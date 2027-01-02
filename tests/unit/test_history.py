"""Tests for the decision history: how each value was found, checked and changed (#5).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sqlite3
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

PAYSLIP = case_files.load('R05_*')[0]       # has a document date and a period
UNCLEAR = case_files.load('R10_*')[0]       # no sender can be confirmed
MONTH_ONLY = case_files.load('R12_*')[0]


class HistoryCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        for name in ('actions', 'base', 'db', 'bestand', 'naming'):
            setattr(cls, name, importlib.import_module(f'ki_scan_{name}'))
        cls.history = importlib.import_module('history')

    def setUp(self) -> None:
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        (self.root / '00_Eingang').mkdir()

    def process(self, case: dict[str, Any]) -> Path:
        """Process one document and return it."""
        reference_run._prepare(self.mods, self.root, case)
        self.model = reference_run.simulated_model(self.mods, case['model'])
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, case['pages'])
        self.assertTrue(self.scan.process(path, self.root, self.model))
        folders = self.mods['k22'].ablage(self.root), self.root / '02_Pruefen'
        [document] = [p for folder in folders for p in folder.rglob('*.pdf')]
        return document

    def trace(self, pdf: Path) -> list[dict[str, Any]]:
        runs = self.history.trace(self.root, self.history.document_id(self.scan.read_xmp(pdf)))
        for run in runs:
            run['fields'] = {v['field']: v for v in run['values']}
        return runs

    def rows(self) -> list[tuple[Any, ...]]:
        with self.db.connect(self.root) as con:
            return [tuple(r) for table in ('history_run', 'history_value')
                    for r in con.execute(f'SELECT * FROM {table} ORDER BY 1, 2')]

    def correct(self, pdf: Path, **changes: str) -> tuple[Path, str]:
        """What the review tab does with a document."""
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        reviews = {r['pdf']: r for r in self.actions.review_documents(self.root)}
        item = reviews.get(pdf) or self.actions.xmp_item(pdf)
        category = item['kategorie']
        values = {**item['werte'], 'route': category['route'], 'entity': category['entity'], 'dateiname': '', **changes}
        values['dateiname'] = self.actions.preview_review(self.root, item, values, config, settings)['stem']
        return self.actions.finalize_review(self.root, item, values, config, settings)


class AnalysisTest(HistoryCase):

    def test_date_and_period_are_traced_to_the_document_and_the_file_name(self) -> None:
        pdf = self.process(PAYSLIP)
        [run] = self.trace(pdf)
        self.assertEqual((run['kind'], run['action'], run['path']),
                         ('analysis', 'intake', self.mods['k22'].kurz(self.root, pdf)))
        date = run['fields']['date']
        self.assertEqual((date['value'], date['precision'], date['status']), ('2026-03-25', 'day', 'confirmed'))
        self.assertEqual((date['recognised'], date['page'], date['position']), ('25. Maerz 2026', 1, 'line 3'))
        self.assertEqual((date['method'], date['rule'], date['check_result']), ('rule', 'ort', 'passed'))
        self.assertIn('2026-03-00', [c['value'] for c in date['candidates']])
        self.assertTrue(pdf.name.startswith(date['value'] + '_' + run['fields']['sender_short_name']['value'] + '_'))
        sender = run['fields']['sender']
        self.assertEqual((sender['value'], sender['method'], sender['text_source']),
                         ('Alpenblick Treuhand AG', 'ai', 'scanner'))
        self.assertTrue(sender['proposed_by'] and sender['checked_by'])
        self.assertEqual(run['fields']['category']['value'], PAYSLIP['model']['route'])
        self.assertEqual(set(run['fields']), set(self.history.FIELDS))

    def test_period_is_separate_from_the_date(self) -> None:
        row = {'index': {}, 'status': 'IDENTITY_VALID'}
        for profile, expected in (
                (None, ('not_applicable', None)),
                ({'status': 'angewendet', 'periode': '2026-03'}, ('confirmed', '2026-03')),
                ({'status': 'ohne_periode'}, ('missing', None)),
                ({'status': 'widerspruch', 'perioden': ['Maerz 2026', 'April 2026']}, ('conflicting', None))):
            with self.subTest(profile):
                period = self.history._period({**row, 'namensprofil': profile})
                self.assertEqual((period['status'], period['value']), expected)

    def test_unconfirmed_values_are_never_stored_as_a_value(self) -> None:
        unclear = {**MONTH_ONLY, 'model': {**MONTH_ONLY['model'], 'date': 'none of the dates'}}
        [run] = self.trace(self.process(unclear))
        date = run['fields']['date']
        self.assertEqual((date['status'], date['value'], date['reason']),
                         ('conflicting', None, 'DATUM_ROLLE_MEHRDEUTIG'))
        self.assertEqual(date['candidates'][0]['value'], '2026-03-00')
        with self.db.connect(self.root) as con, self.assertRaises(sqlite3.IntegrityError):
            con.execute("UPDATE history_value SET value='2026-03' WHERE field='date'")

    def test_status_follows_the_reason_for_the_review(self) -> None:
        index = {'absender': 'Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Strom', 'datum': '2026-03-25',
                 'date_status': 'DATE_VALID', 'precision': 'day'}
        for change, expected in (({'status': 'IDENTITY_VALID'}, 'confirmed'),
                                 ({'status': 'REVIEW_SIGNATURE'}, 'confirmed'),
                                 ({'status': 'REVIEW_TIME_LIMIT'}, 'uncertain'),
                                 ({'status': 'IDENTITY_VALID', 'identity_verified': False}, 'uncertain'),
                                 ({'status': 'REVIEW_SENDER', 'sender_question': ['Muster GmbH']}, 'conflicting'),
                                 ({'status': 'REVIEW_OCR_CONFLICT', 'ocr_field_conflicts': [{'feld': 'absender'}]},
                                  'conflicting')):
            with self.subTest(change):
                run = self.history.analysis('r', 'd', {'index': index, 'identity_verified': True, **change})
                sender = next(v for v in run['values'] if v['field'] == 'sender')
                self.assertEqual((sender['status'], sender['value'] is None), (expected, expected != 'confirmed'))
                self.assertEqual(sender['recognised'], 'Muster AG')
                self.history.record(self.root, [{**run, 'id': str(change)}])      # accepted by the database

    def test_rejected_document_type_is_not_confirmed(self) -> None:
        sender = PAYSLIP['model']['sender']
        for body, expected in ((['Angaben fuer den Monat Maerz', 'Betrag CHF 7000.00'], 'uncertain'),
                               (['Arbeitsvertrag', 'Zwischen den Parteien wird vereinbart'], 'conflicting')):
            with self.subTest(expected):
                self.setUp()
                page = [sender, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', *body]
                [run] = self.trace(self.process({**PAYSLIP, 'pages': [page],
                                                    'setup': {'confirmed': {sender: []}}}))
                found = run['fields']['document_type']
                self.assertEqual((found['status'], found['value'], found['recognised'], found['check_result']),
                                 (expected, None, 'Lohnabrechnung', 'failed'))
                self.assertEqual((run['reason'], found['reason']), ('DOKUMENTART_NICHT_BELEGT',) * 2)

    def test_period_of_a_rejected_payslip_is_not_confirmed(self) -> None:
        period = self.history._period({'namensprofil': {'status': 'angewendet', 'periode': '2026-03'},
                                       'dokumentart_konflikt': {'gegenbeleg': 'abschnitt'}})
        self.assertEqual((period['status'], period['value'], period['recognised']), ('uncertain', None, '2026-03'))

    def test_unreadable_file_has_a_run(self) -> None:
        path = self.root / '00_Eingang' / 'a.pdf'
        path.write_bytes(b'not a PDF')
        self.assertTrue(self.scan.process(path, self.root, lambda *_: {}))
        with self.db.connect(self.root) as con:
            [run] = con.execute('SELECT status, reason FROM history_run').fetchall()
        self.assertEqual(tuple(run), ('REVIEW_NOT_A_PDF', 'KEIN_PDF'))

    def test_interruption_before_the_history_is_completed_on_restart(self) -> None:
        with patch.object(self.history, 'record', side_effect=sqlite3.OperationalError('locked')), \
                self.assertRaises(sqlite3.OperationalError):
            self.process(PAYSLIP)
        self.assertTrue((self.root / '00_Eingang' / 'a.pdf').exists())
        [journal] = self.base.open_batches(self.root)
        self.assertTrue(self.scan.process(None, self.root, self.model, resume_journal=journal))
        [pdf] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
        self.assertEqual(len(self.trace(pdf)), 1)


class CorrectionTest(HistoryCase):

    def test_two_runs_a_correction_and_its_undoing_can_be_reconstructed(self) -> None:
        pdf = self.process(PAYSLIP)
        old_path = self.mods['k22'].kurz(self.root, pdf)
        self.actions.request_reanalysis(self.root, pdf)
        self.assertEqual(self.scan.reanalyse_pending(self.root, self.model), 1)
        corrected, correction_id = self.correct(pdf, betreff='Bonus 2025', datum='2026-03-26')
        runs = self.trace(corrected)
        self.assertEqual([(r['kind'], r['action']) for r in runs],
                         [('analysis', 'intake'), ('analysis', 'reanalysis'), ('correction', 'pruefung_abgeschlossen')])
        self.assertEqual((runs[0]['path'], runs[2]['path']), (old_path, self.mods['k22'].kurz(self.root, corrected)))
        date, subject = runs[2]['fields']['date'], runs[2]['fields']['subject']
        self.assertEqual((date['previous'], date['value'], date['method'], date['scope']),
                         ('2026-03-25', '2026-03-26', 'user', 'document'))
        self.assertEqual((subject['value'], runs[0]['fields']['subject']['value']),
                         ('Bonus 2025', 'Lohnabrechnung März 2026'))
        self.assertEqual(runs[2]['fields']['sender']['previous'], runs[2]['fields']['sender']['value'])
        self.base.CorrectionJournal(self.root).undo(correction_id)
        self.assertEqual([r['kind'] for r in self.trace(pdf)], ['analysis', 'analysis', 'correction', 'undo'])

    def test_locked_database_does_not_make_a_change_look_failed(self) -> None:
        pdf = self.process(PAYSLIP)
        with patch.object(self.history, 'record', side_effect=sqlite3.OperationalError('locked')):
            self.actions.request_reanalysis(self.root, pdf)
            self.assertEqual(self.scan.reanalyse_pending(self.root, self.model), 1)
            self.assertEqual([r['status'] for r in self.actions.requests(self.root)], ['ergebnis_bereit'])
            _, correction_id = self.correct(pdf, betreff='Bonus 2025')
            self.base.CorrectionJournal(self.root).undo(correction_id)
            self.base.CorrectionJournal(self.root).recover()        # still locked at the next start
        self.assertEqual(len(self.trace(pdf)), 1)
        self.base.CorrectionJournal(self.root).recover()
        self.assertEqual([r['kind'] for r in self.trace(pdf)], ['analysis', 'analysis', 'correction', 'undo'])
        self.assertFalse((self.root / 'Programm' / self.history.PENDING).exists())

    def test_filed_from_review(self) -> None:
        pdf = self.process(UNCLEAR)
        filed, _ = self.correct(pdf, absender='Muster AG', dokumentart='Rechnung', betreff='Strom', datum='2026-02-01',
                                route='wohnen_energie')
        runs = self.trace(filed)
        self.assertEqual([r['kind'] for r in runs], ['analysis', 'correction'])
        self.assertEqual({f: v['value'] for f, v in runs[1]['fields'].items() if f != 'sender_short_name'},
                         {'sender': 'Muster AG', 'document_type': 'Rechnung', 'subject': 'Strom', 'date': '2026-02-01',
                          'category': 'wohnen_energie'})

    def test_shown_in_the_details_of_the_document(self) -> None:
        corrected, _ = self.correct(self.process(PAYSLIP), datum='2026-03-26')
        text = dict(self.bestand.document_details(self.root, corrected))['Entscheidungsverlauf']
        self.assertIn('Datum: 2026-03-25 - bestaetigt, gelesen "25. Maerz 2026", Seite 1 Zeile 3, Regel ort', text)
        self.assertIn('Datum: 2026-03-26 - vom Benutzer geaendert, vorher 2026-03-25', text)


class DatabaseTest(HistoryCase):

    def test_restored_from_the_journals_when_the_database_is_lost(self) -> None:
        pdf = self.process(PAYSLIP)
        self.actions.request_reanalysis(self.root, pdf)
        self.assertEqual(self.scan.reanalyse_pending(self.root, self.model), 1)
        corrected, correction_id = self.correct(pdf, datum='2026-03-26')
        self.base.CorrectionJournal(self.root).undo(correction_id)
        self.assertFalse(corrected.exists())
        before = self.rows()
        self.assertGreater(len(before), 10)
        self.db.recover(self.root)
        self.assertEqual(self.rows(), before)
        self.history.rebuild(self.root)
        self.assertEqual(self.rows(), before)

    def test_older_programs_can_open_the_database(self) -> None:
        """K14 to K23 refuse a database with a higher user_version."""
        self.process(PAYSLIP)
        with self.db.connect(self.root) as con:
            self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], 1)

    def test_newer_history_is_refused(self) -> None:
        self.db.set_meta(self.root, self.history.VERSION_KEY, 99)
        with self.assertRaisesRegex(self.db.DbError, 'neueren Version'):
            self.history.record(self.root, [self.history.analysis('r', 'd', {})])

    def test_types_for_extended_fields_are_accepted(self) -> None:
        run = self.history.analysis('r', 'd', {})
        run['values'] = [self.history._value('total', 'confirmed', value='84.20', unit='CHF') | {'type': 'money'},
                         self.history._value('meter', 'confirmed', value='1200', unit='kWh') | {'type': 'number'}]
        self.history.record(self.root, [run])
        [stored] = self.history.trace(self.root, 'd')
        self.assertEqual([(v['type'], v['value'], v['unit']) for v in stored['values']],
                         [('money', '84.20', 'CHF'), ('number', '1200', 'kWh')])

    def test_document_without_history(self) -> None:
        self.assertEqual(self.history.trace(self.root, 'unknown'), [])
        self.db.meta(self.root)
        self.assertEqual(self.history.trace(self.root, 'unknown'), [])

    def test_logs_hold_no_values(self) -> None:
        with reference_run.engine._quiet_logging() as events:
            self.correct(self.process(PAYSLIP), betreff='Sonderbetreff')
        self.assertNotIn('Sonderbetreff', json.dumps(events, default=str))
        self.assertNotIn(PAYSLIP['model']['sender'], json.dumps(events, default=str))


if __name__ == '__main__':
    unittest.main()
