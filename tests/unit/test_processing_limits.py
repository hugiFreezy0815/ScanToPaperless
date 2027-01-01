"""Tests for the size limits: a larger file goes to review unchanged, without being rendered (#4, #14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sys
import tempfile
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


class LimitTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        cls.check = importlib.import_module('pdf_check')

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def written(self, **variant: object) -> Path:
        path = self.folder / 'a.pdf'
        reference_run.write_pdf(path, CASE['pages'])
        risky_pdf.apply(path, variant)
        return path

    def test_file_at_the_limit_is_processed_and_above_it_is_not(self) -> None:
        path = self.written(repeat_pages=3, image_pixels=1000)
        size = path.stat().st_size
        for name, limit, status in (('MAX_PAGES', 3, 'REVIEW_PAGE_LIMIT'),
                                    ('MAX_FILE_BYTES', size, 'REVIEW_FILE_LIMIT')):
            with self.subTest(name):
                with patch.object(self.check, name, limit):
                    self.assertEqual(self.check.limit_status(path), '')
                with patch.object(self.check, name, limit - 1):
                    self.assertEqual(self.check.limit_status(path), status)

    def test_image_size(self) -> None:
        self.assertEqual(self.check.limit_status(self.written(image_pixels=10_000)), '')
        self.assertEqual(self.check.limit_status(self.written(image_pixels=10_001)), 'REVIEW_IMAGE_LIMIT')

    def test_image_size_stored_in_a_separate_object(self) -> None:
        path = self.written(image_pixels=10)
        with pymupdf.open(path) as doc:
            [image] = [x for x in range(1, doc.xref_length()) if doc.xref_is_image(x)]
            number = doc.get_new_xref()
            doc.update_object(number, '20000')
            for key in ('Width', 'Height'):
                doc.xref_set_key(image, key, f'{number} 0 R')
            doc.saveIncr()
        self.assertEqual(self.check.limit_status(path), 'REVIEW_IMAGE_LIMIT')

    def test_signed_file_with_gaps_in_the_object_numbers(self) -> None:
        self.assertEqual(self.check.limit_status(self.written(signed=True)), '')
        self.assertEqual(self.check.limit_status(self.written(signed=True, image_pixels=10_001)), 'REVIEW_IMAGE_LIMIT')

    def test_page_size(self) -> None:
        path = self.folder / 'page.pdf'
        for side, status in ((2384, ''), (14400, 'REVIEW_IMAGE_LIMIT')):     # points: A0 width, largest PDF page
            with pymupdf.open() as doc:
                doc.new_page(width=side, height=side)
                doc.save(path)
            self.assertEqual(self.check.limit_status(path), status)

    def test_encrypted_file_keeps_its_own_reason(self) -> None:
        self.assertEqual(self.check.limit_status(self.written(encrypt='user')), '')

    def test_goes_to_review_unchanged_and_can_be_filed_by_hand(self) -> None:
        actions = importlib.import_module('ki_scan_actions')
        root = self.mods['k22'].neue_wurzel(self.folder)
        (root / '00_Eingang').mkdir()
        reference_run._prepare(self.mods, root, CASE)
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        path = self.written(repeat_pages=501).rename(root / '00_Eingang' / 'a.pdf')
        content = path.read_bytes()
        with patch.object(self.scan, 'split', side_effect=AssertionError('must not be split')):
            self.assertTrue(self.scan.process(path, root, reference_run.simulated_model(self.mods, CASE['model'])))
        self.assertFalse(path.exists())
        [item] = actions.review_documents(root)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual(item['grund_code'], 'PDF_ZU_VIELE_SEITEN')
        self.assertIn('500 Seiten', item['grund'])
        self.assertIn(content, [p.read_bytes() for p in (root / '03_Originale').rglob('*.pdf')])
        record = json.loads(Path(item['sidecar']).read_text(encoding='utf-8'))
        self.assertEqual(record['status'], 'REVIEW_PAGE_LIMIT')

        with self.assertRaisesRegex(actions.ActionError, '500 Seiten'):
            actions.request_reanalysis(root, item['pdf'])
        settings = self.scan.load_settings(root)
        values = {'absender': 'Mustertel AG', 'dokumentart': 'Monatsrechnung', 'betreff': 'Januar',
                  'datum': '2026-02-01', 'route': 'wohnen_telekom'}
        filed, _ = actions.finalize_review(root, item, values, self.scan.runtime_config(root, settings), settings)
        self.assertTrue(Path(filed).is_relative_to(self.mods['k22'].ablage(root)))
        self.assertTrue(Path(filed).read_bytes().startswith(content))

    def test_preview_does_not_render_a_huge_image(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no graphical interface here: {exc}')
        preview = SimpleNamespace(canvas=MagicMock(), label=MagicMock(), image='previous')
        preview.canvas.winfo_width.return_value = preview.canvas.winfo_height.return_value = 400
        with patch.object(gui.tk, 'PhotoImage', return_value='rendered'):
            gui.PagePreview.show(preview, self.written(image_pixels=1000))
        self.assertEqual(preview.image, 'rendered')
        with patch.object(pymupdf.Page, 'get_pixmap', side_effect=AssertionError('must not be rendered')) as render:
            gui.PagePreview.show(preview, self.written(image_pixels=16_000))
        render.assert_not_called()
        self.assertIn('Bild zu gross', preview.canvas.configure.call_args.kwargs['text'])


if __name__ == '__main__':
    unittest.main()
