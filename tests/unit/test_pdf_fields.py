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

    def test_control_characters_do_not_keep_a_document_from_being_filed(self) -> None:
        settled = self.core.refresh_status

        def with_control_character(item: dict) -> None:
            settled(item)
            item['row']['index']['betreff'] = 'Auszug\x07 M\u00e4rz'
        with patch.object(self.core, 'refresh_status', with_control_character):
            pdf = self.process(folders.STATEMENT)
        self.assertTrue(pdf.is_relative_to(self.documents), pdf)
        self.assertEqual(self.scan.read_xmp(pdf)['subject'], 'Auszug März')

    def test_category_folders_keep_their_fields(self) -> None:
        (self.root / 'Programm' / 'archive_location.json').unlink()
        (self.root / '01_Fertig').mkdir(exist_ok=True)
        reference = self.documents
        self.documents = self.root / '01_Fertig'
        pdf = self.process(folders.STATEMENT)
        self.assertEqual(self.shown(pdf)[3], f'2026-03-31, {folders.SENDER}, Kontoauszug')
        self.assertEqual(list(reference.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
