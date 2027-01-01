"""Tests for the metadata of filed PDFs: cleaned values and the standard fields of a PDF (#8, #14).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_sender_folders as folders  # noqa: E402 - found through the path added above


class ValueTest(folders.Base):

    def setUp(self) -> None:
        self.fields = importlib.import_module('pdf_fields')

    def test_clean(self) -> None:
        for value, cleaned in (('Rechnung Nr. 4/2026', 'Rechnung Nr. 4/2026'), ('Zeit: 10:30', 'Zeit: 10:30'),
                               ('C:\\Windows Auszug', 'Windows Auszug'), ('../../etc/x', 'etc/x'),
                               ('\\\\server\\x', 'server x'), ('a\x00b\u202e\u200bc\nd', 'abc d'),
                               ('Mu\u0308ller', 'Müller'), ('usw...', 'usw...')):
            with self.subTest(value):
                self.assertEqual(self.fields.clean(value), cleaned)
        self.assertEqual(self.fields.clean('Wort ' * 100), ' '.join(['Wort'] * 60))
        self.assertEqual(len(self.fields.clean('x' * 400)), 300)

    def test_subject_that_is_only_a_path(self) -> None:
        index = {'absender': 'A', 'dokumentart': 'Rechnung', 'betreff': 'C:\\'}
        self.fields.clean_identity(index)
        self.assertEqual(index['betreff'], 'Rechnung')

    def test_standard_fields_without_optional_values(self) -> None:
        fields = self.fields.standard({'provider': 'A', 'documentType': 'Rechnung', 'subject': 'Strom'})
        self.assertEqual(fields, {'title': 'Strom', 'author': 'A', 'subject': 'Rechnung', 'keywords': 'Rechnung; A'})


class PdfTest(folders.Pipeline):

    def shown(self, pdf: Path) -> list[str]:
        with pymupdf.open(pdf) as doc:
            return [doc.metadata[k] for k in ('title', 'author', 'subject', 'keywords')]

    def test_every_change_keeps_the_standard_fields_in_step(self) -> None:
        pdf = self.process(folders.STATEMENT)
        subject = self.scan.read_xmp(pdf)['subject']
        sender = folders.SENDER
        self.assertEqual(self.shown(pdf), [subject, sender, 'Kontoauszug',
                                           f'Finanzen; Bank; Kontoauszug; {sender}; 2026'])
        config = self.options[0]
        route = next(k for k, r in config['routes'].items() if r['path'][0] == 'Wohnen' and len(r['path']) > 1)
        pdf, _ = self.correct(pdf, route=route)
        self.assertEqual(self.shown(pdf)[3].split('; ')[0], 'Wohnen')
        pdf, _ = self.correct(pdf, betreff='..\\Neuer\x07 Betreff', absender='Andere AG', datum='2025-01-02')
        title, author, _kind, keywords = self.shown(pdf)
        self.assertEqual((title, author), ('Neuer Betreff', 'Andere AG'))
        self.assertTrue(keywords.endswith('; Kontoauszug; Andere AG; 2025'), keywords)

    def test_correction_with_unusable_values(self) -> None:
        pdf = self.process(folders.STATEMENT)
        for value in ('C:\\', '..\\..\\', '\x07'):
            with self.subTest(value):
                pdf, _ = self.correct(pdf, betreff=value)
                self.assertEqual((self.scan.read_xmp(pdf)['subject'], self.shown(pdf)[0]), ('Kontoauszug',) * 2)
                pdf, _ = self.correct(pdf, betreff='Girokonto')
        for field in ('absender', 'tags'):
            with self.subTest(field):
                rel = self.archive.rel_of(self.root, pdf)
                [item] = self.archive.plan(self.root, [rel], {field: '\\'}, *self.options)
                self.assertEqual(item['ausgeschlossen'], 'angabe_unbrauchbar')
                self.assertIn(self.archive.FIELD_LABELS[field], item['grund'])

    def test_long_list_of_tags_is_kept(self) -> None:
        tags = [f'Schlagwort {number}' for number in range(40)]
        pdf, _ = self.correct(self.process(folders.STATEMENT), tags=', '.join([*tags, 'C:\\Pfad\x07', '..\\']))
        self.assertEqual(self.scan.read_xmp(pdf)['tags'].split(','), [*tags, 'Pfad'])

    def test_vehicle_proposed_by_the_model_is_cleaned(self) -> None:
        route = next(k for k, r in self.options[0]['routes'].items() if r.get('entity') == 'text')
        proposal = {'route': route, 'entity': '..\\..\\Wagen\x07'}
        review = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], proposal)
        with patch.object(self.core, 'category', side_effect=review):
            pdf = self.process(folders.STATEMENT)
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['categoryStatus'], xmp['entity']), ('unconfirmed', 'Wagen'))

    def test_only_a_confirmed_vehicle_becomes_known(self) -> None:
        rules = importlib.import_module('ki_scan_rules')
        config = self.options[0]
        route = next(k for k, r in config['routes'].items() if r.get('entity') == 'text')
        review = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], {'route': route, 'entity': 'Fremder-Wagen'})
        with patch.object(self.core, 'category', side_effect=review):
            pdf = self.process(folders.STATEMENT)
        self.assertEqual(self.scan.read_xmp(pdf)['entity'], 'Fremder-Wagen')
        listed = set(rules.known_vehicles(config))
        self.assertEqual(set(rules.known_vehicles(config, self.root)), listed, 'proposal')
        pages = [[*(line.replace('31. Maerz', '30. April').replace('Maerz', 'April') for line in page), 'Zenit Quasar']
                 for page in folders.STATEMENT['pages']]
        with patch.object(self.core, 'category', side_effect=lambda _pages, index, *_: {
                **index, 'route': route, 'entity': 'Zenit Quasar'}):
            by_model = self.process({**folders.STATEMENT, 'pages': pages}, date='2026-04-30',
                                    subject=folders.STATEMENT['model']['subject'].replace('Maerz', 'April'))
        xmp = self.scan.read_xmp(by_model)
        self.assertEqual([xmp.get(k) for k in ('entity', 'categoryStatus', 'categorySource')],
                         ['Zenit-Quasar', 'confirmed', 'ki'])
        self.assertEqual(set(rules.known_vehicles(config, self.root)), listed, 'only the model')
        self.correct(pdf, route=route, entity='Muster-Wagen')
        self.assertEqual(set(rules.known_vehicles(config, self.root)) - listed, {'Muster Wagen'})

    def test_who_confirms_a_vehicle(self) -> None:
        kdb = importlib.import_module('ki_scan_db')
        cases = {'User': ('confirmed', 'manuell', ''), 'Correction': ('confirmed', 'ki', 'betreff,kategorie'),
                 'Rule': ('confirmed', 'regel', ''), 'Checked rule': ('confirmed', 'regel_geprueft', ''),
                 'Model': ('confirmed', 'ki', 'keine'), 'Other field': ('confirmed', 'ki', 'absender,betreff'),
                 'Hint': ('confirmed', 'hinweis_geprueft', ''), 'Open': ('unconfirmed', 'manuell', 'kategorie')}
        kdb.put_documents(self.root, [
            {'rel': f'{name}.pdf', 'xmp': {'entity': name, 'categoryStatus': status, 'categorySource': source,
                                           'manualFields': fields}}
            for name, (status, source, fields) in cases.items()] + [{'rel': 'old.pdf', 'xmp': {
                'entity': 'No source', 'categoryStatus': 'confirmed'}}])
        self.assertEqual(kdb.confirmed_vehicles(self.root), ['Checked rule', 'Correction', 'Rule', 'User'])

    def test_control_characters_do_not_keep_a_document_from_being_filed(self) -> None:
        settled = self.core.refresh_status

        def with_control_character(item: dict) -> None:
            settled(item)
            item['row']['index']['betreff'] = 'Auszug\x07 M\u00e4rz'
        with patch.object(self.core, 'refresh_status', with_control_character):
            pdf = self.process(folders.STATEMENT)
        self.assertTrue(pdf.is_relative_to(self.documents), pdf)
        self.assertEqual(self.scan.read_xmp(pdf)['subject'], 'Auszug März')

if __name__ == '__main__':
    unittest.main()
