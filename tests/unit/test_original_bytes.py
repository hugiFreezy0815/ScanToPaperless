"""Tests for ADR-0003: a file without separator sheets keeps its bytes and its signature in the archive (#4, D-04).

The real pipeline runs in a temporary folder; the AI is simulated and the signatures use a throw-away certificate.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign.fields import SigFieldSpec, append_signature_field

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402
import risky_pdf  # noqa: E402

CASE = case_files.load('R26_*')[0]
INTACT = {'intact': True, 'valid': True, 'modification': 'LTA_UPDATES'}   # only additions that no signature forbids


class PdfTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        cls.pdf_update = importlib.import_module('pdf_update')
        cls.archive = importlib.import_module('ki_scan_archive')

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def written(self, path: Path, pages: list[list[str]] = CASE['pages'], **variant: object) -> Path:
        reference_run.write_pdf(path, pages)
        risky_pdf.apply(path, variant)
        return path


class PipelineTest(PdfTest):

    def setUp(self) -> None:
        super().setUp()
        self.root = self.mods['k22'].neue_wurzel(self.folder)
        (self.root / '00_Eingang').mkdir()
        reference_run._prepare(self.mods, self.root, CASE)
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.model = reference_run.simulated_model(self.mods, CASE['model'])

    def processed(self, **variant: object) -> bytes:
        """Process one file and return its original bytes."""
        path = self.written(self.root / '00_Eingang' / 'a.pdf', **variant)
        content = path.read_bytes()
        self.assertTrue(self.scan.process(path, self.root, self.model))
        self.assertFalse(path.exists())
        self.assertIn(content, [p.read_bytes() for p in (self.root / '03_Originale').rglob('*.pdf')])
        return content

    def filed(self) -> list[Path]:
        return list(self.mods['k22'].ablage(self.root).rglob('*.pdf'))

    def pdfs(self, folder: str) -> list[Path]:
        return list((self.root / folder).rglob('*.pdf'))

    def test_filed_copy_starts_with_the_original_bytes(self) -> None:
        for variant in ({}, {'signed': True}):
            with self.subTest(variant):
                content = self.processed(**variant)
                [filed] = self.filed()
                self.assertTrue(filed.read_bytes().startswith(content))
                record = self.scan.read_xmp(filed)
                self.assertEqual(record['provider'], CASE['model']['sender'])
                self.assertEqual(record.get('signatureStatus'), 'present' if 'signed' in variant else None)
                if 'signed' in variant:
                    self.assertEqual(risky_pdf.signature_status(filed), INTACT)
                filed.unlink()      # otherwise the next variant is a possible duplicate

    def test_encrypted_file_goes_to_review_unchanged_even_without_a_password(self) -> None:
        with patch.object(self.scan, 'prepare_batch', side_effect=AssertionError('no analysis')):
            content = self.processed(encrypt='owner')
        self.assertEqual(self.filed(), [])
        [item] = importlib.import_module('ki_scan_actions').review_documents(self.root)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual(item['daten']['grund_code'], 'PDF_VERSCHLUESSELT')
        self.assertEqual(self.archive.write_check(item['pdf']), 'geschuetzt')
        with self.assertRaises(self.pdf_update.EncryptedError), \
                self.pdf_update.changed_copy(item['pdf'], self.folder / 'b.pdf'):
            pass
        self.assertFalse((self.folder / 'b.pdf').exists())

    def test_locked_signature_field_goes_to_review_unchanged(self) -> None:
        content = self.processed(signed='field_lock')
        self.assertEqual(self.filed(), [])
        [item] = importlib.import_module('ki_scan_actions').review_documents(self.root)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual((item['daten']['grund_code'], item['daten']['signatur']), ('PDF_SIGNATUR_SPERRT', 'locked'))

    def test_later_correction_keeps_the_signature(self) -> None:
        content = self.processed(signed=True)
        [filed] = self.filed()
        self.assertIsNone(self.archive.write_check(filed))
        corrected = self.folder / 'corrected.pdf'
        self.archive.write_pdf(filed, corrected, {'subject': 'Neuer Betreff'}, {'subject': 'Neuer Betreff'})
        self.assertTrue(corrected.read_bytes().startswith(content))
        self.assertEqual(risky_pdf.signature_status(corrected), INTACT)

    def test_signature_without_allowed_changes_goes_to_review_unchanged(self) -> None:
        content = self.processed(signed='no_changes')
        self.assertEqual(self.filed(), [])
        actions = importlib.import_module('ki_scan_actions')
        [item] = actions.review_documents(self.root)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual(item['daten']['grund_code'], 'PDF_SIGNATUR_SPERRT')
        self.assertIn('Signatur', item['grund'])
        self.assertTrue(item['daten']['decision']['facts']['signature_locked'])
        self.assertEqual(self.archive.write_check(item['pdf']), 'signiert')
        # The same file again makes no second review, although the first one carries no part ID.
        again = self.root / '00_Eingang' / 'again.pdf'
        again.write_bytes(content)
        self.assertTrue(self.scan.process(again, self.root, self.model))
        self.assertEqual(self.pdfs('02_Pruefen'), [item['pdf']])

        settings = self.scan.load_settings(self.root)
        values = {'absender': 'Mustertel AG', 'dokumentart': 'Rechnung', 'betreff': 'Januar', 'datum': '2026-02-01',
                  'route': 'wohnen_telekom'}
        with self.assertRaises(self.pdf_update.SignatureLockedError):
            actions.finalize_review(self.root, item, values, self.scan.runtime_config(self.root, settings), settings)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual(self.filed(), [])

    def test_signed_file_with_a_faulty_object_table_goes_to_review_unchanged(self) -> None:
        """The signature is valid, but the PDF library has to repair the file and can only write it anew."""
        path = self.written(self.root / '00_Eingang' / 'a.pdf')
        content = path.read_bytes()
        table = content.index(b'xref\n0 ')
        lines = content[table:].split(b'\n')
        lines[5] = b'%010d' % (int(lines[5][:10]) + 7) + lines[5][10:]       # object 3
        path.write_bytes(content[:table] + b'\n'.join(lines))
        risky_pdf.apply(path, {'signed': True})
        content = path.read_bytes()
        status = risky_pdf.signature_status(path)
        self.assertEqual((status['intact'], status['valid']), (True, True))
        with pymupdf.open(path) as doc:
            self.assertTrue(doc.can_save_incrementally(), 'the fault must not show before the objects are read')
            self.assertFalse(self.pdf_update.can_append(doc))

        self.assertTrue(self.scan.process(path, self.root, self.model))
        self.assertEqual(self.filed(), [])
        [copy] = self.pdfs('02_Pruefen')
        self.assertEqual(copy.read_bytes(), content)
        record = json.loads(copy.with_suffix(self.mods['base'].REVIEW_SUFFIX).read_text(encoding='utf-8'))
        self.assertEqual(record['grund_code'], 'PDF_SIGNATUR_SPERRT')

    def test_unchanged_review_copy_is_recognised_after_an_interruption(self) -> None:
        path = self.written(self.root / '00_Eingang' / 'a.pdf', signed='no_changes')
        with patch.object(self.scan, 'FAULT', 'nach_ablage'), self.assertRaisesRegex(RuntimeError, 'Fehlertest'):
            self.scan.process(path, self.root, self.model)
        [journal] = self.mods['base'].open_batches(self.root)
        self.assertTrue(self.scan.process(None, self.root, self.model, resume_journal=journal))
        [copy] = self.pdfs('02_Pruefen')
        record = json.loads(copy.with_suffix(self.mods['base'].REVIEW_SUFFIX).read_text(encoding='utf-8'))
        self.assertEqual(record['grund_code'], 'PDF_SIGNATUR_SPERRT')

    def test_reason_is_known_everywhere(self) -> None:
        diagnose = importlib.import_module('ki_scan_diagnose')
        self.assertIn('REVIEW_SIGNATURE', diagnose.STATUS)
        self.assertIn('PDF_SIGNATUR_SPERRT', diagnose.CODES)
        self.assertIn('TEXTEBENE_SIGNIERT', diagnose.LAYER_CODES)


class SplitTest(PdfTest):

    def split(self, src: Path, *, marker: int | None = None, drop_blank: bool = False) -> list[Path]:
        with (patch.object(self.scan, 'is_marker', lambda page: page.number == marker),
              patch.object(self.scan, 'event')):
            return [p[0] for p in self.scan.split(src, self.folder, 'token', 'hash', drop_blank)]

    def test_only_a_file_that_stays_whole_keeps_its_bytes(self) -> None:
        pages = [CASE['pages'][0], [], CASE['pages'][0]]
        src = self.written(self.folder / 'a.pdf', pages)
        [whole] = self.split(src)
        self.assertEqual(whole.read_bytes(), src.read_bytes())
        self.assertEqual([len(pymupdf.open(p)) for p in self.split(src, marker=1)], [1, 1])
        self.assertEqual([len(pymupdf.open(p)) for p in self.split(src, drop_blank=True)], [2])

    def test_missing_page_content_is_noticed(self) -> None:
        src = self.written(self.folder / 'a.pdf')
        with pymupdf.open(src) as doc:
            doc.xref_set_key(doc[0].xref, 'Contents', '99999 0 R')
            doc.saveIncr()
        with pymupdf.open(src) as doc:
            self.assertFalse(doc.is_repaired)
        with self.assertRaises(RuntimeError):
            self.split(src)

    def test_blank_pages_of_a_signed_file_stay(self) -> None:
        src = self.written(self.folder / 'a.pdf', [CASE['pages'][0], []], signed=True)
        [whole] = self.split(src, drop_blank=True)
        self.assertEqual(whole.read_bytes(), src.read_bytes())

    def test_text_layer_is_not_added_to_a_signed_file(self) -> None:
        ocr = self.mods['ocr'] if 'ocr' in self.mods else importlib.import_module('ki_scan_ocr')
        word = ocr.Word('Rechnung', 95.0, 100, 100, 200, 40, 1, 1, 1)
        page = SimpleNamespace(page=1, source='tesseract', words=[word], image_px=(1654, 2339), ocr_text='Rechnung')
        for signed in (False, True):
            src = self.written(self.folder / f'{signed}.pdf', [[]], signed=signed)
            with patch.object(ocr, 'verify_page_text', return_value=(True, '')):
                best, changed, notes = ocr.embed_text_layer(src, self.folder / f'text-{signed}.pdf',
                                                            SimpleNamespace(pages=[page]))
            self.assertEqual(changed, [] if signed else [1], notes)
            self.assertEqual([n['code'] for n in notes], ['TEXTEBENE_SIGNIERT'] if signed else [])
            self.assertTrue(best.read_bytes().startswith(src.read_bytes()))


class SignatureTest(PdfTest):

    def signed(self, path: Path) -> bool:
        with pymupdf.open(path) as doc:
            return self.pdf_update.is_signed(doc)

    def test_signature_is_found_without_the_optional_flag(self) -> None:
        def without_flag(form: generic.DictionaryObject, key: str, value: object) -> None:
            if key != '/SigFlags':
                set_item(form, key, value)

        set_item = generic.DictionaryObject.__setitem__
        with patch.object(generic.DictionaryObject, '__setitem__', without_flag):
            src = self.written(self.folder / 'a.pdf', signed=True)
        self.assertNotIn(b'SigFlags', src.read_bytes())
        self.assertTrue(self.signed(src))

    def test_empty_signature_field_is_no_signature(self) -> None:
        src = self.written(self.folder / 'a.pdf')
        writer = IncrementalPdfFileWriter(io.BytesIO(src.read_bytes()))
        append_signature_field(writer, SigFieldSpec('Signature1'))
        with src.open('wb') as out:
            writer.write(out)
        with pymupdf.open(src) as doc:
            self.assertGreater(doc.get_sigflags(), 0)
        self.assertFalse(self.signed(src))


    def test_status_for_the_records(self) -> None:
        status = self.pdf_update.signature_status
        for signed, expected in ((None, ''), (True, 'present'), ('no_changes', 'locked'), ('field_lock', 'locked')):
            with self.subTest(signed):
                self.assertEqual(status(self.written(self.folder / 'a.pdf', signed=signed)), expected)
        self.assertEqual(status(self.written(self.folder / 'b.pdf', encrypt='user')), 'unknown')
        (self.folder / 'c.pdf').write_bytes(b'no PDF')
        self.assertEqual(status(self.folder / 'c.pdf'), 'unknown')

    def test_status_of_a_part_after_splitting_is_broken(self) -> None:
        src = self.written(self.folder / 'a.pdf', CASE['pages'] * 2, signed=True)
        with pymupdf.open(src) as doc, pymupdf.open() as part:
            part.insert_pdf(doc, from_page=0, to_page=0)
            part.save(self.folder / 'part.pdf', garbage=3, deflate=True)
        self.assertEqual(self.pdf_update.signature_status(self.folder / 'part.pdf'), 'broken')


class ChangedCopyTest(PdfTest):

    def test_error_leaves_no_file(self) -> None:
        src, dest = self.written(self.folder / 'a.pdf'), self.folder / 'b.pdf'
        content = src.read_bytes()
        with self.assertRaises(ZeroDivisionError), self.pdf_update.changed_copy(src, dest):
            raise ZeroDivisionError
        self.assertFalse(dest.exists())
        with patch.object(self.pdf_update, '_starts_with', return_value=False), self.assertRaises(RuntimeError), \
                self.pdf_update.changed_copy(src, dest):
            pass
        self.assertFalse(dest.exists())
        self.assertEqual(src.read_bytes(), content)

    def test_repaired_file_is_written_anew(self) -> None:
        src, dest = self.written(self.folder / 'a.pdf'), self.folder / 'b.pdf'
        src.write_bytes(src.read_bytes().replace(b'startxref', b'startxxxx'))
        with self.pdf_update.changed_copy(src, dest) as doc:
            doc.set_metadata({'title': 'T'})
        with pymupdf.open(dest) as doc:
            self.assertFalse(doc.is_repaired)
            self.assertEqual((doc.metadata['title'], len(doc)), ('T', len(CASE['pages'])))

    def test_permission_is_found_in_separate_objects(self) -> None:
        for permission, allowed in ((1, False), (2, True), (3, True)):
            with self.subTest(permission), pymupdf.open() as doc:
                doc.new_page()
                params, reference, signature = (doc.get_new_xref() for _ in range(3))
                doc.update_object(params, f'<</Type/TransformParams/V/1.2/P {permission}>>')
                doc.update_object(reference, f'<</TransformMethod/DocMDP/TransformParams {params} 0 R'
                                             f'/Data {doc.pdf_catalog()} 0 R>>')
                doc.update_object(signature, f'<</Type/Sig/Reference[{reference} 0 R]>>')
                doc.xref_set_key(doc.pdf_catalog(), 'Perms', f'<</DocMDP {signature} 0 R>>')
                self.assertEqual(self.pdf_update.allows_updates(doc), allowed)


if __name__ == '__main__':
    unittest.main()
