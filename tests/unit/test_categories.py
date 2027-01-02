"""Tests for the list of categories: two levels, also for a file of an earlier version (#6).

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

SOURCE = Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'
sys.path.insert(0, str(SOURCE))

routing, cats = importlib.import_module('archive_routing'), importlib.import_module('ki_scan_categories')
OLD = {'bank': {'path': ['Finanzen', 'Bank', '{entity}'], 'description': 'Konto', 'entity': 'provider'},
       'amt': {'path': ['Behoerden', '{entity}', 'Bescheide'], 'description': 'Amt', 'entity': 'provider'},
       'auto': {'path': ['Autos', '{entity}', 'Kauf'], 'description': 'Auto', 'entity': 'text'},
       'einkauf': {'path': ['Einkaeufe', '{entity}'], 'description': 'Einkauf', 'entity': 'provider'},
       'sonst': {'path': ['Sonstiges'], 'description': 'Rest', 'entity': None}}

ADDED = {'finanzen_sonst': ['Finanzen', 'Sonstiges'], 'behoerden_sonst': ['Behoerden', 'Sonstiges'],
         'autos_sonst': ['Autos', 'Sonstiges']}


class CategoriesCase(unittest.TestCase):

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'KI-Scan'
        for name in ('Programm', '04_Protokolle'):
            (self.root / name).mkdir(parents=True)
        self.path = self.root / 'Programm' / 'kategorien.json'
        documents = Path(folder.name) / 'documents'
        documents.mkdir()
        (self.root / 'Programm' / 'archive_location.json').write_text(json.dumps(
            {'version': 1, 'installation': str(self.root), 'archive': str(documents)}), encoding='utf-8')
        self.store()

    def store(self, **changes: Any) -> None:
        data = {'routes': OLD, 'aliases': {}, 'shared_auto_aliases': {'Muster 4': 'Muster-4'}, **changes}
        self.path.write_text(json.dumps(data), encoding='utf-8')

    def paths(self) -> dict[str, list[str]]:
        return {key: route['path'] for key, route in cats.load_config(self.root)['routes'].items()}


class CategoriesTest(CategoriesCase):

    def test_shipped_list_has_two_levels_and_a_fallback(self) -> None:
        stored = json.loads((SOURCE / 'kategorien.json').read_text(encoding='utf-8'))
        loaded = routing.load(SOURCE / 'kategorien.json')
        self.assertEqual(stored, loaded)        # nothing left to convert
        details: dict[str, set[str]] = {}
        for route in loaded['routes'].values():
            main, detail = route['path']
            self.assertNotIn(detail, details.setdefault(main, set()))
            details[main].add(detail)
        for main, names in details.items():
            with self.subTest(main):
                self.assertTrue(names & {'Sonstiges', routing.NO_DETAIL})

    def test_earlier_file_is_read_as_two_levels_and_not_changed(self) -> None:
        before = self.path.read_bytes()
        self.assertEqual(self.paths(), {'bank': ['Finanzen', 'Bank'], 'amt': ['Behoerden', 'Bescheide'],
                                        'auto': ['Autos', 'Kauf'], 'einkauf': ['Einkaeufe', 'Allgemein'],
                                        'sonst': ['Sonstiges', 'Allgemein'], **ADDED})
        modes = {key: route['entity'] for key, route in cats.load_config(self.root)['routes'].items()}
        self.assertEqual(modes, {**dict.fromkeys([*OLD, *ADDED]), 'auto': 'text', 'autos_sonst': 'text'})
        self.assertEqual(self.path.read_bytes(), before)

    def test_unusable_file_is_refused_as_a_whole(self) -> None:
        bank = OLD['bank']
        for change in ({'routes': {}}, {'routes': {'Bank': bank}}, {'version': 3}, {'aliases': {'other': {}}},
                       {'routes': {'bank': {**bank, 'path': ['{entity}', 'Bank']}}},
                       {'routes': {'bank': {**bank, 'path': ['Finanzen', '../Bank']}}},
                       {'routes': {'bank': {**bank, 'extra': 1}}}, {'routes': {'bank': {**bank, 'description': ''}}},
                       {'shared_auto_aliases': {'Muster 4': 'A', 'muster  4': 'B'}},
                       {'shared_auto_aliases': {'Muster 4': '..'}}):
            with self.subTest(change):
                self.store(**change)
                with self.assertRaises(routing.ArchiveError):
                    routing.load(self.path)

    def test_new_version_needs_exactly_two_levels(self) -> None:
        good = {'path': ['Finanzen', 'Bank'], 'description': 'Konto', 'entity': None}
        self.store(version=2, routes={'bank': good})
        self.assertEqual(routing.load(self.path)['routes'], {'bank': good})
        for change in ({'path': ['Finanzen']}, {'path': ['Finanzen', 'Bank', 'Konto']}, {'entity': 'provider'},
                       {'path': ['Finanzen', 'Bank', '{entity}']}, {'path': ['Finanzen', '{entity}']}):
            with self.subTest(change):
                self.store(version=2, routes={'bank': {**good, **change}})
                with self.assertRaises(routing.ArchiveError):
                    routing.load(self.path)
        self.store(version=2, routes={'bank': good, 'konto': good})
        with self.assertRaises(routing.ArchiveError):
            routing.load(self.path)

    def test_fallback_is_only_added_where_none_exists(self) -> None:
        own = {'u_rest': {'name': 'Rest', 'pfad': ['Finanzen', 'Sonstiges', '{entity}'], 'entity': 'provider'}}
        user = json.dumps({'version': 1, 'anpassungen': {}, 'routen': own})
        cats.user_path(self.root).write_text(user, encoding='utf-8')
        found = self.paths()
        self.assertEqual([key for key, path in found.items() if path == ['Finanzen', 'Sonstiges']], ['u_rest'])
        self.assertEqual(found['behoerden_sonst'], ['Behoerden', 'Sonstiges'])
        cats.rename(self.root, 'behoerden_sonst', 'Diverses', 'Diverses')
        cats.set_active(self.root, 'autos_sonst', False)
        found = self.paths()
        self.assertEqual(found['behoerden_sonst'], ['Behoerden', 'Diverses'])
        self.assertEqual(sum(path[0] == 'Behoerden' for path in found.values()), 2)
        self.assertIn('autos_sonst', cats.load_config(self.root)['_inaktiv'])

    def test_categories_of_the_user(self) -> None:
        cats.user_path(self.root).write_text(json.dumps({'version': 1, 'routen': {
            'u_old': {'name': 'Reisen', 'pfad': ['Finanzen', 'Reisen', '{entity}'], 'entity': 'provider'},
            'u_main': {'name': 'Verein', 'pfad': ['Verein'], 'entity': None},
            'u_bad': {'name': 'x', 'pfad': ['Finanzen', '..']}, 'u_empty': {'pfad': []}, 'u_text': {'pfad': 5}},
            'anpassungen': {'amt': {'ordner': 'Entscheide'}}}), encoding='utf-8')
        new, _ = cats.create(self.root, 'Autos', 'Waschen')
        found = self.paths()
        self.assertEqual(['/'.join(found[key]) for key in ('u_old', 'u_main', 'amt', new)],
                         ['Finanzen/Reisen', 'Verein/Allgemein', 'Behoerden/Entscheide', 'Autos/Waschen'])
        self.assertFalse({'u_bad', 'u_empty', 'u_text'} & set(found))
        self.assertEqual(cats.load_config(self.root)['routes'][new]['entity'], 'text')
        cats.rename(self.root, 'u_old', 'Ferien', 'Ferien')
        cats.rename(self.root, 'bank', None, 'Konten')
        found = self.paths()
        self.assertEqual((found['u_old'], found['bank']), (['Finanzen', 'Ferien'], ['Finanzen', 'Konten']))
        with self.assertRaisesRegex(cats.CategoryError, 'Fahrzeugkategorie'):
            cats.merge(self.root, 'u_old', new)

    def test_only_a_vehicle_category_has_a_vehicle(self) -> None:
        cfg = routing.load(self.path)
        index = {'absender': 'Muster / Bank', 'entity': 'Muster 4'}
        self.assertEqual(routing.selection({**index, 'route': 'bank'}, '', cfg), (cfg['routes']['bank'], None))
        self.assertEqual(routing.selection({**index, 'route': 'auto'}, 'Ihr Muster 4', cfg)[1], 'Muster-4')
        for entity, text in (('Muster 4', 'anderer Text'), (None, 'x'), (' ', 'x')):
            with self.subTest(entity), self.assertRaises(routing.ArchiveError):
                routing.selection({'route': 'auto', 'entity': entity}, text, cfg)
        with self.assertRaises(routing.ArchiveError):
            routing.selection({'route': None}, '', cfg)
        self.assertEqual([routing.label(cfg['routes'][k], 'Muster-4') for k in ('bank', 'auto')],
                         ['Finanzen/Bank', 'Autos/Kauf (Muster-4)'])
        self.assertIn('bank: Finanzen/Bank - Konto', routing.instructions(cfg))


if __name__ == '__main__':
    unittest.main()
