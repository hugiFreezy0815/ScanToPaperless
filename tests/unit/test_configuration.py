"""Tests for the check of the configuration files and the version that each analysis records (#6).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import os
import sqlite3
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_partial_dates as pipeline  # noqa: E402 - found through the path added above

configuration = importlib.import_module('configuration')
history = importlib.import_module('history')
name_template = importlib.import_module('name_template')
USER, PROFILE, SHORT, ABBREVIATIONS, _MODELS = configuration.SCHEMAS
SETTINGS, TYPES = configuration.base.SETTINGS_FILE, configuration.document_types.FILE
CASE = pipeline.DATED


class ConfigurationTest(pipeline.PipelineCase):

    def setUp(self) -> None:
        super().setUp()
        pipeline.reference_run._prepare(self.mods, self.root, CASE)
        self.program = self.root / 'Programm'

    def write(self, name: str, data: Any) -> None:
        text = data if isinstance(data, str) else json.dumps(data)
        (self.program / name).write_text(text, encoding='utf-8')

    def types_without_last(self) -> dict[str, Any]:
        data = configuration.document_types.read(self.root).data
        return {**data, 'types': data['types'][:-1]}

    def stored(self) -> dict[str, dict[str, Any]]:
        with history.kdb.connect(self.root) as con:
            return {row[0]: json.loads(row[1]) for row in con.execute('SELECT id, content FROM history_configuration')}

    def during_the_run(self, name: str, data: Any, *, reload: bool = False) -> Any:
        """Write a file after the analysis and before the document is filed."""
        real = self.scan.auto_categories

        def change(root: Path, items: list[dict[str, Any]], *rest: Any) -> None:
            real(root, items, *rest)
            self.write(name, data)
            for item in items if reload else []:
                item['kategorie_neu'] = 'u_a'
        return patch.object(self.scan, 'auto_categories', change)

    def recorded(self, pdf: Path) -> dict[str, Any]:
        return history.trace(self.root, history.document_id(self.scan.read_xmp(pdf)))[-1]

    def test_version_only_changes_with_the_configuration(self) -> None:
        first = configuration.current(self.root)
        self.assertEqual(configuration.current(self.root), first)
        folders = {'version': 1, 'year_folder': False, 'folders': {'Muster AG': 'Muster'}}
        self.write('sender_folders.json', folders)
        self.assertEqual(configuration.current(self.root).id, first.id)
        for name, data in (('sender_folders.json', {**folders, 'year_folder': True}),
                           (PROFILE, {'name_template': '{Betreff}-{Art}'}),
                           (SHORT, {'eintraege': {'Muster AG': 'MAG'}}),
                           (USER, {'routen': {'u_a': {'pfad': ['Finanzen', 'Reisen']}}}),
                           (SETTINGS, {'dateiname_ziellaenge': 50}),
                           (TYPES, self.types_without_last())):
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
                (ABBREVIATIONS, {'eintraege': {}, 'freigegeben': {'x': 1}}, 'freigegeben/x'),
                (PROFILE, {'path_limit': 150.0}, 'path_limit'),
                (SHORT, {'eintraege': {'Muster AG': '///'}}, 'Muster AG'),
                (USER, {'anpassungen': {'bank': {'ordner': 'CON'}}}, '"bank"'),
                (USER, {'anpassungen': {'bank': {'ordner': 'a/../b'}}}, '"bank"'),
                (USER, {'routen': {'u_a': {**good, 'aktiv': False, 'ersetzt_durch': 'u_x'}}}, '"u_x"'),
                (SETTINGS, {'cpu_threads': 0}, 'cpu_threads'), (SETTINGS, '{', ''), (TYPES, '{', ''),
                ('sender_folders.json', '{', ''), ('kategorien.json', {'routes': []}, ''),
                ('kategorien.json', '{', '')):
            path = self.program / name
            before = path.read_bytes() if path.exists() else None
            with self.subTest(name=name, data=data):
                self.write(name, data)
                with self.assertRaises(configuration.ConfigurationError) as caught:
                    configuration.current(self.root)
                self.assertIn(name, str(caught.exception))
                self.assertIn(where, str(caught.exception))
            path.write_bytes(before) if before is not None else path.unlink()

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
        (self.program / PROFILE).unlink()
        self.write('sender_folders.json', '{')
        self.assertEqual([f['code'] for f in check(self.root)['befunde']], ['AUSSTELLER_ORDNER'])

    def test_change_during_the_run_is_recorded(self) -> None:
        with self.during_the_run(PROFILE, {'name_template': '{Betreff}-{Art}'}):
            pdf = self.process(CASE)
        self.assertTrue(pdf.stem.endswith('Kontoauszug'), pdf)
        content = self.stored()[self.recorded(pdf)['configuration']]
        self.assertEqual(content[PROFILE], {'name_template': '{Betreff}-{Art}'})

    def test_category_that_the_run_creates_is_recorded(self) -> None:
        user = {'routen': {'u_a': {'pfad': ['Finanzen', 'Reisen']}}}
        with self.during_the_run(USER, user, reload=True):
            pdf = self.process(CASE)
        self.assertEqual(self.stored()[self.recorded(pdf)['configuration']][USER], user)

    def test_setting_changed_during_the_run_is_not_recorded(self) -> None:
        with self.during_the_run(SETTINGS, {'dateiname_ziellaenge': 50}):
            pdf = self.process(CASE)
        content = self.stored()[self.recorded(pdf)['configuration']]
        self.assertNotEqual(content['settings']['dateiname_ziellaenge'], 50)    # the run still used the earlier one

    def test_file_that_becomes_invalid_during_the_run_sends_the_document_to_review(self) -> None:
        with self.during_the_run(PROFILE, {'name_template': 'nur Text'}):
            pdf = self.process(CASE)
        self.assertIn('02_Pruefen', pdf.parts)
        run = self.recorded(pdf)
        self.assertEqual(run['status'], 'REVIEW_TECHNICAL')
        self.assertNotIn(PROFILE, self.stored()[run['configuration']])
        [review] = [json.loads(p.read_text(encoding='utf-8')) for p in (self.root / '02_Pruefen').rglob('*.json')]
        self.assertIn(PROFILE, review['grund'])

    def test_new_analysis_records_the_configuration(self) -> None:
        pdf = self.process(CASE)
        self.write(PROFILE, {'name_template': '{Betreff}-{Art}'})
        self.actions.request_reanalysis(self.root, pdf)
        self.scan.reanalyse_pending(self.root, pipeline.reference_run.simulated_model(self.mods, CASE['model']))
        run = self.recorded(pdf)
        self.assertEqual((run['action'], run['configuration']), ('reanalysis', configuration.current(self.root).id))
        self.assertIn(run['configuration'], self.stored())

    def test_change_during_a_new_analysis_is_recorded(self) -> None:
        pdf = self.process(CASE)
        real = self.scan.analyse_items

        def analyse(*args: Any, **options: Any) -> None:
            real(*args, **options)
            self.write(PROFILE, {'name_template': '{Betreff}-{Art}'})
        self.actions.request_reanalysis(self.root, pdf)
        with patch.object(self.scan, 'analyse_items', analyse):
            self.scan.reanalyse_pending(self.root, pipeline.reference_run.simulated_model(self.mods, CASE['model']))
        self.assertEqual(self.recorded(pdf)['configuration'], configuration.current(self.root).id)
        self.assertEqual(self.recorded(pdf)['action'], 'reanalysis')

    def test_file_that_becomes_invalid_while_the_program_waits(self) -> None:
        with patch.dict(sys.modules, {} if os.name == 'nt' else {'msvcrt': types.ModuleType('msvcrt')}):
            control = importlib.import_module('ki_scan_control')
        self.write(PROFILE, {'name_template': 'nur Text'})
        path = self.root / '00_Eingang' / 'a.pdf'
        pipeline.reference_run.write_pdf(path, CASE['pages'])
        clock = iter(range(0, 10_000_000, 1000))
        with patch.multiple(control, ROOT=self.root, STOP=self.program / 'stop', PENDING=self.program / 'pending.json',
                            ollama_ready=lambda: True, closed_for_writing=lambda _path: True,
                            time=SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _seconds: None)):
            with self.assertRaises(configuration.ConfigurationError):
                control.watch(None)
            self.assertFalse(control.PENDING.exists())
        self.assertTrue(path.exists())

    def test_window_shows_the_reason_instead_of_starting(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no window: {exc}')
        errors: list[str] = []
        window = SimpleNamespace(error=lambda exc: errors.append(str(exc)), models_confirmed=lambda: True,
                                 watcher_active=lambda: False, launch=lambda: setattr(window, 'watcher', 'started'))
        with patch.object(gui, 'ROOT', self.root):
            self.write(PROFILE, {'name_template': 'nur Text'})
            gui.App.start(window)
            self.assertFalse(hasattr(window, 'watcher'))
            self.assertIn(PROFILE, errors[0])
            (self.program / PROFILE).unlink()
            gui.App.start(window)
        self.assertEqual((window.watcher, len(errors)), ('started', 1))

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
