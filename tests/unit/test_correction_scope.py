"""Tests for how far a decision of the user reaches: one document, or later ones through a confirmed rule (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_date_rule as date_rules  # noqa: E402 - found through the path added above

learning, SENDER, STATEMENT = date_rules.learning, date_rules.SENDER, date_rules.STATEMENT
OTHER_ROUTE, VEHICLE_ROUTE = 'vers_hausrat', 'auto_service'
SPELLING = 'Testmobil GT 200'


class ScopeTest(date_rules.RulesCase):

    def fields(self, pdf: Path) -> dict[str, Any]:
        return self.scan.read_xmp(pdf)

    def test_exception_stays_with_its_document(self) -> None:
        for change in ({'absender': 'Ganz Andere Kasse'}, {'dokumentart': 'Rechnung'}, {'betreff': 'Mein Betreff'},
                       {'datum': '2025-01-02'}, {'route': OTHER_ROUTE}):
            with self.subTest(**change):
                self.setUp()
                self.process({**STATEMENT, 'setup': {}})
                self.finish(**change)
                pdf = self.statement('April')
                self.assertTrue(pdf.name.startswith('2026-04-30_Musterkasse-Beispielstadt_Kontoauszug-Girokonto'))
                if 'absender' in change:
                    [item] = self.actions.review_documents(self.root)
                    self.assertEqual(item['grund_code'], 'ABSENDER_NEU')
                    continue
                found = self.fields(pdf)
                self.assertEqual((pdf.parent, found['archiveRoute'], found['categorySource']),
                                 (self.documents / SENDER, STATEMENT['model']['route'], 'ki'))

    def test_decision_of_the_user_beats_the_rules_and_keeps_them(self) -> None:
        self.process({**STATEMENT, 'setup': {}, 'pages': [[*STATEMENT['pages'][0], 'Saldo per 28.02.2026']]})
        self.finish(datum='2026-02-28', beschriftung='Saldo per', regel=learning.SPECIFIC)
        self.statement('April')         # without the label of the rule, so it goes to review
        filed, _ = self.finish(datum='2026-04-15', route=OTHER_ROUTE)
        found = self.fields(filed)
        self.assertEqual((found['documentdate'], found['archiveRoute']), ('2026-04-15', OTHER_ROUTE))
        later = self.fields(self.statement('Mai', 'Kontoauszug Girokonto', 'Saldo per 30.04.2026'))
        self.assertEqual((later['documentdate'], later['archiveRoute'], later['categorySource']),
                         ('2026-04-30', STATEMENT['model']['route'], 'regel'))

    def test_new_and_revoked_rules_leave_filed_documents_alone(self) -> None:
        first, _ = self.learn('Girokonto {Zeitraum}')
        second = self.statement('April')
        before = {pdf: pdf.read_bytes() for pdf in (first, second)}
        journal = self.base.CorrectionJournal(self.root)
        with journal.transaction('test', 'rule') as tx:
            learning.create_rule(tx, learning.GENERAL, SENDER, '', OTHER_ROUTE)
        third = self.fields(self.statement('Mai'))
        self.assertEqual((third['archiveRoute'], third['categorySource']), (OTHER_ROUTE, 'regel'))
        journal.undo(tx.id)
        self.assertEqual({pdf: pdf.read_bytes() for pdf in before}, before)
        scope = date_rules.rule_scope.Scope()
        self.assertEqual(learning.rules_for(learning.load(self.root), SENDER, 'Kontoauszug', scope), [])

    def later_vehicle(self, **values: Any) -> tuple[str, str]:
        """Choose another vehicle than the document names, then file the next document with the same name."""
        self.process({**STATEMENT, 'setup': {}})
        self.finish(route=VEHICLE_ROUTE, entity='Musterwagen', fahrzeug_dokument=SPELLING, **values)
        config = self.scan.runtime_config(self.root, self.options[1])
        pages = [[line.replace('31. Maerz', '30. April') for line in STATEMENT['pages'][0]] + [f'Fahrzeug: {SPELLING}']]
        model = {**STATEMENT['model'], 'route': VEHICLE_ROUTE, 'entity': SPELLING}
        pdf = self.process({**STATEMENT, 'setup': {}, 'pages': pages, 'model': model}, date='2026-04-30')
        return self.fields(pdf)['entity'], config['shared_auto_aliases'].get(SPELLING, '')

    def test_vehicle_of_one_document_stays_with_it(self) -> None:
        for values in ({}, {'fahrzeug_merken': False}):
            with self.subTest(**values):
                self.setUp()
                self.assertEqual(self.later_vehicle(**values), ('Testmobil-GT-200', ''))

    def test_spelling_of_a_vehicle_is_remembered_if_the_user_agrees(self) -> None:
        self.assertEqual(self.later_vehicle(fahrzeug_merken=True), ('Musterwagen', 'Musterwagen'))

    def test_only_a_new_spelling_is_offered(self) -> None:
        config = {'routes': {'car': {'entity': 'text'}, 'bank': {'entity': 'provider'}},
                  'shared_auto_aliases': {'Testmobil GT': 'Musterwagen'}}
        for spelling, vehicle, route, expected in (
            (SPELLING, 'Musterwagen', 'car', SPELLING), ('Testmobil GT', 'Anderer Wagen', 'car', 'Testmobil GT'),
            ('testmobil gt', 'Musterwagen', 'car', ''), ('Muster Wagen', 'Muster-Wagen', 'car', ''),
            (SPELLING, 'Musterwagen', 'bank', ''), (SPELLING, 'Musterwagen', '', ''), (SPELLING, '', 'car', ''),
            ('', 'Musterwagen', 'car', ''),
        ):
            with self.subTest(spelling, vehicle=vehicle, route=route):
                values = {'fahrzeug_dokument': spelling, 'entity': vehicle, 'route': route}
                self.assertEqual(self.actions.new_vehicle_spelling(values, config), expected)

    def test_changed_category_leaves_filed_documents_alone(self) -> None:
        categories = importlib.import_module('ki_scan_categories')
        filed = self.process(STATEMENT)
        route, before = self.fields(filed)['archiveRoute'], filed.read_bytes()
        categories.rename(self.root, route, 'Konten', 'Konten')
        self.assertEqual(filed.read_bytes(), before)
        pages = [[line.replace('31. Maerz', '30. April') for line in STATEMENT['pages'][0]]]
        later = self.process({**STATEMENT, 'setup': {}, 'pages': pages}, date='2026-04-30')
        self.assertEqual((later.parent, self.fields(later)['subcategory']), (filed.parent, 'Konten'))
        categories.merge(self.root, route, OTHER_ROUTE)
        self.assertEqual(filed.read_bytes(), before)

    def test_vehicle_never_changes_the_folder(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        filed, _ = self.finish(route=VEHICLE_ROUTE, entity='Musterwagen')
        self.assertEqual((filed.parent, self.fields(filed)['entity']), (self.documents / SENDER, 'Musterwagen'))


if __name__ == '__main__':
    unittest.main()
