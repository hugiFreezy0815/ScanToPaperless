"""Tests for the rules for the date of a document and for categories of a sender (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import datetime as dt
import importlib
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_name_pattern as patterns  # noqa: E402 - found through the path added above

date_rule = importlib.import_module('date_rule')
learning = importlib.import_module('ki_scan_learning')
rule_scope = importlib.import_module('rule_scope')
SENDER, STATEMENT = patterns.SENDER, patterns.STATEMENT


class LabelTest(unittest.TestCase):

    def test_places_of_a_label(self) -> None:
        for text, label, found in (
                ('Abrechnung per 31.03.2026', 'Abrechnung per', ['2026-03-31']),
                ('Kunde 4711  Abrechnung per: 31. März 2026', 'abrechnung PER', ['2026-03-31']),
                ('Abrechnungsdatum:\n\n31.03.2026', 'Abrechnungsdatum', ['2026-03-31']),
                ('Abrechnungsdatum:\n\n\n31.03.2026', 'Abrechnungsdatum', []),
                ('Datum   Faellig am\n01.03.2026   31.03.2026', 'Faellig am', ['2026-03-31']),
                ('Datum   Faellig am\n01.03.2026   31.03.2026', 'Datum', ['2026-03-01']),
                ('Datum und Betrag\n01.03.2026   31.03.2026', 'Betrag', []),
                ('Fälligkeit 31.03.2026', 'Faelligkeit', ['2026-03-31']),
                ('Straße 5   Fälligkeit 31.03.2026', 'Fälligkeit', ['2026-03-31']),
                ('Saldo März 2026', 'Saldo', ['2026-03-00']),
                ('Saldo 2026', 'Saldo', ['2026-00-00']),
                ('Saldo per 01.03.2026\nSaldo per 31.03.2026', 'Saldo per', ['2026-03-01', '2026-03-31']),
                ('Saldo per 31.03.2026\nSaldo per 31.03.2026', 'Saldo per', ['2026-03-31']),
                ('Briefkopf 1\nDatum\nFaellig am\n01.03.2026\n31.03.2026', 'Datum', ['2026-03-01']),
                ('Briefkopf 1\nDatum\nFaellig am\n\n1. März 2026\n31.03.2026', 'Faellig am', ['2026-03-31']),
                ('Datum\nFaellig am\nBetrag\n01.03.2026\n31.03.2026\nCHF 20.00', 'Faellig am', ['2026-03-31']),
                ('Muster Bank\nDatum\nFaellig am\n01.03.2026\n31.03.2026', 'Faellig am', []),
                ('Muster Bank\nDatum\nFaellig am\n01.03.2026\n31.03.2026', 'Datum', []),
                ('Muster Bank\nDatum\n31.03.2026\nGuten Tag', 'Datum', ['2026-03-31']),
                ('Saldo per 31.03.26\nVormonat Saldo per 28.02.2026', 'Saldo per', ['31.03.26', '2026-02-28']),
                ('Saldo per 31.03.2026\nRechnung 12.3.26', 'Saldo per', ['2026-03-31']),
                ('Kein Saldo am 31.03.2026', 'Saldo', []),
                ('Beilage\nSaldo per 31.03.2026', 'Saldo per', [])):
            with self.subTest(text, label=label):
                self.assertEqual(date_rule.values(label, [text]), found)

    def test_proposed_label_finds_the_date_again(self) -> None:
        for text, label in (('Kunde 4711 Abrechnung per: 31.03.2026', 'Abrechnung per'),
                            ('Beispielstadt, 31. März 2026', 'Beispielstadt'),
                            ('Abrechnungsdatum\n31.03.2026', 'Abrechnungsdatum'),
                            ('Ihre Bank, Fälligkeit (Valuta) 31.03.2026', 'Valuta'),
                            ('eins zwei drei vier fünf 31.03.2026', 'zwei drei vier fünf'),
                            ('31.03.2026\n' + 'Text ' * 20 + '\nZahlbar bis 31.03.2026', 'Zahlbar bis'),
                            ('Brief 1\nDatum\nFaellig am\n31.03.2026\n30.04.2026', 'Datum'),
                            ('31.03.2026', ''), ('1.4.2026', '')):
            with self.subTest(text):
                self.assertEqual(date_rule.suggest([text], '2026-03-31'), label)
                if label:
                    self.assertEqual(date_rule.values(label, [text]), ['2026-03-31'])

    def test_labels_that_cannot_be_used(self) -> None:
        for label in ('', ' - ', 'a', 'Seite 2', 'Da\x07tum', 'x' * 41):
            with self.subTest(label):
                self.assertTrue(date_rule.problem(label))
        self.assertEqual(date_rule.problem('Abrechnung per'), '')


class FindTest(unittest.TestCase):

    def find(self, pages: list[str], alt: list[str] | None = None, *labels: str, kind: str = 'Rechnung') -> Any:
        stored = {f'r{n}': {'art': date_rule.KIND, 'aussteller': 'Muster Bank', 'dokumentart': 'Rechnung',
                            'beschriftung': label} for n, label in enumerate(labels or ('Saldo per',))}
        return date_rule.find(stored, rule_scope.Scope(), {'absender': 'Muster Bank', 'dokumentart': kind}, pages, alt)

    def test_clear_date(self) -> None:
        found = self.find(['Rechnung 1.1.2026\nSaldo per 31.03.2026'], ['Saldo per 31.03.2026'])
        expected = {'datum': '2026-03-31', 'precision': 'day', 'date_status': 'DATE_VALID', 'date_page': 1,
                    'date_line': 2, 'date_rule': 'r0'}
        self.assertEqual(found, {**found, **expected})

    def test_unclear_dates_stay_open(self) -> None:
        tomorrow = dt.date.today() + dt.timedelta(days=1)
        for pages, alt, reason in ((['Datum 31.03.2026'], None, 'DATUM_REGEL_UNKLAR'),
                                   (['Saldo per 31.03.2026', 'Saldo per 30.04.2026'], None, 'DATUM_REGEL_UNKLAR'),
                                   (['Saldo per 31.03.2026'], ['Saldo per 21.03.2026'], 'DATUM_OCR_KONFLIKT'),
                                   (['Saldo per 31.03.26'], None, 'DATUM_REGEL_UNKLAR'),
                                   (['Saldo per 31.03.2026'], ['Saldo per 31.03.26'], 'DATUM_OCR_KONFLIKT'),
                                   ([f'Saldo per {tomorrow:%d.%m.%Y}'], None, 'DATUM_IN_ZUKUNFT')):
            with self.subTest(pages, alt=alt):
                found = self.find(pages, alt)
                self.assertEqual((found['date_status'], found['date_grund']), ('DATE_PENDING', reason))

    def test_two_rules_that_disagree(self) -> None:
        pages = ['Saldo per 31.03.2026\nDatum 01.04.2026']
        self.assertEqual(self.find(pages, None, 'Saldo per', 'Datum')['date_grund'], 'DATUM_REGEL_UNKLAR')

    def test_other_documents_have_no_rule(self) -> None:
        self.assertIsNone(self.find(['Saldo per 31.03.2026'], kind='Mahnung'))


class RulesCase(patterns.PipelineCase):
    """The AI always reads the date of the letter; the user wants the date of the balance."""

    def statement(self, month: str = 'Maerz', subject: str = 'Kontoauszug Girokonto', *extra: str) -> Path:
        return super().statement(month, subject, *extra)

    def learn_date(self, label: str = 'Saldo per') -> Path:
        self.process({**STATEMENT, 'setup': {}, 'pages': [[*STATEMENT['pages'][0], 'Saldo per 28.02.2026']]})
        return self.finish(datum='2026-02-28', beschriftung=label)[0]

    def finish(self, pattern: str = '', regel: str | None = None, beschriftung: str = '', **changes: str) -> Any:
        finalize = self.actions.finalize_review

        def with_rules(*args: Any, **options: Any) -> Any:
            return finalize(*args, **options, regel=regel, beschriftung=beschriftung)
        with patch.object(self.actions, 'finalize_review', with_rules):
            return super().finish(pattern, **changes)

    def date_of(self, pdf: Path) -> dict[str, Any]:
        return next(v for v in self.trace(pdf)[-1]['values'] if v['field'] == 'date')


class RulesTest(RulesCase):

    def test_next_document_takes_the_date_from_the_label(self) -> None:
        first = self.learn_date()
        self.assertEqual(self.date_of(first)['scope'], 'rule')
        pdf = self.statement('April', 'Kontoauszug Girokonto', 'Saldo per 31.03.2026')
        self.assertEqual((pdf.parent, pdf.name[:10]), (self.documents / SENDER, '2026-03-31'))
        date = self.date_of(pdf)
        self.assertEqual((date['method'], date['rule'][:2], date['value']), ('rule', 'r_', '2026-03-31'))

    def test_document_without_the_label_goes_to_review_with_a_proposal(self) -> None:
        self.learn_date()
        pdf = self.statement('April')
        [item] = self.actions.review_documents(self.root)
        self.assertEqual((pdf.parent.name, item['grund_code']), ('02_Pruefen', 'DATUM_OFFEN'))
        self.assertIn('Datumsregel', item['grund'])
        self.assertEqual(item['datum_vorschlag']['wert'], '2026-04-30')
        self.assertEqual(self.date_of(pdf)['status'], 'conflicting')

    def test_analysis_of_the_date_only_follows_the_rule(self) -> None:
        self.learn_date()
        pdf = self.statement('April', 'Kontoauszug Girokonto', 'Saldo per 31.03.2026')
        self.correct(pdf, datum='2026-04-30')
        pdf = next(p for p in self.pdfs() if p.name.startswith('2026-04-30'))
        self.reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False, felder=['datum'])
        with patch.object(self.core, 'date_search', side_effect=AssertionError('the AI must not be asked')):
            self.scan.reanalyse_pending(self.root, patterns.folders.reference_run.simulated_model(
                self.mods, {**STATEMENT['model'], 'date': '2026-04-30'}))
        [request] = self.reanalysis.records(self.root)
        self.assertEqual(request['neu']['datum'], '2026-03-31')

    def test_revocation_ends_the_rule(self) -> None:
        first = self.learn_date()
        [(rid, rule)] = learning.load(self.root)['regeln'].items()
        learning.revoke_rule(self.root, rid)
        pdf = self.statement('April', 'Kontoauszug Girokonto', 'Saldo per 31.03.2026')
        self.assertEqual(pdf.name[:10], '2026-04-30')
        self.assertTrue(first.exists())
        self.assertEqual((rule['art'], rule['beschriftung'], rule['route']), (date_rule.KIND, 'Saldo per', ''))

    def test_new_label_replaces_the_old_one(self) -> None:
        self.learn_date()
        with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:
            date_rule.create(tx, SENDER, 'Kontoauszug', 'Stand')
        active = learning.active_rules(learning.load(self.root)).values()
        self.assertEqual([r['beschriftung'] for r in active], ['Stand'])
        with self.assertRaises(ValueError), self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:
            date_rule.create(tx, SENDER, 'Kontoauszug', 'Seite 1')

    # ---------------------------------------------------------- categories
    def category_of(self, pdf: Path) -> tuple[str, str]:
        fields = self.scan.read_xmp(pdf)
        return fields['archiveRoute'], fields['categoryStatus']

    def test_category_rule_of_the_user_beats_the_ai(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        self.finish(regel=learning.GENERAL, route='vers_hausrat')
        with patch.object(self.core, 'category', side_effect=AssertionError('the AI must not be asked')), \
                patch.object(self.core, 'memory_category', side_effect=AssertionError('the AI must not be asked')):
            pdf = self.statement('April')
        self.assertEqual(self.category_of(pdf), ('vers_hausrat', 'confirmed'))
        self.assertEqual(pdf.parent, self.documents / SENDER)

    def test_contradicting_rules_leave_the_category_open(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        self.finish(regel=learning.GENERAL, route='vers_hausrat')
        [rule] = learning.load(self.root)['regeln'].values()
        with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:     # as after merging two senders
            tx.db_set('regeln', 'r_old', {**rule, 'route': STATEMENT['model']['route'], 'erstellt': '2026'})
        pdf = self.statement('April')
        self.assertEqual(self.scan.read_xmp(pdf)['categoryStatus'], 'unconfirmed')

    def test_rule_for_one_type_beats_the_default_of_the_sender(self) -> None:
        def rule(art: str, kind: str, route: str) -> dict[str, Any]:
            return {'art': art, 'aussteller': SENDER, 'dokumentart': kind, 'route': route, 'aktiv': True}
        data = {'regeln': {'a': rule(learning.GENERAL, '', 'bank'),
                           'b': rule(learning.SPECIFIC, 'Police', 'vers_hausrat')}}
        config = {'routes': {'bank': {}, 'vers_hausrat': {}}}
        for kind, number in (('Police', 'b'), ('Brief', 'a')):
            self.assertEqual(learning.rule_for(data, config, SENDER, kind)[0], number)

    def test_rules_still_apply_after_a_rename(self) -> None:
        names = importlib.import_module('ki_scan_names')
        registry = patterns.registry(Neue_Kasse={SENDER: names.CONFIRMED})
        types = patterns.document_types.DocumentTypes(patterns.document_types.starter())
        types.rename('Kontoauszug', 'Auszug')
        scope = rule_scope.Scope(registry, types)
        rule = {'aussteller': SENDER, 'dokumentart': 'Kontoauszug'}
        self.assertTrue(scope.covers(rule, 'Neue Kasse', 'Auszug'))
        self.assertTrue(scope.covers({'aussteller': SENDER, 'dokumentart': ''}, 'Neue Kasse', 'Brief'))
        self.assertFalse(scope.covers(rule, 'Neue Kasse', 'Rechnung'))
        self.assertFalse(scope.covers(rule, 'Musterkasse Anderswo', 'Kontoauszug'))

    def test_contradicting_rules_leave_the_decision_to_the_user(self) -> None:
        names = importlib.import_module('ki_scan_names')
        scope = rule_scope.Scope(patterns.registry(Neue_Kasse={SENDER: names.CONFIRMED}))
        rules = {n: {'art': learning.GENERAL, 'aussteller': sender, 'dokumentart': '', 'route': route, 'aktiv': True}
                 for n, sender, route in (('a', SENDER, 'bank'), ('b', 'Neue Kasse', 'vers_hausrat'))}
        config = {'routes': {'bank': {'path': ['x']}, 'vers_hausrat': {'path': ['y']}}}
        item = {'pages': ['Brief'], 'row': {'status': 'IDENTITY_VALID', 'index': {
            'absender': 'Neue Kasse', 'dokumentart': 'Brief'}}}
        found = learning.decide(item, config, {'regeln': rules, 'beobachtungen': {}, 'altbestand': {}}, scope=scope)
        self.assertEqual(found['sperre'], 'regeln_widersprechen')


class DialogTest(RulesCase):

    def setUp(self) -> None:
        super().setUp()
        try:
            self.dialogs = importlib.import_module('date_rule_gui')
            self.shared = importlib.import_module('rule_dialogs')
            self.archive_gui = importlib.import_module('ki_scan_gui_archive')
        except ImportError as exc:
            self.skipTest(f'no window library: {exc}')

    def window(self) -> Any:
        window = self.dialogs.DateRuleDialogs()
        window.ROOT = self.root
        return window

    def test_label_must_give_the_date_of_this_document(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        window = self.window()
        [window.current] = self.actions.review_documents(self.root)
        values = {**window.current['werte'], 'datum': '2026-03-31'}
        with patch.object(self.dialogs.simpledialog, 'askstring', side_effect=['Kontostand', 'Beispielstadt']) as ask, \
                patch.object(self.shared.messagebox, 'askyesno', return_value=True) as confirm:
            self.assertEqual(window.confirm_review_date(values), 'Beispielstadt')
        self.assertEqual(ask.call_args_list[0].kwargs['initialvalue'], 'Beispielstadt')
        self.assertIn('kein Datum', ask.call_args_list[1].args[1])
        for part in (SENDER, 'Kontoauszug', 'Beispielstadt', '2026-03-31', 'kuenftige'):
            self.assertIn(part, confirm.call_args.args[1])
        with patch.object(self.dialogs.simpledialog, 'askstring', return_value=None):
            self.assertIsNone(window.confirm_review_date(values))
        with self.assertRaisesRegex(ValueError, 'Datum eintragen'):
            window.confirm_review_date({**values, 'datum': '0000-00-00'})

    def test_changing_the_label_in_the_list(self) -> None:
        self.learn_date()
        window = Mock(ROOT=self.root, config_data=self.options[0])
        window.rule_tree.get_children.return_value = ()
        self.archive_gui.K15Mixin.load_rules(window)
        row = window.rule_tree.insert.call_args.kwargs
        self.assertEqual(row['values'][:5], ('Datumsregel', SENDER, 'Kontoauszug', 'Saldo per', 'ja'))
        window.rule_tree.selection.return_value = (row['iid'],)
        window.change_label = self.window().change_label
        with patch.object(self.dialogs.simpledialog, 'askstring', return_value='Stand'), \
                patch.object(self.shared.messagebox, 'askyesno', return_value=True):
            self.archive_gui.K15Mixin.rule_change(window)
        window.error.assert_not_called()
        stored = learning.load(self.root)['regeln'].values()
        self.assertEqual({(r['beschriftung'], r['aktiv']) for r in stored}, {('Saldo per', False), ('Stand', True)})

    def test_list_shows_a_rule_of_a_later_version(self) -> None:
        rule = {'art': 'neue_art', 'aussteller': SENDER, 'route': '', 'aktiv': True}
        window = Mock(ROOT=self.root, config_data=self.options[0])
        window.rule_tree.get_children.return_value = ()
        window.rule_tree.selection.return_value = ('r1',)
        with patch.object(learning, 'load', return_value={'regeln': {'r1': rule}}):
            self.archive_gui.K15Mixin.load_rules(window)
            self.archive_gui.K15Mixin.rule_change(window)
        self.assertEqual(window.rule_tree.insert.call_args.kwargs['values'][0], 'neue_art')
        self.assertIn('neueren Version', str(window.error.call_args.args[0]))

    def test_category_rule_needs_a_second_confirmation(self) -> None:
        config = self.options[0]
        with patch.object(self.shared.messagebox, 'askyesno', return_value=False) as ask:
            entries = [(SENDER, '', 'bank'), (SENDER, '', 'bank')]
            self.assertFalse(self.archive_gui.confirm_category_rule(config, entries))
            self.assertTrue(self.archive_gui.confirm_category_rule(config, []))
        ask.assert_called_once()
        self.assertIn('alle Dokumentarten', ask.call_args.args[1])

    def test_cancelling_a_confirmation_files_nothing(self) -> None:
        gui = importlib.import_module('ki_scan_gui')
        values = {'absender': SENDER, 'dokumentart': 'Kontoauszug', 'dateiname': 'x', 'route': 'bank'}
        for answers, filed in (((False, 'P', 'L'), 0), ((True, None, 'L'), 0), ((True, 'P', None), 0),
                               ((True, 'P', 'L'), 1)):
            category, pattern, label = answers
            window = Mock(config_data=self.options[0])
            window.values.return_value = values
            window.review_learn.get.return_value = learning.GENERAL
            window.confirm_review_pattern.return_value = pattern
            window.confirm_review_date.return_value = label
            with self.subTest(answers), patch.object(gui.messagebox, 'askyesno', return_value=True), \
                    patch.object(gui.messagebox, 'showinfo'), patch.object(gui.cats, 'load_config'), \
                    patch.object(gui.k15, 'confirm_category_rule', return_value=category) as confirm, \
                    patch.object(gui.actions, 'finalize_review', return_value=(Path('x.pdf'), 'k')) as finalize:
                gui.App.archive_review(window)
                window.error.assert_not_called()
                self.assertEqual(finalize.call_count, filed)
                self.assertEqual(confirm.call_args.args[1], [(SENDER, '', 'bank')])
        options = finalize.call_args.kwargs
        self.assertEqual(options, {'regel': learning.GENERAL, 'muster': 'P', 'beschriftung': 'L'})

    def test_rules_of_a_correction_are_shown_as_they_are_stored(self) -> None:
        def item(kind: str, old: str = 'bank', **more: Any) -> dict[str, Any]:
            new = {'absender': 'A', 'dokumentart': kind, 'route': 'x'}
            return {'id': kind, 'alt': {'route': old}, 'neu': new, **more}
        items = [item('Brief'), item('Brief'), item('Police'), item('Rechnung', 'x'),
                 item('Mahnung', ausgeschlossen='ja')]
        self.assertEqual(learning.rule_entries(items, learning.SPECIFIC), [('A', 'Brief', 'x'), ('A', 'Police', 'x')])
        self.assertEqual(learning.rule_entries(items, learning.GENERAL), [('A', '', 'x')])
        self.assertEqual(learning.rule_entries(items, 'keins'), [])


if __name__ == '__main__':
    unittest.main()
