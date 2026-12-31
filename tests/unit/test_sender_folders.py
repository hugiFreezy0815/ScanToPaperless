"""Tests for one folder per sender in a separate archive, with the category as metadata only (#8, D-01, D-03).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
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

STATEMENT = case_files.load('R01_*')[0]
UNDATED = case_files.load('R11_*')[0]
SENDER = 'Musterkasse Beispielstadt'
ROUTE = STATEMENT['model']['route']


class Base(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        for name, module in (('folders', 'sender_folders'), ('actions', 'ki_scan_actions'), ('base', 'ki_scan_base'),
                             ('archive', 'ki_scan_archive'), ('core', 'ki_scan_core'), ('move', 'sender_folder_move'),
                             ('reanalysis', 'ki_scan_bestand')):
            setattr(cls, name, importlib.import_module(module))

    def setUp(self) -> None:
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        (self.root / '00_Eingang').mkdir(exist_ok=True)
        self.documents = reference_run._separate_archive(self.root, {})
        self.file = self.root / 'Programm' / self.folders.FILE

    def configure(self, **changes: Any) -> None:
        data = {'version': 1, 'year_folder': False, 'folders': {}, **changes}
        self.file.write_text(json.dumps(data), encoding='utf-8')

    def short_names(self, **names: str) -> None:
        path = self.root / 'Programm' / self.mods['naming'].SHORT_FILE
        path.write_text(json.dumps({'version': 1, 'eintraege': {k.replace('_', ' '): v for k, v in names.items()}}),
                        encoding='utf-8')

    def recorded(self) -> dict[str, str]:
        return json.loads(self.file.read_text(encoding='utf-8'))['folders']


class FolderNameTest(Base):

    def target(self, sender: str, date: str = '2026-03-31') -> str:
        return self.folders.target(self.root, sender, date)

    def test_name_reads_like_the_sender(self) -> None:
        for sender, folder in (('Sparkasse Freiburg', 'Sparkasse Freiburg'), ('Müller & Söhne AG', 'Müller & Söhne'),
                               ('Mu\u0308ller', 'Müller'), ('A/S Muster: Nord', 'A S Muster Nord'),
                               ('Muster..', 'Muster'), ('..\\Muster', 'Muster'),
                               ('Muster\u202e\x07 Bank', 'Muster Bank'),
                               ('Wort ' * 30, ' '.join(['Wort'] * 13))):
            with self.subTest(sender):
                self.assertEqual(self.target(sender), folder)
        self.short_names(Sehr_Lange_Versicherung_AG='SLV Zürich')
        self.assertEqual(self.target('Sehr Lange Versicherung AG'), 'SLV Zürich')

    def test_names_that_windows_refuses(self) -> None:
        for sender in ('CON', 'nul.txt', '...', '???', 'X' * 70):
            with self.subTest(sender), self.assertRaises(self.folders.SenderFolderError):
                self.target(sender)

    def test_year_folder(self) -> None:
        self.configure(year_folder=True)
        self.assertEqual(self.target('Muster', '2026-03'), 'Muster/2026')
        self.assertEqual(self.target('Muster', '0000-00-00'), 'Muster')

    def test_sender_keeps_its_folder_after_a_new_short_name(self) -> None:
        self.folders.prepare(self.root, 'Muster AG', self.target('Muster AG'))
        self.short_names(Muster_AG='Ganz anders')
        self.assertEqual(self.target('Muster AG'), 'Muster')
        self.assertEqual(self.recorded(), {'Muster AG': 'Muster'})

    def test_two_senders_never_share_a_folder(self) -> None:
        self.folders.prepare(self.root, 'Muster AG', 'Muster')
        for sender in ('Muster GmbH', 'MUSTER'):
            with self.subTest(sender), self.assertRaisesRegex(self.folders.SenderFolderError, 'Muster AG'):
                self.target(sender)
        self.assertEqual(self.target('Muster Versicherung'), 'Muster Versicherung')
        self.short_names(Muster_GmbH='Muster Handel')
        self.assertEqual(self.target('Muster GmbH'), 'Muster Handel')

    def test_folder_is_checked_again_when_it_is_created(self) -> None:
        planned = [(sender, self.target(sender)) for sender in ('Muster AG', 'Muster GmbH')]
        self.assertEqual({folder for _, folder in planned}, {'Muster'})
        self.folders.prepare(self.root, *planned[0])
        with self.assertRaisesRegex(self.folders.SenderFolderError, 'Muster AG'):
            self.folders.prepare(self.root, *planned[1])
        with self.assertRaisesRegex(self.folders.SenderFolderError, 'geaendert'):
            self.folders.prepare(self.root, 'Muster AG', 'Anders')
        self.assertEqual(self.recorded(), {'Muster AG': 'Muster'})

    def test_new_sender_is_compared_only_with_senders_of_the_same_folder(self) -> None:
        registry = self.mods['names'].Registry.load(self.root / 'Programm' / self.scan.NAMES_FILE)
        for number in range(50):
            registry.senders[f'Muster {number} AG'] = {'status': 'automatisch', 'varianten': {}, 'dokumentarten': {}}
        registry.save()
        self.configure(folders={f'Muster {number} AG': f'Muster {number}' for number in range(50)})
        with patch.object(self.mods['names'].Registry, 'match_sender', autospec=True,
                          side_effect=self.mods['names'].Registry.match_sender) as match:
            self.assertEqual(self.target('Neuer Aussteller'), 'Neuer Aussteller')
        self.assertLess(match.call_count, 5)

    def test_other_spelling_of_the_same_sender_uses_its_folder(self) -> None:
        names = self.mods['names']
        registry = names.Registry.load(self.root / 'Programm' / self.scan.NAMES_FILE)
        registry.apply([('sender_new', 'Muster AG')])
        registry.senders['Muster AG']['varianten']['Muster Holding'] = names.CONFIRMED
        registry.save()
        self.folders.prepare(self.root, 'Muster AG', 'Muster')
        self.assertEqual(self.target('Muster Holding'), 'Muster')

    def test_invalid_file_stops_the_filing(self) -> None:
        for changes in ({'folders': {'A': '..'}}, {'folders': {'A': 'a/b'}}, {'year_folder': 'yes'},
                        {'version': 2}, {'x': 1}):
            with self.subTest(changes):
                self.configure(**changes)
                with self.assertRaises(self.folders.SenderFolderError):
                    self.target('Muster')
                result = importlib.import_module('ki_scan_betrieb').startpruefung(self.root)
                self.assertEqual((result['blockiert'], result['befunde'][0]['code']), (True, 'AUSSTELLER_ORDNER'))

    def test_prepare_stays_inside_the_archive(self) -> None:
        for folder in ('..', 'A/../..', 'A//B', '/tmp'):
            with self.subTest(folder), self.assertRaises(ValueError):
                self.folders.prepare(self.root, 'Muster', folder)
        self.assertEqual([p.name for p in self.documents.parent.iterdir() if p.name in {'A', 'B'}], [])


class Pipeline(Base):

    def process(self, case: dict[str, Any], **model: Any) -> Path:
        if not (self.root / 'Programm' / self.scan.NAMES_FILE).exists() or not self.pdfs():
            reference_run._prepare(self.mods, self.root, case)
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, case['pages'])
        before = set(self.pdfs())
        answer = reference_run.simulated_model(self.mods, {**case['model'], **model})
        self.assertTrue(self.scan.process(path, self.root, answer))
        [document] = set(self.pdfs()) - before
        return document

    def pdfs(self) -> list[Path]:
        return [p for folder in (self.documents, self.root / '02_Pruefen') for p in folder.rglob('*.pdf')]

    @property
    def options(self) -> tuple[Any, Any]:
        settings = self.scan.load_settings(self.root)
        return self.scan.runtime_config(self.root, settings), settings

    def correct(self, pdf: Path, **changes: str) -> tuple[Path, str]:
        items = self.archive.plan(self.root, [self.archive.rel_of(self.root, pdf)], changes, *self.options)
        self.assertFalse(items[0]['ausgeschlossen'], items[0])
        [result], correction = self.archive.apply(self.root, items, 'test', 'test')
        return Path(result['pfad']), correction

    def findings(self) -> dict[str, int]:
        self.reanalysis.index_archive(self.root, full=True)
        return dict(self.reanalysis.consistency(self.root, *self.options)['befunde'])


class PipelineTest(Pipeline):

    def test_document_with_a_category(self) -> None:
        pdf = self.process(STATEMENT)
        self.assertEqual(pdf.parent, self.documents / SENDER)
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual([xmp.get(k, '') for k in ('category', 'subcategory', 'archivePath', 'categoryStatus')],
                         [*STATEMENT['expected']['category'], SENDER, 'confirmed'])
        self.assertEqual([p.name for p in self.documents.iterdir()], [SENDER])
        self.assertEqual(self.recorded(), {SENDER: SENDER})
        self.assertNotIn('ORDNER_AUSSTELLER_ABWEICHEND', self.findings())

    def test_unclear_category_does_not_keep_a_document_from_being_filed(self) -> None:
        review = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], {'route': ROUTE})
        for error, category in ((review, 'Finanzen'), (ValueError('no answer'), '')):
            with self.subTest(category), patch.object(self.core, 'category', side_effect=error):
                for old in self.pdfs():
                    old.unlink()
                pdf = self.process(STATEMENT)
                self.assertEqual(pdf.parent, self.documents / SENDER)
                xmp = self.scan.read_xmp(pdf)
                self.assertEqual((xmp.get('category', ''), xmp['categoryStatus']), (category, 'unconfirmed'))
                self.assertEqual(self.findings().get('KATEGORIE_UNBESTAETIGT'), 1)
                self.assertNotIn('ROUTE_FEHLT', self.findings())

    def test_unproven_document_type_still_goes_to_review(self) -> None:
        row = {'status': 'IDENTITY_VALID', 'dokumentart_konflikt': {'urteil': 'abweichend'},
               'category_status': 'PENDING', 'text_visible': True, 'sender_confirmed': True,
               'index': {'date_status': 'DATE_VALID', 'datum': '2026-03-31', 'precision': 'day', 'absender': SENDER,
                         'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}}
        folder, _stem, fields = self.scan.destination(self.root, row, *self.options)
        self.assertEqual((folder.name, fields['archiveStatus']), ('02_Pruefen', 'pending'))
        self.assertTrue(self.scan.needs_review(row, self.root, self.options[0]))
        del row['dokumentart_konflikt']
        self.assertFalse(self.scan.needs_review(row, self.root, self.options[0]))
        self.assertTrue(self.scan.proposed(self.root, row, *self.options)[0])
        self.assertEqual(list(self.documents.iterdir()), [])

    def test_changing_the_category_does_not_move_the_file(self) -> None:
        pdf = self.process(STATEMENT)
        config = self.options[0]
        route = next(k for k, r in config['routes'].items()
                     if r['path'][0] != 'Finanzen' and r.get('entity') != 'text')
        changed, correction = self.correct(pdf, route=route)
        self.assertEqual(changed, pdf)
        self.assertEqual(self.scan.read_xmp(pdf)['category'], config['routes'][route]['path'][0])
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(self.scan.read_xmp(pdf)['category'], 'Finanzen')

    def test_confirming_the_proposed_category(self) -> None:
        review = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], {'route': ROUTE})
        with patch.object(self.core, 'category', side_effect=review):
            pdf = self.process(STATEMENT)
        self.correct(pdf, route=ROUTE)
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['categoryStatus'], xmp['manualFields']), ('confirmed', 'kategorie'))

    def reanalyse(self, pdf: Path, **model: str) -> dict[str, Any]:
        self.reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
        answer = reference_run.simulated_model(self.mods, {**STATEMENT['model'], **model})
        self.scan.reanalyse_pending(self.root, answer)
        return next(r for r in self.reanalysis.records(self.root) if r['status'] == 'ergebnis_bereit')

    def test_uncertain_category_is_only_taken_over_one_by_one(self) -> None:
        pdf = self.process(STATEMENT)
        config = self.options[0]
        route = next(k for k, r in config['routes'].items() if r['path'][0] != 'Finanzen' and r.get('entity') != 'text')
        review = self.core.CategoryReview('KEINE_PASSENDE_KATEGORIE', [], {'route': route})
        with patch.object(self.core, 'category', side_effect=review):
            request = self.reanalyse(pdf)
        result = self.reanalysis.accept(self.root, *self.options, {request['id']: {'felder': None}})
        self.assertEqual((result['geaendert'], result['zurueckgehalten']), (0, {request['id']: ['kategorie']}))
        self.assertEqual(self.scan.read_xmp(pdf)['category'], 'Finanzen')
        self.reanalysis.accept(self.root, *self.options, {request['id']: {'felder': ['kategorie']}})
        xmp = self.scan.read_xmp(pdf)
        self.assertEqual((xmp['archiveRoute'], xmp['categoryStatus']), (route, 'confirmed'))

    def test_reanalysis_never_puts_two_senders_into_one_folder(self) -> None:
        pdf = self.process(STATEMENT)
        copy = pdf.with_name('2026-04-30_Musterkasse-Beispielstadt_Kontoauszug.pdf')
        copy.write_bytes(pdf.read_bytes())
        self.reanalysis.request(self.root, [self.archive.rel_of(self.root, p) for p in (pdf, copy)], schutz=False)
        self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, STATEMENT['model']))
        first, second = (r['id'] for r in self.reanalysis.records(self.root))
        decisions = {first: {'felder': ['absender'], 'werte': {'absender': 'Muster AG'}},
                     second: {'felder': ['absender'], 'werte': {'absender': 'Muster GmbH'}}}
        result = self.reanalysis.accept(self.root, *self.options, decisions)
        self.assertEqual((result['geaendert'], result['ausgeschlossen']), (1, {second: 'ziel_ungueltig'}))
        self.assertEqual(self.recorded(), {SENDER: SENDER, 'Muster AG': 'Muster'})

    def test_corrections_planned_together_are_undone_together(self) -> None:
        pdf = self.process(STATEMENT)
        copy = pdf.with_name('2026-04-30_Musterkasse-Beispielstadt_Kontoauszug.pdf')
        copy.write_bytes(pdf.read_bytes())
        items = [self.archive.plan(self.root, [self.archive.rel_of(self.root, p)], {'absender': sender},
                                   *self.options)[0] for p, sender in ((pdf, 'Muster AG'), (copy, 'Muster GmbH'))]
        with self.assertRaisesRegex(self.folders.SenderFolderError, 'Muster AG'):
            self.archive.apply(self.root, items, 'test', 'test')
        self.assertEqual((pdf.exists(), copy.exists(), self.recorded()), (True, True, {SENDER: SENDER}))

    def test_changing_the_sender_moves_the_file_and_back(self) -> None:
        pdf = self.process(STATEMENT)
        changed, correction = self.correct(pdf, absender='Andere Kasse AG')
        self.assertEqual(changed.parent, self.documents / 'Andere Kasse')
        self.assertEqual(self.scan.read_xmp(changed)['archivePath'], 'Andere Kasse')
        self.assertEqual(self.recorded(), {SENDER: SENDER, 'Andere Kasse AG': 'Andere Kasse'})
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual((pdf.exists(), changed.exists()), (True, False))
        self.assertEqual(self.recorded(), {SENDER: SENDER})

    def test_other_year_moves_the_file_only_with_year_folders(self) -> None:
        self.configure(year_folder=True)
        pdf = self.process(STATEMENT)
        self.assertEqual(self.archive.rel_of(self.root, pdf.parent), SENDER + '/2026')
        moved, _ = self.correct(pdf, datum='2025-12-31')
        self.assertEqual(moved.parent, self.documents / SENDER / '2025')
        renamed, _ = self.correct(moved, datum='2025-11-30')
        self.assertEqual(renamed.parent, moved.parent)
        self.configure(folders={SENDER: SENDER})
        kept, _ = self.correct(renamed, betreff='Anderer Betreff')
        self.assertEqual(kept.parent, moved.parent)

    def test_sender_with_the_folder_of_another_is_refused(self) -> None:
        pdf = self.process(STATEMENT)
        [item] = self.archive.plan(self.root, [self.archive.rel_of(self.root, pdf)], {'absender': SENDER + ' GmbH'},
                                   *self.options)
        self.assertEqual(item['ausgeschlossen'], 'ziel_ungueltig')
        self.assertIn(SENDER, item['grund'])

    def test_review_can_be_finished_without_a_category(self) -> None:
        self.assertEqual(self.process(UNDATED).parent.name, '02_Pruefen')
        [item] = self.actions.review_documents(self.root)
        values = {**item['werte'], 'route': '', 'entity': '', 'dateiname': '', 'datum': '2026-03-30'}
        filed, correction = self.actions.finalize_review(self.root, item, values, *self.options)
        self.assertEqual(filed.parent.parent, self.documents)
        xmp = self.scan.read_xmp(filed)
        self.assertEqual((xmp['categoryStatus'], 'kategorie' in xmp['manualFields']), ('unconfirmed', False))
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual((filed.exists(), item['pdf'].exists(), self.recorded()), (False, True, {}))
        filed, _ = self.actions.finalize_review(self.root, item, {**values, 'route': ROUTE}, *self.options)
        self.assertEqual(self.scan.read_xmp(filed)['categoryStatus'], 'confirmed')

    def test_move_in_the_explorer(self) -> None:
        pdf = self.process(STATEMENT)
        config, settings = self.options
        self.archive.reconcile(self.root, config, settings, stable_seconds=0)
        for folder, result in ((SENDER + '/2026', 'nachgefuehrt'), ('Fremder Ordner', 'zur_pruefung')):
            with self.subTest(folder):
                target = self.documents / folder / pdf.name
                target.parent.mkdir(parents=True)
                pdf = pdf.rename(target)
                report = self.archive.reconcile(self.root, config, settings, stable_seconds=0)
                self.assertEqual(len(report[result]), 1, report)
        [item] = self.archive.align_plan(self.root, [self.archive.rel_of(self.root, pdf)], config)
        self.assertEqual(item['ausgeschlossen'], 'anderer_aussteller')
        self.assertEqual(self.scan.read_xmp(pdf)['archivePath'], SENDER + '/2026')
        self.assertEqual(self.findings().get('ORDNER_AUSSTELLER_ABWEICHEND'), 1)

    def test_folders_are_not_merged(self) -> None:
        self.process(STATEMENT)
        with self.assertRaisesRegex(self.archive.ArchiveOpError, 'Aussteller korrigieren'):
            self.archive.merge_plan(self.root, SENDER, 'Andere', *self.options)

    def test_search_by_main_category(self) -> None:
        pdf = self.process(STATEMENT)
        entries = self.archive.ArchiveIndex(self.root)
        entries.update([], [pdf])
        self.assertEqual(len(self.archive.search(entries.entries, haupt='Finanzen')), 1)
        self.assertEqual(self.archive.search(entries.entries, haupt=SENDER), [])


class MoveTest(Pipeline):

    def setUp(self) -> None:
        super().setUp()
        self.pdf = self.process(STATEMENT)
        self.journal = self.base.CorrectionJournal(self.root)

    def plan(self) -> tuple[str, list[dict[str, Any]]]:
        return self.move.plan_sender(self.root, SENDER, *self.options)

    def test_new_short_name_moves_the_documents_only_on_request(self) -> None:
        content = self.pdf.read_bytes()
        self.short_names(**{SENDER.replace(' ', '_'): 'Kasse Süd'})
        folder, items = self.plan()
        self.assertEqual((folder, items[0]['ziel_rel'], self.pdf.exists()), ('Kasse Süd', 'Kasse Süd', True))
        [result], correction = self.move.run(self.root, items, 'test', SENDER, folder)
        moved = self.documents / 'Kasse Süd' / self.pdf.name
        self.assertEqual(Path(result['pfad']), moved)
        self.assertEqual(self.scan.read_xmp(moved)['archivePath'], 'Kasse Süd')
        self.assertFalse(self.pdf.parent.exists())
        self.assertEqual(self.recorded(), {SENDER: 'Kasse Süd'})
        self.assertNotIn('ORDNER_AUSSTELLER_ABWEICHEND', self.findings())
        self.assertTrue(self.plan()[1][0]['unveraendert'])
        self.journal.undo(correction)
        self.assertEqual((self.pdf.read_bytes(), moved.exists()), (content, False))
        self.assertEqual(self.recorded(), {SENDER: SENDER})

    def test_sender_without_documents_gets_the_new_folder(self) -> None:
        self.folders.record(self.root, 'Leer AG', 'Leer')
        self.short_names(Leer_AG='Neu')
        folder, items = self.move.plan_sender(self.root, 'Leer AG', *self.options)
        self.assertEqual((folder, items), ('Neu', []))
        _, correction = self.move.run(self.root, items, 'test', 'Leer AG', folder)
        self.assertEqual(self.recorded()['Leer AG'], 'Neu')
        self.journal.undo(correction)
        self.assertEqual(self.recorded()['Leer AG'], 'Leer')

    def test_folder_of_another_sender_is_refused(self) -> None:
        self.folders.record(self.root, 'Andere AG', 'Andere')
        self.short_names(**{SENDER.replace(' ', '_'): 'ANDERE'})
        with self.assertRaisesRegex(self.folders.SenderFolderError, 'Andere AG'):
            self.plan()

    def test_short_name_changed_after_the_preview(self) -> None:
        name = SENDER.replace(' ', '_')
        self.short_names(**{name: 'Alt'})
        folder, items = self.plan()
        self.short_names(**{name: 'Neu'})
        for planned in (items, []):
            with self.subTest(len(planned)), self.assertRaisesRegex(Exception, 'geaendert'):
                self.move.run(self.root, planned, 'test', SENDER, folder)
        self.assertEqual((self.pdf.exists(), self.recorded()), (True, {SENDER: SENDER}))

    def test_only_another_case_keeps_the_folder(self) -> None:
        self.short_names(**{SENDER.replace(' ', '_'): SENDER.upper()})
        folder, items = self.plan()
        self.assertEqual((folder, items[0]['unveraendert']), (SENDER, True))

    def test_year_folders_for_existing_documents_and_back(self) -> None:
        for value, folder in ((True, SENDER + '/2026'), (False, SENDER)):
            with self.subTest(value):
                self.folders.set_year_folder(self.root, value)
                items = self.move.plan_years(self.root, *self.options)
                [result], _ = self.move.run(self.root, items, 'test')
                self.assertEqual(Path(result['pfad']).parent, self.documents / folder)
        self.assertEqual([p.name for p in (self.documents / SENDER).iterdir()], [self.pdf.name])

    def test_signed_document_stays_and_is_shown(self) -> None:
        self.short_names(**{SENDER.replace(' ', '_'): 'Neu'})
        with patch.object(self.archive, 'write_check', return_value='signiert'):
            folder, items = self.plan()
            self.assertEqual(items[0]['ausgeschlossen'], 'signiert')
            self.move.run(self.root, items, 'test', SENDER, folder)
            findings = self.findings()
        self.assertTrue(self.pdf.exists())
        self.assertEqual(self.recorded(), {SENDER: 'Neu'})
        self.assertEqual((findings.get('ORDNER_SIGNIERT'), findings.get('ORDNER_AUSSTELLER_ABWEICHEND')), (1, None))
        self.assertIn('ORDNER_SIGNIERT', importlib.import_module('ki_scan_diagnose').BEFUND_CODES)

    def test_folder_with_documents_left_is_not_given_to_another_sender(self) -> None:
        self.short_names(**{SENDER.replace(' ', '_'): 'Neu', 'Dritter_AG': SENDER})
        with patch.object(self.archive, 'write_check', return_value='signiert'):
            folder, items = self.plan()
            self.move.run(self.root, items, 'test', SENDER, folder)
        for path in (self.documents / SENDER / 'defekt.pdf', self.documents / SENDER / '2026' / self.pdf.name):
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'x' if path.stem == 'defekt' else self.pdf.read_bytes())
        self.pdf.unlink()
        with self.assertRaisesRegex(self.folders.SenderFolderError, 'liegen noch Dokumente von "' + SENDER):
            self.folders.target(self.root, 'Dritter AG', '2026-01-01')
        self.short_names(Dritter_AG=SENDER)
        self.assertEqual(self.folders.present_name(self.root, SENDER), SENDER)      # its own documents do not count

    def test_undo_is_refused_when_another_sender_has_the_old_folder(self) -> None:
        self.short_names(**{SENDER.replace(' ', '_'): 'Neu', 'Dritter_AG': SENDER})
        folder, items = self.plan()
        [result], correction = self.move.run(self.root, items, 'test', SENDER, folder)
        self.folders.prepare(self.root, 'Dritter AG', self.folders.target(self.root, 'Dritter AG', '2026-01-01'))
        self.assertIn('Dritter AG', ' '.join(self.journal.preview_undo(correction)['probleme']))
        with self.assertRaisesRegex(self.base.Conflict, 'gehoert inzwischen "Dritter AG"'):
            self.journal.undo(correction)
        self.assertEqual((Path(result['pfad']).exists(), self.pdf.exists()), (True, False))
        self.assertEqual(self.recorded(), {SENDER: 'Neu', 'Dritter AG': SENDER})

    def test_year_option_changed_after_the_preview(self) -> None:
        self.folders.set_year_folder(self.root, True)
        items = self.move.plan_years(self.root, *self.options)
        self.folders.set_year_folder(self.root, False)
        with self.assertRaisesRegex(self.archive.PlanOutdated, 'Jahresordner'):
            self.move.run(self.root, items, 'test')
        self.assertTrue(self.pdf.exists())


class ButtonsTest(Base):

    def setUp(self) -> None:
        super().setUp()
        try:
            tk = importlib.import_module('tkinter')
            self.gui = importlib.import_module('sender_folders_gui')
            tk.Tk().destroy()
        except (ImportError, RuntimeError) as exc:
            self.skipTest(f'no window: {exc}')
        except tk.TclError as exc:
            self.skipTest(f'no window: {exc}')
        test, self.errors = self, []

        class Window(self.gui.SenderFoldersBox, tk.Tk):
            ROOT = test.root

            def __init__(self) -> None:
                super().__init__()
                self.short_sender = tk.StringVar(self)
                self.settings = test.scan.load_settings(test.root)
                self.config_data = test.scan.runtime_config(test.root, self.settings)
                self.arc_load = lambda: None
                self.build_sender_folders(self)

            def error(self, exc: Exception) -> None:
                test.errors.append(str(exc))
        self.window_class = Window

    def window(self) -> Any:
        window = self.window_class()
        self.addCleanup(window.destroy)
        return window

    def test_option_and_move(self) -> None:
        window = self.window()
        window.year_folder.set(True)
        window.save_year_folder()
        self.assertTrue(self.folders.year_folder(self.root))
        with patch.object(self.gui.messagebox, 'showinfo') as shown:
            window.apply_sender_folder()
            window.apply_year_folders()
            self.assertEqual(shown.call_count, 2)
            window.short_sender.set('Muster AG')
            window.apply_sender_folder()
            window.last_move()
        self.assertEqual((self.recorded(), self.errors), ({'Muster AG': 'Muster'}, []))

    def test_damaged_file_does_not_stop_the_window(self) -> None:
        self.file.write_text('{', encoding='utf-8')
        self.window()
        self.assertEqual(len(self.errors), 1)


if __name__ == '__main__':
    unittest.main()
