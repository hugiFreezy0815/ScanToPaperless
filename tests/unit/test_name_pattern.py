"""Tests for the patterns for the subject in file names (#9).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src' / 'scantopaperless'))
import test_sender_folders as folders  # noqa: E402 - found through the path added above

name_pattern = importlib.import_module('name_pattern')
rule_scope = importlib.import_module('rule_scope')
document_types = importlib.import_module('document_types')
names = importlib.import_module('ki_scan_names')
SENDER, STATEMENT = folders.SENDER, folders.STATEMENT
INSURER = 'Muster Versicherung'


def registry(**senders: dict[str, str]) -> Any:
    found = names.Registry.load(Path('missing.json'))
    for name, variants in senders.items():
        found.senders[name.replace('_', ' ')] = {'status': names.CONFIRMED, 'varianten': variants, 'dokumentarten': {}}
    return found


class PatternTest(unittest.TestCase):

    def test_patterns_that_cannot_be_used(self) -> None:
        for pattern in ('', '  ', '-', 'Hausrat {Monat}', 'Hausrat {Jahr', '{Jahr} {Zeitraum}', '{Jahr} {Jahr}',
                        'Hausrat 2026', 'Strom Maerz {Jahr}', 'x' * 61,
                        '/ {Jahr}', '--- {Jahr}', 'Haus\x07rat', '..\\..\\Hausrat {Jahr}'):
            with self.subTest(pattern):
                self.assertTrue(name_pattern.problem(pattern))
        for pattern in ('Hausrat', 'Hausrat {Jahr}', '{Zeitraum}', 'Strom Zähler 12 {Zeitraum}', 'Strom/Gas {Jahr}'):
            with self.subTest(pattern):
                self.assertEqual(name_pattern.problem(pattern), '')

    def test_proposed_pattern(self) -> None:
        for subject, pattern in (('Kreditkarte März 2026', 'Kreditkarte {Zeitraum}'),
                                 ('Hausrat 2026', 'Hausrat {Jahr}'),
                                 ('Hausrat Nr. 4711/2', 'Hausrat Nr.'), ('Hausrat', 'Hausrat'),
                                 ('Hausrat (Police 12) 2026', 'Hausrat {Jahr}'), ('Maerz 2026', '{Zeitraum}')):
            with self.subTest(subject):
                self.assertEqual(name_pattern.suggest(subject), pattern)

    def test_example_for_the_confirmation(self) -> None:
        for pattern, subject, text in (('Hausrat {Jahr}', 'Praemie 2025', 'Hausrat 2025'),
                                       ('Strom {Zeitraum}', 'Strom Maerz 2026', 'Strom März 2026'),
                                       ('Strom {Zeitraum}', 'Strom', 'Strom Januar 2026'), ('Hausrat', 'x', 'Hausrat')):
            with self.subTest(pattern, subject=subject):
                self.assertEqual(name_pattern.example(pattern, subject), text)


class FindTest(unittest.TestCase):

    def find(self, subject: str, text: str, *patterns: str, **options: Any) -> dict[str, Any]:
        stored = {f'r{n}': {'art': name_pattern.KIND, 'aussteller': INSURER, 'dokumentart': 'Rechnung', 'muster': p}
                  for n, p in enumerate(patterns)}
        index = {'absender': options.get('sender', INSURER), 'dokumentart': options.get('kind', 'Rechnung'),
                 'betreff': subject}
        scope = rule_scope.Scope(options.get('registry', registry()), options.get('types'))
        return name_pattern.find(stored, index, [text], scope) or {'status': ''}

    def test_different_wording_gives_the_same_subject(self) -> None:
        text = 'Muster Versicherung\nHausratversicherung\nRechnung 2026'
        for subject in ('Hausrat 2026', 'Hausratversicherung Jahresprämie 2026', 'Rechnung 2026',
                        'Jahresrechnung für 2026', 'Rechnung Muster Versicherung 2026'):
            with self.subTest(subject):
                found = self.find(subject, text, 'Hausrat {Jahr}')
                self.assertEqual((found['status'], found.get('betreff')), ('angewendet', 'Hausrat 2026'))

    def test_another_subject_never_gets_the_pattern(self) -> None:
        for text, status in (('Autoversicherung 2026', ''), ('Autoversicherung 2026, auch Hausrat bei uns', 'zweifel')):
            with self.subTest(text):
                self.assertEqual(self.find('Autoversicherung 2026', text, 'Hausrat {Jahr}')['status'], status)
        found = self.find('Kontoauszug Sparkonto', 'Sparkonto', '{Zeitraum}')
        self.assertEqual(found['status'], 'zweifel')
        self.assertIn('Sparkonto', found['text'])

    def test_words_inside_a_longer_word(self) -> None:
        for subject, pattern, status in (('Grundsteuer 2026', 'Steuer {Jahr}', ''), ('Automat 2026', 'Auto {Jahr}', ''),
                                         ('Kreditkarte 2026', 'Kredit {Jahr}', ''),
                                         ('Motorrad 2026', 'Motor {Jahr}', ''),
                                         ('Haftpflichtpolice 2026', 'Haftpflicht {Jahr}', 'angewendet'),
                                         ('Steuererklärung 2026', 'Steuer {Jahr}', 'angewendet')):
            with self.subTest(subject):
                self.assertEqual(self.find(subject, subject, pattern)['status'], status)

    def test_subject_that_says_more_than_the_pattern(self) -> None:
        for subject, word in (('Hausrat und Autoversicherung 2026', 'autoversicherung'),
                              ('Hausrat Storno 2026', 'storno')):
            with self.subTest(subject):
                found = self.find(subject, subject, 'Hausrat {Jahr}')
                self.assertEqual(found['status'], 'zweifel')
                self.assertIn(f'"{word}"', found['text'])

    def test_document_that_names_another_product(self) -> None:
        for text, status in (('Autoversicherung\nUnser Tipp: Hausrat', 'zweifel'),
                             ('Hausrat\nIhre Kreditkarte', 'zweifel'), ('Hausrat\nBankkonto', 'angewendet'),
                             ('Hausratversicherung\nVersicherung', 'angewendet')):
            with self.subTest(text):
                self.assertEqual(self.find('Rechnung 2026', f'{text}\n2026', 'Hausrat {Jahr}')['status'], status)
        self.assertEqual(self.find('Hausrat 2026', 'Hausrat 2026\nAutoversicherung', 'Hausrat {Jahr}')['status'],
                         'angewendet')

    def test_two_patterns(self) -> None:
        text = 'Hausrat Haftpflicht Nachtrag 2026'
        self.assertEqual(self.find('Haftpflicht 2026', text, 'Hausrat {Jahr}', 'Haftpflicht {Jahr}')['betreff'],
                         'Haftpflicht 2026')
        found = self.find('Hausrat Nachtrag 2026', text, 'Hausrat {Jahr}', 'Hausrat Nachtrag {Jahr}')
        self.assertEqual(found['betreff'], 'Hausrat Nachtrag 2026')
        found = self.find('Hausrat und Haftpflicht 2026', text, 'Hausrat {Jahr}', 'Haftpflicht {Jahr}')
        self.assertEqual(found['status'], 'zweifel')
        self.assertIn('"Hausrat {Jahr}", "Haftpflicht {Jahr}"', found['text'])

    def test_month_and_year_come_from_the_document(self) -> None:
        for subject, text, pattern, result in (
                ('Strom', 'Strom\nZeitraum: März 2026', 'Strom {Zeitraum}', 'Strom März 2026'),
                ('Strom Maerz 2026', 'Strom\nIhr Verbrauch im März 2026', 'Strom {Zeitraum}', 'Strom März 2026'),
                ('Strom', 'Strom\nZeitraum: März 2026', 'Strom {Jahr}', 'Strom 2026'),
                ('Strom 2026', 'Strom ohne Jahr', 'Strom {Jahr}', None),
                ('Strom März 2026', 'Strom ohne Monat', 'Strom {Zeitraum}', None),
                ('Strom', 'Strom\nZeitraum: März 2026\nZeitraum: April 2026', 'Strom {Zeitraum}', None),
                ('Strom 2025 2026', 'Strom 2025 2026', 'Strom {Jahr}', None),
                ('Strom', 'Strom vom 3. März 2026', 'Strom {Zeitraum}', None),
                ('Strom', 'Rechnung Strom für März 2026', 'Strom {Zeitraum}', 'Strom März 2026'),
                ('Strom', 'Rechnung Strom März 2026\nRechnung Strom April 2026', 'Strom {Zeitraum}', None),
                ('Strom', 'Rechnung Strom zahlbar im März 2026', 'Strom {Zeitraum}', None),
                ('Strom', 'Wir melden uns im März 2026\nStrom', 'Strom {Zeitraum}', None),
                ('Strom', 'Strom März 2026', 'Strom {Zeitraum}', None),
                ('Strom', 'Strom', 'Strom', 'Strom')):
            with self.subTest(subject, text=text, pattern=pattern):
                found = self.find(subject, text, pattern)
                self.assertEqual((found['status'], found.get('betreff')),
                                 ('angewendet', result) if result else ('zweifel', None))

    def test_only_for_the_same_sender_and_type(self) -> None:
        types = document_types.DocumentTypes(document_types.starter())
        types.rename('Rechnung', 'Faktura')
        renamed = registry(Neue_Versicherung={INSURER: names.CONFIRMED})
        for options, status in (({}, 'angewendet'), ({'sender': 'Muster Bank'}, ''), ({'kind': 'Mahnung'}, ''),
                                ({'sender': 'Neue Versicherung', 'registry': renamed}, 'angewendet'),
                                ({'kind': 'Faktura', 'types': types}, 'angewendet'),
                                ({'kind': 'Mahnung', 'types': types}, '')):
            with self.subTest(**{k: str(v) for k, v in options.items()}):
                self.assertEqual(self.find('Hausrat', 'Hausrat', 'Hausrat', **options)['status'], status)


class PipelineCase(folders.Pipeline):

    def statement(self, month: str = 'Maerz', subject: str = 'Kontoauszug Girokonto Maerz 2026', *extra: str) -> Path:
        """A statement in review or filed; `subject` is what the AI reads in it."""
        day, number = {'Maerz': ('31', '03'), 'April': ('30', '04'), 'Mai': ('31', '05')}[month]
        page = [line.replace('31. Maerz', f'{day}. {month}').replace('Maerz', month) for line in STATEMENT['pages'][0]]
        return self.process({**STATEMENT, 'pages': [[*page, *extra]]}, date=f'2026-{number}-{day}', subject=subject)

    def finish(self, pattern: str = '', **changes: str) -> tuple[Path, str]:
        [item] = self.actions.review_documents(self.root)
        values = {**item['werte'], **{k: item['kategorie'][k] for k in ('route', 'entity')}, 'dateiname': '', **changes}
        return self.actions.finalize_review(self.root, item, values, *self.options, muster=pattern)

    def learn(self, pattern: str = 'Giro {Zeitraum}') -> tuple[Path, str]:
        """The first document of a new sender, filed by the user together with a pattern."""
        self.process({**STATEMENT, 'setup': {}})
        return self.finish(pattern, betreff='Girokonto Maerz 2026')

    def rules(self) -> list[tuple[str, bool]]:
        stored = importlib.import_module('ki_scan_learning').load(self.root)['regeln'].values()
        return sorted((r['muster'], r['aktiv']) for r in stored if r['art'] == name_pattern.KIND)

    def trace(self, pdf: Path) -> list[dict[str, Any]]:
        history = importlib.import_module('history')
        return history.trace(self.root, history.document_id(self.scan.read_xmp(pdf)))


class PipelineTest(PipelineCase):

    def test_next_documents_follow_the_confirmed_pattern(self) -> None:
        first, _ = self.learn('Girokonto {Zeitraum}')
        self.assertIn('Girokonto-Maerz-2026', first.name)
        for month, subject in (('April', 'Auszug Girokonto zum 30.04.2026'), ('Mai', 'Kontoauszug Mai 2026')):
            with self.subTest(month):
                pdf = self.statement(month, subject)
                self.assertEqual(pdf.parent, self.documents / SENDER)
                self.assertTrue(pdf.stem.endswith(f'_Kontoauszug-Girokonto-{month}-2026'), pdf.name)
        [run] = self.trace(pdf)
        value = next(v for v in run['values'] if v['field'] == 'subject')
        self.assertEqual((value['method'], value['recognised'], value['value']),
                         ('rule', 'Kontoauszug Mai 2026', 'Girokonto Mai 2026'))
        self.assertTrue(value['rule'].startswith('r_'))

    def test_document_that_may_be_about_something_else_goes_to_review(self) -> None:
        self.learn('Girokonto {Zeitraum}')
        pdf = self.statement('April', 'Kontoauszug Sparkonto April 2026', 'Sparkonto')
        [item] = self.actions.review_documents(self.root)
        self.assertEqual((pdf.parent.name, item['grund_code']), ('02_Pruefen', 'NAMENSMUSTER_PRUEFEN'))
        self.assertIn('Girokonto {Zeitraum}', item['grund'])
        value = next(v for v in self.trace(pdf)[0]['values'] if v['field'] == 'subject')
        self.assertEqual(value['status'], 'conflicting')
        filed, _ = self.finish()        # the decision of the user comes first and changes no rule
        self.assertIn('Sparkonto', filed.name)
        self.assertEqual(self.rules(), [('Girokonto {Zeitraum}', True)])
        self.assertIn('Girokonto', self.statement('Mai', 'Kontoauszug Mai 2026').name)

    def test_without_a_pattern_nothing_is_remembered(self) -> None:
        self.learn('')
        self.assertEqual(self.rules(), [])
        self.assertNotIn('Girokonto', self.statement('April', 'Kontoauszug April 2026').name)

    def test_undoing_the_review_takes_the_pattern_back(self) -> None:
        _, correction = self.learn('Girokonto {Zeitraum}')
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(self.rules(), [])

    def test_pattern_with_the_same_words_replaces_the_old_one(self) -> None:
        self.learn('Girokonto {Zeitraum}')
        types = document_types.read(self.root)
        types.data['enabled'] = True
        types.rename('Kontoauszug', 'Bankauszug')
        document_types.save(self.root, types, 'test')
        for kind, pattern in (('Kontoauszug', 'Girokonto {Jahr}'), ('Bankauszug', 'Girokonto')):
            with self.base.CorrectionJournal(self.root).transaction('test', 'test') as tx:
                name_pattern.create(tx, SENDER, kind, pattern)
            with self.subTest(kind):
                self.assertEqual([muster for muster, active in self.rules() if active], [pattern])

    def test_earlier_build_can_read_the_rule(self) -> None:
        self.learn('Girokonto {Zeitraum}')
        [rule] = importlib.import_module('ki_scan_learning').load(self.root)['regeln'].values()
        self.assertEqual(rule['route'], '')         # its list of rules needs this field

    def test_document_analysed_again_follows_the_pattern(self) -> None:
        pdf, _ = self.learn('Girokonto {Zeitraum}')
        self.reanalysis.request(self.root, [self.archive.rel_of(self.root, pdf)], schutz=False)
        answer = {**STATEMENT['model'], 'subject': 'Kontoauszug Maerz 2026'}
        self.scan.reanalyse_pending(self.root, folders.reference_run.simulated_model(self.mods, answer))
        [request] = self.reanalysis.records(self.root)
        self.assertEqual(request['neu']['betreff'], 'Girokonto März 2026')

    def test_unusable_pattern_files_nothing(self) -> None:
        with self.assertRaisesRegex(ValueError, 'Erlaubt'):
            self.learn('Giro {Monat}')
        self.assertEqual([p.parent.name for p in self.pdfs()], ['02_Pruefen'])
        self.assertEqual(self.rules(), [])

    def test_revoked_pattern_no_longer_applies(self) -> None:
        first, _ = self.learn('Girokonto {Zeitraum}')
        learning = importlib.import_module('ki_scan_learning')
        [rid] = learning.load(self.root)['regeln']
        learning.revoke_rule(self.root, rid)
        pdf = self.statement('April', 'Kontoauszug April 2026')
        self.assertNotIn('Girokonto', pdf.name)
        self.assertTrue(first.exists())

    def test_rule_is_recorded_only_for_the_subject(self) -> None:
        first, _ = self.learn('Girokonto {Zeitraum}')
        scopes = {v['field']: v['scope'] for v in self.trace(first)[-1]['values']}
        self.assertEqual((scopes['subject'], scopes['sender']), ('rule', 'document'))

    def test_month_in_front_is_not_repeated(self) -> None:
        types = document_types.read(self.root)
        types.data['enabled'] = True
        types.put('Kontoauszug', period='add_to_subject', period_in_front=True)
        document_types.save(self.root, types, 'test')
        self.learn('Girokonto {Zeitraum}')
        pdf = self.statement('April', 'Kontoauszug April 2026', 'Zeitraum: April 2026')
        self.assertEqual(pdf.stem, '2026-04_Musterkasse-Beispielstadt_Kontoauszug-Girokonto')


class WindowTest(PipelineCase):

    def setUp(self) -> None:
        super().setUp()
        try:
            self.dialogs = importlib.import_module('name_pattern_gui')
            self.archive_gui = importlib.import_module('ki_scan_gui_archive')
        except ImportError as exc:
            self.skipTest(f'no window library: {exc}')

    def test_changed_pattern_replaces_the_old_one(self) -> None:
        self.learn('Girokonto {Zeitraum}')
        learning, dialogs = importlib.import_module('ki_scan_learning'), self.dialogs
        rule_dialogs = importlib.import_module('rule_dialogs')
        window = dialogs.NamePatternDialogs()
        window.ROOT = self.root
        [(rid, rule)] = learning.load(self.root)['regeln'].items()
        for answers, confirmed, stored in (([None], True, [('Girokonto {Zeitraum}', True)]),
                                           (['Giro {Zeitraum}'], False, [('Girokonto {Zeitraum}', True)]),
                                           (['Giro {x}', 'Giro {Zeitraum}'], True,
                                            [('Giro {Zeitraum}', True), ('Girokonto {Zeitraum}', False)])):
            with self.subTest(answers, confirmed=confirmed), \
                    patch.object(dialogs.simpledialog, 'askstring', side_effect=answers), \
                    patch.object(rule_dialogs.messagebox, 'askyesno', return_value=confirmed):
                window.change_pattern(rid, rule)
                self.assertEqual(self.rules(), stored)
        with patch.object(dialogs.simpledialog, 'askstring', return_value='Anders'), \
                patch.object(rule_dialogs.messagebox, 'askyesno', return_value=True), \
                self.assertRaisesRegex(ValueError, 'gilt nicht mehr'):
            window.change_pattern(rid, rule)

    def test_confirmation_shows_scope_and_example(self) -> None:
        self.process({**STATEMENT, 'setup': {}})
        dialogs, rule_dialogs = self.dialogs, importlib.import_module('rule_dialogs')
        window = dialogs.NamePatternDialogs()
        window.ROOT = self.root
        [window.current] = self.actions.review_documents(self.root)
        window.config_data, window.settings = self.options
        values = {**window.current['werte'], 'route': '', 'entity': '', 'dateiname': 'x'}
        with patch.object(dialogs.simpledialog, 'askstring', return_value='Giro {Jahr}'), \
                patch.object(rule_dialogs.messagebox, 'askyesno', return_value=True) as ask:
            self.assertEqual(window.confirm_review_pattern(values), 'Giro {Jahr}')
        text = ask.call_args.args[1]
        for part in (SENDER, 'Kontoauszug', 'Giro {Jahr}', '_Kontoauszug-Giro-2026.pdf', 'nur fuer kuenftige'):
            self.assertIn(part, text)
        with patch.object(dialogs.simpledialog, 'askstring', return_value=None):
            self.assertIsNone(window.confirm_review_pattern(values))

    def test_list_of_rules_shows_the_pattern(self) -> None:
        self.learn('Girokonto {Zeitraum}')
        window = Mock(ROOT=self.root, config_data=self.options[0])
        window.rule_tree.get_children.return_value = ()
        self.archive_gui.K15Mixin.load_rules(window)
        shown = window.rule_tree.insert.call_args.kwargs['values']
        self.assertEqual(shown[:5], ('Namensmuster', SENDER, 'Kontoauszug', 'Girokonto {Zeitraum}', 'ja'))
        window.rule_tree.selection.return_value = window.rule_tree.insert.call_args.kwargs['iid'],
        self.archive_gui.K15Mixin.rule_change(window)
        self.assertEqual(window.change_pattern.call_args.args[1]['muster'], 'Girokonto {Zeitraum}')


if __name__ == '__main__':
    unittest.main()
