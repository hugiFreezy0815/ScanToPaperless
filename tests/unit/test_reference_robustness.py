"""Tests of the robustness part of the reference tests: risky PDF variants, worker isolation and their scoring (#3).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import copy
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import pymupdf

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import file_checks  # noqa: E402
import reference_run  # noqa: E402
import risky_pdf  # noqa: E402
import scoring  # noqa: E402
from scoring import Actual  # noqa: E402

PAGES = [['Muster AG', 'Monatsrechnung Mai 2026']]
CASE = {'id': 'T01', 'purpose': 'test', 'pages': PAGES, 'model': {'sender': 'Muster AG'}, 'pdf': {'signed': True},
        'expected': {'outcome': 'filed', 'sender': 'Muster AG', 'folder': 'Muster', 'name': 'a.pdf',
                     'signature_intact': True}}
FILED = {'outcome': 'filed', 'sender': 'Muster AG', 'folder': 'Muster', 'name': 'a.pdf'}


def build(spec: dict[str, object], folder: str) -> Path:
    path = Path(folder) / 'x.pdf'
    reference_run.write_pdf(path, PAGES)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')      # pyHanko imports a deprecated DSA module
        risky_pdf.apply(path, spec)
    return path


class Variants(unittest.TestCase):
    """Every variant is what its name says, so a case never tests less than it claims."""

    def test_encryption(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with pymupdf.open(build({'encrypt': 'user'}, folder)) as doc:
                self.assertTrue(doc.needs_pass)
                self.assertTrue(doc.authenticate(risky_pdf.USER_PASSWORD))
            path = build({'encrypt': 'owner'}, folder)
            self.assertIn(b'/Encrypt', path.read_bytes())
            with pymupdf.open(path) as doc:
                self.assertFalse(doc.needs_pass)
                self.assertIn('Monatsrechnung', doc[0].get_text())

    def test_signature_is_real_and_breaks_when_the_file_is_rebuilt(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = build({'signed': True}, folder)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                self.assertEqual(risky_pdf.signature_status(path)['intact'], True)
                self.assertEqual(risky_pdf.signature_status(path)['valid'], True)
                with pymupdf.open(path) as doc:
                    rebuilt = Path(folder) / 'rebuilt.pdf'
                    doc.save(rebuilt, garbage=3)      # what a page-by-page rebuild does to a signed file
                self.assertFalse(risky_pdf.signature_status(rebuilt)['intact'])
                self.assertIsNone(risky_pdf.signature_status(build({}, folder)))

    def test_active_content_and_attachment(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            raw = build({'active_content': True}, folder).read_bytes()
            for marker in (b'/JavaScript', b'/Launch', b'/SubmitForm', b'/OpenAction'):
                self.assertIn(marker, raw)
            with pymupdf.open(build({'embedded_file': 'a.bat'}, folder)) as doc:
                self.assertEqual(doc.embfile_names(), ['a.bat'])
                self.assertEqual(doc.embfile_get('a.bat'), risky_pdf.EMBEDDED_PAYLOAD)

    def test_damaged_and_large_files(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            whole = len(build({}, folder).read_bytes())
            self.assertLess(len(build({'truncate': 0.5}, folder).read_bytes()), whole)
            self.assertFalse(build({'not_a_pdf': True}, folder).read_bytes().startswith(b'%PDF'))
            with pymupdf.open(build({'repeat_pages': 12}, folder)) as doc:
                self.assertEqual(len(doc), 12)
            path = build({'image_pixels': 3000}, folder)
            self.assertLess(path.stat().st_size, 200_000)
            with pymupdf.open(path) as doc:
                self.assertEqual(doc[0].get_images()[0][2:4], (3000, 3000))

    def test_invalid_specs(self) -> None:
        for spec, message in (({'encrpyt': 'user'}, "unknown key 'encrpyt'"), ({'encrypt': 'yes'}, 'encrypt must'),
                              ({'truncate': 1.5}, 'truncate must'), ({'repeat_pages': 0}, 'repeat_pages must')):
            with self.subTest(message):
                self.assertIn(message, '; '.join(risky_pdf.problems(spec)))
                self.assertIn(message, '; '.join(case_files.problems({**copy.deepcopy(CASE), 'pdf': spec}, 'T01')))
        unsigned = {**copy.deepcopy(CASE), 'pdf': {}}
        self.assertIn('only meaningful for a signed pdf', '; '.join(case_files.problems(unsigned, 'T01')))
        self.assertIn('time_limit_s', '; '.join(case_files.problems({**CASE, 'time_limit_s': 0}, 'T01')))
        self.assertEqual(case_files.problems(copy.deepcopy(CASE), 'T01'), [])


class Scoring(unittest.TestCase):

    def test_not_processed_is_never_correct_routing(self) -> None:
        case = {**CASE, 'expected': {'outcome': 'review'}}
        result = scoring.score_case(case, Actual(outcome='not_processed'))
        self.assertFalse(result['routing_ok'])
        self.assertIn('not processed', ' '.join(result['findings']))
        summary = scoring.summarise([result])
        self.assertEqual(summary['not_processed'], ['T01'])
        self.assertEqual(summary['errors'], [])

    def test_signature(self) -> None:
        kept = scoring.score_case(CASE, Actual(**FILED, signature={'intact': True, 'valid': True}))
        broken = scoring.score_case(CASE, Actual(**FILED, signature={'intact': False, 'valid': True}))
        missing = scoring.score_case(CASE, Actual(**FILED))
        self.assertEqual([kept['signature_ok'], broken['signature_ok'], missing['signature_ok']], [True, False, False])
        self.assertEqual(scoring.summarise([kept, broken, missing])['signature_broken'], ['T01', 'T01'])
        plain = {**CASE, 'expected': {k: v for k, v in CASE['expected'].items() if k != 'signature_intact'}}
        self.assertIsNone(scoring.score_case(plain, Actual(**FILED))['signature_ok'])

    def test_extracted_attachment(self) -> None:
        result = scoring.score_case(CASE, Actual(**FILED, extracted=['05_Temp/a.bat']))
        self.assertIn('embedded file extracted', ' '.join(result['findings']))
        self.assertEqual(scoring.summarise([result])['extracted_attachments'], ['T01'])

    def test_fail_on_knows_the_new_lists(self) -> None:
        for name in ('not_processed', 'signature_broken', 'extracted_attachments'):
            self.assertIn(name, reference_run.FAIL_ON)
            self.assertIn(name, scoring.summarise([]))


class Extraction(unittest.TestCase):

    def test_found_by_name_or_content_outside_pdfs(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {'05_Temp/x/a.bat': b'x', '05_Temp/y.dat': b'..' + risky_pdf.EMBEDDED_PAYLOAD,
                     '01_Fertig/z.pdf': risky_pdf.EMBEDDED_PAYLOAD, '01_Fertig/note.txt': b'nothing'}
            for name, data in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(data)
            found = file_checks.extracted([root / n for n in files], root, 'a.bat', risky_pdf.EMBEDDED_PAYLOAD)
            self.assertEqual(found, ['05_Temp/x/a.bat', '05_Temp/y.dat'])
            self.assertEqual(file_checks.extracted([root / n for n in files], root, None, b'x'), [])


class Isolation(unittest.TestCase):
    """A crash or hang of the pipeline becomes the case's result instead of stopping the run."""

    def test_time_limit(self) -> None:
        with patch.object(reference_run.subprocess, 'run', side_effect=subprocess.TimeoutExpired('x', 7)):
            actual = reference_run.run_isolated({**CASE, 'time_limit_s': 7})
        self.assertEqual(actual.outcome, 'error')
        self.assertIn('time limit of 7 s', actual.error)

    def test_crash(self) -> None:
        done = subprocess.CompletedProcess([], -11, '', 'Fatal Python error: Segmentation fault\n')
        with patch.object(reference_run.subprocess, 'run', return_value=done):
            actual = reference_run.run_isolated(CASE)
        self.assertEqual(actual.outcome, 'error')
        self.assertIn('exit code -11: Fatal Python error', actual.error)

    def test_only_risky_cases_are_isolated(self) -> None:
        plain = {k: v for k, v in CASE.items() if k != 'pdf'}
        with (patch.object(reference_run, 'run_isolated', return_value='isolated'),
              patch.object(reference_run, 'run_k23', return_value='in process')):
            self.assertEqual(reference_run.run_case({}, CASE), 'isolated')
            self.assertEqual(reference_run.run_case({}, plain), 'in process')

    def test_real_worker_round_trip(self) -> None:
        case = case_files.load('R27_*')[0]
        actual = reference_run.run_isolated(case)
        self.assertEqual(actual.outcome, 'filed')
        self.assertEqual((actual.escapes, actual.damaged, actual.extracted), ([], [], []))


if __name__ == '__main__':
    unittest.main()
