"""Tests for changing confirmed rules and for the list of rules (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_date_rule as date_rules  # noqa: E402 - found through the path added above

date_rule, learning = date_rules.date_rule, date_rules.learning
name_pattern = importlib.import_module('name_pattern')
rule_changes = importlib.import_module('rule_changes')
SENDER, STATEMENT = date_rules.SENDER, date_rules.STATEMENT


class RuleCase(date_rules.RulesCase):

    def add(self, create: Any, *values: str) -> str:
        """Store a rule in a correction of its own."""
        with self.base.CorrectionJournal(self.root).transaction('test', 'test') as tx:
            return create(tx, *values)

    def add_pattern(self, pattern: str = 'Giro {Zeitraum}') -> str:
        return self.add(name_pattern.create, SENDER, 'Kontoauszug', pattern)

    def add_category(self, route: str = 'bank') -> str:
        return self.add(learning.create_rule, learning.GENERAL, SENDER, '', route)

    def states(self) -> dict[str, str]:
        return {rid: rule_changes.state(r) for rid, r in learning.load(self.root)['regeln'].items()}

    def steps(self, rid: str) -> list[tuple[str, str]]:
        return [(what, reason) for _, what, reason in rule_changes.history(learning.load(self.root), rid)]


class ChangesTest(RuleCase):

    def test_rule_can_be_switched_off_and_on(self) -> None:
        self.learn_date()
        [rid] = self.states()
        rule_changes.switch_off(self.root, rid, 'Urlaub')
        pdf = self.statement('April', 'Kontoauszug Girokonto', 'Saldo per 31.03.2026')
        self.assertEqual((self.states(), pdf.name[:10]), ({rid: 'ausgeschaltet'}, '2026-04-30'))
        rule_changes.switch_on(self.root, rid, '  wieder \n da ')
        pdf = self.statement('Mai', 'Kontoauszug Girokonto', 'Saldo per 30.04.2026')
        self.assertEqual((self.states(), pdf.name[:10]), ({rid: 'gilt'}, '2026-04-30'))
        self.assertEqual(self.steps(rid), [('bestaetigt', ''), ('ausgeschaltet', 'Urlaub'),
                                           ('eingeschaltet', 'wieder da')])

    def test_revoked_rule_stays_off_until_the_correction_is_undone(self) -> None:
        rid = self.add_category()
        correction = rule_changes.revoke(self.root, rid, 'falsch')
        for step in (rule_changes.switch_on, rule_changes.switch_off, rule_changes.revoke):
            with self.subTest(step.__name__), self.assertRaisesRegex(ValueError, 'ist widerrufen'):
                step(self.root, rid, 'doch')
        self.assertEqual(self.states(), {rid: 'widerrufen'})
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(self.states(), {rid: 'gilt'})

    def test_changed_category_is_a_new_version(self) -> None:
        old = self.add_category()
        rule_changes.set_category(self.root, old, 'vers_hausrat', 'Bank verkauft Versicherungen')
        [(new, rule)] = learning.active_rules(learning.load(self.root)).items()
        self.assertEqual((rule['route'], rule['art']), ('vers_hausrat', learning.GENERAL))
        self.assertEqual(self.states()[old], 'ersetzt')
        rule_changes.switch_off(self.root, new, 'Test')
        self.assertEqual(self.steps(new), [('bestaetigt', ''), ('geaendert', 'Bank verkauft Versicherungen'),
                                           ('ausgeschaltet', 'Test')])
        with self.assertRaisesRegex(ValueError, 'ist ersetzt'):
            rule_changes.switch_on(self.root, old, 'zurueck')

    def test_only_an_active_rule_can_be_changed(self) -> None:
        rid = self.add_category()
        rule_changes.switch_off(self.root, rid, 'Test')
        with self.assertRaisesRegex(ValueError, 'ist ausgeschaltet'):
            rule_changes.set_category(self.root, rid, 'vers_hausrat', 'Test')
        self.assertEqual(self.states(), {rid: 'ausgeschaltet'})

    def test_second_rule_for_the_same_documents_is_refused(self) -> None:
        for first, second, refused in ((self.add_category, self.add_category, True),
                                       (self.add_pattern, self.add_pattern, True),
                                       (self.add_pattern, lambda: self.add_pattern('Depot'), False),
                                       (self.add_pattern, self.add_category, False)):
            with self.subTest(first=first, second=second):
                rid = first()
                rule_changes.switch_off(self.root, rid, 'Test')
                other = second()
                if refused:
                    with self.assertRaisesRegex(ValueError, 'bereits eine andere Regel'):
                        rule_changes.switch_on(self.root, rid, 'Test')
                else:
                    rule_changes.switch_on(self.root, rid, 'Test')
                    rule_changes.revoke(self.root, rid, 'Test')
                rule_changes.revoke(self.root, other, 'Test')

    def test_new_rule_never_overwrites_another_one(self) -> None:
        with patch.object(learning, 'new_id', side_effect=['r_1', 'r_1', 'r_2']):
            first, second = self.add_pattern(), self.add_pattern('Depot')
        self.assertEqual((first, second, self.states()), ('r_1', 'r_2', {'r_1': 'gilt', 'r_2': 'gilt'}))

    def test_every_change_needs_a_usable_reason(self) -> None:
        rid = self.add_category()
        for reason in ('', ' \n ', 'a\x07b', 'x' * 201):
            with self.subTest(reason), self.assertRaises(ValueError):
                rule_changes.switch_off(self.root, rid, reason)
        with self.assertRaisesRegex(ValueError, 'nicht gefunden'):
            rule_changes.switch_off(self.root, 'r_0', 'Test')
        with self.assertRaisesRegex(ValueError, 'gilt bereits'):
            rule_changes.switch_on(self.root, rid, 'Test')
        self.assertEqual(self.states(), {rid: 'gilt'})
        rule_changes.switch_off(self.root, rid, 'Grund')
        [*_, entry] = self.base.CorrectionJournal(self.root).entries()
        self.assertEqual((entry['art'], entry['grund']), ('regel_ausgeschaltet', 'Grund'))

    def test_rule_of_an_earlier_build_without_details(self) -> None:
        rule = {'art': learning.GENERAL, 'aussteller': SENDER, 'dokumentart': '', 'route': 'bank', 'aktiv': False,
                'erstellt': '2026-01-01T10:00:00'}
        self.assertEqual(rule_changes.state(rule), 'ausgeschaltet')
        steps = rule_changes.history({'regeln': {'r': rule}}, 'r')
        self.assertEqual(steps, [('2026-01-01T10:00:00', 'bestaetigt', '')])

    def test_contradicting_category_rules_leave_the_category_open(self) -> None:
        names = importlib.import_module('ki_scan_names')
        self.process({**STATEMENT, 'setup': {}})
        self.finish()
        self.add_category('bank')
        self.add(learning.create_rule, learning.GENERAL, 'Alte Kasse', '', 'vers_hausrat')
        path = self.root / 'Programm' / self.base.NAMES_FILE
        registry = names.Registry.load(path)
        registry.senders[SENDER]['varianten']['Alte Kasse'] = names.CONFIRMED
        registry.save()
        pdf = self.statement('April')               # the AI agrees with one of the two rules
        self.assertEqual(self.scan.read_xmp(pdf)['categoryStatus'], 'unconfirmed')
        value = next(v for v in self.trace(pdf)[-1]['values'] if v['field'] == 'category')
        self.assertEqual(value['reason'], 'KATEGORIE_REGELN_UNEINIG')


class ListTest(RuleCase):

    def setUp(self) -> None:
        super().setUp()
        try:
            self.gui = importlib.import_module('rule_list_gui')
            dialogs = (importlib.import_module('date_rule_gui').DateRuleDialogs,
                       importlib.import_module('name_pattern_gui').NamePatternDialogs)
            self.shared = importlib.import_module('rule_dialogs')
        except ImportError as exc:
            self.skipTest(f'no window library: {exc}')
        self.window = type('Window', (self.gui.RuleList, *dialogs), {})()
        self.window.ROOT, self.window.config_data, self.window.rule_tree = self.root, self.options[0], Mock()
        self.window.rule_tree.get_children.return_value = ()
        self.window.error = Mock()

    def select(self, rid: str | None) -> None:
        self.window.rule_tree.selection.return_value = (rid,) if rid else ()

    def rows(self) -> list[tuple[str, ...]]:
        self.window.rule_tree.insert.reset_mock()
        self.window.load_rules()
        return [call.kwargs['values'][:5] for call in self.window.rule_tree.insert.call_args_list]

    def answers(self, *texts: str | None) -> Any:
        return patch.object(self.gui.simpledialog, 'askstring', side_effect=texts)

    def test_list_shows_what_each_rule_does(self) -> None:
        for create in (self.add_pattern, self.add_category,
                       lambda: self.add(date_rule.create, SENDER, 'Kontoauszug', 'Saldo per')):
            create()
        self.assertEqual(sorted(self.rows()), [
            ('Datumsregel', SENDER, 'Kontoauszug', 'Saldo per', 'gilt'),
            ('Kategorie, alle Arten', SENDER, '', 'Finanzen / Bank', 'gilt'),
            ('Namensmuster', SENDER, 'Kontoauszug', 'Giro {Zeitraum}', 'gilt')])

    def test_steps_from_the_list(self) -> None:
        rid = self.add(date_rule.create, SENDER, 'Kontoauszug', 'Saldo per')
        self.select(rid)
        for step, texts, state in ((self.window.rule_switch, (None,), 'gilt'),
                                   (self.window.rule_switch, ('', 'Pause'), 'ausgeschaltet'),
                                   (self.window.rule_switch, ('weiter',), 'gilt'),
                                   (self.window.rule_revoke, ('falsch',), 'widerrufen')):
            with self.subTest(texts), self.answers(*texts):
                step()
                self.assertEqual(self.states()[rid], state)
        self.window.error.assert_not_called()
        with patch.object(self.gui.messagebox, 'showinfo') as show:
            self.window.rule_history()
        self.assertEqual([line[18:] for line in show.call_args.args[1].splitlines()],
                         ['bestaetigt', 'ausgeschaltet: Pause', 'eingeschaltet: weiter', 'widerrufen: falsch'])

    def test_impossible_step_is_refused_before_any_dialog(self) -> None:
        for create in (self.add_category, self.add_pattern,
                       lambda: self.add(date_rule.create, SENDER, 'Kontoauszug', 'Saldo per')):
            rid = create()
            self.select(rid)
            for end, steps in ((rule_changes.switch_off, ('rule_change',)),
                               (rule_changes.revoke, ('rule_change', 'rule_switch', 'rule_revoke'))):
                end(self.root, rid, 'Test')
                for step in steps:
                    self.window.error.reset_mock()
                    with self.subTest(step, rule=rid, after=end.__name__), self.answers() as ask, \
                            patch.object(self.shared.messagebox, 'askyesno', return_value=False), \
                            patch.object(self.gui.archive_gui, 'choose_category') as choose:
                        getattr(self.window, step)()
                        self.assertIn('Das geht nicht', str(self.window.error.call_args.args[0]))
                        ask.assert_not_called()
                        choose.assert_not_called()

    def test_changing_a_date_rule(self) -> None:
        self.select(self.add(date_rule.create, SENDER, 'Kontoauszug', 'Saldo per'))
        with self.answers('Stand', 'neues Formular'), \
                patch.object(self.shared.messagebox, 'askyesno', return_value=True):
            self.window.rule_change()
        self.window.error.assert_not_called()
        self.assertEqual({row[3:] for row in self.rows()}, {('Saldo per', 'ersetzt'), ('Stand', 'gilt')})

    def test_changing_a_category_rule(self) -> None:
        self.select(self.add_category())
        for route, confirmed, shown in (('bank', True, {'Finanzen / Bank'}),
                                        ('vers_hausrat', False, {'Finanzen / Bank'}),
                                        ('vers_hausrat', True, {'Finanzen / Bank', 'Versicherungen / Hausrat'})):
            with self.subTest(route, confirmed=confirmed), self.answers('Grund'), \
                    patch.object(self.gui.archive_gui, 'choose_category', return_value=route), \
                    patch.object(self.shared.messagebox, 'askyesno', return_value=confirmed):
                self.window.rule_change()
                self.assertEqual({row[3] for row in self.rows()}, shown)
        self.window.error.assert_not_called()

    def test_rule_of_a_later_version_can_only_be_revoked(self) -> None:
        with self.base.CorrectionJournal(self.root).transaction('test', 'test') as tx:
            tx.db_set('regeln', 'r1', {'art': 'neue_art', 'aussteller': SENDER, 'route': '', 'aktiv': True})
        self.assertEqual(self.rows(), [('neue_art', SENDER, '', '', 'gilt')])
        self.select('r1')
        for step in (self.window.rule_change, self.window.rule_switch):
            self.window.error.reset_mock()
            step()
            self.assertIn('neueren Version', str(self.window.error.call_args.args[0]))
        with self.answers('unbekannt'):
            self.window.rule_revoke()
        self.assertEqual(self.states(), {'r1': 'widerrufen'})

    def test_nothing_selected(self) -> None:
        self.select(None)
        for step in ('rule_change', 'rule_switch', 'rule_revoke', 'rule_history'):
            getattr(self.window, step)()
        self.window.error.assert_not_called()


if __name__ == '__main__':
    unittest.main()
