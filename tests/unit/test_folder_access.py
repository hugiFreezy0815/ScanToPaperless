"""Tests for the access to the folders with the documents (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPOSITORY / 'src' / 'scantopaperless'), str(REPOSITORY / 'installer')]
import folder_access  # noqa: E402 - found through the path added above


class AccessTest(unittest.TestCase):

    def test_groups_are_recognised(self) -> None:
        user = '(A;OICI;FA;;;S-1-5-21-1-2-3-1001)'
        for entries, expected in (
                ('(A;OICIID;0x1301bf;;;AU)', True), ('(A;OICIID;0x1200a9;;;BU)', True), ('(A;;FA;;;WD)', True),
                ('(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)' + user, False), ('(D;;FA;;;WD)' + user, False),
                ('NO_ACCESS_CONTROL', True)):
            with self.subTest(entries):
                self.assertEqual(folder_access._names_a_group(f'DigitalDocuments\r\nD:AI{entries}\r\n'), expected)

    @unittest.skipUnless(os.name == 'nt', 'access rights of Windows')
    def test_only_the_user_keeps_access(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Dokumente Übersicht'
            inner = folder / 'Muster AG'
            inner.mkdir(parents=True)
            (inner / 'old.pdf').write_bytes(b'x')
            icacls = Path(os.environ['SystemRoot']) / 'System32' / 'icacls.exe'
            subprocess.run([str(icacls), str(folder), '/grant', '*S-1-5-11:(OI)(CI)M', '*S-1-5-32-545:(OI)(CI)RX'],
                           check=True, capture_output=True)
            self.assertTrue(folder_access.is_open(folder))
            self.assertTrue(folder_access.is_open(inner / 'old.pdf'))
            folder_access.restrict(folder)
            (inner / 'new.pdf').write_bytes(b'y')
            for path in (folder, inner, inner / 'old.pdf', inner / 'new.pdf'):
                with self.subTest(path.name):
                    self.assertFalse(folder_access.is_open(path))
            self.assertEqual((inner / 'old.pdf').read_bytes(), b'x')
            (inner / 'old.pdf').unlink()


class InstallerTest(unittest.TestCase):

    def setUp(self) -> None:
        self.installer = importlib.import_module('Install_KI_Scan')
        self.folders = Path('H:/ScanToPaperless'), Path('H:/DigitalDocuments')

    def test_new_installation_restricts_both_folders(self) -> None:
        messages: list[str] = []
        with patch.object(folder_access, 'restrict') as restrict:
            self.installer.restrict_access(self.folders, messages.append)
        self.assertEqual([call.args[0] for call in restrict.call_args_list], list(self.folders))
        self.assertEqual(len(messages), 1)

    def test_problem_is_reported_and_does_not_stop(self) -> None:
        for error in (OSError('x'), subprocess.CalledProcessError(5, 'icacls'), subprocess.TimeoutExpired('icacls', 1)):
            messages: list[str] = []
            with self.subTest(type(error)), patch.object(folder_access, 'restrict', side_effect=error):
                self.installer.restrict_access(self.folders, messages.append)
                self.assertEqual(sum('andere Benutzer' in text for text in messages), 2)

    def test_update_only_gives_a_hint(self) -> None:
        with patch.object(folder_access, 'is_open', side_effect=[False, True]), \
                patch.object(folder_access, 'restrict', side_effect=AssertionError('must not change anything')):
            [hint] = self.installer.access_notes(self.folders)
        self.assertIn(str(self.folders[1]), hint)
        with patch.object(folder_access, 'is_open', side_effect=OSError):
            self.assertEqual(len(self.installer.access_notes(self.folders)), 2)


if __name__ == '__main__':
    unittest.main()
