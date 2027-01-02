"""Tests for noticing an AI model that was replaced under the same name (#7).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import importlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests' / 'reference'))
import reference_run  # noqa: E402 - found through the path added above

SMALL, LARGE = 'qwen3.5:9b', 'qwen3.5:27b'


class ModelVersionsTest(unittest.TestCase):

    def setUp(self) -> None:
        self.mods = reference_run.engine._import_product()
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.versions, self.base, self.configuration = (
            importlib.import_module(name) for name in ('model_versions', 'ki_scan_base', 'configuration'))
        self.settings = {'ollama_ordner': str(Path(folder.name) / 'Ollama')}
        self.library = Path(self.settings['ollama_ordner'], 'Modelle', 'manifests', 'registry.ollama.ai', 'library')
        for name in (SMALL, LARGE):
            self.install(name, 'first')
        self.file = self.root / 'Programm' / self.versions.FILE

    def install(self, name: str, content: str) -> None:
        path = self.library / name.replace(':', '/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def changed(self) -> list[str]:
        return self.versions.changed(self.root, self.settings)

    def test_replaced_model_needs_a_confirmation(self) -> None:
        self.assertEqual(self.changed(), [])
        self.versions.remember(self.root, self.settings)
        before = self.configuration.current(self.root).id
        self.install(LARGE, 'second')
        self.versions.remember(self.root, self.settings)        # never accepts the new one
        self.assertEqual(self.changed(), [LARGE])
        self.assertIn(LARGE, self.versions.text(self.changed()))
        self.versions.accept(self.root, self.settings)
        self.assertEqual(self.changed(), [])
        self.assertNotEqual(self.configuration.current(self.root).id, before)

    def test_model_added_later_is_remembered(self) -> None:
        (self.library / 'qwen3.5' / '27b').unlink()
        self.versions.remember(self.root, self.settings)
        content = self.file.read_bytes()
        self.versions.remember(self.root, self.settings)
        self.assertEqual(self.file.read_bytes(), content)
        self.install(LARGE, 'first')
        self.assertEqual(self.changed(), [])
        self.versions.remember(self.root, self.settings)
        self.assertEqual(set(self.base.read_json(self.file)['models']), {SMALL, LARGE})

    def test_damaged_file_is_refused_and_kept(self) -> None:
        for content in ('{', '[]', '{"version": 1}'):
            with self.subTest(content):
                self.file.write_text(content, encoding='utf-8')
                for step in (self.versions.changed, self.versions.remember, self.versions.accept):
                    self.assertRaisesRegex(ValueError, 'nicht lesbar', step, self.root, self.settings)
                with self.assertRaises(self.configuration.ConfigurationError):
                    self.configuration.current(self.root)
                self.assertEqual(self.file.read_text(encoding='utf-8'), content)

    def start(self, *args: str) -> str:
        """Start the processing up to the point where it would start Ollama, and return its output."""
        with patch.dict(sys.modules, {} if os.name == 'nt' else {'msvcrt': types.ModuleType('msvcrt')}):
            control = importlib.import_module('ki_scan_control')
        program, output = self.root / 'Programm', io.StringIO()
        settings = {**self.mods['scan'].load_settings(self.root), **self.settings}
        with (patch.multiple(control, ROOT=self.root, PROGRAM=program, STOP=program / 'stop.request',
                             ABBRUCH=program / 'abort.request', PENDING=program / 'pending.json', acquire=object,
                             release=lambda _lock: None, setup_logging=lambda *_: None,
                             ollama_ready=lambda: print('ready to start') or True),
              patch.object(control.scan, 'load_settings', return_value=settings),
              patch.object(control.signal, 'signal'),
              patch.object(sys, 'argv', ['control', *args]), contextlib.redirect_stdout(output)):
            self.assertEqual(control.main(), 1)
        return output.getvalue()

    def test_start_stops_but_the_comparison_runs(self) -> None:
        self.assertRegex(self.start(), r'\nready to start\n$')
        self.versions.remember(self.root, self.settings)
        self.install(SMALL, 'second')
        found = self.start()
        self.assertIn(SMALL, found)
        self.assertNotIn('ready to start', found)
        self.assertRegex(self.start('--vergleichstest'), f'(?s){SMALL}.*ready to start')

    def test_window_asks_before_the_start(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no tkinter: {exc}')
        errors: list[Exception] = []
        window: Any = SimpleNamespace(error=errors.append)
        self.versions.remember(self.root, self.settings)
        with patch.object(gui, 'ROOT', self.root), \
                patch.object(gui.messagebox, 'askyesno', return_value=False) as ask, \
                patch.object(gui.base, 'load_settings', return_value=self.settings):
            self.assertTrue(gui.App.models_confirmed(window))
            ask.assert_not_called()
            self.install(SMALL, 'second')
            self.assertFalse(gui.App.models_confirmed(window))
            self.assertEqual(self.changed(), [SMALL])
            ask.return_value = True
            self.assertTrue(gui.App.models_confirmed(window))
            self.assertEqual((self.changed(), errors), ([], []))
            self.file.write_text('{', encoding='utf-8')
            self.assertFalse(gui.App.models_confirmed(window))
        self.assertEqual(len(errors), 1)


if __name__ == '__main__':
    unittest.main()
