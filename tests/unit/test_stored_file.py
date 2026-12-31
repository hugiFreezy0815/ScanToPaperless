"""Tests for the comparison of a stored file with the approved folder and name (#8).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_sender_folders as folders  # noqa: E402 - found through the path added above


class CheckTest(folders.Base):

    def test_check(self) -> None:
        module = importlib.import_module('stored_file')
        folder = self.documents / 'A'
        folder.mkdir()
        for name in ('a_b_C.pdf', 'a_b_C_002.pdf', 'a_b_C_x.pdf', 'other.pdf'):
            (folder / name).write_bytes(b'x')
        for name in ('a_b_C.pdf', 'a_b_C_002.pdf'):
            module.check(folder / name, folder, 'a_b_C')
        for path, target in ((folder / 'missing.pdf', folder), (folder / 'A_B_c.pdf', folder),
                             (folder / 'other.pdf', folder), (folder / 'a_b_C_x.pdf', folder),
                             (folder / 'a_b_C.pdf', self.documents)):
            with self.subTest(path.name), self.assertRaises(module.MismatchError):
                module.check(path, target, 'a_b_C')


class FilingTest(folders.Pipeline):

    def setUp(self) -> None:
        super().setUp()
        self.publish = self.scan.publish

    def wrong_name(self, source: Path, folder: Path, stem: str) -> Path:
        """Store archive documents under another name, as if something had renamed them."""
        return self.publish(source, folder, stem if folder.name == '02_Pruefen' else 'wrong_' + stem)

    def test_new_document_goes_to_review(self) -> None:
        with patch.object(self.scan, 'publish', self.wrong_name):
            pdf = self.process(folders.STATEMENT)
        self.assertEqual(pdf.parent.name, '02_Pruefen')
        self.assertEqual(list(self.documents.rglob('*.pdf')), [])
        [record] = pdf.parent.glob('*' + self.scan.REVIEW_SUFFIX)
        record = json.loads(record.read_text(encoding='utf-8'))
        self.assertEqual((record['status'], record['grund_code']), ('REVIEW_TECHNICAL', 'TECHNISCHER_FEHLER'))
        self.assertIn('Die Datei heisst wrong_', record['grund'])

    def test_correction_is_undone(self) -> None:
        pdf = self.process(folders.STATEMENT)
        content = pdf.read_bytes()
        with patch.object(self.scan, 'publish', self.wrong_name), self.assertRaisesRegex(Exception, 'Die Datei heisst'):
            self.correct(pdf, betreff='Neu')
        self.assertEqual([p.name for p in self.documents.rglob('*.pdf')], [pdf.name])
        self.assertEqual(pdf.read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
