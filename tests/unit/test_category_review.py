"""Tests for the list of filed documents with an unconfirmed category (#9, D-03).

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
import test_sender_folders as folders  # noqa: E402 - found through the path added above

ROUTE, STATEMENT = folders.ROUTE, folders.STATEMENT


class Case(folders.Pipeline):

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.review = importlib.import_module('category_review')

    def unconfirmed(self, route: str = ROUTE, **model: Any) -> Path:
        """File the statement with a category that the program only proposes."""
        doubt = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], {'route': route} if route else {})
        with patch.object(self.core, 'category', side_effect=doubt):
            return self.process(STATEMENT, **model)

    def rels(self) -> list[str]:
        return [e['rel'] for e in self.review.unconfirmed(self.root)]

    def add_rules(self, **routes: str) -> None:
        """Rules for all documents of a sender. A second spelling stands for a sender that was merged later."""
        learning, names = (importlib.import_module(name) for name in ('ki_scan_learning', 'ki_scan_names'))
        path = self.root / 'Programm' / self.base.NAMES_FILE
        registry = names.Registry.load(path)
        with self.base.CorrectionJournal(self.root).transaction('test', 'x') as tx:
            for spelling, route in routes.items():
                name = folders.SENDER if spelling == 'own' else spelling.replace('_', ' ')
                if name != folders.SENDER:
                    registry.senders[folders.SENDER]['varianten'][name] = names.CONFIRMED
                learning.create_rule(tx, learning.GENERAL, name, '', route)
        registry.save()

    def confirm(self, choices: dict[str, tuple[str, str]]) -> tuple[Any, ...]:
        return self.review.confirm(self.root, choices, *self.options)

    def route(self, entity: str | None) -> str:
        routes = self.options[0]['routes']
        return next(k for k, r in routes.items() if r.get('entity') == entity and r['path'][0] != 'Finanzen')


class ConfirmTest(Case):

    def test_proposal_is_confirmed_without_moving_the_file(self) -> None:
        pdf = self.unconfirmed()
        content = pdf.read_bytes()
        [rel] = self.rels()
        changed, correction, left = self.confirm({rel: (ROUTE, '')})
        self.assertEqual((changed, left, self.rels()), ([rel], {}, []))
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['categoryStatus'], xmp['category'], xmp['manualFields']),
                         ('confirmed', 'Finanzen', 'kategorie'))
        self.assertEqual(self.pdfs(), [pdf])
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual((pdf.read_bytes(), self.rels()), (content, [rel]))

    def test_other_category_and_vehicle(self) -> None:
        pdf = self.unconfirmed('')
        [rel] = self.rels()
        vehicle = self.route('text')
        for choice, reason in ((('', ''), 'keine Kategorie'), (('gibt_es_nicht', ''), 'gibt es nicht mehr'),
                               ((vehicle, ''), 'Fahrzeug fehlt')):
            with self.subTest(reason):
                changed, correction, left = self.confirm({rel: choice})
                self.assertEqual((changed, correction), ([], None))
                self.assertIn(reason, left[rel])
        self.confirm({rel: (vehicle, 'Muster Wagen')})
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['archiveRoute'], xmp['entity'], xmp['categoryStatus']),
                         (vehicle, 'Muster-Wagen', 'confirmed'))

    def test_one_document_that_cannot_change_does_not_stop_the_others(self) -> None:
        self.unconfirmed()
        [rel] = self.rels()
        changed, _correction, left = self.confirm({'weg.pdf': (ROUTE, ''), rel: (ROUTE, '')})
        self.assertEqual((changed, left), ([rel], {'weg.pdf': 'fehlt'}))

    def test_category_confirmed_in_the_meantime_is_kept(self) -> None:
        pdf = self.unconfirmed()
        [rel] = self.rels()
        vehicle = self.route('text')
        self.confirm({rel: (vehicle, 'Muster Wagen')})
        changed, correction, left = self.confirm({rel: (ROUTE, '')})
        self.assertEqual((changed, correction), ([], None))
        self.assertIn('inzwischen', left[rel])
        self.assertEqual(self.scan.read_xmp(pdf)['archiveRoute'], vehicle)

    def test_file_that_changes_before_it_is_written(self) -> None:
        pdf = self.unconfirmed()
        [rel] = self.rels()
        plan = self.archive.plan
        for times, changed in ((1, [rel]), (2, None)):
            with self.subTest(times=times):
                left = [b'\n'] * times

                def plan_then_change(*args: Any, left: list[bytes] = left) -> Any:
                    items = plan(*args)
                    if left:
                        pdf.write_bytes(pdf.read_bytes() + left.pop())
                    return items
                with patch.object(self.archive, 'plan', plan_then_change):
                    if changed is None:
                        with self.assertRaises(self.archive.PlanOutdated):
                            self.confirm({rel: (ROUTE, '')})
                    else:
                        result = self.confirm({rel: (ROUTE, '')})
                        self.assertEqual((result[0], result[2]), (changed, {}))
                        self.base.CorrectionJournal(self.root).undo(result[1])

    def test_decision_is_remembered_without_a_rule(self) -> None:
        self.unconfirmed()
        [rel] = self.rels()
        learning = importlib.import_module('ki_scan_learning')
        with patch.object(learning, 'observe', wraps=learning.observe) as observed, \
                patch.object(learning, 'create_rule') as rule:
            self.confirm({rel: (ROUTE, '')})
        self.assertEqual(observed.call_args.args[2:7], (folders.SENDER, 'Kontoauszug', ROUTE, None, 'manuell'))
        rule.assert_not_called()

    def test_confirmed_document_is_not_listed(self) -> None:
        self.process(STATEMENT)
        self.assertEqual(self.rels(), [])


class ConflictTest(Case):

    def conflict(self, sender: str = folders.SENDER) -> str:
        return self.review.RuleConflicts(self.root, self.options[0]).text(sender, 'Kontoauszug')

    def test_contradicting_rules_are_named(self) -> None:
        self.unconfirmed()
        self.add_rules(own=ROUTE)
        self.assertEqual(self.conflict(), '')
        self.add_rules(Alte_Kasse=ROUTE)
        self.assertEqual(self.conflict(), '')
        self.add_rules(Neue_Kasse='vers_hausrat')
        categories = importlib.import_module('ki_scan_categories')
        for route in (ROUTE, 'vers_hausrat'):
            self.assertEqual(self.conflict().count(categories.label(self.options[0], route)), 1)
        self.assertEqual(self.conflict('Ganz Anders'), '')

    def test_conflict_ends_with_one_of_the_rules(self) -> None:
        self.unconfirmed()
        self.add_rules(own=ROUTE, Alte_Kasse='vers_hausrat')
        self.assertIn('widersprechen', self.conflict())
        learning = importlib.import_module('ki_scan_learning')
        rid = next(iter(learning.load(self.root)['regeln']))
        importlib.import_module('rule_changes').switch_off(self.root, rid, 'Test')
        self.assertEqual(self.conflict(), '')


class WindowTest(Case):

    def setUp(self) -> None:
        super().setUp()
        try:
            tk = importlib.import_module('tkinter')
            self.gui = importlib.import_module('category_review_gui')
            tk.Tk().destroy()
        except ImportError as exc:
            self.skipTest(f'no window: {exc}')
        except tk.TclError as exc:
            self.skipTest(f'no window: {exc}')
        test, self.errors, self.opened = self, [], []

        class Window(self.gui.CategoryReviewWindow, tk.Tk):
            ROOT = test.root

            def __init__(self) -> None:
                super().__init__()
                self.config_data, self.settings = test.options
                self.build_category_review(self)

            def open_path(self, path: Path) -> None:
                test.opened.append(path)

            def error(self, exc: Exception) -> None:
                test.errors.append(str(exc))
        self.window_class = Window

    def window(self) -> Any:
        window = self.window_class()
        self.addCleanup(window.destroy)
        return window

    def test_confirm_and_change(self) -> None:
        pdf = self.unconfirmed()
        window = self.window()
        window.open_category_review()
        [rel] = window.category_tree.get_children()
        self.assertIn('Finanzen', window.category_tree.set(rel, 'proposal'))
        window.confirm_proposals()
        self.assertIn('markieren', window.category_note.cget('text'))
        window.category_tree.selection_set(rel)
        window.open_unconfirmed()
        self.assertEqual(self.opened, [pdf])
        with patch.object(self.gui.messagebox, 'showwarning') as warned:
            window.set_chosen_category({})
            self.assertIn('keine Kategorie', warned.call_args.args[1])
        window.category_tree.selection_set(rel)
        window.confirm_proposals()
        self.assertEqual((window.category_tree.get_children(), self.errors), ((), []))
        self.assertIn('1 Dokument(e) bestaetigt. Korrektur', window.category_note.cget('text'))

    def test_conflict_of_rules_is_shown(self) -> None:
        self.unconfirmed()
        window = self.window()
        window.open_category_review()
        [rel] = window.category_tree.get_children()
        self.assertEqual(window.category_tree.set(rel, 'conflict'), '')
        self.add_rules(own=ROUTE, Alte_Kasse='vers_hausrat')
        window.load_unconfirmed()
        self.assertIn('widersprechen', window.category_tree.set(rel, 'conflict'))
        self.assertEqual(self.errors, [])

    def test_window_opens_only_once(self) -> None:
        window = self.window()
        window.open_category_review()
        tree = window.category_tree
        self.unconfirmed()
        window.open_category_review()
        self.assertIs(window.category_tree, tree)
        self.assertEqual(len(tree.get_children()), 1)
        window.category_window.destroy()
        window.open_category_review()
        self.assertEqual(len(window.category_tree.get_children()), 1)

    def test_long_list_of_reasons_says_how_many_are_missing(self) -> None:
        self.unconfirmed()
        window = self.window()
        window.open_category_review()
        with patch.object(self.gui.messagebox, 'showwarning') as warned:
            window.confirm_categories({f'{n}.pdf': (ROUTE, '') for n in range(25)})
        self.assertIn('... und 5 weitere', warned.call_args.args[1])

    def test_errors_are_shown(self) -> None:
        self.unconfirmed()
        window = self.window()
        window.open_category_review()
        window.category_tree.selection_set(window.category_tree.get_children())
        with patch.object(self.gui.category_review, 'confirm', side_effect=ValueError('a')):
            window.confirm_proposals()
        with patch.object(self.gui.category_review, 'unconfirmed', side_effect=ValueError('b')):
            window.load_unconfirmed()
        self.assertEqual(self.errors, ['a', 'b'])


if __name__ == '__main__':
    unittest.main()
