"""Tests for the access to the folders with the documents (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPOSITORY / 'src' / 'scantopaperless'), str(REPOSITORY / 'installer'),
                str(REPOSITORY / 'tests' / 'reference')]
import reference_run  # noqa: E402 - both found through the path added above

import folder_access  # noqa: E402


class AccessTest(unittest.TestCase):

    def test_groups_are_recognised(self) -> None:
        user = '(A;OICI;FA;;;S-1-5-21-1-2-3-1001)'
        for entries, expected in (
                ('(A;OICIID;0x1301bf;;;AU)', True), ('(A;OICIID;0x1200a9;;;BU)', True), ('(A;;FA;;;WD)', True),
                ('(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)' + user, False), ('(D;;FA;;;WD)' + user, False),
                ('(A;OICI;0x1200a9;;;DU)' + user, True), ('(A;OICI;0x1200a9;;;S-1-5-21-1-2-3-513)', True),
                ('(A;OICI;0x1200a9;;;S-1-5-113)', True), ('(A;OICI;FA;;;S-1-5-21-1-2-3-1513)', False),
                ('NO_ACCESS_CONTROL', True)):
            with self.subTest(entries):
                self.assertEqual(folder_access._names_a_group(f'DigitalDocuments\r\nD:AI{entries}\r\n'), expected)

    def test_only_groups_with_access_are_removed(self) -> None:
        open_folder = 'D:(A;OICI;FA;;;SY)(A;OICI;FA;;;DU)(A;OICI;FA;;;BU)(A;OICI;FA;;;S-1-5-21-9-9-9-513)'
        for entries, removed in ((open_folder, {'*S-1-5-21-1-2-3-513', '*S-1-5-32-545', '*S-1-5-21-9-9-9-513'}),
                                 ('D:(A;OICI;FA;;;SY)', None)):
            with self.subTest(entries), patch.object(folder_access, 'os', SimpleNamespace(name='nt')), \
                    patch.object(folder_access, '_user', return_value='S-1-5-21-1-2-3-1001'), \
                    patch.object(folder_access, '_entries', side_effect=[entries, 'D:(A;OICI;FA;;;SY)']), \
                    patch.object(folder_access, '_run') as run:
                folder_access.restrict('folder')
                calls = [set(call.args[3:]) for call in run.call_args_list if '/remove:g' in call.args]
                self.assertEqual(calls, [removed] if removed else [])

    @unittest.skipUnless(os.name == 'nt', 'access rights of Windows')
    def test_only_the_user_keeps_access(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'Dokumente Übersicht'
            inner = folder / 'Muster AG'
            inner.mkdir(parents=True)
            (inner / 'old.pdf').write_bytes(b'x')
            icacls = Path(os.environ['SystemRoot']) / 'System32' / 'icacls.exe'
            subprocess.run([str(icacls), str(folder), '/grant', '*S-1-5-11:(OI)(CI)M', '*S-1-5-32-545:(OI)(CI)RX',
                            '*S-1-5-113:(OI)(CI)RX'],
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


class InstallationTest(unittest.TestCase):

    def setUp(self) -> None:
        self.mods = reference_run.engine._import_product()
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.target = Path(folder.name) / 'Backup'
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))

    def back_up(self, restrict: Any) -> tuple[Path, str]:
        operation = importlib.import_module('ki_scan_betrieb')
        with patch.object(operation.folder_access, 'restrict', restrict), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            return operation.vollsicherung(self.root, self.target), output.getvalue()

    def test_backup_is_closed_before_the_first_copy(self) -> None:
        contents: list[tuple[Path, list[Path]]] = []
        backup, output = self.back_up(lambda folder: contents.append((folder, list(folder.iterdir()))))
        self.assertEqual((contents, output), ([(backup, [])], ''))

    def test_backup_runs_although_its_folder_stays_open(self) -> None:
        for error in (OSError('x'), subprocess.CalledProcessError(5, 'icacls')):
            with self.subTest(type(error)):
                backup, output = self.back_up(Mock(side_effect=error))
                self.assertIn(f'{backup}: auch andere Benutzer', output)
                self.assertTrue(list(backup.rglob('*.json')))

    def test_check_before_an_update_shows_the_hint(self) -> None:
        installer = importlib.import_module('Install_KI_Scan')
        with patch.object(installer, 'access_notes', return_value=['open']), \
                patch.object(installer, 'detect', return_value='V4.8.0'):
            self.assertIn('open', installer.preflight(self.root, require_models=False)[1])


if __name__ == '__main__':
    unittest.main()
