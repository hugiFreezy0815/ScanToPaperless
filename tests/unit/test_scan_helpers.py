"""Tests of the helpers that moved from ki_scan_v473 to ki_scan_v480 (refactoring step 3b, item 1).

They cover the branches the regression suite does not reach. Usage (from the repository root):
python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
import qrcode

REPOSITORY = Path(__file__).resolve().parents[2]
_isolation = tempfile.TemporaryDirectory()
unittest.addModuleCleanup(_isolation.cleanup)
sys.path.insert(0, str(REPOSITORY / 'src' / 'scantopaperless'))
# The product reads its root folder on import. It must never find a real installation here.
with patch.dict(os.environ, KI_SCAN_ROOT=_isolation.name):
    scan = importlib.import_module('ki_scan_v480')


def _add_separator(document: pymupdf.Document, text: str) -> None:
    image = io.BytesIO()
    qrcode.make(text).save(image, format='PNG')
    document.new_page().insert_image(pymupdf.Rect(150, 150, 450, 450), stream=image.getvalue())


class SplitTest(unittest.TestCase):
    """Separator sheets and blank pages."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def page_ranges(self, separator: str, *, drop_blank: bool) -> list[tuple[int, int]]:
        """Split text, blank page, separator, text and return the page range of every part."""
        source = self.root / 'scan.pdf'
        with pymupdf.open() as document:
            document.new_page().insert_text((50, 50), 'Erste Seite mit synthetischem Text')
            document.new_page()
            _add_separator(document, separator)
            document.new_page().insert_text((50, 50), 'Letzte Seite mit synthetischem Text')
            document.save(source)
        return [pages for _, _, pages in scan.split(source, self.root, 'token', 'hash', drop_blank)]

    def test_separator_splits_and_blank_page_stays_by_default(self) -> None:
        self.assertEqual(self.page_ranges(scan.MARK, drop_blank=False), [(1, 2), (4, 4)])

    def test_blank_page_is_dropped_only_when_switched_on(self) -> None:
        self.assertEqual(self.page_ranges(scan.MARK, drop_blank=True), [(1, 1), (4, 4)])

    def test_other_qr_code_does_not_split(self) -> None:
        self.assertEqual(self.page_ranges(scan.MARK + 'x', drop_blank=False), [(1, 4)])


class FolderReasonTest(unittest.TestCase):
    """Reason shown when a confirmed category does not lead to an archive folder (F28)."""

    ROW = {'classified': {'route': 'r', 'entity': 'e'}, '_source': 'text'}

    def reason(self, error: Exception | None) -> dict | None:
        with patch.object(scan.v46, 'proposed_destination', side_effect=error):
            return scan.folder_reason(Path(), self.ROW, {})

    def test_known_errors_have_their_own_code(self) -> None:
        for message, code in (('Ambiguous existing archive folder', 'MEHRDEUTIGER_ARCHIVORDNER'),
                              ('Similar archive entity; verify', 'NAMENSKONFLIKT_ORDNER'),
                              ('Different provider legal form', 'NAMENSKONFLIKT_ORDNER'),
                              ('Archive entity not verified in text', 'FAHRZEUG_NICHT_ZUGEORDNET'),
                              ('Path budget exceeded', 'PFAD_ZU_LANG'),
                              ('Archive path too long', 'PFAD_ZU_LANG')):
            with self.subTest(message):
                reason = self.reason(ValueError(message))
                self.assertEqual((reason['code'], reason['fehler']), (code, message))

    def test_unknown_error_is_technical(self) -> None:
        self.assertEqual(self.reason(OSError('disk'))['code'], 'TECHNISCHER_FEHLER')

    def test_no_reason_without_an_error_or_a_category(self) -> None:
        self.assertIsNone(self.reason(None))
        self.assertIsNone(scan.folder_reason(Path(), {}, {}))

    def test_review_file_keeps_the_proposal_and_the_reason(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            document = Path(folder) / 'document.pdf'
            document.write_bytes(b'synthetic')
            row = {'status': 'IDENTITY_VALID', 'classified': {'route': 'r', 'entity': 'e'}, 'proposed_path': 'A/e'}
            scan.note_folder_problem(row, {'code': 'PFAD_ZU_LANG'})
            record = scan.review_record(document, row, 'token', 'batch', 'part')
        self.assertEqual((record['schema'], record['version']), (scan.REVIEW_SCHEMA, scan.VERSION))
        self.assertEqual(record['grund_code'], 'PFAD_ZU_LANG')
        self.assertEqual(record['felder']['kategorie'],
                         {'route': 'r', 'entity': 'e', 'pfad': 'A/e', 'status': 'geprueft',
                          'hinweis': 'Kategorie bestaetigt, Archivordner ungeklaert'})


if __name__ == '__main__':
    unittest.main()
