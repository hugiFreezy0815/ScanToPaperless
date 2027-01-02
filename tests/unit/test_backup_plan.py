"""Tests for the regular backups: drives, daily run, warnings and the window (#11).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import datetime as dt
import functools
import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_archive_location as location_tests  # noqa: E402 - found through the path added above

NOW = dt.datetime.now().astimezone()


class Base(location_tests.Base):

    def setUp(self) -> None:
        super().setUp()
        self.plan = importlib.import_module('backup_plan')
        self.backup = importlib.import_module('backup')
        for folder in ('02_Pruefen', '03_Originale'):
            (self.root / folder).mkdir(exist_ok=True)
        patcher = patch.object(self.backup, '_same_drive', return_value=False)      # the test has one drive only
        patcher.start()
        self.addCleanup(patcher.stop)
        self.a, self.b = self.folder / 'disk-a', self.folder / 'disk-b'
        self.a.mkdir()

    def target(self, folder: Path, **changes: Any) -> dict[str, Any]:
        return {'name': folder.name, 'folder': str(folder), 'max_age_days': 2, 'off_site': False, **changes}

    def configure_targets(self, *targets: dict[str, Any]) -> None:
        self.plan.save(self.root, list(targets))

    def states(self, drive: Path) -> int:
        return len(self.backup.states(drive / self.backup.FOLDER))

    def last(self, drive: Path, when: dt.datetime) -> None:
        self.plan._record(self.root, str(drive), last=when.isoformat())


class PlanTest(Base):

    def test_targets(self) -> None:
        self.assertEqual(self.plan.targets(self.root), [])
        self.configure_targets(self.target(self.a), self.target(self.b, off_site=True))
        self.assertEqual([target['name'] for target in self.plan.targets(self.root)], ['disk-a', 'disk-b'])

    def test_invalid_targets_are_refused(self) -> None:
        good = self.target(self.a)
        for targets, message in (
                ([{**good, 'max_age_days': 0}], 'max_age_days'), ([{**good, 'max_age_days': True}], 'max_age_days'),
                ([{**good, 'extra': 1}], 'extra'), ([{**good, 'name': ' '}], 'name'),
                ([{**good, 'folder': 'Sicherung'}], 'Ordner auf dem Laufwerk'),
                ([{**good, 'folder': self.folder.anchor}], 'nicht das Laufwerk selbst'),
                ([good, {**good, 'name': 'other'}], 'denselben Ordner'),
                ([good, {**good, 'folder': str(self.b)}], 'denselben Name')):
            with self.subTest(message), self.assertRaisesRegex(self.plan.PlanError, message):
                self.configure_targets(*targets)
        file = self.root / 'Programm' / self.plan.FILE
        self.assertFalse(file.exists())
        for text in ('{', '[]', '{"version": 2, "targets": []}'):
            file.write_text(text, encoding='utf-8')
            [problem] = self.plan.problems(self.root)
            self.assertIn('Es wird nichts gesichert', problem)
            self.assertIn(problem, self.plan.summary(self.root))
            self.assertIsNone(self.plan.launch(self.root))

    def test_once_a_day_on_each_connected_drive(self) -> None:
        self.configure_targets(self.target(self.b), self.target(self.a))
        for _ in range(2):
            self.plan.run_due(self.root)
        self.assertEqual((self.states(self.a), self.states(self.b)), (1, 0))
        self.b.mkdir()
        self.plan.run_due(self.root)
        self.assertEqual((self.states(self.a), self.states(self.b)), (1, 1))
        self.last(self.a, NOW - dt.timedelta(days=1))
        self.plan.run_due(self.root)
        self.assertEqual((self.states(self.a), self.states(self.b)), (2, 1))
        self.plan.run_due(self.root, now=True)
        self.assertEqual((self.states(self.a), self.states(self.b)), (3, 2))
        self.assertEqual(self.plan.problems(self.root), [])

    def test_missing_backup_is_reported(self) -> None:
        self.assertEqual(self.plan.problems(self.root), [self.plan.NOTHING])
        self.configure_targets(self.target(self.a))
        [problem] = self.plan.problems(self.root)
        self.assertIn('noch keine Sicherung', problem)
        self.last(self.a, NOW - dt.timedelta(days=2))
        self.assertEqual(self.plan.problems(self.root, NOW), [])
        [problem] = self.plan.problems(self.root, NOW + dt.timedelta(seconds=1))
        self.assertIn('vor 2 Tagen', problem)
        self.assertIn(str(self.a), problem)
        (self.root / 'Programm' / self.plan.STATUS).write_text('damaged', encoding='utf-8')
        self.assertIn('noch keine Sicherung', self.plan.problems(self.root)[0])

    def test_failure_is_remembered_and_the_next_drive_is_used(self) -> None:
        self.b.mkdir()
        self.configure_targets(self.target(self.a), self.target(self.b))
        real = self.backup.run

        def fail(failure: Exception, root: Path, drive: str, *rest: Any, **options: Any) -> Any:
            if drive == str(self.a):
                raise failure
            return real(root, drive, *rest, **options)
        for failure, text in ((self.backup.BackupError('Zu wenig Platz'), 'Zu wenig Platz'),
                              (PermissionError('C:\\secret'), 'PermissionError')):
            with patch.object(self.backup, 'run', functools.partial(fail, failure)):
                self.plan.run_due(self.root)
            [problem] = self.plan.problems(self.root)
            self.assertIn(text, problem)
            self.assertNotIn('secret', problem)
        self.assertEqual(self.states(self.b), 1)
        self.plan.run_due(self.root)        # the next try works
        self.assertEqual(self.plan.problems(self.root), [])

    def test_running_backup_is_not_a_failure(self) -> None:
        self.configure_targets(self.target(self.a))
        with patch.object(self.backup, 'run', side_effect=self.backup.BackupRunningError('runs')):
            self.plan.run_due(self.root)
        self.assertEqual(self.plan._status(self.root), {})

    def test_note_stays_until_it_is_read_and_keeps_the_old_states(self) -> None:
        self.configure_targets(self.target(self.a))
        results = [self.backup.Result(self.a, note) for note in ('20 von 40', '', '')]
        with patch.object(self.backup, 'run', side_effect=results) as run:
            for _ in range(2):
                self.plan.back_up(self.root, self.a)
            self.assertIn('20 von 40', self.plan.summary(self.root))
            self.plan.confirm(self.root)
            self.plan.back_up(self.root, self.a)
        self.assertEqual([call.kwargs['keep_all'] for call in run.call_args_list], [False, True, False])
        self.assertEqual((self.plan.notes(self.root), self.plan.problems(self.root)), ([], []))

    def test_backup_on_another_drive_is_not_remembered(self) -> None:
        self.plan.back_up(self.root, self.a)
        self.assertEqual((self.states(self.a), self.plan._status(self.root)), (1, {}))

    def test_advice_for_a_second_drive_outside(self) -> None:
        self.configure_targets(self.target(self.a, off_site=True))
        self.assertIn(self.plan.TOO_FEW, self.plan.summary(self.root))
        self.configure_targets(self.target(self.a), self.target(self.b))
        self.assertIn(self.plan.TOO_FEW, self.plan.summary(self.root))
        self.configure_targets(self.target(self.a), self.target(self.b, off_site=True))
        self.assertNotIn(self.plan.TOO_FEW, self.plan.summary(self.root))

    def test_process_in_the_background(self) -> None:
        self.assertIsNone(self.plan.launch(self.root))
        self.configure_targets(self.target(self.a))
        lock = self.root / 'Programm' / self.base.INSTALL_LOCK
        lock.touch()
        self.assertIsNone(self.plan.launch(self.root))
        lock.unlink()
        with patch.object(self.plan.subprocess, 'Popen') as started:
            self.plan.launch(self.root, now=True)
        self.assertEqual(started.call_args.args[0][-1], self.plan.NOW)


class ProcessTest(Base):
    """The real process of an installation, with a real second drive."""

    def other_drive(self) -> Path:
        here = self.root.stat().st_dev
        for place in ('/dev/shm', 'C:\\', 'D:\\'):       # Linux, and the drives of the test computer
            if os.path.isdir(place) and os.stat(place).st_dev != here:
                folder = tempfile.TemporaryDirectory(dir=place, ignore_cleanup_errors=True)
                self.addCleanup(folder.cleanup)
                return Path(folder.name)
        self.skipTest('only one drive')

    def test_backup_by_the_process(self) -> None:
        drive = self.other_drive()
        for file in Path(self.plan.__file__).parent.glob('*.py'):
            shutil.copy(file, self.root / 'Programm')
        (self.documents / 'a.pdf').write_bytes(b'one')
        self.configure_targets(self.target(drive))
        with patch.object(self.plan, '__file__', str(self.root / 'Programm' / 'backup_plan.py')):
            self.assertEqual(self.plan.launch(self.root).wait(timeout=120), 0)
        self.assertEqual((self.plan.problems(self.root), self.states(drive)), ([], 1))
        new = self.folder / 'new'
        self.assertEqual(self.backup.restore(drive, new / 'ScanToPaperless', new / 'DigitalDocuments'), [])
        self.assertEqual((new / 'DigitalDocuments' / 'a.pdf').read_bytes(), b'one')


class WindowTest(Base):

    def setUp(self) -> None:
        super().setUp()
        try:
            self.gui = importlib.import_module('backup_gui')
        except ImportError as exc:
            self.skipTest(f'no window: {exc}')
        tk = self.gui.tk

        class Window(self.gui.BackupBox, tk.Tk):  # type: ignore[name-defined, misc]
            ROOT = self.root
        try:
            self.window = Window()
        except tk.TclError as exc:
            self.skipTest(f'no display: {exc}')
        self.addCleanup(self.window.destroy)
        self.errors: list[str] = []
        self.window.error = lambda exc: self.errors.append(str(exc))
        self.window.build_backup(self.window)

    def shown(self) -> str:
        return str(self.window.backup_label.cget('text'))

    def add(self, name: str, folder: Path, days: str = '2', *, outside: bool = False) -> None:
        self.window.backup_name.set(name)
        self.window.backup_days.set(days)
        self.window.backup_off_site.set(outside)
        with patch.object(self.gui.filedialog, 'askdirectory', return_value=folder.as_posix()):
            self.window.add_backup_target()

    def test_drives_are_added_and_removed(self) -> None:
        self.assertIn(self.plan.NOTHING, self.shown())
        self.window.back_up_now()           # nothing to do yet, so it shows the window
        self.add('A', self.a, outside=True)
        self.add('B', self.b)
        self.assertIn('nicht erreichbar', self.errors.pop())
        self.add('', self.a)
        self.assertIn('Namen', self.errors.pop())
        self.add('C', self.a)
        self.assertIn('denselben Ordner', self.errors.pop())
        self.assertEqual(self.plan.targets(self.root), [self.target(self.a, name='A', off_site=True)])
        self.assertIn('A: noch keine Sicherung', self.shown())
        self.window.backup_list.selection_set(self.window.backup_list.get_children()[0])
        self.window.remove_backup_target()
        self.assertEqual((self.plan.targets(self.root), self.errors), ([], []))

    def test_state_and_one_warning(self) -> None:
        self.configure_targets(self.target(self.a))
        process = Mock(**{'poll.return_value': None})
        with patch.object(self.plan, 'launch', return_value=process) as launch, \
                patch.object(self.gui.messagebox, 'showwarning') as warning:
            self.window.poll_backup()
            self.assertIn('Sicherung laeuft', self.shown())
            warning.assert_not_called()
            process.poll.return_value = 0
            self.window.poll_backup()
            warning.assert_called_once()
            self.window.poll_backup()
            launch.assert_called_once()     # the next one after an hour
            self.window.back_up_now()
            self.last(self.a, NOW)
            self.window.poll_backup()
            warning.assert_called_once()
        self.assertIn(f'zuletzt {NOW:%d.%m.%Y}', self.shown())
        self.a.rmdir()
        self.window.back_up_now()
        self.assertIn('angeschlossen', self.errors.pop())

    def test_note_is_confirmed(self) -> None:
        self.configure_targets(self.target(self.a))
        self.plan._record(self.root, str(self.a), last=NOW.isoformat(), note='20 von 40')
        self.window.show_backup()
        self.assertTrue(self.window.confirm_backup_button.winfo_manager())
        self.window.confirm_backup()
        self.assertFalse(self.window.confirm_backup_button.winfo_manager())

    def test_damaged_file_is_shown(self) -> None:
        (self.root / 'Programm' / self.plan.FILE).write_text(json.dumps({'version': 2}), encoding='utf-8')
        self.window.show_backup()
        self.assertIn('Es wird nichts gesichert', self.shown())
        for action in (self.window.back_up_now, self.window.edit_backup_targets):
            action()
            self.assertIn('ungueltig', self.errors.pop())


if __name__ == '__main__':
    unittest.main()
