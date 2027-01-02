"""Tests for the file names: what stays, what is left out when a name is too long, and what is never cut.

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'src' / 'scantopaperless'))
import ki_scan_naming as naming  # noqa: E402 - found through the path added above

FOLDER = Path('H:/KI-Scan/01_Fertig/Finanzen/Steuern/Stadt-Ruebendorf')
CAR_FOLDER = Path('H:/KI-Scan/01_Fertig/Autos/Korvi-4KT/Kauf')
CITY, TAX_OFFICE = 'Stadt Rübendorf', 'Kantonales Steueramt Zürich'
CAR = 'Korvi 4KT Privilege Launch Edition AWD'
TAX_OFFICE_SHORT = {'kantonales steueramt zuerich': 'Steueramt ZH'}
UPPER = 80      # characters of a whole file name, the default setting


def stem_for(kind: str, subject: str, sender: str = CITY, **options: Any) -> tuple[str, dict[str, Any]]:
    values = {'datum': options.pop('date', '2026-06-25'), 'precision': 'day', 'absender': sender, 'dokumentart': kind,
              'betreff': subject}
    return naming.stem_for(values, options.pop('folder', FOLDER), **options)


def subject_of(stem: str) -> str:
    return stem.split('_', 2)[2]


class NameTest(unittest.TestCase):

    def assert_whole_words(self, stem: str, *sources: str) -> None:
        known = {naming.fold(w) for s in sources for w in naming.words(naming.clean(s, 10_000).replace('-', ' '))}
        _, sender, subject = stem.split('_', 2)
        self.assertEqual({naming.fold(w) for w in f'{sender}-{subject}'.split('-')} - known, set())

    def assert_subjects(self, cases: tuple[tuple[str, str, str], ...], sender: str = 'Muster AG') -> None:
        for kind, subject, expected in cases:
            with self.subTest(subject):
                self.assertEqual(subject_of(stem_for(kind, subject, sender)[0]), expected)

    def test_only_superfluous_words_are_left_out_of_a_short_name(self) -> None:
        for kind, subject, expected in (
                ('Veranlagungsverfügung', 'Veranlagungsverfügung Direkte Bundessteuer Veranlagung Steuerperiode 2025',
                 'Veranlagungsverfuegung-Direkte-Bundessteuer-2025'),
                ('Nachtrag', 'Nachtrag zum Versicherungsschein Ae', 'Nachtrag-Versicherungsschein'),
                ('Rechnung', 'Rechnung für Herrn Max Muster Hausratversicherung 2026',
                 'Rechnung-Hausratversicherung-2026'),
                ('Schreiben', 'Schreiben an Frau Meier Kündigung Mietvertrag', 'Schreiben-Kuendigung-Mietvertrag'),
                ('Rechnung', 'Rechnung Dokument Hausratversicherung Unterlagen 2026',
                 'Rechnung-Hausratversicherung-2026')):
            with self.subTest(subject):
                stem, info = stem_for(kind, subject)
                self.assertEqual((subject_of(stem), info['woerter_entfernt']), (expected, 0))
                self.assertEqual(info['dateiname_laenge'], len(f'{stem}.pdf'))
                self.assertLessEqual(info['dateiname_laenge'], UPPER)
                self.assert_whole_words(stem, kind, subject, CITY)

    def test_long_name_loses_the_least_important_words(self) -> None:
        for kind, subject, sender, expected in (
                ('Veranlagungsverfügung', 'Beiblatt Direkte Bundessteuer Veranlagung Direkte Bundessteuer 2025', CITY,
                 'Veranlagungsverfuegung-Direkte-Bundessteuer-2025'),
                ('Police', 'Police Hausrat Haftpflicht Privat Bauherren Gebaeude Wasser Glas Diebstahl auswaerts',
                 'Mobiliar Versicherungsgesellschaft AG', 'Police-Hausrat-Haftpflicht'),
                ('Beilage', 'Beilage zur Steuererklaerung Wertschriftenverzeichnis Liegenschaften Unterhalt 2025',
                 TAX_OFFICE, 'Beilage-Steuererklaerung-2025'),
                ('Steuerrechnung', 'Steuerrechnung Staats- und Gemeindesteuern Kirchensteuer Personalsteuer '
                 'provisorisch 2025', CITY, 'Steuerrechnung-Kirchensteuer-Personalsteuer-2025'),
                ('Nachtrag', 'Nachtrag 2 zur Police Motorfahrzeug Teilkasko Vollkasko Parkschaden',
                 'AXA Versicherungen AG', 'Nachtrag-2-Motorfahrzeug-Teilkasko-Vollkasko')):
            with self.subTest(subject):
                stem, info = stem_for(kind, subject, sender)
                self.assertEqual(subject_of(stem), expected)
                self.assertLessEqual(len(f'{stem}.pdf'), UPPER)
                self.assertEqual((info['gekuerzt'], info['ueber_obergrenze']), (True, False))
                self.assert_whole_words(stem, kind, subject, sender)

    def test_vehicle_years_months_and_numbers_stay(self) -> None:
        stem, _ = stem_for('Rechnung', f'Neufahrzeugrechnung {CAR} Ueberfuehrung Zulassung', 'Korvi Switzerland AG',
                           protect=[CAR], date='2026-11-30')
        self.assertEqual(stem, '2026-11-30_Korvi-Switzerland_Rechnung-4KT-Privilege-Launch-Edition-AWD')
        stem, _ = stem_for('Rechnung', 'Rechnung Dezember 2026 Mobile Abo Roaming Ausland Kundennummer 2079525 Vertrag',
                           'Swisscom (Schweiz) AG')
        self.assertLessEqual({'Dezember', '2026', '2079525'}, set(stem.split('-')))
        self.assertLessEqual(len(f'{stem}.pdf'), UPPER)

    def test_name_stays_too_long_rather_than_lose_something_important(self) -> None:
        subject = 'Steuerausscheidungsbescheid 2025 2026 Nr 123456789 Januar Februar Maerz April'
        stem, info = stem_for('Steuerausscheidungsbescheid', subject, TAX_OFFICE)
        self.assertTrue(info['ueber_obergrenze'])
        for word in ('2025', '2026', '123456789', 'Januar', 'April'):
            self.assertIn(word, stem)
        self.assert_whole_words(stem, subject, TAX_OFFICE)

    def test_type_is_neither_changed_nor_repeated(self) -> None:
        self.assertEqual(stem_for('Monatsrechnung', 'Monatsrechnung Dezember 2026', 'Muster AG')[0],
                         '2026-06-25_Muster_Monatsrechnung-Dezember-2026')
        self.assert_subjects((
            ('Rechnung', 'Rechnung Neufahrzeug Neufahrzeugrechnung', 'Rechnung-Neufahrzeug'),
            ('Police', 'Versicherungspolice Hausrat 2027', 'Police-Versicherung-Hausrat-2027'),
            ('Mitteilung', 'Steuermitteilung 2025', 'Mitteilung-Steuer-2025'),
            ('Rechnung', 'Monatsrechnung November 2026', 'Rechnung-Monatsrechnung-November-2026'),
            ('Rechnung', 'Jahresrechnung 2026', 'Rechnung-Jahresrechnung-2026'),
            ('Rechnung', 'Teilrechnung 2', 'Rechnung-Teilrechnung-2'),
            ('Steuerveranlagung Liegenschaften', 'Steuerveranlagung Liegenschaften 2025',
             'Steuerveranlagung-Liegenschaften-2025')))

    def test_no_part_of_an_expression_is_left_alone(self) -> None:
        subject = 'Veranlagungsverfügung Direkte Bundessteuer Staats- und Gemeindesteuern Steuerperiode 2025'
        stem, _ = stem_for('Veranlagungsverfügung', subject, TAX_OFFICE)
        self.assertEqual(subject_of(stem), 'Veranlagungsverfuegung-2025')
        self.assertEqual(stem_for('Veranlagungsverfügung', subject, TAX_OFFICE, short_names=TAX_OFFICE_SHORT)[0],
                         '2026-06-25_Steueramt-ZH_Veranlagungsverfuegung-Direkte-Bundessteuer-2025')
        stem, _ = stem_for('Steuerausscheidungsbescheid', 'Steuerausscheidung Interkantonale und internationale '
                           'Steuerausscheidung Staats- und Gemeindesteuern Periode 2025', TAX_OFFICE,
                           short_names=TAX_OFFICE_SHORT)
        self.assertEqual(subject_of(stem), 'Steuerausscheidungsbescheid-Gemeindesteuern-2025')

    def test_limits_can_be_set(self) -> None:
        stem, info = stem_for('Rechnung', 'Rechnung Dezember 2026 Mobile Abo Roaming Ausland', 'Swisscom (Schweiz) AG',
                              settings={'dateiname_ziellaenge': 60, 'dateiname_obergrenze': 120})
        self.assertTrue(stem.endswith('Mobile-Abo-Roaming-Ausland'), stem)
        self.assertEqual(info['obergrenze'], 120)

    def test_path_limit_of_windows_is_never_exceeded(self) -> None:
        for length in (190, 230):
            with self.subTest(length), self.assertRaisesRegex(ValueError, 'Path budget'):
                stem_for('Kontoauszug', 'Kontoauszug Privatkonto Januar Februar Maerz April Mai Juni 2026', 'Muster AG',
                         folder=Path('H:/' + 'x' * length))

    def test_type_is_mandatory(self) -> None:
        with self.assertRaisesRegex(ValueError, 'Missing identity'):
            naming.subject_part('', 'Rechnung')


class VehicleTest(unittest.TestCase):

    def stem(self, subject: str, **settings: object) -> tuple[str, dict[str, Any]]:
        return stem_for('Rechnung', subject, 'Garage von Moos AG', settings=settings, folder=CAR_FOLDER,
                        date='2026-11-30', short_names={'garage von moos': 'von Moos'}, vehicle=(CAR, 'Korvi-4KT'))

    def test_name_has_the_model_without_its_variant(self) -> None:
        for settings in ({}, {'dateiname_obergrenze': 60}, {'fahrzeug_im_dateinamen': 'basismodell'}):
            with self.subTest(settings):
                stem, info = self.stem(f'Rechnung {CAR}', **settings)
                self.assertEqual(stem, '2026-11-30_von-Moos_Rechnung-Korvi-4KT')
                self.assertEqual(info['fahrzeug_variante_entfernt'], 4)
        self.assertEqual(subject_of(self.stem(f'Rechnung Service {CAR} Winterreifen 2026')[0]),
                         'Rechnung-Service-Korvi-4KT-Winterreifen-2026')

    def test_complete_name_on_request(self) -> None:
        self.assertEqual(self.stem(f'Rechnung {CAR}', fahrzeug_im_dateinamen='vollstaendig')[0],
                         '2026-11-30_von-Moos_Rechnung-Korvi-4KT-Privilege-Launch-Edition-AWD')

    def test_nothing_is_left_out_if_the_model_does_not_match(self) -> None:
        self.assertEqual(naming.vehicle_name_parts(CAR, 'Korvi-7X'), ((CAR, 'Korvi-7X'), frozenset()))
        self.assertEqual(naming.vehicle_name_parts('Korvi 4KT', 'Korvi-4KT')[1], frozenset())
        self.assertEqual(naming.vehicle_name_parts('Mercedes-Benz GLC 300 4MATIC', 'Mercedes-Benz GLC')[1],
                         {'300', '4matic'})


class SenderTest(unittest.TestCase):

    def test_legal_form_is_left_out(self) -> None:
        for sender, expected in (
                ('Korvi Switzerland AG', 'Korvi-Switzerland'), ('Swisscom (Schweiz) AG', 'Swisscom-Schweiz'),
                ('Muster Handels GmbH & Co. KG', 'Muster-Handels'), ('Banque Exemple S.A.', 'Banque-Exemple'),
                ('Atelier Beispiel Sàrl', 'Atelier-Beispiel'), ('AB AG', 'AB-AG'), ('AG', 'AG'),
                (CITY, 'Stadt-Ruebendorf'), ('AG Cinema Zürich', 'AG-Cinema-Zuerich')):
            with self.subTest(sender):
                self.assertEqual(naming.sender_for_name(sender, {}, None, {})[0], expected)
        self.assertEqual(naming.sender_for_name('Korvi Switzerland AG', {'rechtsform_entfernen': False}, None, {}),
                         ('Korvi-Switzerland-AG', 'voll'))

    def test_long_sender_ends_with_a_whole_word(self) -> None:
        sender = 'ALTE LEIPZIGER Lebensversicherung auf Gegenseitigkeit ALH Gruppe Niederlassung Schweiz Zweigstelle'
        part = naming.sender_part(sender)
        self.assertLessEqual(len(part), 65)
        self.assertTrue(naming.clean(sender, 10_000).startswith(part + '-'), part)
        self.assertEqual(naming.sender_part('A' * 80 + ' Beispiel'), 'A' * 80)

    def test_short_names_are_checked(self) -> None:
        self.assertEqual(naming.validate_short_names({TAX_OFFICE: 'Steueramt ZH'}), [])
        for entries, error in (
                ({'A AG': 'Ax', 'B AG': 'AX'}, 'doppelt'), ({'A AG': 'x'}, '2-40'), ({'A AG': 'x' * 41}, '2-40'),
                ({'A AG': '  '}, 'leer'), ({'A AG': 1}, 'ungueltig'), ({' ': 'Ax'}, 'ungueltig'), (['A AG'], 'Objekt')):
            with self.subTest(entries):
                [found] = naming.validate_short_names(entries)
                self.assertIn(error, found)


class RegisterTest(unittest.TestCase):
    """Names that depend on files of the installation."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'Programm').mkdir()

    def write(self, name: str, text: str) -> None:
        (self.root / 'Programm' / name).write_text(text, encoding='utf-8')

    def test_short_name_is_used(self) -> None:
        self.write(naming.SHORT_FILE, json.dumps({'version': 1, 'eintraege': {
            TAX_OFFICE: 'Steueramt ZH', 'Korvi Switzerland AG': 'Korvi'}}))
        stem, info = stem_for('Rechnung', f'Neufahrzeugrechnung {CAR}', 'Korvi Switzerland AG', root=self.root,
                              protect=[CAR])
        self.assertEqual(stem, '2026-06-25_Korvi_Rechnung-Neufahrzeug-4KT-Privilege-Launch-Edition-AWD')
        self.assertEqual(info['absender_art'], 'kurzname')
        stem, _ = stem_for('Rechnung', 'Rechnung 2026', 'Kantonales  Steueramt  Zuerich', root=self.root)
        self.assertEqual(stem, '2026-06-25_Steueramt-ZH_Rechnung-2026')

    def test_broken_files_count_as_empty(self) -> None:
        for text in ('{', '[]'):
            for name in (naming.SHORT_FILE, naming.ABBREV_FILE, naming.PROFILE_FILE):
                self.write(name, text)
            with self.subTest(text):
                self.assertEqual(naming.load_short_names(self.root), {})
                self.assertEqual(naming.load_abbreviations(self.root), {})
                self.assertEqual(naming.load_profiles(self.root), {'lohnabrechnung': False})

    def test_only_released_abbreviations_are_used(self) -> None:
        self.write(naming.ABBREV_FILE, json.dumps({'eintraege': {'Direkte': 'Dir', 'Bundessteuer': 'BSt'},
                                                   'freigegeben': {'Direkte': True}}))
        for settings, expected in (({'abkuerzungen': True}, 'Rechnung-Dir-Bundessteuer'),
                                   ({}, 'Rechnung-Direkte-Bundessteuer')):
            with self.subTest(settings):
                stem, _ = stem_for('Rechnung', 'Rechnung Direkte Bundessteuer', root=self.root, settings=settings)
                self.assertEqual(subject_of(stem), expected)

    def test_next_free_name(self) -> None:
        for expected in ('a.pdf', 'a_002.pdf', 'a_003.pdf'):
            self.assertEqual(naming.free_name(self.root, 'a'), expected)
            (self.root / expected).touch()
        self.assertEqual(naming.free_name(self.root, 'a', own=self.root / 'a_002.pdf'), 'a_002.pdf')


class PayrollTest(unittest.TestCase):

    def test_period_of_a_payslip(self) -> None:
        for text, expected in (
                ('Lohnabrechnung März 2026', '2026-03'), ('Abrechnungsmonat: 05/2026', '2026-05'),
                ('Periode: Mai 2026', '2026-05'), ('Zeitraum 01.05.2026 - 31.05.2026', '2026-05'),
                ('Lohnabrechnung Mai 2026\n\nKorrektur Lohnabrechnung April 2026', '2026-05')):
            with self.subTest(text):
                self.assertEqual(naming.payroll_profile('Lohnabrechnung', [text])['periode'], expected)
        self.assertEqual(naming.payroll_profile('Lohnabrechnung', ['Lohnabrechnung Mai 2026'])['betreff'],
                         'Lohnabrechnung Mai 2026')

    def test_no_period_is_invented(self) -> None:
        self.assertIsNone(naming.payroll_profile('Rechnung', ['Lohnabrechnung Mai 2026']))
        for text, status in (('Lohnabrechnung\nZuerich, 31.05.2026', 'ohne_periode'),
                             ('Zeitraum 01.05.2026 - 30.06.2026', 'ohne_periode'),
                             ('Lohnabrechnung Mai 2026\nPeriode: Juni 2026', 'widerspruch')):
            with self.subTest(text):
                self.assertEqual(naming.payroll_profile('Lohnabrechnung', [text])['status'], status)


class HintTest(unittest.TestCase):

    def test_hints_for_the_preview(self) -> None:
        for info, expected in (
                ({'ueber_obergrenze': True, 'dateiname_laenge': 84, 'obergrenze': 80}, 'ueber Obergrenze (84 > 80)'),
                ({'dateiname_laenge': 70, 'ziel': 60}, 'ueber Ziel (70 > 60)'),
                ({'pfadbedingt': True}, 'Pfadlaenge begrenzt'), ({'absender_art': 'kurzname'}, 'Kurzname'),
                ({'woerter_entfernt': 2}, '2 Wort/Woerter entfallen')):
            with self.subTest(expected):
                self.assertEqual(naming.exceptions(info), [expected])
        self.assertEqual(naming.exceptions({}), [])


if __name__ == '__main__':
    unittest.main()
