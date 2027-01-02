"""Tests for the checks that a date has to pass before it counts as the date of the document (#6).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import datetime as dt
import importlib
import sys
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
checks = importlib.import_module('date_checks')
core = importlib.import_module('ki_scan_core')
naming = importlib.import_module('ki_scan_naming')


def found(date: str, source: str = 'modell') -> dict[str, Any]:
    return {'datum': date, 'date_status': 'DATE_VALID', 'date_source': source}


class DateChecksTest(unittest.TestCase):

    def reason(self, date: dict[str, Any], *pages: str, tolerance: int = 0) -> str | None:
        """Why the date stays open, or None if it is taken over as it is."""
        result = checks.check(tolerance, date, list(pages))
        if result['date_status'] == 'DATE_VALID':
            self.assertIs(result, date)
        return result.get('date_grund')

    def test_tolerance_for_the_future(self) -> None:
        for days, tolerance, source, expected in (
                (0, 0, 'modell', None), (1, 0, 'modell', 'DATUM_IN_ZUKUNFT'), (1, 0, 'regel', 'DATUM_IN_ZUKUNFT'),
                (10, 10, 'modell', None), (11, 10, 'modell', 'DATUM_IN_ZUKUNFT')):
            with self.subTest(days=days, tolerance=tolerance, source=source):
                date = (dt.date.today() + dt.timedelta(days=days)).isoformat()
                self.assertEqual(self.reason(found(date, source), 'Rechnung', tolerance=tolerance), expected)

    def test_dates_with_another_meaning(self) -> None:
        reason = 'DATUM_ANDERE_BEDEUTUNG'
        for text, expected in (
                ('Zahlbar bis 30.04.2026', reason), ('Geburtsdatum: 30.04.2026', reason),
                ('Zu bezahlen bis 30.04.2026', reason), ('Kündigungstermin: 30.04.2026', reason),
                ('Gültig vom 01.01.2026 bis 30.04.2026', reason), ('Vertragsdauer: 30.04.2026 - 30.04.2027', reason),
                ('Vertragsbeginn 30.04.2026', reason), ('Gueltig bis 30.04.2026', reason),
                ('Vertragsbeginn 30.04.2026\nBeispielstadt, 30.04.2026', None), ('Rechnungsdatum: 30.04.2026', None),
                ('30.04.2026', None)):
            with self.subTest(text=text):
                self.assertEqual(self.reason(found('2026-04-30'), text), expected)
        self.assertIsNone(self.reason(found('2026-04-30', 'regel'), 'Gueltig bis 30.04.2026'))

    def test_year_with_two_digits(self) -> None:
        other, no_date = found('2026-03-01'), dict(core.PENDING, date_grund='DATUM_KEINE_KANDIDATEN')
        for text, date, expected in (
                ('Rechnungsdatum: 05.04.26\nLieferung 01.03.2026', other, 'DATUM_JAHR_ZWEISTELLIG'),
                ('Rechnungsdatum:\n05.04.26', no_date, 'DATUM_JAHR_ZWEISTELLIG'),
                ('Beispielstadt, 05.04.26', other, 'DATUM_JAHR_ZWEISTELLIG'),
                ('Rechnungsdatum: 05.04.26\nBeispielstadt, 5. April 2026', found('2026-04-05'), None),
                ('Rechnungsdatum: 01.03.2026\nEinzahlung 05.04.26', other, None),
                ('Rechnungsdatum: 01.03.2026\nDatum: 28.02.26', other, None),
                ('Beispielstadt, 01.03.2026\nDatum: 28.02.26', other, None),
                ('Datum   Text   Betrag\n05.04.26   Laden   12.00\nBeispielstadt, 01.03.2026', other, None),
                ('Rechnungsdatum: 45.04.26\nBeispielstadt, 01.03.2026', other, None),
                ('Beilage\nRechnungsdatum: 05.04.26', other, None),
                ('Rechnungsdatum: 05.04.26', found('2026-03-01', 'regel'), None)):
            with self.subTest(text=text):
                self.assertEqual(self.reason(date, text), expected)

    def test_proposal_for_a_year_with_two_digits(self) -> None:
        for lines, value in ((['Datum: 05.04.26'], '2026-04-05'), (['Datum: 05.04.98'], '1998-04-05'),
                             (['Datum: 05.04.26', 'Beispielstadt, 06.04.26'], None)):
            with self.subTest(lines=lines):
                result = checks.check(0, found('2026-03-01'), ['\n'.join(lines)])
                self.assertEqual(result.get('datum_vorschlag', {}).get('wert'), value)
                self.assertEqual((result['datum'], result['datum_abgelehnt']['wert']), ('0000-00-00', '2026-03-01'))

    def test_short_year_in_the_near_future_is_not_overlooked(self) -> None:
        date = dt.date.today() + dt.timedelta(days=5)
        result = checks.check(0, found('2026-03-01'), [f'Rechnungsdatum: {date:%d.%m.%y}\nLieferung 01.03.2026'])
        self.assertEqual((result['date_grund'], result['datum_vorschlag']['wert']),
                         ('DATUM_JAHR_ZWEISTELLIG', date.isoformat()))

    def test_technical_reason_stays(self) -> None:
        open_date = dict(core.PENDING, date_grund='DATUM_TECHNISCHER_FEHLER')
        self.assertEqual(self.reason(open_date, 'Rechnungsdatum: 05.04.26'), 'DATUM_TECHNISCHER_FEHLER')

    def test_reasons_have_a_text(self) -> None:
        for reason in ('DATUM_JAHR_ZWEISTELLIG', 'DATUM_ANDERE_BEDEUTUNG', 'DATUM_IN_ZUKUNFT'):
            self.assertIn(reason, core.DATE_CODES)

    def test_period_that_ends_before_it_starts(self) -> None:
        for text, expected in (
                ('Zeitraum 31.03.2026 - 01.03.2026', '31.03.2026 - 01.03.2026'),
                ('Abrechnungsperiode: vom 1.4.2026 bis 31.3.2026', '1.4.2026 bis 31.3.2026'),
                ('Zeitraum vom 31.03.2026 bis zum 01.03.2026', '31.03.2026 bis zum 01.03.2026'),
                ('Zeitraum 31.03.26 - 01.03.26', '31.03.26 - 01.03.26'),
                ('Zeitraum: 31. März 2026 - 1. März 2026', '31. märz 2026 - 1. märz 2026'),
                ('Zeitraum vom 1. März 2026 bis zum 31.03.26', ''), ('Zeitraum 01.03.2026 - 31.03.2026', ''),
                ('Zeitraum 01.12.2025 - 31.01.2026', ''),
                ('Zeitraum 01.03.2026 - 01.03.2026', ''), ('31.03.2026 - 01.03.2026', '')):
            with self.subTest(text=text):
                self.assertEqual(naming.reversed_period([text]), expected)


if __name__ == '__main__':
    unittest.main()
