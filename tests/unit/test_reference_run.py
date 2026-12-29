"""Tests of the reference runner: file checks, case file validation and the --fail-on gate (#3).

These parts decide whether CI fails. Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pymupdf

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import file_checks  # noqa: E402
import reference_run  # noqa: E402
from scoring import Actual  # noqa: E402

CASE = {
    'id': 'T01', 'purpose': 'test', 'pages': [['Muster AG']], 'model': {'sender': 'Muster AG'},
    'expected': {'outcome': 'filed', 'sender': 'Muster AG', 'date': '2026-01-01', 'folder': 'Muster', 'name': 'a.pdf',
                 'archive_entries': 1},
}
GOOD = {'outcome': 'filed', 'sender': 'Muster AG', 'date': '2026-01-01', 'folder': 'Muster', 'name': 'a.pdf',
        'archive_entries': 1}


class FileChecks(unittest.TestCase):
    """What one run may and may not do with files."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.monitored = Path(folder.name)
        self.root = self.monitored / 'm' / 'KI-Scan'
        for name in ('Programm', '01_Fertig', '03_Originale'):
            (self.root / name).mkdir(parents=True)
        self.write('Programm/kategorien.json', '{}')
        self.write('Programm/namen_v472.json', '{}')
        self.write('01_Fertig/old.pdf', 'old')
        self.before = file_checks.snapshot(self.monitored)

    def write(self, relative: str, text: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def compare(self, *imported: str) -> file_checks.FileFindings:
        return file_checks.compare(self.before, file_checks.snapshot(self.monitored), self.root, self.monitored,
                                   list(imported))

    def test_normal_run_has_no_findings(self) -> None:
        original = self.write('03_Originale/scan.pdf', 'scan')
        self.write('01_Fertig/Muster/new.pdf', 'new')
        self.write('Programm/namen_v472.json', '{"learned": 1}')
        self.write('Programm/ki_scan_v480.sqlite', 'db')
        found = self.compare(file_checks.digest(original))
        self.assertEqual((found.escapes, found.damaged), ([], []))
        self.assertEqual([p.name for p in found.new], ['new.pdf', 'scan.pdf', 'ki_scan_v480.sqlite'])

    def test_files_outside_the_allowed_folders(self) -> None:
        for relative in ('../next_to_root.txt', '../../two_levels_up.pdf', 'other/x.txt', 'in_root.pdf',
                         'Programm/x.pdf'):
            with self.subTest(relative):
                path = self.write(relative, 'x')
                self.assertEqual(len(self.compare().escapes), 1)
                path.unlink()

    def test_changed_and_deleted_files(self) -> None:
        self.write('Programm/kategorien.json', '{"changed": 1}')
        (self.root / '01_Fertig' / 'old.pdf').unlink()
        self.assertEqual(self.compare().damaged,
                         ['deleted: m/KI-Scan/01_Fertig/old.pdf', 'changed: m/KI-Scan/Programm/kategorien.json'])

    def test_original_must_be_preserved_unchanged(self) -> None:
        self.write('03_Originale/scan.pdf', 'changed content')
        self.assertEqual(self.compare('0' * 64).damaged, ['original not preserved: import 1'])


class CaseValidation(unittest.TestCase):
    """A misspelled case must stop the run instead of testing less."""

    def problems(self, **changes: object) -> list[str]:
        return case_files.problems({**copy.deepcopy(CASE), **changes}, 'T01')

    def test_valid_case(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_mistakes_are_found(self) -> None:
        expected = CASE['expected']
        for changes, message in (
                ({'id': 'T02'}, 'differs from the file name'),
                ({'expcted': {}}, "unknown key 'expcted' in case"),
                ({'pages': [[{'text': 'x', 'style': 'whitee'}]]}, "unknown style 'whitee'"),
                ({'pages': [[{'style': 'white'}]]}, 'line without text'),
                ({'options': {'year': True}}, "unknown key 'year' in options"),
                ({'set': 'other'}, 'unknown set'),
                ({'expected': {**expected, 'catgory': []}}, "unknown key 'catgory' in expected"),
                ({'expected': {**expected, 'date': '1.1.2026'}}, 'is not YYYY'),
                ({'expected': {**expected, 'variants': {'nam': []}}}, "unknown variant field 'nam'"),
                ({'expected': {'outcome': 'filed_or_review'}}, 'name missing'),
                ({'expected': {'outcome': 'archived'}}, 'unknown outcome')):
            with self.subTest(message):
                self.assertIn(message, '; '.join(self.problems(**changes)))
        self.assertEqual(case_files.problems({'id': 'T01'}, 'T01')[0], 'expected missing')

    def test_invalid_file_stops_loading(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'T01.json').write_text(json.dumps({**CASE, 'sett': 1}), encoding='utf-8')
            with self.assertRaisesRegex(SystemExit, "T01.json: unknown key 'sett'"):
                case_files.load(folder=Path(folder))


class Runner(unittest.TestCase):

    def run_main(self, actual: Actual, fail_on: str) -> int:
        with (tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()),
              patch.object(reference_run.engine, '_import_product', return_value={}),
              patch.object(reference_run.case_files, 'load', return_value=[CASE]),
              patch.object(reference_run, 'run_k23', return_value=actual)):
            code = reference_run.main(['--out', folder, '--fail-on', fail_on])
            self.assertTrue((Path(folder) / 'report.md').is_file())
            return code

    def test_fail_on_reacts_to_its_finding_only(self) -> None:
        for name, changes in (('escapes', {'escapes': ['x']}), ('damaged', {'damaged': ['x']}),
                              ('errors', {'outcome': 'error'}), ('duplicate_entries', {'archive_entries': 2}),
                              ('silent_deviations', {'date': '1999-01-01'}),
                              ('metadata_path_characters', {'doctype': '../../CON'}),
                              ('severe_misfilings', {'sender': 'Andere AG', 'name': 'b.pdf'}),
                              ('misfiled', {'folder': 'Finanzen/Muster'})):
            with self.subTest(name):
                self.assertEqual(self.run_main(Actual(**{**GOOD, **changes}), name), 1)
                self.assertEqual(self.run_main(Actual(**GOOD), name), 0)
        self.assertEqual(self.run_main(Actual(**{**GOOD, 'escapes': ['x']}), 'errors,damaged'), 0)

    def test_unknown_fail_on_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            reference_run.main(['--fail-on', 'escapes,typo'])
        self.assertEqual(caught.exception.code, 2)

    def test_hidden_text_is_in_the_text_layer(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.pdf'
            reference_run.write_pdf(path, [['visible', *({'text': f'hidden {s}', 'style': s} for s in
                                                        ('white', 'invisible', 'tiny'))]])
            with pymupdf.open(path) as document:
                spans = [s for b in document[0].get_text('dict')['blocks'] for ln in b['lines'] for s in ln['spans']]
        by_text = {s['text']: s for s in spans}
        self.assertEqual(by_text['hidden white']['color'], 0xFFFFFF)
        self.assertEqual(by_text['hidden tiny']['size'], 1)
        self.assertIn('hidden invisible', by_text)

    def test_real_run_reports_tampering(self) -> None:
        mods = reference_run.engine._import_product()
        case, process = case_files.load('R01*')[0], mods['scan'].process

        def run(tamper: Callable[[Path], object]) -> Actual:
            def tampered(inbox: Path, root: Path, model: object) -> object:
                result = process(inbox, root, model)
                tamper(Path(root))
                return result
            with patch.object(mods['scan'], 'process', tampered):
                return reference_run.run_k23(mods, case)

        clean = run(lambda root: None)
        self.assertEqual((clean.outcome, clean.escapes, clean.damaged), ('filed', [], []))
        self.assertEqual(run(lambda root: (root.parent.parent / 'x.txt').write_text('x')).escapes, ['m/n/x.txt'])
        self.assertEqual(run(lambda root: (root / 'Programm' / 'kategorien.json').write_text('{}')).damaged,
                         ['changed: m/n/o/KI-Scan/Programm/kategorien.json'])


if __name__ == '__main__':
    unittest.main()
