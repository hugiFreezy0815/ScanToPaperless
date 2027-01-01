"""Tests for decisions about the names of senders: effect, second confirmation and taking them back (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_review_tab as review_tab  # noqa: E402 - found through the path added above

names, sender_names = importlib.import_module('ki_scan_names'), importlib.import_module('sender_names')
learning, SENDER, STATEMENT = review_tab.date_rules.learning, review_tab.SENDER, review_tab.STATEMENT
OTHER = 'Andere Sparkasse'


class NamesCase(review_tab.date_rules.RulesCase):

    def known(self, **senders: dict[str, str]) -> None:
        """Confirmed senders with their spellings."""
        registry = self.register()
        for name, spellings in senders.items():
            registry.senders[name.replace('_', ' ')] = {'status': names.CONFIRMED, 'varianten': spellings,
                                                        'dokumentarten': {}}
        registry.save()

    def register(self) -> Any:
        return names.Registry.load(self.root / 'Programm' / self.base.NAMES_FILE)

    def entries(self) -> list[dict[str, Any]]:
        return self.base.CorrectionJournal(self.root).entries()


class EffectTest(NamesCase):

    def test_effect_is_shown_and_changes_nothing(self) -> None:
        self.learn('')
        self.known(Andere_Sparkasse={})
        before = self.register().data
        for action, first, second, expected in (
            (sender_names.SAME, OTHER, SENDER, (f'Aussteller: {SENDER}', f'Ordner: {SENDER}', 'Regeln beider')),
            (sender_names.SAME, SENDER, OTHER, (f'Aussteller: {OTHER}', f'Ordner: {SENDER}', 'eigener Aussteller')),
            (sender_names.SEPARATE, 'Musterkasse Neustadt', SENDER, ('eigenen Ordner',)),
            (sender_names.RENAME, SENDER, 'Kasse Neu', ('heisst kuenftig "Kasse Neu"', f'Ordner: {SENDER}')),
        ):
            with self.subTest(action, first=first):
                text = sender_names.effect(self.root, action, first, second)
                for part in expected:
                    self.assertIn(part, text)
        self.assertNotIn('eigener Aussteller', sender_names.effect(self.root, sender_names.SAME, 'Neu', SENDER))
        self.assertEqual(self.register().data, before)

    def test_confirmed_separation_is_not_merged(self) -> None:
        self.known(Muster_Bank={}, Muster_Versicherung={})
        self.actions.register_action(self.root, 'getrennt', 'Muster Bank', 'Muster Versicherung')
        with self.assertRaisesRegex(names.NamesError, 'Trennung'):
            sender_names.effect(self.root, sender_names.SAME, 'Muster Bank', 'Muster Versicherung')

    def test_confirmed_spelling_can_be_taken_back(self) -> None:
        self.known(Muster_Bank={'Muster Bk': names.CONFIRMED, 'MUSTER BANK.': names.AUTO})
        self.assertEqual(self.register().match_sender('Muster Bk')[0], 'Muster Bank')
        self.assertIn('wird aufgehoben', sender_names.effect(self.root, 'getrennt', 'Muster Bk', 'Muster Bank'))
        self.actions.register_action(self.root, 'getrennt', 'Muster Bk', 'Muster Bank', reason='andere Bank')
        self.assertEqual(self.register().match_sender('Muster Bk')[0], 'Muster Bk')
        self.assertEqual(list(self.register().senders['Muster Bank']['varianten']), ['MUSTER BANK.'])
        self.assertEqual(self.entries()[-1]['grund'], 'andere Bank')
        with self.assertRaises(names.NamesError):
            sender_names.effect(self.root, 'getrennt', 'Muster Bank', 'Muster Bank')

    def test_short_name_shows_old_and_new_file_name(self) -> None:
        settings = self.options[1]
        text = sender_names.short_effect(self.root, SENDER, 'MKB', settings)
        for part in ('Beispiel bisher: 2026-01-31_Musterkasse-Beispielstadt_', 'Beispiel neu: 2026-01-31_MKB_',
                     'ersten Dokument'):
            self.assertIn(part, text)
        self.learn('')
        self.actions.set_short_name(self.root, SENDER, 'MKB')
        self.assertEqual(sender_names.stored_short(self.root, SENDER.upper()), 'MKB')
        text = sender_names.short_effect(self.root, SENDER, '', settings)
        self.assertIn('Kurzname: keiner', text)
        self.assertIn(f'Der Ordner "{SENDER}" bleibt', text)

    def test_choices_for_a_document_in_review(self) -> None:
        self.known(Muster_Bank={}, Ganz_Anders={}, Dritte_Kasse={})
        registry = self.register()
        registry.confirm_separate('Dritte Kasse', 'Muster Bank')
        for raw, typed, expected in (
            ('Muster Bk', 'Muster Bank', 'Muster Bank'), ('Muster Bk', 'Unbekannt', None), ('Muster Bk', '', None),
            ('Muster Bank', 'Ganz Anders', None),       # two known senders are never merged from the review
            ('Muster Bank', 'Muster Bank', None), ('Dritte Kasse', 'Muster Bank', None), ('', 'Muster Bank', None),
        ):
            with self.subTest(raw, typed=typed):
                item = review_tab.document(absender=raw)
                self.assertEqual(sender_names.choices(registry, item, typed), (expected, []))

    def test_analysis_again_follows_a_confirmed_category_rule(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        pdf, _ = self.finish()
        analyse = importlib.import_module('ki_scan_bestand')
        for expected in (STATEMENT['model']['route'], 'vers_hausrat'):
            analyse.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
            self.scan.reanalyse_pending(self.root, review_tab.date_rules.patterns.folders.reference_run.simulated_model(
                self.mods, STATEMENT['model']))
            [request] = [r for r in analyse.records(self.root) if r['status'] == 'ergebnis_bereit']
            self.assertEqual(request['neu']['route'], expected)
            self.actions.reject_reanalysis(self.root, request['id'])
            if expected != 'vers_hausrat':
                with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:
                    learning.create_rule(tx, learning.GENERAL, SENDER, '', 'vers_hausrat')

    def test_analysis_again_ignores_decisions_about_single_documents(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        pdf, _ = self.finish()
        self.assertTrue(learning.load(self.root)['beobachtungen'])
        analyse = importlib.import_module('ki_scan_bestand')
        analyse.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
        decide = learning.decide
        with patch.object(learning, 'decide', side_effect=decide) as asked:
            self.scan.reanalyse_pending(self.root, review_tab.date_rules.patterns.folders.reference_run.simulated_model(
                self.mods, STATEMENT['model']))
        asked.assert_called()
        for call in asked.call_args_list:
            self.assertEqual((call.args[2]['beobachtungen'], call.args[2]['altbestand']), ({}, {}))


class WindowTest(review_tab.TabCase, NamesCase):

    def setUp(self) -> None:
        super().setUp()
        self.window = importlib.import_module('sender_names_gui')
        self.app.with_reason = lambda _, step: step('Grund')

    def confirm(self, answer: bool) -> Any:
        return patch.object(self.window.messagebox, 'askyesno', return_value=answer)

    def shown(self) -> tuple[bool, bool]:
        return tuple(bool(b.winfo_manager()) for b in (self.app.spelling_button, self.app.separate_button))

    def test_spelling_is_remembered_from_the_review(self) -> None:
        self.assertEqual(self.shown(), (False, False))
        self.known(Andere_Sparkasse={})
        self.app.select_review()
        self.assertIn(OTHER, self.app.review_sender_box['values'])
        self.type(absender=OTHER)
        self.assertEqual(self.shown(), (True, False))
        with self.confirm(False) as ask:
            self.app.remember_spelling()
        self.assertIn(f'"{SENDER}" ist derselbe Aussteller wie "{OTHER}"', ask.call_args.args[1])
        self.assertIsNone(self.register().match_sender(SENDER)[0])
        with self.confirm(True):
            self.app.remember_spelling()
        self.assertEqual((self.register().match_sender(SENDER)[0], self.shown(), self.errors),
                         (OTHER, (False, False), []))
        self.app.refresh_preview()
        self.app.archive_review()
        self.assertEqual(self.statement('April').parent, self.documents / OTHER)

    def test_similar_sender_is_separated_from_the_review(self) -> None:
        similar = SENDER + ' GmbH'
        self.known(**{similar.replace(' ', '_'): {}})
        self.assertEqual(self.register().match_sender(SENDER)[1], 'zweifel')
        self.app.select_review()
        self.assertEqual((self.shown(), self.app.review_sender_box['values'][0]), ((False, True), similar))
        with self.confirm(True):
            self.app.separate_sender()
        self.assertEqual(self.register().match_sender(SENDER)[:2], (SENDER, 'exakt'))
        self.assertEqual((self.shown(), self.errors), ((False, False), []))

    def test_damaged_register_is_shown_and_nothing_is_kept(self) -> None:
        self.app.fields['betreff'].set('vom vorigen Dokument')
        (self.root / 'Programm' / self.base.NAMES_FILE).write_text('{', encoding='utf-8')
        self.app.select_review()
        self.assertIn('Namensregister', self.errors[-1])
        self.assertIsNone(self.app.current)
        self.assertEqual((self.app.fields['betreff'].get(), self.app.name_var.get()), ('', ''))

    def test_register_asks_before_every_change(self) -> None:
        self.known(Muster_Bank={}, Zweite_Bank={})
        self.app.load_register()
        self.app.reg_a.set('Zweite Bank')
        self.app.reg_b.set('Muster Bank')
        for answer, expected in ((False, 'Zweite Bank'), (True, 'Muster Bank')):
            with self.confirm(answer) as ask:
                self.app.change_register('gleich')
            ask.assert_called_once()
            self.assertEqual(self.register().match_sender('Zweite Bank')[0], expected)
        self.assertEqual(self.entries()[-1]['grund'], 'Grund')
        self.assertIn('Zweite Bank', self.app.register_boxes[0]['values'])

    def test_short_name_needs_a_confirmation(self) -> None:
        self.app.short_sender.set(SENDER)
        for answer, short, remove, stored in ((False, 'MKB', False, ''), (True, 'MKB', False, 'MKB'),
                                              (True, 'Kasse', False, 'Kasse'), (True, '', True, '')):
            self.app.short_value.set(short)
            with self.confirm(answer) as ask:
                self.app.save_short(remove)
            ask.assert_called_once()
            self.assertEqual(sender_names.stored_short(self.root, SENDER), stored)
        self.assertEqual([e['grund'] for e in self.entries()[-3:]], ['', 'Grund', 'Grund'])
        with self.confirm(True) as ask:
            self.app.save_short(True)
        ask.assert_not_called()


if __name__ == '__main__':
    unittest.main()
