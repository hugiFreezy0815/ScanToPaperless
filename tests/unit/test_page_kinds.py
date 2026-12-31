"""Tests of the test for nearly blank pages that moved from ki_scan_ocr_v46 (refactoring step 3b, item 5).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
ocr = importlib.import_module('ki_scan_ocr_v480')

WHITE = (1, 1, 1)


class PageKindTest(unittest.TestCase):
    """The kind decides whether a page is recognised again and whether it may be removed as blank."""

    def check(self, blank: bool, kind: str, *, text: str = '', color: tuple[float, ...] = (0, 0, 0),
              square: float = 0) -> None:
        with pymupdf.open() as doc:
            page = doc.new_page()
            if text:
                page.insert_text((50, 50), text, color=color)
            if square:
                page.draw_rect(pymupdf.Rect(50, 100, 50 + square, 100 + square), fill=color, color=None)
            self.assertEqual((ocr.near_blank(page), ocr.classify(page)), (blank, kind))

    def test_limits_are_unchanged(self) -> None:
        self.assertEqual((ocr.MIN_ALNUM, ocr.BLANK_INK), (25, 0.0005))

    def test_text_over_an_image_is_a_scan(self) -> None:
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((50, 50), 'Invoice date and provider are visible here.')
            pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 20, 20))
            pixmap.clear_with(0)
            page.insert_image(pymupdf.Rect(100, 100, 200, 200), pixmap=pixmap)
            self.assertEqual(ocr.classify(page), 'scan')

    def test_light_grey_content_is_not_blank(self) -> None:
        self.check(False, 'scan', square=100, color=(0.7, 0.7, 0.7))

    def test_empty_page_and_a_speck_of_dust_are_blank(self) -> None:
        self.check(True, 'leer')
        self.check(True, 'leer', square=5)

    def test_visible_content_without_text_is_a_scan(self) -> None:
        self.check(False, 'scan', square=100)

    def test_a_few_characters_do_not_hide_content(self) -> None:
        self.check(False, 'scan', text='1234', square=100)

    def test_enough_text_is_never_blank(self) -> None:
        self.check(False, 'digital', text='Invoice date and provider are visible here.')

    def test_limit_counts_letters_and_digits_only(self) -> None:
        """Invisible text shows no ink, so only its length decides."""
        self.check(True, 'leer', text='x' * (ocr.MIN_ALNUM - 1) + ' ...---...', color=WHITE)
        self.check(False, 'digital', text='x' * ocr.MIN_ALNUM, color=WHITE)


if __name__ == '__main__':
    unittest.main()
