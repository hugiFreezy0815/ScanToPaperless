"""Tests for the search for personal data in the repository (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'ci'))
import check_repository  # noqa: E402 - found through the path added above


class CheckRepositoryTest(unittest.TestCase):

    def found(self, text: str, name: str = 'notes.md') -> list[str]:
        return list(check_repository.findings(name, text.encode()))

    def test_personal_data_is_found(self) -> None:
        # Put together here, so that this file passes the check itself.
        for label, text in (('e-mail address', 'muster' + '@gmail.com'), ('IBAN', 'CH56 0483 5012 3456 ' + '7800 9'),
                            ('IBAN', 'DE02 1203 0000 0000 ' + '2020 51'),
                            ('IBAN', 'DE02 1203 0000 0000 ' + '2020 51 EUR'),
                            ('IBAN', 'CH5604835012345678' + '009 CHF'),
                            ('IBAN', 'DE02 1203 0000 0000 ' + '2020 51 CH93 0076 2011 6238 5295 7'),
                            ('phone number', '+41 79 ' + '123 45 67'), ('phone number', '0049 (0)30 ' + '1234567'),
                            ('phone number', '079 ' + '123 45 67'),
                            ('Swiss insurance number', '756.9217.' + '0769.85')):
            with self.subTest(label):
                [finding] = self.found(f'first line\n{text}, more')
                self.assertEqual(finding, f'notes.md:2: {label}')

    def test_synthetic_data_is_allowed(self) -> None:
        for text in ('info@example.com', 'a.b@bank.example', 'CH93 0076 2011 6238 5295 7', 'CH56 0483 5012 3456 7800 0',
                     '756.1234.5678.90', '756.1234.5678.97', '2026-05-01 10 20 30 40', 'uses: actions/checkout@v4'):
            with self.subTest(text):
                self.assertEqual(self.found(text), [])

    def test_documents_are_not_allowed(self) -> None:
        for name in ('scan.pdf', 'tests/Scan.PNG', 'archive.db', 'noextension'):
            with self.subTest(name):
                self.assertEqual(len(self.found('', name)), 1)
        self.assertEqual(self.found('', '.gitignore'), [])


class PinnedDownloadsTest(unittest.TestCase):

    def test_workflows_only_use_fixed_versions(self) -> None:
        for path in (ROOT / '.github' / 'workflows').glob('*.yml'):
            text = path.read_text(encoding='utf-8')
            for line in text.splitlines():
                with self.subTest(path.name, line=line):
                    if 'uses:' in line:
                        self.assertRegex(line, r'@[0-9a-f]{40} # v\d+\.\d+\.\d+$')
                    if 'pip install' in line:
                        self.assertRegex(line, r' --require-hashes -r requirements[/\\]\w+\.txt$')


if __name__ == '__main__':
    unittest.main()
