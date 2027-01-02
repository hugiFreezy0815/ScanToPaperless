"""Tests for the check of the configuration files and the version that each analysis records (#6).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sqlite3
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_partial_dates as pipeline  # noqa: E402 - found through the path added above

configuration = importlib.import_module('configuration')
history = importlib.import_module('history')
name_template = importlib.import_module('name_template')
USER, PROFILE, SHORT, ABBREVIATIONS, _MODELS = configuration.SCHEMAS
CASE = pipeline.DATED


class ConfigurationTest(pipeline.PipelineCase):

    def setUp(self) -> None:
        super().setUp()
        pipeline.reference_run._prepare(self.mods, self.root, CASE)
        self.program = self.root / 'Programm'

    def write(self, name: str, data: Any) -> None:
        text = data if isinstance(data, str) else json.dumps(data)
        (self.program / name).write_text(text, encoding='utf-8')

    def test_version_only_changes_with_the_configuration(self) -> None:
        first = configuration.current(self.root)
        self.assertEqual(configuration.current(self.root), first)
        folders = {'version': 1, 'year_folder': False, 'folders': {'Muster AG': 'Muster'}}
        self.write('sender_folders.json', folders)
        self.assertEqual(configuration.current(self.root).id, first.id)
        for name, data in (('sender_folders.json', {**folders, 'year_folder': True}),
                           (PROFILE, {'name_template': '{Betreff}-{Art}'}), (SHORT, {'eintraege': {'Muster AG': 'M'}}),
                           (USER, {'routen': {'u_a': {'pfad': ['Finanzen', 'Reisen']}}})):
            with self.subTest(name):
                before = configuration.current(self.root).id
                self.write(name, data)
                self.assertNotEqual(configuration.current(self.root).id, before)

    def test_invalid_file_is_refused_as_a_whole(self) -> None:
        good = {'pfad': ['Finanzen', 'Reisen']}
        for name, data, where in (
                (USER, '{', ''), (USER, '', ''), (USER, {'routen': {'u_a': good, 'u_b': {}}}, 'routen/u_b'),
                (USER, {'routen': {'u_a': good, 'u_b': {'pfad': ['CON']}}}, '"u_b"'),
                (USER, {'routen': {'a b': good}}, '"a b"'),
                (USER, {'anpassungen': {'bank': {'aktiv': 'nein'}}}, 'anpassungen/bank/aktiv'),
                (PROFILE, {'name_template': '{Art}'}, 'name_template'), (PROFILE, {'path_limit': 9}, 'path_limit'),
                (PROFILE, [], 'Aufbau'), (SHORT, {'eintraege': {'Muster AG': 1}}, 'eintraege/Muster AG'),
                (ABBREVIATIONS, {'eintraege': {}, 'freigegeben': {'x': 1}}, 'freigegeben/x')):
            with self.subTest(name=name, data=data):
                self.write(name, data)
                with self.assertRaises(configuration.ConfigurationError) as caught:
                    configuration.current(self.root)
                self.assertIn(name, str(caught.exception))
                self.assertIn(where, str(caught.exception))
            (self.program / name).unlink()

    def test_invalid_file_stops_the_run_and_keeps_the_scan(self) -> None:
        self.write(PROFILE, {'name_template': 'nur Text'})
        path = self.root / '00_Eingang' / 'a.pdf'
        pipeline.reference_run.write_pdf(path, CASE['pages'])
        with self.assertRaises(configuration.ConfigurationError):
            self.scan.process(path, self.root, None)
        self.assertTrue(path.exists())
        self.assertFalse(list(self.mods['k22'].ablage(self.root).rglob('*.pdf')))

    def test_start_check_shows_the_reason(self) -> None:
        check = importlib.import_module('ki_scan_betrieb').startpruefung
        self.assertEqual(check(self.root), {'blockiert': False, 'befunde': []})
        self.write(PROFILE, {'name_template': 'nur Text'})
        found = check(self.root)
        [finding] = found['befunde']
        self.assertEqual((found['blockiert'], finding['code']), (True, 'KONFIGURATION'))
        self.assertIn(PROFILE, finding['text'])

    def test_unreadable_file_is_not_overwritten(self) -> None:
        self.write(PROFILE, '{"lohnabrechnung": tru')
        with self.assertRaisesRegex(ValueError, 'nicht lesbar'):
            name_template.save(self.root, name_template.DEFAULT)
        self.assertEqual((self.program / PROFILE).read_text(encoding='utf-8'), '{"lohnabrechnung": tru')

    def test_analysis_records_the_configuration_that_it_used(self) -> None:
        pdf = self.process(CASE)
        [run] = history.trace(self.root, history.document_id(self.scan.read_xmp(pdf)))
        version = configuration.current(self.root)
        self.assertEqual(run['configuration'], version.id)
        self.assertIn(f'Konfiguration: {version.id}', history.describe([run]))
        with history.kdb.connect(self.root) as con:
            stored = [tuple(row) for row in con.execute('SELECT id, content FROM history_configuration')]
        self.assertEqual(stored, [(version.id, version.content)])

    def test_locked_database_does_not_stop_the_run(self) -> None:
        with patch.object(history.kdb, 'connect', side_effect=sqlite3.OperationalError('locked')):
            history.note_configuration(self.root, configuration.Version('a', '{}'))


if __name__ == '__main__':
    unittest.main()
