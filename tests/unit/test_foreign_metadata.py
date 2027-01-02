"""Tests for PDFs whose XML metadata is broken or made to overload the reader (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_unreadable_files as files  # noqa: E402 - found through the path added above

LEVELS = 12
ENTITIES = '<!ENTITY e0 "xxxxxxxxxx">' + ''.join(f'<!ENTITY e{n} "{f"&e{n - 1};" * 10}">' for n in range(1, LEVELS))
METADATA = {
    'not XML': '<x:xmpmeta',
    'entities that grow without end': f'<?xml version="1.0"?><!DOCTYPE a [{ENTITIES}]><a>&e{LEVELS - 1};</a>',
    'local file': '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY f SYSTEM "file:///etc/hosts">]><a>&f;</a>',
}
TIME_LIMIT_S = 60


class ForeignMetadataTest(unittest.TestCase):

    setUpClass = classmethod(files.PipelineTest.setUpClass.__func__)
    setUp, scanned = files.PipelineTest.setUp, files.PipelineTest.scanned

    def with_metadata(self, xml: str, **variant: object) -> Path:
        path = self.scanned(**variant)
        with pymupdf.open(path) as document:
            document.set_xml_metadata(xml)
            document.saveIncr()
        return path

    def test_document_is_filed_and_the_metadata_replaced(self) -> None:
        for number, (kind, xml) in enumerate(METADATA.items()):
            with self.subTest(kind):
                start = time.monotonic()
                case = {**files.CASE, 'pages': [[*files.CASE['pages'][0], f'Exemplar {number}']]}
                with patch.object(files, 'CASE', case):
                    path = self.with_metadata(xml)
                self.assertTrue(self.scan.process(path, self.root, self.model))
                self.assertLess(time.monotonic() - start, TIME_LIMIT_S)
                stored = [p for p in self.stored() if self.scan.read_xmp(p).get('provider')]
                self.assertEqual(len(stored), number + 1)

    def stored(self) -> list[Path]:
        return [p for folder in (self.mods['k22'].ablage(self.root), self.review) for p in folder.rglob('*.pdf')]

    def test_signed_document_in_review_is_still_known(self) -> None:
        """It stays unchanged there. Continuing after an interruption must not store it a second time."""
        for number, (kind, xml) in enumerate(METADATA.items()):
            with self.subTest(kind):
                path = self.with_metadata(xml, signed='no_changes')
                content = path.read_bytes()
                self.assertTrue(self.scan.process(path, self.root, self.model))
                [pdf] = [p for p in self.stored() if p.read_bytes() == content]
                self.assertEqual(self.scan.read_xmp(pdf), {})
                self.assertIn(pdf, self.scan.published_index(self.root).values())
                self.assertEqual(len(self.stored()), number + 1)


if __name__ == '__main__':
    unittest.main()
