"""Tests of the helpers that moved from ki_scan_v473 to ki_scan (refactoring step 3b, item 1).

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
    scan = importlib.import_module('ki_scan')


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


if __name__ == '__main__':
    unittest.main()
