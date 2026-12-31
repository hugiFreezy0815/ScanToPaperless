"""Tests for the configurable template of file names (#8).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_sender_folders as folders  # noqa: E402 - found through the path added above

INDEX = {'datum': '2026-01-31', 'precision': 'day', 'absender': 'Muster AG', 'dokumentart': 'Rechnung',
         'betreff': 'Strom Januar 2026'}


class TemplateTest(folders.Pipeline):

    def setUp(self) -> None:
        super().setUp()
        self.template = importlib.import_module('name_template')
        self.naming = importlib.import_module('ki_scan_naming')
        self.file = self.root / 'Programm' / self.naming.PROFILE_FILE

    def name(self, **values: str) -> str:
        return self.naming.stem_for({**INDEX, **values}, self.documents, {}, self.root)[0]

    def test_names(self) -> None:
        for template, name in (('{Art}-{Betreff}', 'Rechnung-Strom-Januar-2026'),
                               ('{Betreff}-{Art}', 'Strom-Januar-2026-Rechnung'),
                               ('Privat-{Art}-{Betreff}', 'Privat-Rechnung-Strom-Januar-2026')):
            with self.subTest(template):
                self.template.save(self.root, template)
                self.assertEqual(self.name(), '2026-01-31_Muster_' + name)
        self.assertEqual(self.name(betreff='Rechnung'), '2026-01-31_Muster_Privat-Rechnung')

    def test_fixed_words_count_for_the_length(self) -> None:
        subject = {'betreff': 'Nebenkosten Wohnung Musterstrasse Hinterhaus Zusammenstellung Verbrauch 2026'}
        self.template.save(self.root, 'Sehr-Privat-{Art}-{Betreff}')
        name = self.name(**subject)
        self.assertLessEqual(len(name) + 4, 80)
        self.assertRegex(name, '_Sehr-Privat-Rechnung-.*2026$')

    def test_refused_templates(self) -> None:
        for template in ('', '{Art}', '{Art}-{Art}-{Betreff}', '{Art}{Betreff}', '{Art}_{Betreff}',
                         '../{Art}-{Betreff}',
                         'Büro-{Art}-{Betreff}', '-{Art}-{Betreff}', '{Datum}-{Art}-{Betreff}', '{Art}-{Betreff}\n',
                         'x' * 20 + '-{Art}-{Betreff}'):
            with self.subTest(template), self.assertRaises(ValueError):
                self.template.save(self.root, template)
        self.assertFalse(self.file.exists())

    def test_unusable_file_means_the_default(self) -> None:
        for content in ('{', '[]', '{"name_template": 5}', '{"name_template": "{Art}"}'):
            with self.subTest(content):
                self.file.write_text(content, encoding='utf-8')
                self.assertEqual(self.template.load(self.root), self.template.DEFAULT)

    def test_saving_keeps_the_other_profile_and_can_be_undone(self) -> None:
        self.template.update(self.root, {'lohnabrechnung': True}, 'test')
        before = self.file.read_bytes()
        self.template.save(self.root, '{Betreff}-{Art}')
        self.assertEqual(json.loads(self.file.read_text(encoding='utf-8')),
                         {'lohnabrechnung': True, 'name_template': '{Betreff}-{Art}'})
        self.assertTrue(self.naming.load_profiles(self.root)['lohnabrechnung'])
        journal = self.base.CorrectionJournal(self.root)
        journal.undo(journal.entries()[-1]['id'])
        self.assertEqual(self.file.read_bytes(), before)

    def test_only_future_documents_get_the_new_name(self) -> None:
        old = self.process(folders.STATEMENT)
        self.template.save(self.root, '{Betreff}-{Art}')
        self.assertTrue(old.exists())
        items = self.archive.plan(self.root, [self.archive.rel_of(self.root, old)], {'route': 'bank'}, *self.options)
        self.assertTrue(items[0]['unveraendert'])
        pdf, _ = self.correct(old, betreff='Girokonto')
        self.assertTrue(pdf.stem.endswith('_Girokonto-Kontoauszug'), pdf)
        self.assertEqual(self.scan.read_xmp(pdf)['fileNameSubject'], 'Girokonto-Kontoauszug')
        self.assertNotIn('NAME_XMP_ABWEICHEND', self.findings())

    def test_path_limit(self) -> None:
        folder = 'x' * 130
        index = {**INDEX, 'betreff': 'Nebenkosten Wohnung Musterstrasse Hinterhaus Zusammenstellung'}
        normal = self.naming.stem_for(index, folder, {}, self.root)[0]
        self.template.save_path_limit(self.root, '200')
        short = self.naming.stem_for(index, folder, {}, self.root)[0]
        self.assertLess(len(short), len(normal))
        self.assertLessEqual(len(f'{folder}/{short}_002.pdf'), 200)
        with self.assertRaisesRegex(ValueError, 'Path budget'):
            self.naming.stem_for(INDEX, 'x' * 200, {}, self.root)
        for text in ('', '119', '241', '-200', '2e2', '\u0661\u0662\u0660'):
            with self.subTest(text), self.assertRaisesRegex(ValueError, '120 bis 240'):
                self.template.save_path_limit(self.root, text)
        self.file.write_text('{"path_limit": true}', encoding='utf-8')
        self.assertEqual(self.template.path_limit(self.root), 240)

    def test_path_limit_holds_for_typed_names_and_moves(self) -> None:
        pdf = self.process(folders.STATEMENT)
        rel = self.archive.rel_of(self.root, pdf)
        self.template.save_path_limit(self.root, '120')
        long_name = '2026-03-31_Muster_' + '-'.join(['Wort'] * 20)
        sender = folders.SENDER.replace(' ', '_')
        self.short_names(**{sender: 'Neuer langer Ordnername fuer diesen einen Aussteller'})
        typed = self.archive.plan(self.root, [rel], {'dateiname': long_name}, *self.options)
        _, moved = self.move.plan_sender(self.root, folders.SENDER, *self.options)
        for [item] in (typed, moved):
            self.assertEqual((item['ausgeschlossen'], item['grund']), ('pfad_zu_lang', 'Pfad laenger als 120 Zeichen'))
        with patch.object(self.template, 'SHORTEST_LIMIT', 10):     # a path that is already too long may stay
            self.template.save_path_limit(self.root, '50')
            [item] = self.archive.plan(self.root, [rel], {'tags': 'Neu'}, *self.options)
        self.assertEqual(item['ausgeschlossen'], '')


class RowTest(folders.Base):

    def test_preview_while_typing_and_saving(self) -> None:
        try:
            tk = importlib.import_module('tkinter')
            window = tk.Tk()
        except Exception as exc:  # noqa: BLE001 - no tkinter (ImportError) or no display (TclError)
            self.skipTest(f'no window: {exc}')
        self.addCleanup(window.destroy)
        errors: list[Exception] = []
        row = importlib.import_module('name_template_gui').NameTemplateRow()
        row.ROOT, row.error = self.root, errors.append
        row.build_name_template(window)
        row.build_path_limit(window)
        self.assertIn('Muster_Rechnung-Strom-2026.pdf', row.template_preview.get())
        row.name_template.set('{Betreff}-{Art}')
        self.assertIn('Muster_Strom-2026-Rechnung.pdf', row.template_preview.get())
        row.save_name_template()
        self.assertEqual(importlib.import_module('name_template').load(self.root), '{Betreff}-{Art}')
        row.name_template.set('{Art}')
        self.assertIn('muss', row.template_preview.get())
        row.save_name_template()
        self.assertEqual(len(errors), 1)
        for text, limit in (('200', '200'), ('999', '200')):
            row.path_limit.set(text)
            row.save_path_limit()
            self.assertEqual(row.path_limit.get(), limit)
        self.assertEqual(len(errors), 2)


if __name__ == '__main__':
    unittest.main()
