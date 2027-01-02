"""Tests for the review tab: open fields, their place in the PDF, and the preview of name and folder (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import pymupdf  # noqa: E402 - found through the path added above
import test_date_rule as date_rules  # noqa: E402

review_fields = importlib.import_module('review_fields')
SENDER, STATEMENT = date_rules.SENDER, date_rules.STATEMENT


def document(*codes: str, state: str = 'geprueft', **values: str) -> dict[str, Any]:
    """A document in review. All fields are confirmed unless `values` or `state` say otherwise."""
    found = {'absender': SENDER, 'dokumentart': 'Brief', 'betreff': 'Zinsen', 'datum': '2026-03-31', **values}
    return {'daten': {'felder': {k: {'wert': v, 'status': state} for k, v in found.items()}}, 'werte': found,
            'gruende': [(code, f'Grund {code}') for code in codes], 'datum_vorschlag': {}}


class OpenFieldsTest(unittest.TestCase):

    def names(self, item: dict[str, Any]) -> list[str]:
        return list(review_fields.open_fields(item))

    def test_only_what_is_open_is_asked(self) -> None:
        every = list(review_fields.NAMES)
        for item, expected, general in (
            (document('ABSENDER_NEU'), ['absender'], []),
            (document('ABSENDER_NEU', 'DATUM_OFFEN', datum='0000-00-00'), ['absender', 'datum'], []),
            (document('NAMENSMUSTER_PRUEFEN'), ['betreff'], []),
            (document('TEXT_VERBORGEN'), every, []),
            (document('MOEGLICHES_DUPLIKAT'), [], ['Grund MOEGLICHES_DUPLIKAT']),
            (document('MOEGLICHES_DUPLIKAT', dokumentart=''), ['dokumentart'], ['Grund MOEGLICHES_DUPLIKAT']),
            (document('MOEGLICHES_DUPLIKAT', state='vorschlag'), every, ['Grund MOEGLICHES_DUPLIKAT']),
        ):
            with self.subTest(item['gruende'], expected=expected):
                self.assertEqual(self.names(item), expected)
                self.assertEqual(review_fields.general_reasons(item), general)

    def test_document_of_an_earlier_build_asks_for_everything(self) -> None:
        item = {**document('UNBEKANNT'), 'daten': {}}
        self.assertEqual(self.names(item), list(review_fields.NAMES))

    def test_two_readings_of_one_field(self) -> None:
        item = document('OCR_WIDERSPRUCH')
        item['daten']['ocr'] = {'freigabe_widersprueche': [{'feld': 'betreff'}, {'feld': 'fahrzeug'}]}
        self.assertEqual(self.names(item), ['betreff'])
        item['daten']['ocr'] = {}
        self.assertEqual(review_fields.general_reasons(item), ['Grund OCR_WIDERSPRUCH'])

    def test_proposed_date_is_named_as_a_proposal(self) -> None:
        item = {**document('DATUM_OFFEN', datum='0000-00-00'), 'datum_vorschlag': {'wert': '2026-03-31', 'seite': 2}}
        self.assertIn('Vorschlag der KI (Seite 2)', review_fields.open_fields(item)['datum'])
        self.assertIn('Grund DATUM_OFFEN', review_fields.open_fields(item)['datum'])
        item['gruende'] = [('TEXT_VERBORGEN', 'verborgener Text')]
        self.assertIn('verborgener Text', review_fields.open_fields(item)['datum'])
        item['werte']['datum'] = '2026-00-00'       # the field does not show the proposal
        self.assertEqual(review_fields.open_fields(item)['datum'], 'verborgener Text')
        item['werte']['datum'] = '0000-00-00'
        page, texts = review_fields.evidence(item, 'datum')
        self.assertEqual((page, texts[0]), (2, '31.03.2026'))

    def test_texts_to_look_for(self) -> None:
        for date in ('0000-00-00', '2026-00-00', '2026-03-00', ''):
            self.assertEqual(review_fields.date_texts(date), [])
        for text in ('5.3.2026', '05.03.2026', '5. März 2026', '5 Maerz 2026', '05.03.26', '2026-03-05'):
            self.assertIn(text, review_fields.date_texts('2026-03-05'))
        item = document(absender='Kurz AG', betreff='x' * 100)
        item['daten']['felder']['absender']['original'] = 'Kurz Holding AG'
        self.assertEqual(review_fields.evidence(item, 'absender'), (None, ['Kurz Holding AG', 'Kurz AG']))
        self.assertEqual(review_fields.evidence(item, 'betreff'), (None, []))


class PlaceTest(unittest.TestCase):

    def setUp(self) -> None:
        try:
            self.preview = importlib.import_module('page_preview')
        except ImportError as exc:
            self.skipTest(f'no window library: {exc}')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = Path(folder.name) / 'x.pdf'
        with pymupdf.open() as doc:
            for text in ('Beispielbank', 'Saldo per 31.03.2026', 'Beispielbank 31.03.2026'):
                doc.new_page().insert_text((72, 72), text)
            doc.save(self.pdf)

    def test_best_text_and_known_page_first(self) -> None:
        with self.preview.open_checked(self.pdf) as doc:
            for texts, page, expected in (
                (['31.03.2026'], None, (1, ('31.03.2026',))), (['31.03.2026'], 3, (2, ('31.03.2026',))),
                (['fehlt', 'BEISPIELBANK'], None, (0, ('BEISPIELBANK',))), (['fehlt'], 9, None), ([], 1, None),
            ):
                with self.subTest(texts, page=page):
                    self.assertEqual(self.preview.find(doc, texts, page), expected)

    def test_marking_shows_a_change_and_keeps_the_file(self) -> None:
        tk = importlib.import_module('tkinter')
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'no display: {exc}')
        self.addCleanup(window.destroy)
        before, preview = self.pdf.read_bytes(), self.preview.PagePreview(window)
        preview.show(self.pdf, 1)
        plain = preview.image.cget('data')
        self.assertTrue(preview.show_text(self.pdf, ['31.03.2026']))
        self.assertEqual(preview.page, 1)
        self.assertNotEqual(preview.image.cget('data'), plain)
        self.assertFalse(preview.show_text(self.pdf, ['fehlt']))
        self.assertEqual(preview.page, 1)
        self.assertFalse(preview.show_text(self.pdf.with_name('weg.pdf'), ['x']))
        self.assertEqual(self.pdf.read_bytes(), before)


class TabCase(date_rules.RulesCase):
    """The real window with one document of a new sender in review."""

    def setUp(self) -> None:
        super().setUp()
        try:
            gui, self.tab = importlib.import_module('ki_scan_gui'), importlib.import_module('review_gui')
        except ImportError as exc:
            self.skipTest(f'no window library: {exc}')
        self.process({**STATEMENT, 'setup': {}})
        for target, name, value in (
            (gui, 'ROOT', self.root), (gui, 'PROGRAM', self.root / 'Programm'), (gui.App, 'ROOT', self.root),
            (gui.App, 'PROGRAM', self.root / 'Programm'), (gui.App, 'start_reconcile', lambda *_, **__: None),
            (gui.App, 'poll_status', lambda *_: None), (gui.App, 'startup_recover', lambda *_: None),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        try:
            self.app = gui.App()
        except gui.tk.TclError as exc:
            self.skipTest(f'no display: {exc}')
        self.addCleanup(self.app.destroy)
        self.errors: list[str] = []
        self.app.error = lambda exc: self.errors.append(str(exc))
        self.app.load_reviews()
        self.app.review_list.selection_set(0)
        self.app.select_review()

    def visible(self) -> list[str]:
        return [name for name, row in self.app.field_rows.items() if row[1].winfo_manager()]

    def type(self, **values: str) -> None:
        """Type into fields and wait for the preview."""
        for name, text in values.items():
            (self.app.name_var if name == 'name' else self.app.fields[name]).set(text)
        self.assertIsNotNone(self.app.preview_job)
        self.app.refresh_preview()

    def filed(self) -> list[str]:
        return [p.name for p in self.documents.rglob('*.pdf')]


class TabTest(TabCase):

    def test_one_click_files_what_is_shown(self) -> None:
        self.assertIn('absender', self.visible())
        self.assertNotIn('datum', self.visible())
        name, folder = self.app.name_var.get(), self.app.target_label.cget('text')
        self.assertTrue(name.startswith('2026-03-31_'), name)
        self.assertIn(SENDER, folder)
        self.assertEqual(self.app.place_label.cget('text'), 'Markiert: Aussteller')
        with patch.object(self.tab.messagebox, 'askyesno') as ask:
            self.app.archive_review()
        ask.assert_not_called()
        self.assertEqual((self.errors, self.filed()), ([], [name + '.pdf']))
        self.assertIsNone(self.app.current)
        self.assertEqual(self.app.name_var.get(), '')
        self.app.archive_review()       # a second click files nothing else
        self.assertEqual(len(self.filed()), 1)

    def test_recognised_fields_on_request(self) -> None:
        self.app.all_fields.set(True)
        self.app.show_fields()
        self.assertEqual(self.visible(), list(review_fields.NAMES))
        self.assertEqual(self.app.field_rows['datum'][2].cget('text'), '')

    def test_preview_follows_the_input(self) -> None:
        self.type(absender='Andere Kasse', betreff='Zinsen')
        self.assertIn('Andere Kasse', self.app.target_label.cget('text'))
        self.assertIn('Zinsen', self.app.name_var.get())
        for values, problem in (({'datum': '31.3.'}, 'JJJJ-MM-TT'),
                                ({'datum': '2026-03-31', 'absender': ''}, 'Pflicht')):
            self.type(**values)
            self.assertIn(problem, self.app.name_hint.cget('text'))
            self.assertEqual(self.app.target_label.cget('text'), '')
            self.app.archive_review()
            self.assertIn(problem, self.errors[-1])
        self.assertEqual(self.filed(), [])

    def test_name_of_the_user_stays(self) -> None:
        proposal = self.app.name_var.get()
        self.type(name='2026-03-31_Kasse_Eigener')
        self.type(betreff='Zinsen')
        self.assertEqual(self.app.name_var.get(), '2026-03-31_Kasse_Eigener')
        self.assertIn('Vorschlag: 2026-03-31_', self.app.name_hint.cget('text'))
        self.type(name='')
        self.assertIn('Zinsen', self.app.name_var.get())
        self.assertNotEqual(self.app.name_var.get(), proposal)
        self.type(name='mit Leerzeichen')
        self.assertIn('Dateiname', self.app.name_hint.cget('text'))

    def test_nothing_is_filed_that_was_not_shown(self) -> None:
        self.app.fields['betreff'].set('Zinsen')
        with patch.object(self.tab.messagebox, 'showinfo') as info:
            self.app.archive_review()
        info.assert_called_once()
        self.assertEqual(self.filed(), [])
        self.app.archive_review()
        self.assertIn('Zinsen', self.filed()[0])

    def test_name_field_can_be_emptied_to_type_another_name(self) -> None:
        proposal = self.app.name_var.get()
        with patch.object(self.app, 'focus_get', return_value=self.app.name_box), \
                patch.object(self.tab.messagebox, 'showinfo') as info:
            self.type(name='')
            self.assertEqual(self.app.name_var.get(), '')
            self.app.archive_review()       # the proposal is not shown at this moment
            info.assert_called_once()
            self.assertEqual((self.filed(), self.app.name_var.get()), ([], proposal))
            self.app.archive_review()
        self.assertEqual((self.errors, self.filed()), ([], [proposal + '.pdf']))

    def test_every_problem_of_the_preview_is_shown(self) -> None:
        self.type(name='2026-03-31_Kasse_Eigener')
        result = self.app.preview_of(self.app.values())
        with patch.object(self.app, 'preview_of', side_effect=[result, OSError('Netz weg')]):
            self.assertIsInstance(self.app.refresh_preview(), OSError)
        self.assertIn('Netz weg', self.app.name_hint.cget('text'))
        self.assertEqual(self.app.name_var.get(), '2026-03-31_Kasse_Eigener')

    def test_conflict_of_category_rules_is_shown(self) -> None:
        self.assertNotIn('widersprechen', self.app.reason.cget('text'))
        learning = date_rules.learning
        with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:
            rid = learning.create_rule(tx, learning.GENERAL, SENDER, '', 'vers_hausrat')
        rule = learning.load(self.root)['regeln'][rid]
        with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:     # as after merging two senders
            tx.db_set('regeln', 'r_old', {**rule, 'route': 'bank'})
        self.app.select_review()
        self.assertIn('Regeln widersprechen sich', self.app.reason.cget('text'))
        self.assertEqual(self.errors, [])

    def test_next_document_starts_afresh(self) -> None:
        self.app.review_learn.set(date_rules.learning.GENERAL)
        for choice in (self.app.review_pattern, self.app.review_date, self.app.unknown_date, self.app.all_fields):
            choice.set(True)
        item = self.app.current
        item['werte']['datum'], item['datum_vorschlag'] = '0000-00-00', {'wert': '2026-02-28', 'seite': 1}
        item['gruende'].append(('MOEGLICHES_DUPLIKAT', 'vielleicht doppelt'))
        item['kategorie_vorschlag'] = {'art': 'bestehende', 'route': 'vers_hausrat'}
        self.app.select_review()
        self.assertEqual(self.app.review_learn.get(), 'keins')
        for choice in (self.app.review_pattern, self.app.review_date, self.app.unknown_date, self.app.all_fields):
            self.assertFalse(choice.get())
        self.assertEqual(self.app.fields['datum'].get(), '2026-02-28')
        self.assertIn('vielleicht doppelt', self.app.reason.cget('text'))
        self.assertIn('Versicherungen / Hausrat', self.app.proposal_label.cget('text'))
        self.assertTrue(self.app.proposal_button.winfo_manager())

    def test_open_date_needs_a_decision(self) -> None:
        self.type(datum='0000-00-00')
        self.app.archive_review()
        self.assertIn('Datum eintragen', self.errors[-1])
        self.assertEqual(self.filed(), [])
        self.app.unknown_date.set(True)
        self.app.archive_review()
        self.assertEqual(len(self.filed()), 1)

    def test_category_is_changed_in_the_same_step(self) -> None:
        self.app.select_route('vers_hausrat')
        self.app.refresh_preview()
        self.app.archive_review()
        [pdf] = self.documents.rglob('*.pdf')
        fields = self.scan.read_xmp(pdf)
        self.assertEqual((fields['archiveRoute'], fields['categoryStatus']), ('vers_hausrat', 'confirmed'))

    def test_new_name_of_a_vehicle_is_only_remembered_after_a_question(self) -> None:
        dialogs = importlib.import_module('rule_dialogs')
        self.app.select_route('auto_service')
        self.app.entity_var.set('Musterwagen')
        self.app.vehicle_in_doc = 'Testmobil GT 200'
        self.app.refresh_preview()
        name = self.app.name_var.get()
        config = self.root / 'Programm' / 'kategorien.json'
        with patch.object(dialogs.messagebox, 'askyesnocancel', return_value=None) as ask:
            self.app.archive_review()
            for part in ('"Testmobil GT 200"', '"Musterwagen"', name + '.pdf'):
                self.assertIn(part, ask.call_args.args[1])
            self.assertEqual((ask.call_args.kwargs['default'], self.filed(), self.errors), ('no', [], []))
            for answer in (False, True):
                ask.return_value = answer
                with self.subTest(answer=answer), \
                        patch.object(self.tab.actions, 'finalize_review', side_effect=ValueError('stop')) as file:
                    self.app.archive_review()
                    self.assertIs(file.call_args.args[2]['fahrzeug_merken'], answer)
            self.app.archive_review()
        self.assertEqual(self.filed(), [name + '.pdf'])
        self.assertIn('"Testmobil GT 200": "Musterwagen"', config.read_text(encoding='utf-8-sig'))

    def test_vehicle_only_for_categories_that_need_one(self) -> None:
        box = self.app.entity_box
        self.assertFalse(box.winfo_manager())
        vehicle = next(r['route'] for r in self.app.routes if r['entity'] == 'text')
        self.app.select_route(vehicle)
        self.app.refresh_preview()
        self.assertTrue(box.winfo_manager())
        self.app.change_main()
        self.assertEqual(self.app.selected_route(), '')


if __name__ == '__main__':
    unittest.main()
