"""Tests for the backup with its earlier states, and for bringing it back (#11).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import io
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_archive_location as location_tests  # noqa: E402 - found through the path added above

STATEMENT = location_tests.STATEMENT


class BackupTest(location_tests.Base):

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.backup = importlib.import_module('backup')
        cls.database = importlib.import_module('ki_scan_db')

    def setUp(self) -> None:
        super().setUp()
        for folder in ('02_Pruefen', '03_Originale'):
            (self.root / folder).mkdir(exist_ok=True)
        self.drive = self.folder / 'drive'
        self.drive.mkdir()
        self.store = self.drive / self.backup.FOLDER
        patcher = patch.object(self.backup, '_same_drive', return_value=False)      # the test has one drive only
        patcher.start()
        self.addCleanup(patcher.stop)

    def process(self, name: str = 'a.pdf') -> Path:
        location_tests.reference_run._prepare(self.mods, self.root, STATEMENT)
        path = self.root / '00_Eingang' / name
        location_tests.reference_run.write_pdf(path, STATEMENT['pages'])
        model = location_tests.reference_run.simulated_model(self.mods, STATEMENT['model'])
        self.assertTrue(self.scan.process(path, self.root, model))
        [document] = self.documents.rglob('*.pdf')
        return document

    def document(self, name: str, content: bytes) -> Path:
        path = self.documents / 'Muster AG' / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content)
        return path

    def contents(self) -> set[Path]:
        return {path for path in (self.store / self.backup.CONTENTS).rglob('*') if path.is_file()}

    def restored(self, name: str = '', **folders: Path) -> tuple[Path, Path, list[str]]:
        root = folders.get('root', self.folder / 'new' / 'ScanToPaperless')
        archive = folders.get('archive', self.folder / 'new' / 'DigitalDocuments')
        return root, archive, self.backup.restore(self.drive, root, archive, name)

    # ------------------------------------------------------------ backup and the way back
    def test_everything_comes_back_and_works(self) -> None:
        pdf = self.process()
        self.reanalysis.index_archive(self.root, full=True)
        content, name, changed = pdf.read_bytes(), pdf.relative_to(self.documents), pdf.stat().st_mtime_ns
        original = [p.read_bytes() for p in (self.root / '03_Originale').rglob('*.pdf')]
        trace = self.history.trace(self.root, self.history.document_id(self.scan.read_xmp(pdf)))
        self.assertTrue(trace)
        self.assertEqual(len(self.database.documents(self.root)), 1)
        self.backup.run(self.root, self.drive)
        shutil.rmtree(self.root)
        shutil.rmtree(self.documents)
        root, archive, problems = self.restored()
        self.assertEqual(problems, [])
        self.assertEqual(((archive / name).read_bytes(), (archive / name).stat().st_mtime_ns), (content, changed))
        self.assertEqual([p.read_bytes() for p in (root / '03_Originale').rglob('*.pdf')], original)
        self.assertEqual(self.location.folder(root), archive)
        self.assertFalse(self.operation.startpruefung(root)['blockiert'])
        self.assertEqual(self.history.trace(root, self.history.document_id(self.scan.read_xmp(archive / name))), trace)

    def test_earlier_state_survives_damage_on_the_computer(self) -> None:
        pdf = self.document('a.pdf', b'good')
        first = self.backup.run(self.root, self.drive)
        before = {path: path.read_bytes() for path in self.contents()}
        pdf.write_bytes(b'encrypted by someone')
        self.document('b.pdf', b'new')
        self.backup.run(self.root, self.drive)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        _, archive, problems = self.restored(first.stem)
        self.assertEqual(problems, [])
        self.assertEqual([p.read_bytes() for p in archive.rglob('*.pdf')], [b'good'])
        _, archive, _ = self.restored(root=self.folder / 'second' / 'a', archive=self.folder / 'second' / 'b')
        self.assertEqual({p.read_bytes() for p in archive.rglob('*.pdf')}, {b'encrypted by someone', b'new'})

    def test_only_new_content_is_read_and_stored(self) -> None:
        self.document('a.pdf', b'one')
        self.document('copy.pdf', b'one')
        self.backup.run(self.root, self.drive)
        before = self.contents()
        self.assertEqual(sum(path.suffix == '.pdf' for path in before), 1)
        self.document('b.pdf', b'two')
        with patch.object(self.backup, '_copy', side_effect=self.backup._copy) as copied:
            self.backup.run(self.root, self.drive)
        self.assertEqual({Path(call.args[0]).name for call in copied.call_args_list
                          if Path(call.args[0]).suffix == '.pdf'}, {'b.pdf'})
        self.assertEqual({path.read_bytes() for path in self.contents() - before if path.suffix == '.pdf'}, {b'two'})

    def test_lost_content_is_stored_again(self) -> None:
        self.document('a.pdf', b'one')
        self.backup.run(self.root, self.drive)
        [stored] = [path for path in self.contents() if path.suffix == '.pdf']
        stored.unlink()
        self.backup.run(self.root, self.drive)
        self.assertEqual(stored.read_bytes(), b'one')

    def test_program_is_not_locked_while_files_are_copied(self) -> None:
        self.document('a.pdf', b'one')
        held = []
        self.backup.run(self.root, self.drive, lambda *_: held.append(self.base.write_lock_held(self.root)))
        self.assertTrue(held)
        self.assertFalse(any(held))

    def test_readable_without_the_program(self) -> None:
        self.document('a.pdf', b'one')
        state = json.loads(self.backup.run(self.root, self.drive).read_text(encoding='utf-8'))
        sha = state['files']['01_Fertig/Muster AG/a.pdf']['sha256']
        self.assertEqual(sha, hashlib.sha256(b'one').hexdigest())
        self.assertEqual((self.store / 'Dateien' / sha[:2] / f'{sha}.pdf').read_bytes(), b'one')
        self.assertIn('Nichts in diesem Ordner aendern', (self.store / 'LIESMICH.txt').read_text(encoding='utf-8'))

    def test_other_users_are_kept_out_before_the_first_document_is_there(self) -> None:
        access, before = importlib.import_module('folder_access'), []
        look = patch.object(access, 'restrict', side_effect=lambda folder: before.append(list(folder.iterdir())))
        with look as restrict:
            for _ in range(2):
                self.backup.run(self.root, self.drive)
        restrict.assert_called_once_with(self.store)
        self.assertEqual(before, [[]])
        shutil.rmtree(self.store)
        with patch.object(access, 'restrict', side_effect=OSError), patch.object(access, 'is_open', return_value=True):
            code, output = self.command('--sichern', self.drive, '--ziel', self.root)
        self.assertEqual(code, 0, output)
        self.assertIn('andere Benutzer', output)

    # ------------------------------------------------------------ problems of the backup
    def test_interrupted_backup_leaves_the_last_state(self) -> None:
        self.document('a.pdf', b'one')
        first = self.backup.run(self.root, self.drive)
        self.document('b.pdf', b'two')
        with patch.object(self.backup, '_write_state', side_effect=OSError), self.assertRaises(OSError):
            self.backup.run(self.root, self.drive)
        with patch.object(self.backup.os, 'fsync', side_effect=OSError), self.assertRaises(OSError):
            self.document('c.pdf', b'three')
            self.backup.run(self.root, self.drive)
        self.assertEqual(self.backup.states(self.store), [first])
        self.assertEqual([path for path in self.contents() if path.suffix == '.tmp'], [])

    def test_faulty_copy_does_not_count(self) -> None:
        self.document('a.pdf', b'one')
        with patch.object(self.backup.base, 'sha256', return_value='0'), \
                self.assertRaisesRegex(self.backup.BackupError, 'fehlerhaft'):
            self.backup.run(self.root, self.drive)
        self.assertEqual(self.backup.states(self.store), [])

    def test_file_that_moves_during_the_backup(self) -> None:
        pdf = self.document('a.pdf', b'one')
        real = self.backup._store

        def move(path: Path, *rest: Any) -> Any:
            if Path(path).name == 'a.pdf':
                pdf.rename(pdf.with_name('b.pdf'))
            return real(path, *rest)
        with patch.object(self.backup, '_store', move):
            state = self.backup.read_state(self.backup.run(self.root, self.drive))
        found = [name for name in state['files'] if name.startswith('01_Fertig/Muster')]
        self.assertEqual(found, ['01_Fertig/Muster AG/b.pdf'])

    def test_refused(self) -> None:
        self.document('a.pdf', b'one')
        with self.assertRaisesRegex(self.backup.BackupError, 'nicht erreichbar'):
            self.backup.run(self.root, self.folder / 'missing')
        with patch.object(self.backup, '_same_drive', return_value=True), \
                self.assertRaisesRegex(self.backup.BackupError, 'demselben Laufwerk'):
            self.backup.run(self.root, self.drive)
        with patch.object(self.backup.shutil, 'disk_usage') as usage, \
                self.assertRaisesRegex(self.backup.BackupError, 'Zu wenig Platz'):
            usage.return_value.free = 0
            self.backup.run(self.root, self.drive)
        self.documents.rename(self.folder / 'moved')        # must not count as an empty archive
        with self.assertRaisesRegex(self.backup.BackupError, 'Keine Sicherung'):
            self.backup.run(self.root, self.drive)
        self.assertEqual(self.backup.states(self.store), [])

    def test_backup_of_another_installation_is_not_mixed(self) -> None:
        path = self.backup.run(self.root, self.drive)
        state = self.backup.read_state(path)
        path.unlink()
        self.backup._write_state(self.store, {**state, 'installation': 'H:\\other'})
        with self.assertRaisesRegex(self.backup.BackupError, 'anderen Installation'):
            self.backup.run(self.root, self.drive)

    # ------------------------------------------------------------ problems of the way back
    def test_missing_and_damaged_files_are_reported(self) -> None:
        for name in ('a', 'b', 'c'):
            self.document(f'{name}.pdf', name.encode())
        self.backup.run(self.root, self.drive)
        stored = {path.read_bytes(): path for path in self.contents()}
        stored[b'a'].unlink()
        stored[b'b'].write_bytes(b'x')
        _, archive, problems = self.restored()
        self.assertEqual(problems, ['Fehlt in der Sicherung: 01_Fertig/Muster AG/a.pdf',
                                    'In der Sicherung beschaedigt: 01_Fertig/Muster AG/b.pdf'])
        self.assertEqual([p.name for p in archive.rglob('*.pdf')], ['c.pdf'])

    def test_difference_between_database_and_document_is_reported(self) -> None:
        pdf = self.process()
        self.reanalysis.index_archive(self.root, full=True)
        pdf.write_bytes(pdf.read_bytes() + b'\n')
        self.backup.run(self.root, self.drive)
        [problem] = self.restored()[2]
        self.assertIn('INDEX_SHA_ABWEICHEND', problem)

    def test_nothing_is_overwritten(self) -> None:
        pdf = self.document('a.pdf', b'one')
        self.backup.run(self.root, self.drive)
        pdf.write_bytes(b'newer')
        with self.assertRaisesRegex(self.backup.BackupError, 'nicht leer'):
            self.restored(root=self.root)
        with self.assertRaisesRegex(self.backup.BackupError, 'Archivordner'):
            self.restored(archive=self.documents)
        self.assertEqual(pdf.read_bytes(), b'newer')
        self.assertFalse((self.folder / 'new' / 'ScanToPaperless').exists())

    def test_interrupted_restore_cannot_be_used(self) -> None:
        self.document('a.pdf', b'one')
        self.backup.run(self.root, self.drive)
        shutil.rmtree(self.root)
        shutil.rmtree(self.documents)
        with patch.object(self.location, 'write', side_effect=OSError), self.assertRaises(OSError):
            self.restored(root=self.root, archive=self.documents)
        self.assertTrue(self.operation.startpruefung(self.root)['blockiert'])

    def test_damaged_state_is_refused_and_an_older_one_used_for_the_next_backup(self) -> None:
        self.document('a.pdf', b'one')
        first, second = (self.backup.run(self.root, self.drive) for _ in range(2))
        text = second.read_text(encoding='utf-8')
        for damaged, message in (('{', 'nicht lesbar'), ('[]', 'nicht lesbar'),
                                 (text.replace('a.pdf', 'z.pdf'), 'beschaedigt'),
                                 (text.replace('"version": 1', '"version": 2'), 'Programmversion')):
            second.write_text(damaged, encoding='utf-8')
            with self.subTest(message), self.assertRaisesRegex(self.backup.BackupError, message):
                self.restored()
        self.assertEqual(self.backup.newest(self.store), self.backup.read_state(first))
        first.unlink()
        with self.assertRaisesRegex(self.backup.BackupError, 'Kein Stand'):
            self.backup.newest(self.store)

    def test_paths_outside_of_the_folders_are_refused(self) -> None:
        self.backup.run(self.root, self.drive)
        for path in ('01_Fertig/../../x.pdf', 'Windows/x.dll', 'Programm', 'Programm/C:x', 'Programm/..\\x', '/etc/x'):
            with self.subTest(path), self.assertRaisesRegex(self.backup.BackupError, 'ungueltigen Pfad'):
                self.backup._target(self.root, self.documents, path)

    def test_unknown_state_or_empty_drive(self) -> None:
        with self.assertRaisesRegex(self.backup.BackupError, 'keine Sicherung'):
            self.restored()
        self.backup.run(self.root, self.drive)
        with self.assertRaisesRegex(self.backup.BackupError, 'den Stand 2020 nicht'):
            self.restored('2020')

    # ------------------------------------------------------------ commands
    def command(self, *arguments: object) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = self.installer.main([str(a) for a in arguments])
        return code, output.getvalue()

    def test_commands_of_the_installer(self) -> None:
        self.document('a.pdf', b'one')
        code, output = self.command('--sichern', self.drive, '--ziel', self.root)
        self.assertEqual(code, 0, output)
        new = self.folder / 'new'
        code, output = self.command('--zurueckholen', self.drive, '--ziel', new / 'ScanToPaperless')
        self.assertEqual(code, 1)
        self.assertIn('--archiv', output)
        arguments = ('--zurueckholen', self.drive, '--ziel', new / 'ScanToPaperless',
                     '--archiv', new / 'DigitalDocuments')
        code, output = self.command(*arguments)
        self.assertEqual(code, 0, output)
        self.assertIn('Vollstaendig zurueckgeholt', output)
        start = (new / 'ScanToPaperless' / 'Programm' / 'KI-Scan-V480-starten.cmd').read_text(encoding='utf-8')
        self.assertIn(str(new / 'ScanToPaperless'), start)
        code, output = self.command(*arguments)
        self.assertEqual(code, 1)
        self.assertIn('nicht leer', output)


@unittest.skipUnless(os.name == 'nt', 'drives of Windows')
class DriveTest(unittest.TestCase):

    def test_folder_on_the_same_drive_is_refused(self) -> None:
        backup = importlib.import_module('backup')
        folder = Path(__file__).resolve().parent
        self.assertIn('demselben Laufwerk', backup.target_problem(folder, folder))


if __name__ == '__main__':
    unittest.main()
