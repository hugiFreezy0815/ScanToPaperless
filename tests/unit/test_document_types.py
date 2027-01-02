"""Tests for the list of document types: mapping, period, changes by the user and the effect on filing (#6).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import copy
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402

try:
    import tkinter as tk
    from tkinter import ttk
    tk.Tk().destroy()
    DISPLAY = True
except Exception:  # noqa: BLE001 - no tkinter (ImportError) or no display (TclError)
    DISPLAY = False

PAYSLIP = case_files.load('R06_*')[0]       # the AI says "Gehaltsabrechnung"
STATEMENT = case_files.load('R01_*')[0]


class Base(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        cls.module = importlib.import_module('document_types')
        cls.history = importlib.import_module('history')
        cls.db = importlib.import_module('ki_scan_db')
        cls.actions = importlib.import_module('ki_scan_actions')
        cls.base = importlib.import_module('ki_scan_base')

    def setUp(self) -> None:
        self.types = self.module.DocumentTypes(self.module.starter())


class ListTest(Base):

    def test_words_of_the_ai_are_mapped_to_one_entry(self) -> None:
        for text, name in (('Rechnung', 'Rechnung'), ('FACTURE', 'Rechnung'), ('Versicherungs-Police', 'Police'),
                           ('Gehaltsabrechnung', 'Lohnabrechnung'), ('Kuendigung', 'Kündigung'),
                           ('Kontoauszug Nr. 4/2026', 'Kontoauszug'), ('Rechnung 2026-0457', 'Rechnung')):
            with self.subTest(text):
                self.assertEqual(self.types.match(text)['name'], name)

    def test_nothing_is_guessed(self) -> None:
        for text in ('', '2026', 'Vertragskuendigung', 'Vertrag Kuendigung', 'Rechnung Reparatur', 'Sonstiges',
                     'Monatsrechnung/../../CON', 'Rechnungen'):
            with self.subTest(text):
                self.assertIsNone(self.types.match(text))

    def test_add_rename_merge_and_turn_off(self) -> None:
        self.types.put('Baubewilligung', ['Baugenehmigung', ' ', 'Baugenehmigung '])
        self.assertEqual(self.types.match('Baugenehmigung')['name'], 'Baubewilligung')
        self.types.rename('Baubewilligung', 'Bewilligung')
        self.assertEqual(self.types.match('Baubewilligung')['name'], 'Bewilligung')
        self.types.rename('Bewilligung', 'Baugenehmigung')      # a synonym becomes the name
        self.assertEqual(self.types.match('Bewilligung')['name'], 'Baugenehmigung')
        self.types.merge('Baugenehmigung', 'Bescheid')
        self.assertEqual(self.types.match('Baubewilligung')['name'], 'Bescheid')
        self.assertNotIn('Baugenehmigung', self.types.names)
        self.types.put('Bescheid', active=False)
        self.assertIsNone(self.types.match('Bescheid'))
        self.assertNotIn('Bescheid', self.types.names)

    def test_invalid_change_leaves_the_list_as_it_was(self) -> None:
        before = copy.deepcopy(self.types.data)
        for change in (lambda t: t.put('X'), lambda t: t.put('../Rechnung'), lambda t: t.put('Neu', ['Facture']),
                       lambda t: t.put('Neu', ['--']), lambda t: t.put('Neu', period='monthly'),
                       lambda t: t.put('Neu', period_in_front=True),
                       lambda t: t.rename('Rechnung', 'Police'), lambda t: t.rename('Fehlt', 'Neu'),
                       lambda t: t.merge('Rechnung', 'Rechnung'), lambda t: t.merge('Rechnung', 'Fehlt')):
            with self.assertRaises(self.module.DocumentTypesError):
                change(self.types)
            self.assertEqual(self.types.data, before)
        self.assertEqual(self.types.match('Facture')['name'], 'Rechnung')

    def test_fields_that_a_name_does_not_need(self) -> None:
        month = 'Zeitraum Maerz 2026'
        for name, in_front, line, expected in (
                ('Payslip', False, month, {'betreff'}), ('Lohnabrechnung', True, month, {'betreff', 'datum'}),
                ('Lohnabrechnung', True, 'Bern, 25. Maerz 2026', set()), ('Kontoauszug', False, month, set()),
                ('Kontoauszug', True, month, {'datum'}), ('Rechnung', False, month, set()),
                ('Unbekannt', False, month, set())):
            with self.subTest(name=name, in_front=in_front, line=line):
                if in_front:
                    self.types.entry(name)['period_in_front'] = True
                self.assertEqual(self.types.not_needed(name, [line]), expected)

    def test_period(self) -> None:
        def result(name: str, subject: str, *lines: str) -> tuple[Any, ...] | None:
            profile = self.types.period_profile(name, subject, ['\n'.join(lines)])
            return profile and (profile['status'], profile.get('periode'), profile.get('betreff'))
        month = 'Zeitraum 01.04.2026 - 30.04.2026'
        for name, subject, lines, expected in (
                ('Lohnabrechnung', 'Lohn Max Muster', ['Gehaltsabrechnung April 2026'],
                 ('angewendet', '2026-04', 'Lohnabrechnung April 2026')),
                ('Lohnabrechnung', 'Lohn', ['Lohn April 2026', 'Lohn Mai 2026'], ('widerspruch', None, None)),
                ('Lohnabrechnung', 'Lohn', ['Bern, 25. April 2026'], ('ohne_periode', None, None)),
                ('Kontoauszug', 'Privatkonto', [month], ('angewendet', '2026-04', 'Privatkonto April 2026')),
                ('Kontoauszug', 'Konto April', [month], ('angewendet', '2026-04', 'Konto April 2026')),
                ('Kontoauszug', 'Auszug Mai', [month], ('angewendet', '2026-04', 'Auszug Mai')),
                ('Kontoauszug', 'Nr. 4/2026', [month], ('angewendet', '2026-04', 'Nr. 4/2026')),
                ('Kontoauszug', 'Konto', ['Kontoauszug April 2026', 'Kontoauszug Mai 2026'],
                 ('mehrdeutig', None, None)),
                ('Kontoauszug', 'Konto', ['Lohn April 2026'], ('ohne_periode', None, None)),
                ('Rechnung', 'Strom', [month], None)):
            with self.subTest(subject=subject, lines=lines):
                self.assertEqual(result(name, subject, *lines), expected)


class PipelineTest(Base):

    def setUp(self) -> None:
        super().setUp()
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.file = self.root / 'Programm' / self.module.FILE
        (self.root / '00_Eingang').mkdir()

    def process(self, case: dict[str, Any], *, enabled: bool = True, **model: str) -> Path:
        reference_run._prepare(self.mods, self.root, case)
        if not enabled:
            self.file.unlink()
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, case['pages'])
        self.model = reference_run.simulated_model(self.mods, {**case['model'], **model})
        self.assertTrue(self.scan.process(path, self.root, self.model))
        folders = self.mods['k22'].ablage(self.root), self.root / '02_Pruefen'
        [document] = [p for folder in folders for p in folder.rglob('*.pdf')]
        return document

    def run_of(self, pdf: Path) -> dict[str, Any]:
        run = self.history.trace(self.root, self.history.document_id(self.scan.read_xmp(pdf)))[-1]
        return {**run, **{v['field']: v for v in run['values']}}

    def test_file_name_has_the_name_from_the_list(self) -> None:
        pdf = self.process(PAYSLIP)
        self.assertIn('_Lohnabrechnung-April-2026', pdf.name)
        self.assertEqual(self.scan.read_xmp(pdf)['documentType'], 'Lohnabrechnung')
        run = self.run_of(pdf)
        kind = run['document_type']
        self.assertEqual((kind['value'], kind['recognised'], kind['rule']),
                         ('Lohnabrechnung', 'Gehaltsabrechnung', 'liste'))
        self.assertEqual((run['period']['value'], run['period']['rule']), ('2026-04', 'Lohnabrechnung'))
        self.assertEqual(run['document_types'], self.module.load(self.root).reference)

    def test_without_the_list_nothing_changes(self) -> None:
        pdf = self.process(PAYSLIP, enabled=False)
        self.assertEqual(self.scan.read_xmp(pdf)['documentType'], 'Gehaltsabrechnung')
        self.assertEqual(self.run_of(pdf)['document_types'], '')

    def test_unknown_type_goes_to_review_and_can_be_chosen_there(self) -> None:
        self.module.save(self.root, self.types, 'test')
        with patch.object(self.module.DocumentTypes, 'match', return_value=None):
            pdf = self.process(STATEMENT)
        [item] = self.actions.review_documents(self.root)
        self.assertEqual(item['grund_code'], 'DOKUMENTART_UNBEKANNT')
        self.assertIn('Kontoauszug', item['grund'])
        run = self.run_of(pdf)
        kind = run['document_type']
        self.assertEqual((kind['status'], kind['recognised'], kind['reason'], run['sender']['status']),
                         ('uncertain', 'Kontoauszug', 'DOKUMENTART_UNBEKANNT', 'confirmed'))
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        category = item['kategorie']
        values = {**item['werte'], 'route': category['route'], 'entity': category['entity'], 'dateiname': ''}
        with self.assertRaisesRegex(self.actions.ActionError, 'steht nicht in der Liste'):
            self.actions.preview_review(self.root, item, {**values, 'dokumentart': 'Auszugsblatt'}, config, settings)
        values['dokumentart'] = 'Bankauszug'
        preview = self.actions.preview_review(self.root, item, values, config, settings)
        self.assertIn('_Kontoauszug-', preview['stem'])

    def test_contradiction_counts_more_than_an_unknown_type(self) -> None:
        row = {'index': {'dokumentart': 'Zettel'}, 'status': 'IDENTITY_VALID', 'identity_verified': True,
               'document_type_unknown': 'Zettel'}
        for doubt, expected in ((None, ('uncertain', 'DOKUMENTART_UNBEKANNT')),
                                ({'gegenbeleg': 'unbelegt'}, ('uncertain', 'DOKUMENTART_NICHT_BELEGT')),
                                ({'gegenbeleg': 'ueberschrift'}, ('conflicting', 'DOKUMENTART_NICHT_BELEGT'))):
            with self.subTest(doubt):
                run = self.history.analysis('r', 'd', {**row, 'dokumentart_konflikt': doubt})
                kind = next(v for v in run['values'] if v['field'] == 'document_type')
                self.assertEqual((kind['status'], kind['reason']), expected)

    def test_reanalysis_uses_the_list(self) -> None:
        pdf = self.process(PAYSLIP, enabled=False)
        self.types.data['enabled'] = True
        self.module.save(self.root, self.types, 'on')
        self.actions.request_reanalysis(self.root, pdf)
        self.assertEqual(self.scan.reanalyse_pending(self.root, self.model), 1)
        [request] = self.actions.requests(self.root, ('ergebnis_bereit',))
        self.assertEqual((request['neu']['dokumentart'], request['neu']['betreff']),
                         ('Lohnabrechnung', 'Lohnabrechnung April 2026'))

    def test_changes_in_the_archive_use_the_list(self) -> None:
        archive, reanalysis = (importlib.import_module(f'ki_scan_{name}') for name in ('archive', 'bestand'))
        pdf = self.process(STATEMENT, enabled=False)
        self.types.data['enabled'] = True
        self.module.save(self.root, self.types, 'on')
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        rel = archive.rel_of(self.root, pdf)
        model = {**STATEMENT['model'], 'doctype': 'Auszugsblatt Privat'}
        reanalysis.request(self.root, [rel], schutz=False)
        self.assertEqual(self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, model)), 1)
        [request] = reanalysis.records(self.root)
        result = reanalysis.accept(self.root, config, settings, {request['id']: {'felder': None}})
        self.assertEqual((result['geaendert'], result['ausgeschlossen']), (0, {request['id']: 'dokumentart_unbekannt'}))
        self.assertTrue(pdf.exists())
        [item] = archive.plan(self.root, [rel], {'dokumentart': 'Facture'}, config, settings)
        self.assertEqual((item['ausgeschlossen'], item['neu']['dokumentart']), ('', 'Rechnung'))
        [item] = archive.plan(self.root, [rel], {'betreff': 'Privatkonto'}, config, settings)
        self.assertEqual(item['ausgeschlossen'], '')

    def test_damaged_list_stops_the_run_and_keeps_the_scan(self) -> None:
        reference_run._prepare(self.mods, self.root, STATEMENT)
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, STATEMENT['pages'])
        for text in ('{', '{"version": 1}', '[]'):
            self.file.write_text(text, encoding='utf-8')
            with self.subTest(text), self.assertRaisesRegex(self.module.DocumentTypesError, 'aus einer Sicherung'):
                self.scan.process(path, self.root, None)
            self.assertTrue(path.exists())
            self.assertFalse(list(self.mods['k22'].ablage(self.root).rglob('*.pdf')))

    def test_change_has_a_revision_and_can_be_undone(self) -> None:
        self.module.save(self.root, self.types, 'first')
        before = self.file.read_bytes()
        self.types.put('Baubewilligung')
        self.module.save(self.root, self.types, 'second')
        self.assertEqual(self.module.read(self.root).data['revision'], 3)
        journal = self.base.CorrectionJournal(self.root)
        journal.undo(next(e['id'] for e in journal.entries() if e['beschreibung'] == 'second'))
        self.assertEqual(self.file.read_bytes(), before)
        again = self.module.read(self.root)
        again.put('Anderes')
        self.module.save(self.root, again, 'third')
        self.assertEqual(again.data['revision'], self.types.data['revision'])
        self.assertNotEqual(again.reference, self.types.reference)

    def test_history_of_the_previous_version_is_upgraded(self) -> None:
        run = {**self.history.analysis('old', 'd', {}), 'values': []}
        del run['document_types'], run['decision'], run['configuration']
        with patch.object(self.history, 'MIGRATIONS', self.history.MIGRATIONS[:1]), \
                patch.object(self.history, 'RUN_COLUMNS', self.history.RUN_COLUMNS[:-3]):
            self.history.record(self.root, [run])
        self.history.record(self.root, [self.history.analysis('new', 'd', {'document_types': '7-a'})])
        self.assertEqual([r['document_types'] for r in self.history.trace(self.root, 'd')], ['', '7-a'])


@unittest.skipUnless(DISPLAY, 'needs a display')
class TabTest(Base):

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        gui = importlib.import_module('document_types_gui')
        self.gui, root, errors = gui, self.root, []

        class Window(gui.DocumentTypesTab, tk.Tk):
            ROOT = root

            def __init__(self) -> None:
                super().__init__()
                self.tabs = {'dokumentarten': tk.Frame(self)}
                self.review_type_box = ttk.Combobox(self)
                self.build_document_types()

            def error(self, exc: Exception) -> None:
                errors.append(str(exc))
        self.window, self.errors = Window(), errors
        self.addCleanup(self.window.destroy)

    def test_list_is_changed_in_the_tab(self) -> None:
        window = self.window
        self.assertFalse(window.review_type_box['values'])
        window.types_enabled.set(True)
        window.types_toggle()
        self.assertIn('Rechnung', window.review_type_box['values'])
        window.type_name.set('Baubewilligung')
        window.type_synonyms.set('Baugenehmigung; Permis')
        window.type_period.set(self.gui.PERIOD_LABELS['add_to_subject'])
        window.type_in_front.set(True)
        window.types_put()
        self.assertFalse(window.type_in_front.get())
        self.assertEqual(self.module.load(self.root).match('Permis')['name'], 'Baubewilligung')
        window.types_tree.selection_set('Baubewilligung')
        window.types_pick()
        self.assertEqual(window.type_synonyms.get(), 'Baugenehmigung; Permis')
        self.assertTrue(window.type_in_front.get())
        with patch.object(self.gui.simpledialog, 'askstring', return_value='Rechnung'):
            window.types_rename()
        self.assertEqual(len(self.errors), 1)
        window.types_tree.selection_set('Baubewilligung')
        with patch.object(self.gui.simpledialog, 'askstring', return_value='Bescheid'), \
                patch.object(self.gui.messagebox, 'askyesno', return_value=True):
            window.types_merge()
        self.assertEqual(self.module.load(self.root).match('Permis')['name'], 'Bescheid')


if __name__ == '__main__':
    unittest.main()
