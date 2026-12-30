"""Tests of the robustness part of the reference tests: risky PDF variants, worker isolation and their scoring (#3).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import copy
import sys
import tempfile
import time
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

    def test_only_metadata_may_be_added_after_signing(self) -> None:
        def add_text(doc: pymupdf.Document) -> None:
            doc[0].insert_text((50, 300), 'Betrag CHF 9999.00')

        def add_metadata(doc: pymupdf.Document) -> None:
            doc.set_metadata({'title': 'Monatsrechnung'})
            doc.set_xml_metadata('<x:xmpmeta xmlns:x="adobe:ns:meta/"/>')

        for change, kept in ((None, True), (add_metadata, True), (add_text, False)):
            with self.subTest(change), tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
                warnings.simplefilter('ignore')
                path = build({'signed': True}, folder)
                if change:
                    with pymupdf.open(path) as doc:
                        change(doc)
                        doc.saveIncr()
                with self.assertLogs('pyhanko') if change is add_text else self.assertNoLogs('pyhanko', 'ERROR'):
                    status = risky_pdf.signature_status(path)
                self.assertTrue(status['intact'] and status['valid'])
                self.assertEqual(scoring.signature_kept(Actual(**FILED, signature=status)), kept)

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

    def test_invalid_review_reason(self) -> None:
        for expected, message in (({'outcome': 'review', 'review_reason': 'pages'}, "unknown review_reason 'pages'"),
                                  ({'outcome': 'any', 'review_reason': 'encrypted'}, 'only meaningful for outcome')):
            with self.subTest(message):
                case = {**copy.deepcopy(CASE), 'pdf': {}, 'expected': expected}
                self.assertIn(message, '; '.join(case_files.problems(case, 'T01')))


class Scoring(unittest.TestCase):

    def test_not_processed_is_never_correct_routing(self) -> None:
        for want in case_files.OUTCOMES:
            with self.subTest(want):
                case = {**CASE, 'expected': {**CASE['expected'], 'outcome': want}}
                result = scoring.score_case(case, Actual(outcome='not_processed'))
                self.assertFalse(result['routing_ok'])
        self.assertIn('not processed', ' '.join(result['findings']))
        summary = scoring.summarise([result])
        self.assertEqual(summary['not_processed'], ['T01'])
        self.assertEqual(summary['errors'], [])

    def test_review_needs_the_expected_reason(self) -> None:
        case = {**CASE, 'expected': {'outcome': 'review', 'review_reason': 'page_limit'}}
        right, wrong = (scoring.score_case(case, Actual(outcome='review', review_reason=reason))
                        for reason in ('page_limit', 'OCR_VERDACHT'))
        self.assertEqual((right['routing_ok'], right['findings']), (True, []))
        self.assertFalse(wrong['routing_ok'])
        self.assertIn("review for 'OCR_VERDACHT' instead of 'page_limit'", ' '.join(wrong['findings']))
        summary = scoring.summarise([right, wrong])
        self.assertEqual((summary['review_routing']['hits'], summary['review_routing']['n']), (1, 2))
        self.assertIn('expected **review** (`page_limit`)', scoring.render_markdown('test', summary, [right, wrong]))

    def test_unreadable_files_do_not_count_as_recognition_errors(self) -> None:
        for case in case_files.load():
            if case['expected'].get('review_reason') in ('encrypted', 'not_a_pdf', 'page_limit', 'image_limit'):
                with self.subTest(case['id']):
                    result = scoring.score_case(case, Actual('review', review_reason=case['expected']['review_reason']))
                    self.assertEqual({f['verdict'] for f in result['fields']}, {'not applicable'})

    def test_signature(self) -> None:
        intact = {'intact': True, 'valid': True, 'modification': 'NONE'}
        kept = scoring.score_case(CASE, Actual(**FILED, signature=intact))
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

    def run_script(self, script: str, *arguments: str, limit: int = 60) -> Actual:
        """Run a small Python script in place of the worker."""
        command = [sys.executable, '-c', script, *arguments]
        with patch.object(reference_run, '_worker_command', return_value=command):
            return reference_run.run_isolated({**CASE, 'time_limit_s': limit})

    def test_time_limit_also_ends_the_programs_of_the_worker(self) -> None:
        child = ("import sys, time\nfor _ in range(200):\n    with open(sys.argv[1], 'a') as f:\n        f.write('x')\n"
                 "    time.sleep(0.05)")
        worker = 'import subprocess, sys; subprocess.run([sys.executable, "-c", sys.argv[1], sys.argv[2]])'
        with tempfile.TemporaryDirectory() as folder:
            alive = Path(folder) / 'alive.txt'
            actual = self.run_script(worker, child, str(alive), limit=3)
            self.assertEqual(actual.outcome, 'error')
            self.assertIn('time limit of 3 s', actual.error)
            size = alive.stat().st_size
            self.assertGreater(size, 0)
            time.sleep(0.5)
            self.assertEqual(alive.stat().st_size, size)

    def test_crash_with_any_bytes_in_the_message(self) -> None:
        actual = self.run_script("import os; os.write(2, b'first line\\nung\\xfcltig'); os._exit(3)")
        self.assertEqual(actual.outcome, 'error')
        self.assertIn('exit code 3: ung\ufffdltig', actual.error)

    def test_worker_without_a_result(self) -> None:
        self.assertIn('exit code 0', self.run_script('pass').error)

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
