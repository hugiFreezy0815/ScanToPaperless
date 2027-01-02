"""Tests for the filing decision (#13): the rules, the search for hidden text and the way through the pipeline.

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_sender_folders as folders  # noqa: E402 - found through the path added above

filing_decision = importlib.import_module('filing_decision')
hidden_text = importlib.import_module('hidden_text')
ocr = importlib.import_module('ki_scan_ocr')
SENDER, STATEMENT = folders.SENDER, folders.STATEMENT
CLEAR = filing_decision.Facts(problem='', text_visible=True, signature_locked=False, sender_confirmed=True,
                              type_in_doubt=False, name_has_date=True, duplicate=False, category_confirmed=True)
HIDDEN = {'white': {'color': (1, 1, 1)}, 'invisible': {'render_mode': 3}, 'tiny': {'fontsize': 1}}


class RulesTest(unittest.TestCase):

    def test_every_open_point_has_its_reason(self) -> None:
        for change, reasons, notes in (
                ({}, (), ()),
                ({'problem': 'ABSENDER_BESTAETIGEN'}, ('ABSENDER_BESTAETIGEN',), ()),
                ({'problem': 'PDF_VERSCHLUESSELT'}, ('PDF_VERSCHLUESSELT',), ()),
                ({'text_visible': False}, ('TEXT_VERBORGEN',), ()),
                ({'text_visible': None}, ('TEXT_VERBORGEN',), ()),
                ({'text_visible': None, 'problem': 'TECHNISCHER_FEHLER'}, ('TECHNISCHER_FEHLER',), ()),
                ({'signature_locked': True}, ('PDF_SIGNATUR_SPERRT',), ()),
                ({'signature_locked': None}, ('PDF_SIGNATUR_SPERRT',), ()),
                ({'signature_locked': None, 'problem': 'TECHNISCHER_FEHLER'}, ('TECHNISCHER_FEHLER',), ()),
                ({'sender_confirmed': False}, ('ABSENDER_NEU',), ()),
                ({'duplicate': True}, ('MOEGLICHES_DUPLIKAT',), ()),
                ({'duplicate': None}, ('MOEGLICHES_DUPLIKAT',), ()),
                ({'duplicate': None, 'problem': 'OCR_FEHLGESCHLAGEN'}, ('OCR_FEHLGESCHLAGEN',), ()),
                ({'duplicate': True, 'problem': 'DATUM_UNPLAUSIBEL'}, ('DATUM_UNPLAUSIBEL', 'MOEGLICHES_DUPLIKAT'), ()),
                ({'type_in_doubt': True}, ('DOKUMENTART_NICHT_BELEGT',), ()),
                ({'name_has_date': False}, ('DATUM_OFFEN',), ()),
                ({'folder_problem': 'PFAD_ZU_LANG'}, ('PFAD_ZU_LANG',), ()),
                ({'category_confirmed': False}, (), ('KATEGORIE_UNBESTAETIGT',)),
                ({'problem': 'DATUM_OFFEN', 'name_has_date': False}, ('DATUM_OFFEN',), ()),
                ({'sender_confirmed': False, 'type_in_doubt': True}, ('ABSENDER_NEU', 'DOKUMENTART_NICHT_BELEGT'), ())):
            with self.subTest(change):
                decision = filing_decision.decide(dataclasses.replace(CLEAR, **change))
                self.assertEqual((decision.reasons, decision.notes, decision.file), (reasons, notes, not reasons))

    def test_every_reason_code_keeps_the_document_in_review(self) -> None:
        scan = folders.reference_run.engine._import_product()['scan']
        for code in {*scan.REASON_CODES.values()}:
            self.assertEqual(filing_decision.decide(dataclasses.replace(CLEAR, problem=code)).reasons, (code,))
        for code in scan.FOLDER_PROBLEMS:
            self.assertEqual(filing_decision.decide(dataclasses.replace(CLEAR, folder_problem=code)).reasons, (code,))

    def test_nothing_is_filed_without_facts(self) -> None:
        decision = filing_decision.decide(filing_decision.Facts())
        self.assertFalse(decision.file)
        self.assertEqual({*decision.reasons, *decision.notes} - {'IDENTITAET_UNGEKLAERT'}, set(filing_decision.TEXTS))

    def test_record_holds_rules_facts_and_result(self) -> None:
        record = filing_decision.decide(dataclasses.replace(CLEAR, sender_confirmed=False)).record()
        self.assertEqual((record['rules'], record['file'], record['reasons']),
                         (filing_decision.RULES, False, ['ABSENDER_NEU']))
        self.assertEqual(filing_decision.Facts(**json.loads(json.dumps(record))['facts']).sender_confirmed, False)


class HiddenTextTest(unittest.TestCase):

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'a.pdf'

    def misleads(self, doc: pymupdf.Document, value: str = '', **page: Any) -> bool:
        """`page` describes the last page as the text recognition saw it."""
        doc.save(self.path)
        pages = [ocr.PageResult(n + 1, 'digital') for n in range(len(doc))]
        doc.close()
        for key, content in page.items():
            setattr(pages[-1], key, content)
        return hidden_text.misleads(self.path, pages, [value])

    def letter(self, text: str = '', **options: Any) -> pymupdf.Document:
        doc = pymupdf.open()
        doc.new_page()      # a page without text
        page = doc.new_page()
        page.insert_text((60, 90), 'Muster AG, Rechnung', fontsize=9)
        page.insert_text((60, 300), text, **options)
        return doc

    def test_hidden_text_is_found(self) -> None:
        for style, options in HIDDEN.items():
            for rotation in (0, 90):
                with self.subTest(style, rotation=rotation):
                    doc = self.letter('Absender: Andere AG', **options)
                    doc[1].set_rotation(rotation)
                    self.assertTrue(self.misleads(doc))

    def test_visible_text_and_short_marks_pass(self) -> None:
        self.assertFalse(self.misleads(self.letter('Fusszeile', fontsize=5, color=(0.6, 0.6, 0.6))))
        for options in ({'color': (1, 1, 1)}, {'render_mode': 3}):
            self.assertFalse(self.misleads(self.letter('/s1/', **options)))
        table = self.letter()
        table[1].draw_rect((50, 280, 300, 310), fill=(0, 0, 0.5))
        table[1].insert_text((60, 300), 'Betrag', color=(1, 1, 1))
        self.assertFalse(self.misleads(table))

    def test_text_layer_of_a_scan_passes_unless_the_scan_is_empty_there(self) -> None:
        with self.letter('Telefon 123') as letter:
            image = letter[1].get_pixmap(dpi=150)
        for text, y, found in (('Telefon 123', 300, False), ('Andere AG', 500, True)):
            with self.subTest(text):
                scan = pymupdf.open()
                page = scan.new_page()
                page.insert_image(page.rect, pixmap=image)
                page.insert_text((60, y), text, render_mode=3)
                self.assertEqual(self.misleads(scan, kind='scan', ocr_text='Telefon 123'), found)

    def test_text_outside_the_visible_part_of_the_page_is_not_read_at_all(self) -> None:
        doc = self.letter('Absender: Andere AG')
        doc[1].set_cropbox(pymupdf.Rect(0, 0, 595, 200))
        self.assertNotIn('Andere', doc[1].get_text())
        self.assertFalse(self.misleads(doc))

    def picture_page(self, *, over: bool = False, **options: Any) -> pymupdf.Document:
        """A page with a picture and a text on it, or behind it with `over`."""
        doc = self.letter()
        pixels = bytes((x * 7 + y * 40) % 256 for y in range(20) for x in range(60))
        picture = pymupdf.Pixmap(pymupdf.csGRAY, 60, 20, pixels, 0)
        draw = [lambda: doc[1].insert_image((50, 400, 550, 500), pixmap=picture, keep_proportion=False),
                lambda: doc[1].insert_text((60, 450), 'Andere Bank 2026', **options)]
        for step in reversed(draw) if over else draw:
            step()
        return doc

    def test_invisible_text_is_only_normal_on_a_picture(self) -> None:
        doc = self.letter()
        doc[1].insert_text((60, 90), 'Andere AG', render_mode=3)      # at the place of visible text
        self.assertTrue(self.misleads(doc))
        doc = self.letter()
        doc[1].insert_text((60, 90), 'Muster AG', render_mode=3)
        self.assertFalse(self.misleads(doc, source='tesseract'))      # written by the program itself

    def test_text_in_the_colour_of_the_page_over_other_text_or_a_line(self) -> None:
        for name, place in (('text', (60, 102)), ('line', (60, 303))):
            for rotation in (0, 90):
                with self.subTest(name, rotation=rotation):
                    doc = self.letter()
                    doc[1].draw_line((50, 300), (300, 300))
                    doc[1].insert_text(place, 'Andere AG', color=(1, 1, 1))
                    doc[1].set_rotation(rotation)
                    self.assertTrue(self.misleads(doc))

    def test_hidden_text_in_small_pieces(self) -> None:
        for text, gap, found in (('Andere AG', 0, True), ('abcdef', 60, False)):      # the second: marks far apart
            for options in ({'render_mode': 3}, {'color': (1, 1, 1)}):
                with self.subTest(text, **options):
                    doc, x = self.letter(), 60.0
                    doc[1].draw_line((50, 300), (500, 300))
                    for letter in text:
                        doc[1].insert_text((x, 303), letter, **options)
                        x += pymupdf.get_text_length(letter) + gap
                    self.assertEqual(self.misleads(doc), found)

    def test_light_text_that_can_be_seen(self) -> None:
        doc = self.letter()
        for x, color in ((59, (1, 1, 1)), (61, (1, 1, 1)), (60, (0, 0, 0))):      # a light edge around the text
            doc[1].insert_text((x, 300), 'Muster AG', color=color)
        doc[1].insert_text((60, 400), 'Muster AG', fontsize=30, render_mode=2, color=(0, 0, 0), fill=(1, 1, 1))
        doc[1].draw_rect((50, 485, 300, 505), fill=(0, 0.5, 0))
        doc[1].insert_text((60, 500), 'Achtung', color=(1, 0, 0))
        self.assertFalse(self.misleads(doc))

    def test_white_text_on_a_scan(self) -> None:
        with self.letter() as letter:
            image = letter[1].get_pixmap(dpi=150)
        scan = pymupdf.open()
        page = scan.new_page()
        page.insert_image(page.rect, pixmap=image)
        page.insert_text((60, 102), 'Andere AG', color=(1, 1, 1))
        self.assertTrue(self.misleads(scan, 'Andere AG', kind='scan', ocr_text='Muster AG'))

    def test_value_that_only_hidden_text_on_a_picture_gives(self) -> None:
        for name, options in (('invisible', {'render_mode': 3}), ('transparent', {'fill_opacity': 0}),
                              ('behind', {'over': True})):
            for value, seen, found in (('Andere Bank', 'Muster AG', True), ('Andere Bank', 'Andcre Bank', False),
                                       ('Muster AG', '', False), ('Fremde AG', '', False), ('', '', False),
                                       ('Bank 2026', 'Bank 2025', True)):
                with self.subTest(name, value=value, seen=seen):
                    self.assertEqual(self.misleads(self.picture_page(**options), value, kind='scan', ocr_text=seen,
                                                   error='' if seen else 'OCR_LEER'), found)

    def test_text_on_a_picture_that_can_be_seen(self) -> None:
        self.assertFalse(self.misleads(self.picture_page(), 'Andere Bank', kind='scan', ocr_text='x'))

    def test_page_that_the_settings_exclude_from_the_recognition(self) -> None:
        self.assertFalse(self.misleads(self.picture_page(render_mode=3), 'Andere Bank', kind='scan'))

    def test_very_large_page_is_rendered_small(self) -> None:
        doc = pymupdf.open()
        doc.new_page(width=14000, height=200).insert_text((60, 100), 'Plan Nord', fontsize=90)
        self.assertFalse(self.misleads(doc))


class PipelineTest(folders.Pipeline):

    def review(self) -> dict[str, Any]:
        [item] = self.actions.review_documents(self.root)
        return item

    def finish(self, **changes: str) -> tuple[Path, str]:
        item = self.review()
        category = item['kategorie']
        values = {**item['werte'], 'route': category['route'], 'entity': category['entity'], 'dateiname': '', **changes}
        return self.actions.finalize_review(self.root, item, values, *self.options)

    def decision(self, pdf: Path) -> dict[str, Any]:
        history = importlib.import_module('history')
        return json.loads(history.trace(self.root, history.document_id(self.scan.read_xmp(pdf)))[0]['decision'])

    def sender_status(self) -> str:
        names = self.mods['names']
        return names.Registry.load(self.root / 'Programm' / self.scan.NAMES_FILE).senders[SENDER]['status']

    def test_first_document_of_a_new_sender_is_confirmed_once(self) -> None:
        case = {**STATEMENT, 'setup': {}}
        first = self.process(case)
        item = self.review()
        self.assertEqual((first.parent.name, item['grund_code']), ('02_Pruefen', 'ABSENDER_NEU'))
        self.assertIn('Neuer Aussteller', item['grund'])
        self.assertEqual(self.decision(first)['reasons'], ['ABSENDER_NEU'])
        self.assertEqual(list(self.documents.rglob('*.pdf')), [])
        filed, correction = self.finish()
        self.assertEqual((filed.parent, self.sender_status()), (self.documents / SENDER, 'bestaetigt'))
        april = [line.replace('31. Maerz', '30. April').replace('Maerz', 'April') for line in case['pages'][0]]
        second = self.process({**case, 'pages': [april]}, date='2026-04-30', subject='Kontoauszug Girokonto April 2026')
        self.assertEqual(second.parent, self.documents / SENDER)
        self.assertEqual((self.decision(second)['file'], self.decision(second)['reasons']), (True, []))
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(self.sender_status(), 'automatisch')

    def test_review_can_be_undone_after_the_sender_was_renamed(self) -> None:
        first = self.process({**STATEMENT, 'setup': {}})
        _filed, correction = self.finish()
        registry = self.mods['names'].Registry.load(self.root / 'Programm' / self.scan.NAMES_FILE)
        registry.rename_sender(SENDER, 'Musterkasse Neu')
        registry.save()
        journal = self.base.CorrectionJournal(self.root)
        self.assertEqual(journal.preview_undo(correction)['probleme'], [])
        journal.undo(correction)
        self.assertEqual(self.pdfs(), [first])

    def test_confirmation_ends_with_the_last_review(self) -> None:
        for order in ((0, 1), (1, 0)):
            with self.subTest(order):
                self.setUp()
                self.process({**STATEMENT, 'setup': {}})
                april = [line.replace('31. Maerz', '30. April').replace('Maerz', 'April')
                         for line in STATEMENT['pages'][0]]
                self.process({**STATEMENT, 'setup': {}, 'pages': [april]}, date='2026-04-30',
                             subject='Kontoauszug Girokonto April 2026')
                corrections = []
                for _ in order:
                    item = self.actions.review_documents(self.root)[0]
                    category = {k: item['kategorie'][k] for k in ('route', 'entity')}
                    values = {**item['werte'], **category, 'dateiname': ''}
                    corrections.append(self.actions.finalize_review(self.root, item, values, *self.options)[1])
                for number, status in zip(order, ('bestaetigt', 'automatisch'), strict=True):
                    self.base.CorrectionJournal(self.root).undo(corrections[number])
                    self.assertEqual(self.sender_status(), status)

    def test_confirmation_by_the_user_is_not_taken_back(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        registry = self.mods['names'].Registry.load(self.root / 'Programm' / self.scan.NAMES_FILE)
        registry.senders[SENDER] = {'status': 'bestaetigt', 'varianten': {}, 'dokumentarten': {}}
        registry.save()
        _filed, correction = self.finish()
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(self.sender_status(), 'bestaetigt')

    def test_failed_search_for_hidden_text_sends_the_document_to_review(self) -> None:
        with patch.object(hidden_text, 'misleads', side_effect=RuntimeError('secret text')):
            pdf = self.process(STATEMENT)
        item = self.review()
        self.assertEqual((pdf.parent.name, item['grund_code']), ('02_Pruefen', 'TECHNISCHER_FEHLER'))
        self.assertIn('Suche nach verborgenem Text', item['grund'])
        self.assertNotIn('nicht zu sehen', item['grund'])
        self.assertNotIn('secret', json.dumps(item['daten']))

    def test_sender_of_a_filed_document_is_not_new(self) -> None:
        filed = self.process(STATEMENT)
        path = self.root / 'Programm' / self.scan.NAMES_FILE
        registry = self.mods['names'].Registry.load(path)
        registry.senders[SENDER]['status'] = 'automatisch'
        registry.save()
        for sender, code in ((SENDER.upper(), ''), ('Ganz Anderer Verein', 'ABSENDER_NEU')):
            with self.subTest(sender):
                request = self.actions.request_reanalysis(self.root, filed)
                record = self.base.read_json(self.actions._request_path(self.root, request))
                record['alt']['absender'] = sender
                self.actions._save_request(self.root, record)
                answer = folders.reference_run.simulated_model(self.mods, STATEMENT['model'])
                self.scan.reanalyse_pending(self.root, answer)
                [result] = self.actions.requests(self.root, ('ergebnis_bereit',))
                self.assertEqual(result['neu']['grund_code'], code)
                self.actions.reject_reanalysis(self.root, request)

    def test_confirmed_type_does_not_hide_another_heading(self) -> None:
        case = {**STATEMENT, 'pages': [[line.replace('Kontoauszug', 'Vertrag') for line in STATEMENT['pages'][0]]]}
        self.process(case, subject='Vertrag Girokonto Maerz 2026')
        self.assertEqual(self.review()['grund_code'], 'DOKUMENTART_NICHT_BELEGT')

    def test_hidden_text_goes_to_review(self) -> None:
        page = [*STATEMENT['pages'][0], {'text': 'Absender: Andere AG', 'style': 'white'}]
        self.process({**STATEMENT, 'pages': [page]})
        self.assertEqual(self.review()['grund_code'], 'TEXT_VERBORGEN')

    def test_all_reasons_are_shown(self) -> None:
        page = [*STATEMENT['pages'][0], {'text': 'Absender: Andere AG', 'style': 'white'}]
        self.process({**STATEMENT, 'setup': {}, 'pages': [page]})
        self.assertRegex(self.review()['grund'], 'nicht zu sehen .*; Neuer Aussteller')

    def test_all_reasons_are_kept_with_a_folder_problem(self) -> None:
        row = {'status': 'IDENTITY_VALID', 'text_visible': True, 'signature_locked': False, 'duplicate_of': '',
               'freigabe': {'code': 'PFAD_ZU_LANG', 'text': 'x'},
               'index': {'date_status': 'DATE_VALID', 'datum': '2026-03-31', 'precision': 'day', 'absender': SENDER,
                         'dokumentart': 'Kontoauszug', 'betreff': 'Kontoauszug'}}
        folder, _stem, _fields = self.scan.destination(self.root, row, *self.options)
        self.assertEqual((folder.name, row['decision']['reasons']), ('02_Pruefen', ['ABSENDER_NEU', 'PFAD_ZU_LANG']))

    def test_similar_sender_is_not_confirmed_by_a_review(self) -> None:
        self.process(STATEMENT)
        journal, registry = self.base.CorrectionJournal(self.root), self.root / 'Programm' / self.scan.NAMES_FILE
        before = registry.read_bytes()
        with journal.transaction('test', 'test') as tx:
            self.actions.confirm_sender(self.root, {'absender': SENDER + ' AG', 'dokumentart': 'Brief'}, tx)
        self.assertEqual(registry.read_bytes(), before)


class SettingsTest(unittest.TestCase):

    def test_removed_setting_does_not_stop_an_updated_installation(self) -> None:
        base = importlib.import_module('ki_scan_base')
        self.assertEqual(base.validate_settings({'kategorie_unsicher': 'absender_ordner'}), base.DEFAULTS)
        with self.assertRaises(base.SettingsError):
            base.validate_settings({'unbekannt': 1})


if __name__ == '__main__':
    unittest.main()
