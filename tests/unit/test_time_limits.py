"""Tests for the time limits: a PDF that hangs or crashes MuPDF, and an analysis that takes too long (#14).

The checking process is real; a small script makes it hang or crash for certain file names.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pymupdf

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402
import risky_pdf  # noqa: E402

CASE = case_files.load('R31_*')[0]
STUB = """
import os, sys
sys.path.insert(0, {source!r})
import pdf_check
real = pdf_check.try_out
def try_out(path, page_done):
    name = os.path.basename(path)
    with open({log!r}, 'a') as log:
        log.write(name + '\\n')
    marker = path + '.seen'
    if 'once' in name and not os.path.exists(marker):
        open(marker, 'w').close()
        os._exit(3)
    if 'hang' in name:
        page_done()
        while True:
            pass
    if 'crash' in name:
        os.abort()
    return real(path, page_done)
pdf_check.try_out = try_out
pdf_check.serve()
"""


class Base(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        cls.check = importlib.import_module('pdf_check')
        cls.actions = importlib.import_module('ki_scan_actions')

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.checker = self.check.Checker()
        self.addCleanup(self.checker.stop)

    def written(self, name: str, **variant: object) -> Path:
        path = self.folder / name
        reference_run.write_pdf(path, CASE['pages'])
        risky_pdf.apply(path, variant)
        return path

    def use_stub(self) -> Path:
        stub, log = self.folder / 'stub.py', self.folder / 'checked.txt'
        stub.write_text(STUB.format(source=str(Path(self.check.__file__).parent), log=str(log)), encoding='utf-8')
        context = patch.object(self.check, 'SCRIPT', stub)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return log


class CheckerTest(Base):

    def test_one_process_checks_many_files(self) -> None:
        self.assertEqual(self.checker.check(self.written('Prüfung – é.pdf')), '')
        process = self.checker.process
        self.assertEqual(self.checker.check(self.written('b.pdf', repeat_pages=501)), 'REVIEW_PAGE_LIMIT')
        for variant in ({'not_a_pdf': True}, {'encrypt': 'user'}, {'truncate': 0.6}):
            self.assertEqual(self.checker.check(self.written('c.pdf', **variant)), '')   # reason: pipeline
        self.assertIs(self.checker.process, process)
        self.assertIsNone(process.poll())

    def test_hang_and_crash_are_tried_twice_and_the_next_file_works(self) -> None:
        log = self.use_stub()
        with patch.object(self.check, 'PAGE_LIMIT_S', 1.5):     # only here: a crash can take longer to be noticed
            self.assertEqual(self.checker.check(self.written('hang.pdf')), 'REVIEW_PDF_TIME')
        self.assertEqual(self.checker.check(self.written('crash.pdf')), 'REVIEW_PDF_CRASH')
        self.assertEqual(self.checker.check(self.written('once.pdf')), '')
        self.assertEqual(self.checker.check(self.written('good.pdf')), '')
        self.assertEqual(log.read_text().split(),
                         ['hang.pdf'] * 2 + ['crash.pdf'] * 2 + ['once.pdf'] * 2 + ['good.pdf'])

    def with_content(self, name: str, content: bytes, **variant: object) -> Path:
        """A readable PDF with extra page content, for which MuPDF prints messages."""
        path = self.written(name, **variant)
        with pymupdf.open(path) as doc:
            number = doc.get_new_xref()
            doc.update_object(number, '<<>>')
            doc.update_stream(number, content)
            streams = ' '.join(f'{x} 0 R' for x in (number, *doc[0].get_contents()))
            doc.xref_set_key(doc[0].xref, 'Contents', f'[{streams}]')
            doc.saveIncr()
        return path

    def test_text_of_the_file_in_messages_is_no_answer(self) -> None:
        for content in (b'/A#0Adone#20REVIEW_X Do\n', b'/A#0Adone#20 Do\n', b'/Gr#FCn gs /CS#FC cs\n'):
            with self.subTest(content):
                self.checker.stop()     # no answers left from the case before
                self.assertEqual(self.checker.check(self.with_content('a.pdf', content)), '')
                # An answer too many would be taken for the answer to the next file.
                self.assertEqual(self.checker.check(self.written('b.pdf', repeat_pages=501)), 'REVIEW_PAGE_LIMIT')

    def test_process_ends_with_the_program(self) -> None:
        self.checker.check(self.written('a.pdf'))
        self.checker.process.stdin.close()      # what the system does when the program ends or is killed
        self.assertEqual(self.checker.process.wait(timeout=20), 0)

    def test_check_that_cannot_start_is_not_the_fault_of_the_file(self) -> None:
        broken = self.folder / 'broken.py'
        broken.write_text('raise SystemExit(1)')
        with patch.object(self.check, 'SCRIPT', broken), self.assertRaises(OSError):
            self.checker.check(self.written('a.pdf'))


class PipelineTest(Base):

    def setUp(self) -> None:
        super().setUp()
        self.root = self.mods['k22'].neue_wurzel(self.folder)
        (self.root / '00_Eingang').mkdir()
        reference_run._prepare(self.mods, self.root, CASE)
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods),
                        patch.object(self.check, 'CHECKER', self.checker)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.model = reference_run.simulated_model(self.mods, CASE['model'])

    def test_file_that_crashes_is_never_opened_by_the_program(self) -> None:
        self.use_stub()
        path = self.written('a.pdf').rename(self.root / '00_Eingang' / 'a.pdf')
        content = path.read_bytes()
        with patch.object(self.checker, 'check', return_value='REVIEW_PDF_CRASH'):
            self.assertTrue(self.scan.process(path, self.root, self.model))
        [item] = self.actions.review_documents(self.root)
        self.assertEqual((item['grund_code'], item['pdf'].read_bytes()), ('PDF_ABSTURZ', content))
        self.assertFalse(path.exists())
        archive = importlib.import_module('ki_scan_bestand')
        with patch.object(pymupdf, 'open', side_effect=AssertionError('must not be opened')):
            self.assertEqual(archive.document_details(self.root, item['pdf'])[-1][0], 'Lesbarkeit')
            self.assertEqual(self.scan.published_index(self.root), {})
            for action in (lambda: self.actions.request_reanalysis(self.root, item['pdf']),
                           lambda: self.actions.manual_split(self.root, item['pdf'], [1]),
                           lambda: self.actions.finalize_review(self.root, item, {}, {}, {})):
                with self.assertRaisesRegex(self.actions.ActionError, 'nicht sicher'):
                    action()

    def test_other_files_of_the_group_are_filed(self) -> None:
        inbox = self.root / '00_Eingang'
        files = [self.written(n).rename(inbox / n) for n in ('1.pdf', '2.pdf')]
        files[1].write_bytes(files[1].read_bytes() + b'\n')
        with patch.object(self.checker, 'check', side_effect=['REVIEW_PDF_TIME', '']):
            self.assertTrue(self.scan.process_group(files, self.root, self.model))
        self.assertEqual([r['grund_code'] for r in self.actions.review_documents(self.root)], ['PDF_ZEITLIMIT'])
        self.assertEqual(len(list(self.mods['k22'].ablage(self.root).rglob('*.pdf'))), 1)

    def test_reanalysis_checks_the_file_first(self) -> None:
        path = self.written('a.pdf').rename(self.root / '00_Eingang' / 'a.pdf')
        self.assertTrue(self.scan.process(path, self.root, self.model))
        [filed] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
        for status, result in (('REVIEW_IMAGE_LIMIT', 'fehlgeschlagen'), ('', 'ergebnis_bereit')):
            with self.subTest(status):
                request = self.actions.request_reanalysis(self.root, filed)
                with (patch.object(self.checker, 'check', return_value=status) as check,
                      patch.object(self.scan, 'prepare_batch', wraps=self.scan.prepare_batch) as prepare):
                    self.scan.reanalyse_pending(self.root, self.model)
                check.assert_called_once()
                self.assertEqual(prepare.called, not status)
                [state] = [r['status'] for r in self.actions.requests(self.root) if r['id'] == request]
                self.assertEqual(state, result)

    def test_preview_does_not_open_it(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no graphical interface here: {exc}')
        pdf = self.written('a.pdf')
        pdf.with_suffix(self.scan.REVIEW_SUFFIX).write_text(json.dumps({'status': 'REVIEW_PDF_TIME'}), encoding='utf-8')
        preview = SimpleNamespace(canvas=MagicMock(), label=MagicMock(), image='previous')
        with patch.object(pymupdf, 'open', side_effect=AssertionError('must not be opened')) as opened:
            gui.PagePreview.show(preview, pdf)
        opened.assert_not_called()

    def test_analysis_over_the_limit_goes_to_review_at_any_request(self) -> None:
        """Whichever request the limit hits, the document is never filed, and the next document is not affected."""
        km = importlib.import_module('ki_scan_model')
        simulated = self.model
        requests = []
        limit_at = None

        class TimedModel(km.Model):
            def switch(self, model: str | None) -> None:
                self.active = model

            def api(self, path: str, data: dict | None = None, timeout: float | None = None) -> dict:
                requests.append(path)
                if len(requests) == limit_at:
                    self.document_end = time.monotonic() - 1        # this request took too long
                prompt = data['prompt'].split('\n\nAUFGABE:\n')
                answer = simulated(data['model'], prompt[1], prompt[0], data['format'])
                return {'response': json.dumps(answer), 'done_reason': 'stop'}

        def run() -> tuple[list[str], int]:
            requests.clear()
            for filed in self.mods['k22'].ablage(self.root).rglob('*.pdf'):
                filed.unlink()      # otherwise the document is a possible duplicate
            path = self.root / '00_Eingang' / 'a.pdf'
            path.write_bytes(self.written('x.pdf').read_bytes() + b'\n' * run.count)
            run.count += 1
            known = {r['pdf'] for r in self.actions.review_documents(self.root)}
            self.assertTrue(self.scan.process(path, self.root, TimedModel(1)))
            codes = [r['grund_code'] for r in self.actions.review_documents(self.root) if r['pdf'] not in known]
            return codes, len(list(self.mods['k22'].ablage(self.root).rglob('*.pdf')))
        run.count = 0

        self.assertEqual(run(), ([], 1))
        count = len(requests)
        self.assertGreater(count, 2)
        for limit_at in range(1, count):
            with self.subTest(limit_at):
                self.assertEqual(run(), (['ANALYSE_ZEITLIMIT'], 0))
                self.assertEqual(len(requests), limit_at)
        limit_at = None
        self.assertEqual(run(), ([], 1))

    def test_time_adds_up_over_both_models(self) -> None:
        km = importlib.import_module('ki_scan_model')
        call = km.Model(1)
        call.begin_document(km.DOCUMENT_LIMIT_S + 1, teil=1)
        with self.assertRaises(km.DocumentTimeLimitError):
            call('qwen3.5:9b', 'system', '{}', {})
        self.assertTrue(call.time_is_up)
        call.begin_document(0.0, teil=2)
        self.assertFalse(call.time_is_up)

    def test_time_of_the_text_recognition_counts(self) -> None:
        """Pages over the limit are not recognised, and the document goes to review without a request to the AI."""
        km = importlib.import_module('ki_scan_model')
        ocr = importlib.import_module('ki_scan_ocr')
        recognised = []

        def slow(*_args: object) -> list:
            recognised.append(1)
            clock[0] += km.DOCUMENT_LIMIT_S
            return []
        clock = [0]
        paths = [self.folder / 'long.pdf', self.folder / 'next.pdf']
        for path, count in zip(paths, (4, 1), strict=True):
            reference_run.write_pdf(path, CASE['pages'][:1] * count)
        engine = ocr.OcrEngine({'ocr_parallel': 1, 'ocr_strategie': 'immer_neu'}, runner=slow)
        with patch.object(ocr, 'classify', return_value='scan'), patch.object(ocr, 'tesseract_exe', return_value=''), \
                patch.object(ocr, 'time', SimpleNamespace(monotonic=lambda: clock[0])):
            long, other = engine.run(paths)
        self.assertEqual([p.error for p in long.pages][1:], ['OCR_ZEITLIMIT'] * 3)
        self.assertEqual((long.elapsed_s, len(recognised)), (km.DOCUMENT_LIMIT_S, 2))
        self.assertNotEqual(other.pages[0].error, 'OCR_ZEITLIMIT')      # each document has its own limit

        class UsedModel(km.Model):
            def api(self, *_args: object, **_options: object) -> dict:
                raise AssertionError('no time left for a request')
        path = self.root / '00_Eingang' / 'a.pdf'
        path.write_bytes(self.written('x.pdf').read_bytes())
        with patch.object(ocr.DocResult, 'elapsed_s', km.DOCUMENT_LIMIT_S + 1):
            self.assertTrue(self.scan.process(path, self.root, UsedModel(1)))
        self.assertEqual([r['grund_code'] for r in self.actions.review_documents(self.root)], ['ANALYSE_ZEITLIMIT'])

    def test_reasons_are_known_everywhere(self) -> None:
        diagnose = importlib.import_module('ki_scan_diagnose')
        for status in ('REVIEW_PDF_TIME', 'REVIEW_PDF_CRASH', 'REVIEW_TIME_LIMIT'):
            self.assertIn(status, diagnose.STATUS)
            self.assertIn(self.scan.REASON_CODES[status], diagnose.CODES)
            self.assertIn(self.scan.REASON_CODES[status], self.actions.REASON_TEXT)


if __name__ == '__main__':
    unittest.main()
