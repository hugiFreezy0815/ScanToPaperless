"""Tests for the logs: their size and age, and that they tell nothing about the documents (#14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import datetime as dt
import importlib
import io
import logging
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402

CASE = case_files.load('R01_*')[0]


class LogTest(unittest.TestCase):

    def setUp(self) -> None:
        self.mods = reference_run.engine._import_product()
        context = reference_run.engine._portable(self.mods)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.logs = importlib.import_module('log_files')
        self.folder = self.root / self.logs.FOLDER
        for folder in (self.folder, self.root / '00_Eingang'):
            folder.mkdir(exist_ok=True)
        self.today = self.folder / f'{dt.date.today()}.log'

    def test_one_file_per_day_with_a_limit(self) -> None:
        handler = self.logs.DailyLog(self.root)
        record = logging.LogRecord('ki_scan', logging.INFO, '', 0, 'Prüfung %s', ('eins',), None)
        handler.emit(record)
        handler.emit(record)
        self.assertEqual(self.today.read_bytes()[:3], b'\xef\xbb\xbf')
        self.assertEqual(self.today.read_text(encoding='utf-8-sig'), 'Prüfung eins\n' * 2)
        with patch.object(self.logs, 'MAX_BYTES', 10):
            handler.emit(record)
            handler.emit(record)
        [*_, last] = lines = self.today.read_text(encoding='utf-8-sig').splitlines()
        self.assertEqual(len(lines), 3)  # noqa: PLR2004 - two entries and the note
        self.assertIn('voll', last)
        record.created -= 86400 * 2
        old = self.folder / '2020-01-01.log'
        old.touch()
        handler.emit(record)        # another day has its own file, and old ones are deleted then
        self.assertFalse(old.exists())
        self.assertEqual(len(list(self.folder.glob('*.log'))), 2)  # noqa: PLR2004

    def test_only_old_logs_are_deleted(self) -> None:
        limit = dt.date.today() - dt.timedelta(days=self.logs.KEEP_DAYS)
        old = limit - dt.timedelta(days=1)
        kept = {f'{limit}.log', f'ollama-{limit}.log', f'V480-vergleichstest-{old}.csv', f'Diagnose-{old}.txt',
                f'Notiz-{old}.log', '2020-99-99.log'}
        for name in {*kept, f'{old}.log', f'ollama-{old}.log'}:
            (self.folder / name).touch()
        self.logs.remove_old(self.root)
        self.assertEqual({path.name for path in self.folder.iterdir()}, kept)

    def test_log_tells_nothing_about_the_document(self) -> None:
        scan = self.mods['scan']
        root_logger = logging.getLogger()
        before, level = root_logger.handlers[:], root_logger.level
        self.addCleanup(root_logger.setLevel, level)
        self.addCleanup(setattr, root_logger, 'handlers', before)
        reference_run._prepare(self.mods, self.root, CASE)
        words = {word.lower() for line in CASE['pages'][0] for word in re.findall(r'[^\W\d_]{5,}', line)}
        words |= {word.lower() for value in CASE['model'].values() if isinstance(value, str)
                  for word in re.findall(r'[^\W\d_]{5,}', value)}
        numbers = {number for line in CASE['pages'][0] for number in re.findall(r"\d[\d'.]*[.']\d\d+", line)}
        for name, answers in (('filed', {}), ('review', {'subject': ''})):
            path = self.root / '00_Eingang' / f'Privatname-{name}.pdf'
            reference_run.write_pdf(path, [*CASE['pages'], [name]])
            with contextlib.redirect_stdout(io.StringIO()):
                scan.setup_logging(self.root)
                model = reference_run.simulated_model(self.mods, {**CASE['model'], **answers})
                self.assertTrue(scan.process(path, self.root, model))
        log = self.today.read_text(encoding='utf-8-sig').lower()
        self.assertIn('part ', log)
        self.assertNotIn('privatname', log)
        self.assertEqual({text for text in numbers if text in log}, set())
        self.assertEqual({word for word in words if re.search(rf'\b{word}\b', log)}, set())


if __name__ == '__main__':
    unittest.main()
