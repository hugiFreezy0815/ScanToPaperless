"""Tests for files that cannot be read: they go to review unchanged and never stop the other scans (#4, #14).

The real pipeline and the real watcher loop run in a temporary folder; the AI is simulated.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pymupdf

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402
import risky_pdf  # noqa: E402

CASE = case_files.load('R24_*')[0]
KINDS = {'PDF_VERSCHLUESSELT': {'encrypt': 'user'}, 'KEIN_PDF': {'not_a_pdf': True},
         'PDF_BESCHAEDIGT': {'truncate': 0.6}}


class PipelineTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan, cls.base = cls.mods['scan'], cls.mods['base']

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.inbox = self.root / '00_Eingang'
        self.inbox.mkdir()
        self.review = self.root / '02_Pruefen'
        reference_run._prepare(self.mods, self.root, CASE)
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.model = reference_run.simulated_model(self.mods, CASE['model'])

    def scanned(self, name: str = 'a.pdf', **variant: object) -> Path:
        path = self.inbox / name
        reference_run.write_pdf(path, CASE['pages'])
        risky_pdf.apply(path, variant)
        return path

    def reviews(self) -> list[dict[str, object]]:
        """Review files, each checked to belong to an existing PDF."""
        records = [json.loads(p.read_text(encoding='utf-8')) for p in self.review.glob('*' + self.base.REVIEW_SUFFIX)]
        self.assertEqual({r['file'] for r in records}, {p.name for p in self.review.glob('*.pdf')})
        return records

    def open_batches(self) -> list[Path]:
        return self.base.open_batches(self.root)

    def test_goes_to_review_unchanged_with_the_reason(self) -> None:
        actions = importlib.import_module('ki_scan_actions')
        for code, variant in KINDS.items():
            with self.subTest(code):
                path = self.scanned(**variant)
                content = path.read_bytes()
                self.assertTrue(self.scan.process(path, self.root, self.model))
                self.assertFalse(path.exists())
                [record] = [r for r in self.reviews() if r['grund_code'] == code]
                self.assertEqual((self.review / record['file']).read_bytes(), content)
                shown = next(r for r in actions.review_documents(self.root) if r['pdf'].name == record['file'])
                self.assertEqual(shown['grund'], record['grund'])
        self.assertEqual(self.open_batches(), [])

    def test_only_separator_sheets(self) -> None:
        with patch.object(self.scan, 'is_marker', return_value=True):
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        self.assertEqual([r['grund_code'] for r in self.reviews()], ['PDF_OHNE_SEITEN'])

    def test_same_file_again_makes_no_second_review(self) -> None:
        for _ in range(2):
            self.assertTrue(self.scan.process(self.scanned(not_a_pdf=True), self.root, self.model))
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_interrupted_after_publishing_is_completed_without_a_copy(self) -> None:
        for step in ('nach_ablage', 'vor_pruefdatei', 'vor_abschluss'):
            with self.subTest(step):
                path = self.scanned(not_a_pdf=True)
                path.write_bytes(risky_pdf.NOT_A_PDF + step.encode())
                before = len(self.reviews())
                with patch.object(self.scan, 'FAULT', step), self.assertRaisesRegex(RuntimeError, 'Fehlertest'):
                    self.scan.process(path, self.root, self.model)
                [journal] = self.open_batches()
                self.assertTrue(self.scan.process(None, self.root, self.model, resume_journal=journal))
                self.assertEqual(len(self.reviews()), before + 1)
                self.assertEqual({r['grund_code'] for r in self.reviews()}, {'KEIN_PDF'})
                self.assertFalse(path.exists())
                self.assertEqual(self.open_batches(), [])

    def test_fault_of_the_computer_stops_as_before(self) -> None:
        """A full disk is not the fault of the file: it stays in the inbox."""
        for fault in (OSError('disk full'), pymupdf.mupdf.FzErrorSystem('cannot write')):
            with self.subTest(type(fault)), patch.object(self.scan, 'split', side_effect=fault):
                path = self.scanned()
                self.assertFalse(self.scan.process(path, self.root, self.model))
                self.assertTrue(path.exists())
                self.assertEqual(self.reviews(), [])

    def test_unreadable_file_cannot_be_filed_and_stays_unchanged(self) -> None:
        actions = importlib.import_module('ki_scan_actions')
        self.scan.process(self.scanned(encrypt='user'), self.root, self.model)
        [item] = actions.review_documents(self.root)
        content = item['pdf'].read_bytes()
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        values = {'absender': 'Mustertel AG', 'dokumentart': 'Rechnung', 'betreff': 'Januar', 'datum': '2026-02-01',
                  'route': 'wohnen_telekom'}
        with self.assertRaises(Exception):  # noqa: B017 - PyMuPDF raises different types; the state below counts
            actions.finalize_review(self.root, item, values, config, settings)
        self.assertEqual(item['pdf'].read_bytes(), content)
        self.assertEqual(list(self.mods['k22'].ablage(self.root).rglob('*.pdf')), [])

    def test_watcher_continues_with_the_other_scans(self) -> None:
        with patch.dict(sys.modules, {} if os.name == 'nt' else {'msvcrt': types.ModuleType('msvcrt')}):
            control = importlib.import_module('ki_scan_control')
        program = self.root / 'Programm'
        rounds = []

        def wait(_seconds: float) -> None:
            """Between two rounds of the watcher: a second scan arrives after the first batch; then stop."""
            rounds.append(len(self.reviews()))
            if len(rounds) == 5:      # noqa: PLR2004 - the first batch is done
                self.scanned('later.pdf')
            if len(rounds) > 10:      # noqa: PLR2004 - enough rounds for the second one
                control.STOP.touch()

        clock = iter(range(0, 10_000_000, 1000))
        with (patch.multiple(control, ROOT=self.root, STOP=program / 'stop.request', PENDING=program / 'pending.json',
                             ollama_ready=lambda: True, closed_for_writing=lambda _path: True,
                             time=SimpleNamespace(monotonic=lambda: next(clock), sleep=wait))):
            self.scanned('broken.pdf', truncate=0.6)
            control.watch(self.model)
            self.assertFalse(control.PENDING.exists())
        self.assertEqual([r['grund_code'] for r in self.reviews()], ['PDF_BESCHAEDIGT'])
        self.assertEqual(len(list(self.mods['k22'].ablage(self.root).rglob('*.pdf'))), 1)
        self.assertEqual(list(self.inbox.iterdir()), [])

    def test_group_files_the_readable_documents(self) -> None:
        files = [self.scanned('1.pdf', truncate=0.6), self.scanned('2.pdf'), self.scanned('3.pdf', encrypt='user')]
        self.assertTrue(self.scan.process_group(files, self.root, self.model))
        self.assertEqual({r['grund_code'] for r in self.reviews()}, {'PDF_BESCHAEDIGT', 'PDF_VERSCHLUESSELT'})
        self.assertEqual(len(list(self.mods['k22'].ablage(self.root).rglob('*.pdf'))), 1)

    def test_reasons_are_known_everywhere(self) -> None:
        diagnose = importlib.import_module('ki_scan_diagnose')
        self.assertLessEqual(self.scan.UNREADABLE.keys(), diagnose.STATUS)
        self.assertLessEqual({self.scan.REASON_CODES[s] for s in self.scan.UNREADABLE}, diagnose.CODES)

    def test_preview_never_keeps_the_previous_document(self) -> None:
        try:
            gui = importlib.import_module('ki_scan_gui')
        except ImportError as exc:
            self.skipTest(f'no graphical interface here: {exc}')
        for variant in KINDS.values():
            preview = SimpleNamespace(canvas=MagicMock(), label=MagicMock(), image='previous')
            gui.PagePreview.show(preview, self.scanned(**variant))
            self.assertIsNone(preview.image)
            self.assertEqual(preview.canvas.configure.call_args.kwargs['image'], '')
            self.assertIn('Keine Vorschau', preview.canvas.configure.call_args.kwargs['text'])


if __name__ == '__main__':
    unittest.main()
