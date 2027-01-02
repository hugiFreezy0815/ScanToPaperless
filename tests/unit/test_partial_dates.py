"""Tests for the date of a document and in its name: without a day, missing, implausible, period in front (#6).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import datetime as dt
import importlib
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402

MONTH_ONLY = case_files.load('R12_*')[0]
UNDATED = case_files.load('R11_*')[0]
DATED = case_files.load('R01_*')[0]
PAYSLIP = case_files.load('R05_*')[0]


class PipelineCase(unittest.TestCase):
    """Runs cases of the reference set in an installation of its own."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan, cls.naming = cls.mods['scan'], cls.mods['naming']
        for name, module in (('types', 'document_types'), ('history', 'history'), ('actions', 'ki_scan_actions'),
                             ('duplicates', 'possible_duplicates'), ('archive', 'ki_scan_archive'),
                             ('reanalysis', 'ki_scan_bestand'), ('operation', 'ki_scan_betrieb')):
            setattr(cls, name, importlib.import_module(module))

    def setUp(self) -> None:
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        (self.root / '00_Eingang').mkdir()

    def process(self, case: dict[str, Any], *, enabled: bool = True, in_front: bool = False, pages: Any = None,
                **model: str) -> Path:
        reference_run._prepare(self.mods, self.root, case)
        if not enabled:
            (self.root / 'Programm' / self.types.FILE).unlink()
        if in_front:
            types = self.types.read(self.root)
            types.entry(case['model']['doctype'])['period_in_front'] = True
            self.types.save(self.root, types, 'period in front')
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, pages or case['pages'])
        simulated = reference_run.simulated_model(self.mods, {**case['model'], **model})
        self.assertTrue(self.scan.process(path, self.root, simulated))
        folders = self.mods['k22'].ablage(self.root), self.root / '02_Pruefen'
        [document] = [p for folder in folders for p in folder.rglob('*.pdf')]
        return document


class PartialDatesTest(PipelineCase):

    def recorded_date(self, pdf: Path) -> tuple[Any, ...]:
        run = self.history.trace(self.root, self.history.document_id(self.scan.read_xmp(pdf)))[-1]
        value = next(v for v in run['values'] if v['field'] == 'date')
        return value['status'], value['value'], value['precision'], value['reason']

    def finish(self, date: str) -> Path:
        [item] = self.actions.review_documents(self.root)
        settings = self.scan.load_settings(self.root)
        category = item['kategorie']
        values = {**item['werte'], 'route': category['route'], 'entity': category['entity'], 'dateiname': '',
                  'datum': date}
        config = self.scan.runtime_config(self.root, settings)
        self.actions.finalize_review(self.root, item, values, config, settings)
        [document] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
        return document

    def test_month_is_enough(self) -> None:
        pdf = self.process(MONTH_ONLY)
        self.assertEqual(pdf.name, '2026-03_Mustertel_Monatsrechnung-Maerz-2026.pdf')
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['documentdate'], xmp['documentDatePrecision']), ('2026-03', 'month'))
        self.assertEqual(self.recorded_date(pdf)[:3], ('confirmed', '2026-03', 'month'))
        details = importlib.import_module('ki_scan_bestand').document_details(self.root, pdf)
        self.assertEqual(dict(details)['Datum'], '2026-03 (nur Monat)')
        self.assertEqual(self.actions.supplement_list(self.root), [])

    def test_without_the_list_names_stay_as_they_were(self) -> None:
        pdf = self.process(MONTH_ONLY, enabled=False)
        self.assertTrue(pdf.name.startswith('2026-03-00_Mustertel_'), pdf.name)

    def test_document_without_a_date_goes_to_review(self) -> None:
        pdf = self.process(UNDATED)
        [item] = self.actions.review_documents(self.root)
        self.assertEqual(item['grund_code'], 'DATUM_OFFEN')
        self.assertEqual(self.recorded_date(pdf)[:2], ('missing', None))
        done = self.finish('2026-00-00')
        self.assertTrue(done.name.startswith('2026_Muster-Versicherung'), done.name)
        self.assertEqual(self.scan.read_xmp(done)['documentDateStatus'], 'DATE_VALID')
        self.assertEqual(self.actions.supplement_list(self.root), [])

    def test_without_the_list_an_undated_document_is_filed(self) -> None:
        pdf = self.process(UNDATED, enabled=False)
        self.assertTrue(pdf.name.startswith('0000-00-00_'), pdf.name)

    def test_date_changed_later(self) -> None:
        pdf = self.process(MONTH_ONLY)
        settings = self.scan.load_settings(self.root)
        for date, start in (('2026-03-31', '2026-03-31_'), ('2026-00-00', '2026_'), ('2026-04-00', '2026-04_')):
            pdf, _ = self.actions.set_date(self.root, pdf, date, settings)
            self.assertTrue(pdf.name.startswith(start + 'Mustertel_Monatsrechnung'), pdf.name)
            self.assertEqual(self.actions.supplement_list(self.root), [])

    def statement(self, *lines: str, date: str) -> dict[str, Any]:
        """The review entry of an account statement with these lines."""
        self.process(DATED, pages=[['Musterkasse Beispielstadt', *lines, 'Musterkasse Beispielstadt, Anstalt']],
                     date=date, subject='Kontoauszug Girokonto')
        [item] = self.actions.review_documents(self.root)
        return item

    def test_reanalysis_without_a_date_keeps_the_date(self) -> None:
        pdf = self.process(MONTH_ONLY)
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        self.reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
        model = {**MONTH_ONLY['model'], 'date': 'none of the dates', 'subject': 'Monatsrechnung Abo'}
        self.assertEqual(self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, model)), 1)
        [request] = self.reanalysis.records(self.root)
        self.assertEqual(request['neu']['grund_code'], 'DATUM_OFFEN')
        self.reanalysis.accept(self.root, config, settings, {request['id']: {'felder': None}})
        [document] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
        self.assertTrue(document.name.startswith('2026-03_Mustertel_'), document.name)
        self.assertEqual(self.scan.read_xmp(document)['documentdate'], '2026-03')

    def test_implausible_date_is_only_taken_over_one_by_one(self) -> None:
        reanalysis = importlib.import_module('ki_scan_bestand')
        lines = ['Musterkasse Beispielstadt', 'Beispielstadt, 31. Januar 2026', 'Kontoauszug April 2026',
                 'Datum 30.04.2026', 'Musterkasse Beispielstadt, Anstalt']
        pdf = self.process(DATED, pages=[lines], date='2026-04-30', subject='Kontoauszug Girokonto')
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
        model = {**DATED['model'], 'date': '2026-01-31', 'subject': 'Kontoauszug Privatkonto'}
        self.assertEqual(self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, model)), 1)
        [request] = reanalysis.records(self.root)
        self.assertEqual(request['neu']['grund_code'], 'DATUM_UNPLAUSIBEL')
        for fields, changed, held in ((None, 0, {request['id']: ['datum']}), (['datum'], 1, {})):
            result = reanalysis.accept(self.root, config, settings, {request['id']: {'felder': fields}})
            self.assertEqual((result['geaendert'], result['zurueckgehalten']), (changed, held))
            self.assertEqual(pdf.exists(), not changed)
        [document] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
        self.assertTrue(document.name.startswith('2026-01-31_'), document.name)

    def test_date_in_the_future_is_not_used(self) -> None:
        date = f'{dt.date.today().year + 1}-03-31'
        item = self.statement('Datum: ' + date, 'Kontoauszug Girokonto', date=date)
        self.assertEqual(item['grund_code'], 'DATUM_OFFEN')
        self.assertIn('Zukunft', item['grund'])
        self.assertEqual(self.recorded_date(item['pdf']), ('uncertain', None, None, 'DATUM_IN_ZUKUNFT'))

    def test_date_in_the_future_within_the_tolerance(self) -> None:
        date = dt.date.today() + dt.timedelta(days=3)
        settings = self.root / 'Programm' / self.scan.base.SETTINGS_FILE
        changed = {**self.scan.load_settings(self.root), 'datum_zukunft_tage': 5}
        settings.write_text(json.dumps(changed), encoding='utf-8')
        pdf = self.process(DATED, pages=[['Musterkasse Beispielstadt', f'Datum: {date:%d.%m.%Y}',
                                          'Musterkasse Beispielstadt, Anstalt']],
                           date=date.isoformat(), subject='Kontoauszug Girokonto')
        self.assertTrue(pdf.name.startswith(date.isoformat()), pdf.name)

    def test_year_with_two_digits_goes_to_review_with_a_proposal(self) -> None:
        item = self.statement('Datum: 31.01.26', 'Kontoauszug Girokonto', date='2026-01-31')
        self.assertEqual((item['grund_code'], item['datum_vorschlag']['wert']), ('DATUM_OFFEN', '2026-01-31'))
        self.assertEqual(self.recorded_date(item['pdf']), ('uncertain', None, None, 'DATUM_JAHR_ZWEISTELLIG'))

    def test_second_date_with_a_short_year_does_not_matter(self) -> None:
        pdf = self.process(DATED, pages=[['Musterkasse Beispielstadt', 'Rechnungsdatum: 01.03.2026', 'Datum: 28.02.26',
                                          'Musterkasse Beispielstadt, Anstalt']],
                           date='2026-03-01', subject='Kontoauszug Girokonto')
        self.assertTrue(pdf.name.startswith('2026-03-01_'), pdf.name)

    def test_period_that_ends_before_it_starts_goes_to_review(self) -> None:
        item = self.statement('Beispielstadt, 31.03.2026', 'Zeitraum 31.03.2026 - 01.03.2026', date='2026-03-31')
        self.assertEqual(item['grund_code'], 'DATUM_UNPLAUSIBEL')
        self.assertIn('endet vor seinem Beginn', item['grund'])

    def test_date_long_before_the_period_goes_to_review(self) -> None:
        item = self.statement('Beispielstadt, 31. Januar 2026', 'Kontoauszug April 2026', date='2026-01-31')
        self.assertEqual(item['grund_code'], 'DATUM_UNPLAUSIBEL')
        self.assertIn('2026-04', item['grund'])
        self.assertEqual(item['werte']['datum'], '2026-01-31')
        self.assertEqual(self.recorded_date(item['pdf']), ('uncertain', None, 'day', 'DATUM_UNPLAUSIBEL'))

    def test_date_and_period(self) -> None:
        for date, period, status in (
                ('2026-03-31', '', 'IDENTITY_VALID'), ('2026-00-00', '2026-01', 'IDENTITY_VALID'),
                ('2026-00-00', '2027-01', 'IDENTITY_VALID'), ('2026-00-00', '2027-02', 'REVIEW_DATE_IMPLAUSIBLE'),
                ('2026-03-20', '2026-04', 'IDENTITY_VALID'), ('2025-12-00', '2026-01', 'IDENTITY_VALID'),
                ('2026-03-20', '2026-05', 'REVIEW_DATE_IMPLAUSIBLE'), ('2026-03-20', '2024-02', 'IDENTITY_VALID')):
            with self.subTest(date=date, period=period):
                row = {'status': 'IDENTITY_VALID', 'index': {
                    'datum': date, 'precision': self.scan.precision_of(date), 'date_status': 'DATE_VALID',
                    'abrechnungsperiode': period}}
                self.scan.check_date(row)
                self.assertEqual(row['status'], status)

    def test_date_in_a_file_name(self) -> None:
        for name, date in (('2026-03-31_A_B.pdf', '2026-03-31'), ('2026-03_A_B', '2026-03-00'),
                           ('2026_A_B', '2026-00-00'), ('0000-00-00_A_B', '0000-00-00'), ('Rechnung.pdf', ''),
                           ('20260331_A', ''), ('2026-3_A', '')):
            with self.subTest(name):
                self.assertEqual(self.naming.name_date(name), date)
        self.assertIsNone(self.naming.STEM_RE.fullmatch('2026-_A_B'))

    def test_duplicate_is_found_under_both_forms_of_the_name(self) -> None:
        pdf = self.process(MONTH_ONLY)
        old = pdf.with_name(pdf.name.replace('2026-03_', '2026-03-00_'))
        pdf.rename(old)
        self.assertEqual(self.duplicates.find(old, pdf.stem, [old]), old)
        self.assertTrue(self.duplicates._same_name(pdf.stem, old.with_name(old.stem + '_002.pdf')))
        self.assertFalse(self.duplicates._same_name(pdf.stem, old.with_name(old.stem + '-A.pdf')))

    # ------------------------------------------------------------ period in front (D-08)
    def assert_consistent(self, pdf: Path) -> None:
        """No check of the archive objects to a name that starts with the period."""
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        self.reanalysis.index_archive(self.root, full=True)
        rows = self.reanalysis.consistency(self.root, config, settings)['zeilen']
        self.assertFalse([r for r in rows if r[1].startswith(('DATUM_NAME', 'NAME_'))], rows)
        found = self.operation.dokument_pruefen(self.root, self.archive.rel_of(self.root, pdf))
        self.assertNotIn('DATEINAME_DATUM_ABWEICHEND', found)
        self.assertNotIn('ABWEICHUNG_DATEINAME_XMP', [s['grund'] for s in self.actions.supplement_list(self.root)])
        [proposal] = self.actions.rename_proposals(self.root, [pdf], settings)
        self.assertFalse(proposal['aenderung'], proposal)

    def change(self, pdf: Path, **changes: str) -> Path:
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        items = self.archive.plan(self.root, [self.archive.rel_of(self.root, pdf)], changes, config, settings)
        [result], _ = self.archive.apply(self.root, items, 'test', 'test')
        return Path(result['pfad'])

    def test_name_starts_with_the_period(self) -> None:
        pdf = self.process(PAYSLIP, in_front=True)
        self.assertEqual(pdf.name, '2026-03_Alpenblick-Treuhand_Lohnabrechnung.pdf')
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['documentdate'], xmp['fileNameDate']), ('2026-03-25', '2026-03'))
        self.assertEqual(self.recorded_date(pdf)[:2], ('confirmed', '2026-03-25'))
        self.assert_consistent(pdf)

    def test_rest_of_the_subject_stays(self) -> None:
        pdf = self.process(DATED, in_front=True, pages=[[*DATED['pages'][0], 'Zeitraum: Maerz 2026']])
        self.assertEqual(pdf.name, '2026-03_Musterkasse-Beispielstadt_Kontoauszug-Girokonto.pdf')

    def test_month_is_removed_from_the_subject(self) -> None:
        for subject, rest in (('Girokonto für März 2026', 'Girokonto'), ('Maerz 2026 - Girokonto', 'Girokonto'),
                              ('Girokonto 03/2026', 'Girokonto'), ('Girokonto April 2026', 'Girokonto April 2026'),
                              ('Girokonto 13.2026', 'Girokonto 13.2026'), ('März 2026', ''),
                              *((s, s) for s in ('Auszug vom 25.03.2026', 'Auszug vom 25. März 2026',
                                                 'Girokonto 01.03.2026 - 31.03.2026', 'Kontoauszug Nr. 3/2026'))):
            with self.subTest(subject):
                self.assertEqual(self.types.without_month(subject, '2026-03'), rest)

    def turn_on(self, in_front: bool) -> None:
        types = self.types.read(self.root)
        types.entry('Lohnabrechnung')['period_in_front'] = in_front
        self.types.save(self.root, types, 'period in front')

    def test_reanalysis_takes_over_the_period(self) -> None:
        pdf = self.process(PAYSLIP)
        names = ('2026-03_Alpenblick-Treuhand_Lohnabrechnung',
                 '2026-03-25_Alpenblick-Treuhand_Lohnabrechnung-Maerz-2026')
        for in_front, name in zip((True, False), names, strict=True):
            self.turn_on(in_front)
            settings = self.scan.load_settings(self.root)
            config = self.scan.runtime_config(self.root, settings)
            self.reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
            self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, PAYSLIP['model']))
            [request] = [r for r in self.reanalysis.records(self.root) if r['status'] == 'ergebnis_bereit']
            self.assertEqual(request['neu']['dateiname'], name)
            self.reanalysis.accept(self.root, config, settings, {request['id']: {'felder': None}})
            [pdf] = self.mods['k22'].ablage(self.root).rglob('*.pdf')
            self.assertEqual(pdf.stem, name)
            self.assertEqual(self.scan.read_xmp(pdf).get('fileNameDate'), '2026-03' if in_front else None)
            self.assert_consistent(pdf)

    def test_duplicate_is_found_after_the_option_changed(self) -> None:
        for in_front in (True, False):
            with self.subTest(in_front=in_front):
                self.setUp()
                self.process(PAYSLIP, in_front=not in_front)
                self.turn_on(in_front)
                path = self.root / '00_Eingang' / 'b.pdf'
                reference_run.write_pdf(path, [[*PAYSLIP['pages'][0], 'Kopie']])
                self.scan.process(path, self.root, reference_run.simulated_model(self.mods, PAYSLIP['model']))
                self.assertEqual([d['grund_code'] for d in self.actions.review_documents(self.root)],
                                 ['MOEGLICHES_DUPLIKAT'])

    def large_model(self, case: dict[str, Any], **model: str) -> tuple[Any, list[str]]:
        """A simulated model, and a list that gets an entry for each question to the large one."""
        simulated = reference_run.simulated_model(self.mods, {**case['model'], **model})
        asked: list[str] = []
        api = simulated.api

        def counted(path: str, data: dict[str, Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
            if data and data.get('prompt') and data['model'] == self.scan.core.LARGE:
                asked.append(data['model'])
            return api(path, data, timeout)
        simulated.api = counted
        return simulated, asked

    def test_large_model_is_only_asked_for_what_the_name_needs(self) -> None:
        undated = [[line.replace('Zug, 25. Maerz 2026', 'Eintritt 01.02.2020') for line in PAYSLIP['pages'][0]]]
        for in_front, pages, missing, needed in (
                (True, undated, {'date': ''}, False), (False, undated, {'date': ''}, True),
                (False, None, {'subject': ''}, False)):
            with self.subTest(in_front=in_front, missing=missing):
                self.setUp()
                simulated, asked = self.large_model(PAYSLIP, **missing)
                with unittest.mock.patch.object(reference_run, 'simulated_model', return_value=simulated):
                    pdf = self.process(PAYSLIP, in_front=in_front, pages=pages)
                self.assertEqual(bool(asked), needed)
                self.assertEqual('02_Pruefen' in pdf.parts, needed, pdf)

    def test_subject_without_evidence_needs_no_large_model(self) -> None:
        simulated, asked = self.large_model(PAYSLIP, subject='')
        invoke = self.scan.core.base.invoke

        def without_block(call: Any, model: str, prompt: str, *rest: Any, **options: Any) -> dict[str, Any]:
            answer = invoke(call, model, prompt, *rest, **options)
            return {**answer, 'subject_ref': ''} if 'subject_ref' in answer else answer
        with unittest.mock.patch.object(reference_run, 'simulated_model', return_value=simulated), \
                unittest.mock.patch.object(self.scan.core.base, 'invoke', side_effect=without_block):
            pdf = self.process(PAYSLIP)
        self.assertEqual(asked, [])
        self.assertNotIn('02_Pruefen', pdf.parts)
        self.assertIn('Lohnabrechnung', pdf.name)

    def test_period_without_a_date_is_enough(self) -> None:
        pages = [[line for line in PAYSLIP['pages'][0] if '25.' not in line]]
        pdf = self.process(PAYSLIP, in_front=True, pages=pages, date='none of the dates')
        self.assertEqual(pdf.name, '2026-03_Alpenblick-Treuhand_Lohnabrechnung.pdf')
        self.assertEqual([s['pdf'] for s in self.actions.supplement_list(self.root)], [pdf])
        dated, _ = self.actions.set_date(self.root, pdf, '2026-03-25', self.scan.load_settings(self.root))
        self.assertEqual(dated.name, pdf.name)
        self.assertEqual(self.scan.read_xmp(dated)['documentdate'], '2026-03-25')
        self.assertEqual(self.actions.supplement_list(self.root), [])

    def test_without_a_period_the_name_starts_with_the_date(self) -> None:
        pages = [[line.replace(' Maerz 2026', '') if line.startswith('Lohn') else line for line in PAYSLIP['pages'][0]]]
        pdf = self.process(PAYSLIP, in_front=True, pages=pages, subject='Lohn')
        self.assertTrue(pdf.name.startswith('2026-03-25_'), pdf.name)
        self.assertNotIn('fileNameDate', self.scan.read_xmp(pdf))

    def test_several_periods_go_to_review(self) -> None:
        pages = [[*DATED['pages'][0], 'Zeitraum: Maerz 2026', 'Zeitraum: April 2026']]
        self.assertEqual(self.process(DATED, in_front=True, pages=pages).parent.name, '02_Pruefen')

    def test_period_in_front_after_review(self) -> None:
        pdf = self.process(PAYSLIP, in_front=True, doctype='Etwas anderes')
        self.assertEqual(pdf.parent.name, '02_Pruefen')
        [item] = self.actions.review_documents(self.root)
        item['werte'].update(dokumentart='Lohnabrechnung', betreff='Lohnabrechnung März 2026')
        with unittest.mock.patch.object(self.actions, 'review_documents', return_value=[item]):
            done = self.finish('2026-03-25')
        self.assertEqual(done.name, '2026-03_Alpenblick-Treuhand_Lohnabrechnung.pdf')
        xmp = self.scan.read_xmp(done)
        self.assertEqual((xmp['fileNameDate'], xmp['subject']), ('2026-03', 'Lohnabrechnung'))
        self.assert_consistent(done)

    def test_later_changes_keep_the_period_in_front(self) -> None:
        pdf = self.process(PAYSLIP, in_front=True)
        pdf = self.change(pdf, datum='2026-03-26')
        self.assertEqual(pdf.name, '2026-03_Alpenblick-Treuhand_Lohnabrechnung.pdf')
        self.assertEqual(self.scan.read_xmp(pdf)['documentdate'], '2026-03-26')
        pdf = self.change(pdf, betreff='Lohnabrechnung Bonus')
        self.assertEqual(pdf.name, '2026-03_Alpenblick-Treuhand_Lohnabrechnung-Bonus.pdf')
        self.assert_consistent(pdf)
        self.assertEqual(self.actions.xmp_item(pdf)['werte']['datum'], '2026-03-26')

    def test_name_without_the_period_follows_the_date_again(self) -> None:
        for changes in ({'dokumentart': 'Schreiben'}, {'dateiname': '2026-03-25_Alpenblick-Treuhand_Lohn'}):
            with self.subTest(changes):
                self.setUp()
                pdf = self.change(self.process(PAYSLIP, in_front=True), **changes)
                self.assertTrue(pdf.name.startswith('2026-03-25_'), pdf.name)
                self.assertNotIn('fileNameDate', self.scan.read_xmp(pdf))


if __name__ == '__main__':
    unittest.main()
