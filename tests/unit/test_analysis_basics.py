"""Tests of the AI basics that moved from the V4.6 analysis modules (refactoring step 3b, items 4 and 5).

They replace the self-tests of ki_scan_identity_v46_r26 and ki_scan_text_v46 for the parts V4.8 uses.
No AI service is contacted.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import jsonschema

REPOSITORY = Path(__file__).resolve().parents[2]
_isolation = tempfile.TemporaryDirectory()
unittest.addModuleCleanup(_isolation.cleanup)
sys.path.insert(0, str(REPOSITORY / 'src' / 'scantopaperless'))
# The product reads its root folder on import. It must never find a real installation here.
with patch.dict(os.environ, KI_SCAN_ROOT=_isolation.name):
    core = importlib.import_module('ki_scan_core')
basics = importlib.import_module('analysis_basics')

ANSWER = {'absender': 'Muster AG', 'sender_ref': 'P1', 'dokumentart': 'Monatsrechnung', 'betreff': 'Strom November',
          'subject_ref': 'P1'}
SOURCE = {'P1': 'Rechnung Strom', 'P2': 'Muster\nAG, Bern'}


class PromptTest(unittest.TestCase):

    def test_prompts_are_unchanged(self) -> None:
        """Update a hash only together with a comparison of the results with the real models."""
        for name, prompt, expected in (('BASE', basics.BASE, 'f367985503f589bc'),
                                       ('RULES', core.RULES, 'ed244f80d43a97d3'),
                                       ('DATE_RULES', core.DATE_RULES, 'dbc4d75fc2006834')):
            with self.subTest(name):
                self.assertEqual(hashlib.sha256(prompt.encode()).hexdigest()[:16], expected)


class EvidenceTest(unittest.TestCase):

    def test_case_white_space_and_soft_hyphens_do_not_matter(self) -> None:
        self.assertTrue(basics.evidence('Muster AG', 'MUSTER\n  A\u00adG'))
        self.assertFalse(basics.evidence('Fremd AG', 'Muster AG'))
        self.assertFalse(basics.evidence('  ', 'Muster AG'))

    def test_contains_needs_whole_words(self) -> None:
        self.assertTrue(basics.contains('Muster', 'Firma Muster, Bern'))
        self.assertFalse(basics.contains('Muster', 'Mustermann'))

    def test_groups_cover_every_page_within_the_limit(self) -> None:
        pages = ['kurz', ' ', 'wort ' * 3000]
        chunks = basics.groups(pages)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(sum(map(len, chunk.values())) <= basics.GROUP_LIMIT for chunk in chunks))
        blocks = {key: text for chunk in chunks for key, text in chunk.items()}
        self.assertEqual({key.split(':')[0] for key in blocks}, {'P1', 'P3'})
        for key, text in blocks.items():
            page, span = key[1:].split(':')
            start, end = map(int, span.split('-'))
            self.assertEqual(pages[int(page) - 1][start - 1:end], text)


class WindowsTest(unittest.TestCase):
    """The excerpts decide what the models see and are named by position in their answers."""

    def test_limits_are_unchanged(self) -> None:
        """Update a limit only together with a comparison of the results with the real models."""
        self.assertEqual((basics.WINDOW_LIMIT, basics.WINDOW_OVERLAP, basics.GROUP_LIMIT), (3200, 350, 6900))

    def test_page_is_covered_with_overlap(self) -> None:
        for text in ('short', 'x' * 7622, 'abc def\n' * 2500, 'y' * basics.WINDOW_LIMIT):
            spans = list(basics.windows(text))
            self.assertEqual((spans[0][0], spans[-1][1]), (0, len(text)))
            self.assertTrue(all(end - start <= basics.WINDOW_LIMIT for start, end in spans))
            self.assertTrue(all(a[1] - b[0] == basics.WINDOW_OVERLAP for a, b in zip(spans, spans[1:], strict=False)))

    def test_cut_prefers_a_line_break_then_a_space(self) -> None:
        line_break = 'x' * 2500 + '\n' + 'x' * 300 + ' ' + 'x' * 2000
        space = 'x' * 2800 + ' ' + 'x' * 2000
        too_early = 'x' * 1000 + '\n' + 'x' * 4000
        for text, cut in ((line_break, 2501), (space, 2801), (too_early, basics.WINDOW_LIMIT)):
            self.assertEqual(next(iter(basics.windows(text))), (0, cut))

    def test_empty_page_gives_nothing(self) -> None:
        self.assertEqual([list(basics.windows(t)) for t in ('', ' \n ')], [[], []])


class ProposalTest(unittest.TestCase):
    """An answer of the model counts only where the document supports it."""

    def test_wrong_block_of_the_issuer_is_corrected(self) -> None:
        self.assertEqual(core.checked_proposal(ANSWER, SOURCE), {**ANSWER, 'sender_ref': 'P2'})

    def test_invented_issuer_is_dropped(self) -> None:
        self.assertNotIn('absender', core.checked_proposal({**ANSWER, 'absender': 'Erfunden AG'}, SOURCE))

    def test_general_subject_or_unknown_block_is_dropped(self) -> None:
        for change in ({'betreff': 'Rechnung'}, {'dokumentart': 'Dokument'}, {'subject_ref': 'P9'}):
            with self.subTest(change):
                self.assertNotIn('betreff', core.checked_proposal({**ANSWER, **change}, SOURCE))

    def test_missing_subject_that_the_name_does_not_need(self) -> None:
        answer = {**ANSWER, 'dokumentart': 'Lohnabrechnung', 'betreff': ''}
        self.assertEqual(core.checked_proposal(answer, SOURCE, subject_needed=False)['betreff'], 'Lohnabrechnung')
        self.assertNotIn('betreff', core.checked_proposal({**answer, 'dokumentart': ''}, SOURCE, subject_needed=False))
        general = core.checked_proposal({**answer, 'betreff': 'Dokument'}, SOURCE, subject_needed=False)
        self.assertEqual(general['betreff'], 'Lohnabrechnung')

    def test_missing_block_of_a_subject_that_the_name_does_not_need(self) -> None:
        answer = {**ANSWER, 'dokumentart': 'Lohnabrechnung', 'betreff': '', 'subject_ref': ''}
        source = {**SOURCE, 'P3': 'LOHNABRECHNUNG Maerz'}
        self.assertEqual(core.checked_proposal(answer, source, subject_needed=False)['subject_ref'], 'P3')
        self.assertNotIn('betreff', core.checked_proposal(answer, SOURCE, subject_needed=False))
        wrong = {**answer, 'subject_ref': 'P9'}
        self.assertNotIn('betreff', core.checked_proposal(wrong, source, subject_needed=False))
        self.assertNotIn('betreff', core.checked_proposal({**answer, 'betreff': 'Lohn Maerz'}, source))

    def test_type_alone_does_not_compete_with_a_subject(self) -> None:
        entries = [
            {'name': 'Lohnabrechnung', 'synonyms': ['Payslip'], 'period': 'replace_subject', 'active': True},
            {'name': 'Rechnung', 'synonyms': [], 'period': 'none', 'active': True}]
        types = importlib.import_module('document_types').DocumentTypes(
            {'version': 1, 'revision': 1, 'enabled': True, 'types': entries})
        full, alone, other, bill, bill_alone = (
            {'dokumentart': kind, 'betreff': subject} for kind, subject in (
                ('Lohnabrechnung', 'Lohn Maerz'), ('Payslip', 'Payslip'), ('Lohnabrechnung', 'Lohn April'),
                ('Rechnung', 'Strom'), ('Rechnung', 'Rechnung')))
        for subjects, expected in (([full, alone], [full]), ([alone, full, other], [full, other]), ([alone], [alone]),
                                   ([bill, alone], [bill, alone]), ([bill, bill_alone], [bill, bill_alone])):
            with self.subTest(subjects):
                self.assertEqual(core.without_stand_ins(subjects, types, ['Zeitraum Maerz 2026']), expected)
        self.assertEqual(core.without_stand_ins([full, alone], types, ['Bern']), [full, alone])

        asked = []

        def answer(_call: object, _model: str, prompt: str, blocks: dict, *_rest: object) -> dict:
            asked.append(prompt)
            if 'Phase ERKENNUNG' not in prompt:
                raise InterruptedError
            return {'absender': 'Muster AG', 'sender_ref': '', **(full if len(asked) == 1 else alone),
                    'subject_ref': next(iter(blocks))}
        pages = ['Muster AG\nZeitraum Maerz 2026\n' + 'Posten 100.00 Franken\n' * 1000]
        with patch.object(core.base, 'invoke', side_effect=answer), self.assertRaises(InterruptedError):
            core.identity_pass(pages, core.SMALL, None, lambda **_details: None, types=types)
        self.assertGreater(len(asked), 2)
        self.assertIn('Phase GEGENPRUEFUNG', asked[-1])     # not asked to choose between the two


class OriginalDateTest(unittest.TestCase):

    def original(self, page: str, precision: str) -> str:
        [option] = [o for o in core.calendar_options([page]) if o['precision'] == precision]
        index = {'datum': option['value'], 'precision': precision, 'date_page': 1, 'date_context': option['context']}
        return core.original_date_text([page], index)

    def test_original_spelling_is_returned(self) -> None:
        for page, precision, expected in (('Bern, 5. MÄRZ 2026', 'day', '5. MÄRZ 2026'),
                                          ('Bern, im Dezember 2026', 'month', 'Dezember 2026'),
                                          ('Ausgabe 2026 Bern', 'year', '2026')):
            with self.subTest(precision):
                self.assertEqual(self.original(page, precision), expected)

    def test_date_that_does_not_match_the_page_stays_empty(self) -> None:
        index = {'datum': '2026-03-05', 'precision': 'day', 'date_page': 1, 'date_context': 'andere stelle'}
        self.assertEqual(core.original_date_text(['Bern, 5. März 2026'], index), '')
        self.assertEqual(core.original_date_text([], index), '')


class InvokeTest(unittest.TestCase):

    SCHEMA = basics.obj(verdict=basics.string(20, ['yes', 'no']))

    def ask(self, payload: object, answer: dict) -> list[tuple]:
        calls: list[tuple] = []

        def call(*request: object) -> dict:
            calls.append(request)
            return answer

        self.assertEqual(basics.invoke(call, 'model', 'prompt', payload, self.SCHEMA), answer)
        return calls

    def test_request_is_compact_json(self) -> None:
        self.assertEqual(self.ask({'text': 'Zürich'}, {'verdict': 'yes'}),
                         [('model', 'prompt', '{"text":"Zürich"}', self.SCHEMA)])

    def test_too_long_input_is_refused_before_the_call(self) -> None:
        with self.assertRaisesRegex(basics.Review, 'budget'):
            basics.invoke(self.fail, 'model', 'prompt', 'x' * basics.MAX_PAYLOAD, self.SCHEMA)

    def test_answer_outside_the_schema_is_refused(self) -> None:
        for answer in ({'verdict': 'maybe'}, {}, {'verdict': 'yes', 'extra': 1}):
            with self.subTest(answer), self.assertRaises(jsonschema.ValidationError):
                self.ask({}, answer)


class LocalModelTest(unittest.TestCase):
    """Loading and unloading; the service is replaced by a list of loaded models."""

    def connect(self, *loaded: str, stuck: bool = False) -> tuple[basics.LocalModel, list[str]]:
        models = list(loaded)
        connection = basics.LocalModel()

        def answer(request: object, timeout: int) -> io.BytesIO:  # noqa: ARG001 - signature of OpenerDirector.open
            self.assertTrue(request.full_url.startswith('http://127.0.0.1:11434/api/'))
            if request.data and not stuck:
                models.remove(json.loads(request.data)['model'])
            return io.BytesIO(json.dumps({'models': [{'name': name} for name in models]}).encode())

        connection.opener = SimpleNamespace(open=answer)
        return connection, models

    def test_other_project_model_is_unloaded(self) -> None:
        connection, models = self.connect(basics.SMALL)
        connection.switch(basics.LARGE)
        self.assertEqual((connection.active, models), (basics.LARGE, []))

    def test_foreign_model_is_never_unloaded(self) -> None:
        connection, models = self.connect(basics.SMALL, 'other')
        with self.assertRaisesRegex(basics.Review, 'Unrelated model'):
            connection.switch(basics.LARGE)
        self.assertEqual((connection.active, models), (None, [basics.SMALL, 'other']))

    def test_failed_unload_is_noticed(self) -> None:
        connection, _ = self.connect(basics.SMALL, stuck=True)
        with self.assertRaisesRegex(basics.Review, 'not confirmed'):
            connection.switch(basics.LARGE)

    def test_close_unloads_only_the_active_model(self) -> None:
        connection, models = self.connect(basics.LARGE)
        connection.close()
        self.assertEqual(models, [basics.LARGE])
        connection.switch(basics.LARGE)
        connection.close()
        self.assertEqual((connection.active, models), (None, []))


if __name__ == '__main__':
    unittest.main()
