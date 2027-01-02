"""Tests for the checks of the drive and of the local AI, and for showing why a run ends by itself (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests' / 'reference'))
import reference_run  # noqa: E402 - found through the path added above


class Base(unittest.TestCase):

    def setUp(self) -> None:
        self.mods = reference_run.engine._import_product()
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.program = self.root / 'Programm'
        self.environment = importlib.import_module('local_environment')
        self.reason = self.program / importlib.import_module('ki_scan_base').STOP_REASON


class DriveTest(Base):

    def test_only_a_built_in_ntfs_drive_is_accepted(self) -> None:
        location = importlib.import_module('archive_location')
        check = importlib.import_module('ki_scan_betrieb').startpruefung
        removable, network = 2, 4
        fixed = self.environment.FIXED
        for drive, expected in (((fixed, 'NTFS'), ''), ((network, ''), 'Netzlaufwerk'),
                                ((removable, 'NTFS'), 'Wechseldatentraeger'), ((fixed, 'exFAT'), 'exFAT')):
            with self.subTest(drive), patch.object(self.environment, '_drive', return_value=drive):
                found = location.problem(self.root)
                self.assertIn(expected, found)
                self.assertEqual(bool(found), bool(expected))
                self.assertEqual(check(self.root)['blockiert'], bool(expected))

    def test_unknown_drive_is_refused(self) -> None:
        location = importlib.import_module('archive_location')
        with patch.object(self.environment, '_drive', side_effect=OSError('no answer')):
            self.assertEqual(location.problem(self.root), 'no answer')

    def test_drive_of_this_computer(self) -> None:
        self.assertEqual(self.environment.drive_problem(self.root), '')


class NetworkTest(Base):

    def reachable(self, address: str) -> bool:
        """Whether a program that listens on this address counts as open. 127.0.0.2 stands for the network."""
        with socket.create_server((address, 0)) as server, \
                patch.object(self.environment, '_network_addresses', return_value=['127.0.0.2']):
            return self.environment.reachable_from_network(server.getsockname()[1])

    def test_open_port_is_noticed(self) -> None:
        self.assertTrue(self.reachable('0.0.0.0'))
        self.assertFalse(self.reachable('127.0.0.1'))

    def test_addresses_of_the_computer_itself_do_not_count(self) -> None:
        entries = [(0, 0, 0, '', (address, 0)) for address in ('127.0.1.1', '::1', '192.0.2.7', '2001:db8::7')]
        with patch.object(self.environment.socket, 'getaddrinfo', return_value=entries):
            self.assertEqual(self.environment._network_addresses(), ['192.0.2.7', '2001:db8::7'])
        with patch.object(self.environment.socket, 'getaddrinfo', side_effect=socket.gaierror):
            self.assertFalse(self.environment.reachable_from_network(1))


class StopReasonTest(Base):

    def run_control(self, *, ready: tuple[bool, ...] = (False, True), ended: int | None = None, network: bool = False,
                    models: tuple[str, ...] = ('qwen3.5:9b', 'qwen3.5:27b'), watch: Any = None) -> dict[str, str]:
        """Start the processing with a simulated Ollama. Returns the environment that Ollama gets."""
        with patch.dict(sys.modules, {} if os.name == 'nt' else {'msvcrt': types.ModuleType('msvcrt')}):
            control = importlib.import_module('ki_scan_control')
        self.started: dict[str, str] = {}
        process = SimpleNamespace(poll=lambda: ended, send_signal=lambda _s: None, wait=lambda **_: 0, pid=0)

        def popen(*_args: Any, env: dict[str, str], **_options: Any) -> Any:
            self.started = env
            return process
        fakes = SimpleNamespace(Popen=popen, STDOUT=None, CREATE_NEW_PROCESS_GROUP=0,
                                TimeoutExpired=subprocess.TimeoutExpired)
        answers = iter(ready)
        ollama = self.root.parent / 'Ollama'
        ollama.mkdir(exist_ok=True)
        settings = {**self.mods['scan'].load_settings(self.root), 'ollama_ordner': str(ollama)}
        model = SimpleNamespace(api=lambda _path: {'models': [{'name': name} for name in models]})
        with (patch.multiple(control, ROOT=self.root, PROGRAM=self.program, STOP=self.program / 'stop.request',
                             ABBRUCH=self.program / 'abort.request', PENDING=self.program / 'pending.json',
                             acquire=object, release=lambda _lock: None, setup_logging=lambda *_: None,
                             ollama_ready=lambda: next(answers), subprocess=fakes, LocalModel=lambda: model,
                             signal=SimpleNamespace(SIGINT=0, CTRL_BREAK_EVENT=0, signal=lambda *_: None),
                             watch=watch or (lambda _call: None)),
              patch.object(control.scan, 'load_settings', return_value=settings),
              patch.object(control.scan, 'shared_model', return_value=SimpleNamespace(finish=lambda: None)),
              patch.object(control.local_environment, 'reachable_from_network', return_value=network),
              patch.object(tempfile, 'tempdir', tempfile.tempdir), patch.dict(os.environ, OLLAMA_ORIGINS='*'),
              patch.object(sys, 'argv', ['control']), contextlib.redirect_stdout(io.StringIO())):
            self.code = control.main()
        return self.started

    def test_ollama_only_serves_this_computer(self) -> None:
        self.reason.write_text('from an earlier run', encoding='utf-8')
        environment = self.run_control()
        self.assertEqual(self.code, 0)
        self.assertFalse(self.reason.exists())
        self.assertEqual((environment['OLLAMA_HOST'], environment['OLLAMA_ORIGINS'], environment['OLLAMA_NO_CLOUD']),
                         ('127.0.0.1:11434', '', '1'))

    def test_reason_is_kept_for_the_window(self) -> None:
        def crash(_call: object) -> None:
            raise KeyError('Muster AG')

        def invalid_file(_call: object) -> None:
            raise importlib.import_module('configuration').ConfigurationError('kategorien.json ist ungueltig')
        for options, expected in (
                ({'watch': invalid_file}, r'^kategorien\.json ist ungueltig$'),
                ({'ready': (True,)}, 'laeuft bereits'), ({'ended': 1}, 'konnte nicht starten'),
                ({'network': True}, 'von anderen Computern aus erreichbar'),
                ({'models': ()}, 'qwen3.5:27b, qwen3.5:9b'),
                ({'watch': crash}, r'Fehler beendet \(KeyError\)')):
            with self.subTest(expected):
                self.run_control(**options)
                found = self.reason.read_text(encoding='utf-8')
                self.assertEqual(self.code, 1)
                self.assertRegex(found, expected)
                self.assertNotIn('Muster', found)        # nothing from a document

    def test_log_names_the_reason(self) -> None:
        for options, code in (({'ready': (True,)}, 'OLLAMA_LAEUFT_BEREITS'), ({'ended': 1}, 'OLLAMA_BEENDET'),
                              ({'network': True}, 'OLLAMA_IM_NETZ'), ({'models': ()}, 'MODELLE_FEHLEN')):
            with self.subTest(code), patch.object(self.mods['scan'], 'event') as event:
                self.run_control(**options)
                event.assert_any_call('steuerung', 'Start nicht moeglich', grund=code)

    def test_reason_why_a_batch_cannot_be_reset(self) -> None:
        with patch.dict(sys.modules, {} if os.name == 'nt' else {'msvcrt': types.ModuleType('msvcrt')}):
            control = importlib.import_module('ki_scan_control')
        base = control.base
        batch = SimpleNamespace(data={'token': 'T1'}, claim=Mock(side_effect=base.Locked('x')))
        with (patch.multiple(control, ROOT=self.root, PROGRAM=self.program, acquire=object, release=lambda _lock: None),
              patch.object(base, 'open_batches', return_value=['journal']),
              patch.object(base.BatchJournal, 'load', return_value=batch), contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(control.reset_open_batch(), 1)
        self.assertIn('T1 wird gerade verarbeitet', self.reason.read_text(encoding='utf-8'))

    def test_window_shows_the_reason_once(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no tkinter: {exc}')

        def shown(code: int | None) -> list[str]:
            window: Any = SimpleNamespace(watcher=SimpleNamespace(poll=lambda: code, returncode=code))
            with patch.object(gui, 'PROGRAM', self.program), patch.object(gui.messagebox, 'showwarning') as warning:
                gui.App.show_stop_reason(window)
                gui.App.show_stop_reason(window)
            self.assertEqual(window.watcher is None, code is not None)
            return [call.args[1] for call in warning.call_args_list]
        self.assertEqual(shown(None), [])
        self.assertEqual(shown(0), [])
        self.assertRegex(shown(1)[0], 'unerwartet')
        self.reason.write_text('first\nsecond\n', encoding='utf-8')
        self.assertEqual(shown(0), ['first\nsecond'])

    def test_second_start_is_refused(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no tkinter: {exc}')
        errors: list[str] = []
        launched: list[tuple[str, ...]] = []
        window: Any = SimpleNamespace(error=errors.append, models_confirmed=lambda: True, watcher_active=lambda: True,
                                      launch=lambda *args: launched.append(args))
        with patch.object(gui, 'ROOT', self.root):
            gui.App.start(window)
            self.assertEqual((errors, launched), (['KI-Scan laeuft bereits.'], []))
            window.watcher_active = lambda: False
            gui.App.start(window)
        self.assertEqual(launched, [()])


if __name__ == '__main__':
    unittest.main()
