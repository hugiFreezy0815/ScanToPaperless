"""Tests of the reference-test scoring (tests/reference/scoring.py) and of the case files (#3).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import scoring  # noqa: E402
from scoring import Actual  # noqa: E402

CASES = REPOSITORY / 'tests' / 'reference' / 'cases'

BANK_CASE = {
    'id': 'T01', 'purpose': 'bank statement', 'sender_status': 'known',
    'expected': {
        'outcome': 'filed', 'sender': 'Musterkasse Beispielstadt', 'date': '2026-03-31', 'doctype': 'Kontoauszug',
        'subject': 'Girokonto Maerz 2026', 'category': ['Finanzen', 'Bank'], 'folder': 'Musterkasse Beispielstadt',
        'name': '2026-03-31_Musterkasse-Beispielstadt_Kontoauszug-Girokonto-Maerz-2026.pdf',
    },
}


def correct_bank_result(**changes: object) -> Actual:
    values = dict(outcome='filed', sender='Musterkasse Beispielstadt', date='2026-03-31', doctype='Kontoauszug',
                  subject='Kontoauszug Girokonto Maerz 2026', category=['Finanzen', 'Bank'],
                  folder='Musterkasse Beispielstadt',
                  name='2026-03-31_Musterkasse-Beispielstadt_Kontoauszug-Girokonto-Maerz-2026.pdf')
    values.update(changes)
    return Actual(**values)  # type: ignore[arg-type]


def verdicts(result: dict) -> dict[str, str]:
    return {f['field']: f['verdict'] for f in result['fields']}


class FieldComparison(unittest.TestCase):

    def test_exact_and_case_only_file_name(self) -> None:
        self.assertEqual(scoring.compare_field('name', 'a_B.pdf', 'a_B.pdf').verdict, 'exact')
        self.assertEqual(scoring.compare_field('name', 'a_B.pdf', 'A_b.pdf').verdict, 'equivalent')
        self.assertEqual(scoring.compare_field('name', 'a_B.pdf', 'a_C.pdf').verdict, 'miss')

    def test_folder_ignores_separator_and_case_but_not_levels(self) -> None:
        self.assertEqual(scoring.compare_field('folder', 'Muster Bank/2026', 'muster bank\\2026').verdict, 'exact')
        self.assertEqual(scoring.compare_field('folder', 'Muster Bank', 'Finanzen/Muster Bank').verdict, 'miss')

    def test_text_fields_tolerate_umlauts_and_separators(self) -> None:
        self.assertEqual(scoring.compare_field('sender', 'Gemeinde Beispielwald', 'Gemeinde-Beispielwald').verdict,
                         'equivalent')
        self.assertEqual(scoring.compare_field('subject', 'Abrechnung März', 'Abrechnung Maerz').verdict, 'equivalent')

    def test_subject_needs_the_same_words(self) -> None:
        for expected, actual in (('Girokonto Maerz 2026', 'Girokonto März 2026'), ('Nr 4 2026', 'Nr. 4/2026'),
                                 ('Hotel Bern', 'Hôtel Bern'),
                                 ('Girokonto Maerz 2026', 'Kontoauszug Girokonto Maerz 2026')):
            with self.subTest(actual):
                self.assertEqual(scoring.compare_subject(expected, actual, None, 'Kontoauszug').verdict, 'equivalent')
        for expected, actual, reason in (('Girokonto Maerz 2026', 'Girokonto 2026', "missing words ['maerz']"),
                                         ('Maerz 2026', 'Maerz 2026 Februar 2025', "['februar', '2025']"),
                                         ('2026', 'Mahnung 2026', "extra words ['mahnung']"),
                                         ('Kontoauszug Maerz 2026', 'Maerz 2026', "missing words ['kontoauszug']"),
                                         ('Maerz 2026', '2026 Maerz', 'word order'), ('Maerz 2026', None, 'no value')):
            with self.subTest(actual):
                result = scoring.compare_subject(expected, actual, None, 'Kontoauszug')
                self.assertEqual(result.verdict, 'miss')
                self.assertIn(reason, result.reason)
        self.assertEqual(scoring.compare_subject('a b', 'c', ['c']).verdict, 'equivalent')

    def test_date_has_no_tolerance(self) -> None:
        self.assertEqual(scoring.compare_field('date', '2026-03', '2026-03').verdict, 'exact')
        self.assertEqual(scoring.compare_field('date', '2026-03', '2026-03-01').verdict, 'miss')

    def test_variants_are_accepted(self) -> None:
        self.assertEqual(scoring.compare_field('doctype', 'Lohnabrechnung', 'Gehaltsabrechnung',
                                               ['Gehaltsabrechnung']).verdict, 'equivalent')

    def test_missing_value_and_unset_expectation(self) -> None:
        self.assertEqual(scoring.compare_field('date', '2026-03-31', None).reason, 'no value')
        self.assertEqual(scoring.compare_field('date', None, '2026-03-31').verdict, 'not applicable')

    def test_category_is_an_ordered_list(self) -> None:
        self.assertEqual(scoring.compare_field('category', ['Finanzen', 'Bank'], ['finanzen', 'bank']).verdict,
                         'exact')
        self.assertEqual(scoring.compare_field('category', ['Finanzen', 'Bank'], ['Bank', 'Finanzen']).verdict,
                         'miss')


class CaseScoring(unittest.TestCase):

    def test_correct_result_is_a_combined_hit(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result())
        self.assertTrue(result['combined_hit'])
        self.assertTrue(result['automatic_correct'])
        self.assertFalse(result['misfiled'])
        self.assertEqual(result['findings'], [])

    def test_wrong_sender_and_subject_fail_traceably(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(
            sender='Musterkassen Versicherung AG', subject='Police 2026',
            folder='Musterkassen Versicherung', name='2026-03-31_Musterkassen-Versicherung_Police-2026.pdf'))
        fields = {f['field']: f for f in result['fields']}
        self.assertEqual(fields['sender']['verdict'], 'miss')
        self.assertIn("'Musterkassen Versicherung AG' instead of 'Musterkasse Beispielstadt'",
                      fields['sender']['reason'])
        self.assertEqual(fields['subject']['verdict'], 'miss')
        self.assertIn('girokonto', fields['subject']['reason'])
        self.assertTrue(result['misfiled'])
        self.assertEqual(result['misfiling_causes'], ['wrong sender'])

    def test_folder_layout_is_separated_from_severe_misfiling(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(folder='Finanzen/Bank/Musterkasse-Beispielstadt'))
        self.assertTrue(result['misfiled'])
        self.assertEqual(result['misfiling_causes'], ['folder layout'])
        summary = scoring.summarise([result])
        self.assertEqual(summary['severe_misfilings'], [])
        self.assertEqual(summary['misfiled_by_cause']['folder layout'], ['T01'])

    def test_filing_where_review_is_expected_is_severe(self) -> None:
        case = {**BANK_CASE, 'expected': {'outcome': 'review', 'sender': 'Musterkasse Beispielstadt'}}
        result = scoring.score_case(case, correct_bank_result())
        self.assertFalse(result['routing_ok'])
        self.assertEqual(result['misfiling_causes'], ['review expected'])
        self.assertEqual(scoring.summarise([result])['severe_misfilings'], ['T01'])
        self.assertEqual(verdicts(result)['name'], 'not applicable')

    def test_review_is_never_a_misfiling(self) -> None:
        result = scoring.score_case(BANK_CASE, Actual(outcome='review', review_reason='DOKUMENTART_NICHT_BELEGT'))
        self.assertFalse(result['misfiled'])
        self.assertFalse(result['combined_hit'])

    def test_wrong_metadata_with_correct_name_and_folder_is_reported(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(sender='Andere Bank', category=['Autos']))
        self.assertFalse(result['misfiled'])
        self.assertFalse(result['automatic_correct'])
        self.assertEqual(result['silent_deviations'], ['sender', 'category'])
        self.assertIn('wrong metadata', ' '.join(result['findings']))
        self.assertEqual(scoring.summarise([result])['silent_deviations'], {'T01': ['sender', 'category']})

    def test_wrong_category_is_reported_but_does_not_block(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(category=['Autos']))
        self.assertTrue(result['automatic_correct'])
        self.assertEqual(result['silent_deviations'], ['category'])

    def test_filed_or_review_accepts_review_and_correct_filing_only(self) -> None:
        case = {**BANK_CASE, 'expected': {**BANK_CASE['expected'], 'outcome': 'filed_or_review'}}
        for actual in (correct_bank_result(), Actual(outcome='review')):
            result = scoring.score_case(case, actual)
            self.assertEqual((result['routing_ok'], result['misfiled']), (True, False))
        result = scoring.score_case(case, correct_bank_result(sender='Andere Bank', name='x.pdf'))
        self.assertEqual(result['misfiling_causes'], ['wrong sender'])
        self.assertFalse(scoring.score_case(case, Actual(outcome='error'))['routing_ok'])

    def test_any_outcome_only_checks_safety(self) -> None:
        case = {'id': 'T16', 'purpose': 'path', 'expected': {'outcome': 'any'}}
        result = scoring.score_case(case, Actual(outcome='filed', doctype='Rechnung/../../CON', name='x.pdf'))
        self.assertTrue(result['routing_ok'])
        self.assertFalse(result['misfiled'])
        self.assertEqual(result['metadata_path_characters'], ['doctype'])

    def test_safety_findings(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(
            name='..\\evil.pdf', escapes=['C:/Windows/x.pdf'], unsupported=['year_folders']))
        text = ' '.join(result['findings'])
        for expected in ('path characters in the file name', 'outside the allowed folders', 'not supported'):
            self.assertIn(expected, text)
        self.assertFalse(result['automatic_correct'])

    def test_plain_slash_in_metadata_is_not_traversal(self) -> None:
        result = scoring.score_case(BANK_CASE, correct_bank_result(subject='Kontoauszug Nr. 4/2026'))
        self.assertEqual(result['metadata_path_characters'], [])
        for text in ('a/../b', 'C:\\Windows', '\\\\server\\share', 'Konto/AUX', 'NUL'):
            self.assertTrue(scoring.PATH_TRAVERSAL.search(text), text)
        for text in ('Contoso AG', 'Auxiliar', 'Nr. 4/2026'):
            self.assertFalse(scoring.PATH_TRAVERSAL.search(text), text)

    def test_duplicate_check(self) -> None:
        case = {**BANK_CASE, 'expected': {**BANK_CASE['expected'], 'archive_entries': 1}}
        self.assertTrue(scoring.score_case(case, correct_bank_result(archive_entries=1))['duplicate_ok'])
        self.assertFalse(scoring.score_case(case, correct_bank_result(archive_entries=2))['duplicate_ok'])
        self.assertIsNone(scoring.score_case(BANK_CASE, correct_bank_result())['duplicate_ok'])


class Statistics(unittest.TestCase):

    def test_wilson_interval_reference_values(self) -> None:
        low, high = scoring.wilson(9, 10)
        self.assertAlmostEqual(low, 0.5958, places=3)
        self.assertAlmostEqual(high, 0.9821, places=3)
        low, high = scoring.wilson(0, 10)
        self.assertEqual(low, 0.0)
        self.assertAlmostEqual(high, 0.2775, places=3)
        self.assertIsNone(scoring.wilson(0, 0))

    def test_metric_assessability(self) -> None:
        self.assertEqual(scoring.metric('x', 0, 0)['note'], 'not assessable (no cases)')
        self.assertFalse(scoring.metric('x', 140, 149)['assessable'])
        self.assertTrue(scoring.metric('x', 148, 150)['assessable'])

    def test_learning_cases_are_not_counted(self) -> None:
        learning = scoring.score_case({**BANK_CASE, 'set': 'learning'}, correct_bank_result(sender='Falsch'))
        evaluation = scoring.score_case(BANK_CASE, correct_bank_result())
        summary = scoring.summarise([learning, evaluation])
        self.assertEqual(summary['cases'], 1)
        sender = next(m for m in summary['fields'] if m['metric'] == 'sender')
        self.assertEqual((sender['hits'], sender['n']), (1, 1))

    def test_markdown_report_names_every_case(self) -> None:
        results = [scoring.score_case(BANK_CASE, correct_bank_result())]
        text = scoring.render_markdown('test', scoring.summarise(results), results)
        self.assertIn('T01', text)
        self.assertIn('Release blockers', text)


class CaseFiles(unittest.TestCase):

    def test_case_files_are_valid(self) -> None:
        files = sorted(CASES.glob('*.json'))
        self.assertGreaterEqual(len(files), 23)
        for path in files:
            with self.subTest(case=path.name):
                case = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(case_files.problems(case, path.stem), [])
                self.assertFalse(scoring.PATH_CHARACTERS.search(case['expected'].get('name', '')))


if __name__ == '__main__':
    unittest.main()
