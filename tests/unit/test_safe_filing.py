"""Tests for safe filing: a stop at any file operation, locked files, leftovers and possible duplicates (#4).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402

CASE = case_files.load('R18_*')[0]
PAYSLIP = case_files.load('R05_*')[0]
# Filed under its period, with an entry in the list of missing dates
UNDATED = {**PAYSLIP,
           'pages': [['Alpenblick Treuhand AG', 'Lohnabrechnung', 'Zeitraum: Maerz 2026', 'Lohn CHF 7000.00']],
           'model': {**PAYSLIP['model'], 'date': 'none of the dates'}}


class PowerCutError(BaseException):
    """The program is gone: no code of the product may handle this."""


class FilingCase(unittest.TestCase):
    case = CASE

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        cls.base = importlib.import_module('ki_scan_base')
        cls.actions = importlib.import_module('ki_scan_actions')

    def setUp(self) -> None:
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.new_root(self.case)

    def new_root(self, case: dict[str, Any]) -> None:
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = self.mods['k22'].neue_wurzel(Path(folder.name))
        self.inbox = self.root / '00_Eingang'
        self.inbox.mkdir()
        reference_run._prepare(self.mods, self.root, case)
        if case is UNDATED:
            document_types = importlib.import_module('document_types')
            types = document_types.read(self.root)
            types.entry(case['model']['doctype'])['period_in_front'] = True
            document_types.save(self.root, types, 'period in front')
        self.model = reference_run.simulated_model(self.mods, case['model'])

    def scanned(self, pages: list[list[Any]] | None = None, name: str = 'a.pdf') -> Path:
        path = self.inbox / name
        reference_run.write_pdf(path, pages or self.case['pages'])
        return path

    def filed(self) -> list[Path]:
        return sorted(self.mods['k22'].ablage(self.root).rglob('*.pdf'))

    def reviews(self) -> list[dict[str, Any]]:
        return self.actions.review_documents(self.root)


class InterruptionTest(FilingCase):

    @contextlib.contextmanager
    def stop_at(self, number: int | None, error: Callable[[], BaseException], *, after: bool) -> Iterator[list[str]]:
        """Let the file operation with this number fail; `after`: once it is done. Collects all operations."""
        done: list[str] = []

        def watched(name: str, original: Callable[..., Any], affects: Callable[..., bool]) -> Callable[..., Any]:
            def call(*args: Any, **kwargs: Any) -> Any:
                if not affects(*args):
                    return original(*args, **kwargs)
                done.append(name)
                hit = len(done) == number
                if hit and not after:
                    raise error()
                result = original(*args, **kwargs)
                if hit:
                    raise error()
                return result
            return call

        def in_inbox(path: Path, *_: Any) -> bool:
            return Path(path).parent == self.inbox

        def always(*_: Any) -> bool:
            return True
        with patch.object(self.scan, 'publish', watched('publish', self.scan.publish, always)), \
                patch.object(self.scan, 'create_json', watched('create_json', self.scan.create_json, always)), \
                patch.object(self.base, 'atomic_json', watched('atomic_json', self.base.atomic_json, always)), \
                patch.object(Path, 'unlink', watched('unlink', Path.unlink, in_inbox)):
            yield done

    def restart(self, path: Path) -> None:
        """What the user does after an interruption: continue the open batch, then process what is in the inbox."""
        for journal in self.base.open_batches(self.root):
            self.assertTrue(self.scan.process(None, self.root, self.model, resume_journal=journal))
        if path.exists():
            self.assertTrue(self.scan.process(path, self.root, self.model))

    def check_every_step(self, case: dict[str, Any], error: Callable[[], BaseException], *, after: bool) -> None:
        self.new_root(case)
        with self.stop_at(None, error, after=False) as operations:
            self.assertTrue(self.scan.process(self.scanned(case['pages']), self.root, self.model))
        self.assertGreater(len(operations), 5)
        for number, name in enumerate(operations, 1):
            with self.subTest(case['id'], number=number, operation=name):
                self.new_root(case)
                path = self.scanned(case['pages'])
                content = path.read_bytes()
                with self.stop_at(number, error, after=after), contextlib.suppress(PowerCutError, OSError):
                    self.scan.process(path, self.root, self.model)
                self.check_nothing_lost(path, content)
                self.restart(path)
                self.check_nothing_lost(path, content)
                self.assertFalse(path.exists())
                self.assertEqual(self.base.open_batches(self.root), [])
                self.assertEqual((len(self.filed()), len(self.reviews())), (1, 0))
                supplement = self.base.read_json(self.root / 'Programm' / self.base.SUPPLEMENT_FILE, {})
                self.assertEqual(len(supplement.get('eintraege', {})), int(case is UNDATED))

    def check_nothing_lost(self, path: Path, content: bytes) -> None:
        originals = list((self.root / '03_Originale').glob('*.pdf'))
        self.assertTrue(path.exists() or originals)
        for original in originals:
            self.assertEqual(hashlib.sha256(original.read_bytes()).digest(), hashlib.sha256(content).digest())

    def test_power_cut_after_every_file_operation(self) -> None:
        for case in (CASE, UNDATED):
            self.check_every_step(case, PowerCutError, after=True)

    def test_disk_full_at_every_file_operation(self) -> None:
        for case in (CASE, UNDATED):
            self.check_every_step(case, lambda: OSError(28, 'No space left on device'), after=False)


class LockedFileTest(FilingCase):

    def setUp(self) -> None:
        super().setUp()
        for context in (patch.object(self.base, 'LOCKED_WAIT_S', 0.5), patch.object(self.base.time, 'sleep')):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)

    def test_short_lock_is_waited_for(self) -> None:
        answers = [PermissionError(13, 'in use'), PermissionError(13, 'in use'), 'done']

        def operation() -> str:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        self.assertEqual(self.base.when_unlocked(operation), 'done')

    def test_other_errors_and_long_locks_are_reported(self) -> None:
        for error in (FileExistsError(17, 'exists'), OSError(28, 'full'), PermissionError(13, 'in use')):
            with self.subTest(type(error)), patch.object(self.base, 'LOCKED_WAIT_S', 0), self.assertRaises(type(error)):
                self.base.when_unlocked(lambda error=error: (_ for _ in ()).throw(error))

    def test_locked_status_file_is_skipped_without_waiting(self) -> None:
        """The status is written many times per document; waiting each time would hold up the processing."""
        replace, status_file = self.base.os.replace, self.root / 'Programm' / self.base.STATUS_FILE

        def locked(source: Path, target: Path) -> None:
            if Path(target) == status_file:
                raise PermissionError(13, 'in use')
            replace(source, target)
        with patch.object(self.base.os, 'replace', locked), patch.object(self.base.time, 'sleep') as sleep:
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        sleep.assert_not_called()
        self.assertEqual(len(self.filed()), 1)
        self.assertEqual(list(status_file.parent.glob(f'.{status_file.name}.*.tmp')), [])

    def test_file_locked_in_the_inbox_after_filing(self) -> None:
        path, unlink, refused = self.scanned(), Path.unlink, []

        def locked_twice(target: Path, *args: Any, **kwargs: Any) -> None:
            if target == path and len(refused) < 2:  # noqa: PLR2004 - two refusals
                refused.append(target)
                raise PermissionError(13, 'in use')
            unlink(target, *args, **kwargs)
        with patch.object(Path, 'unlink', locked_twice):
            self.assertTrue(self.scan.process(path, self.root, self.model))
        self.assertFalse(path.exists())
        self.assertEqual((len(refused), len(self.filed()), self.base.open_batches(self.root)), (2, 1, []))

    def test_read_only_file_is_filed(self) -> None:
        """Windows does not delete a read-only file; the batch could never be completed."""
        path, unlink = self.scanned(), Path.unlink
        path.chmod(0o444)

        def as_windows(target: Path, *args: Any, **kwargs: Any) -> None:
            if target == path and not target.stat().st_mode & 0o200:
                raise PermissionError(5, 'access denied')
            unlink(target, *args, **kwargs)
        with patch.object(Path, 'unlink', as_windows):
            self.assertTrue(self.scan.process(path, self.root, self.model))
        self.assertFalse(path.exists())
        self.assertEqual(len(self.filed()), 1)


class PossibleDuplicateTest(FilingCase):

    def second(self, pages: list[list[Any]]) -> None:
        self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        self.assertEqual(len(self.filed()), 1)
        path = self.scanned(pages, 'b.pdf')
        path.write_bytes(path.read_bytes() + b'\n')      # never the same bytes
        self.content = path.read_bytes()
        self.assertTrue(self.scan.process(path, self.root, self.model))
        self.assertFalse(path.exists())

    def test_same_content_goes_to_review_and_can_still_be_filed(self) -> None:
        [first] = CASE['pages']
        with_ocr_error = first[3].replace('Monatsrechnung', 'Monatsrechnunq')
        self.second([[*first[:3], with_ocr_error, *first[4:]]])
        [filed] = self.filed()
        [review] = self.reviews()
        self.assertEqual(review['grund_code'], 'MOEGLICHES_DUPLIKAT')
        self.assertEqual(review['grund'], f'Moeglicherweise schon vorhanden: {filed.name}')
        self.assertEqual(review['daten']['decision']['facts']['duplicate'], True)
        self.assertIn(self.content, [p.read_bytes() for p in (self.root / '03_Originale').iterdir()])
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        category = review['kategorie']
        values = dict(review['werte'], route=category['route'], entity=category['entity'], dateiname='')
        values['dateiname'] = self.actions.preview_review(self.root, review, values, config, settings)['stem']
        self.actions.finalize_review(self.root, review, values, config, settings)
        self.assertEqual((len(self.filed()), self.reviews()), (2, []))

    def test_duplicate_is_also_named_if_something_else_is_open(self) -> None:
        with patch.object(self.scan.hidden_text, 'misleads', side_effect=[False, True]):
            self.second(CASE['pages'])
        [filed], [review] = self.filed(), self.reviews()
        self.assertEqual(review['daten']['decision']['reasons'], ['TEXT_VERBORGEN', 'MOEGLICHES_DUPLIKAT'])
        self.assertEqual(review['daten']['duplicate_of'], str(filed))
        self.assertIn(filed.name, review['grund'])

    def test_document_in_review_counts_too(self) -> None:
        for together in (False, True):
            with self.subTest(together=together):
                self.setUp()
                first, second = CASE['pages'][0], [*CASE['pages'][0], 'Kopie']
                with patch.object(self.scan.hidden_text, 'misleads', return_value=True), \
                        patch.object(self.scan, 'split', side_effect=self.two_parts if together else self.scan.split):
                    for name, page in (('a.pdf', first), ('b.pdf', second))[:1 if together else 2]:
                        self.assertTrue(self.scan.process(self.scanned([page], name), self.root, self.model))
                reasons = sorted(r['daten']['decision']['reasons'] for r in self.reviews())
                self.assertEqual(reasons, [['TEXT_VERBORGEN'], ['TEXT_VERBORGEN', 'MOEGLICHES_DUPLIKAT']])

    def unknown_type(self) -> Any:
        """The analysis itself leaves a question open, so the file in review gets a technical name."""
        def check(item: dict[str, Any], *_: Any) -> None:
            item['row'].update(status='REVIEW_DOCUMENT_TYPE', reason='x')
        return patch.object(self.scan, 'check_document_type', check)

    def test_document_in_review_with_a_technical_name_counts_too(self) -> None:
        with self.unknown_type():
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        [first] = self.reviews()
        self.assertIn('Dokument-001', first['pdf'].name)
        self.assertTrue(self.scan.process(self.scanned([[*CASE['pages'][0], 'Kopie']], 'b.pdf'), self.root, self.model))
        self.assertEqual(self.filed(), [])
        [second] = [r for r in self.reviews() if r['pdf'] != first['pdf']]
        self.assertEqual(second['daten']['duplicate_of'], str(first['pdf']))

    def test_two_documents_of_one_scan_with_technical_names(self) -> None:
        with self.unknown_type(), patch.object(self.scan, 'split', side_effect=self.two_parts):
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        self.assertEqual(sorted(r['daten']['decision']['reasons'] for r in self.reviews()),
                         [['DOKUMENTART_UNBEKANNT'], ['DOKUMENTART_UNBEKANNT', 'MOEGLICHES_DUPLIKAT']])

    def analysed_again(self, pdf: Path) -> dict[str, Any]:
        self.actions.request_reanalysis(self.root, pdf)
        self.assertEqual(self.scan.reanalyse_pending(self.root, self.model), 1)
        [request] = self.actions.requests(self.root)
        return request['neu']

    def test_new_analysis_searches_again(self) -> None:
        with patch.object(self.scan.core, 'stage_small', side_effect=ValueError('x')):
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))      # no sender found
        [review] = self.reviews()
        self.assertTrue(self.scan.process(self.scanned([[*CASE['pages'][0], 'Kopie']], 'b.pdf'), self.root, self.model))
        [filed] = self.filed()
        new = self.analysed_again(review['pdf'])
        self.assertEqual((new['automatisch_moeglich'], new['grund_code']), (False, 'MOEGLICHES_DUPLIKAT'))
        self.assertIn(filed.name, new['grund'])

    def test_new_analysis_finds_a_renamed_duplicate_and_not_the_document_itself(self) -> None:
        self.second([[*CASE['pages'][0], 'Kopie']])
        [filed], [review] = self.filed(), self.reviews()
        renamed = filed.rename(filed.with_name(filed.name.replace('.pdf', '-neu.pdf')))
        self.assertIn(renamed.name, self.analysed_again(review['pdf'])['grund'])

    def test_new_analysis_without_a_duplicate(self) -> None:
        with self.unknown_type():
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        self.assertTrue(self.analysed_again(self.reviews()[0]['pdf'])['automatisch_moeglich'])

    def test_new_analysis_keeps_an_earlier_duplicate(self) -> None:
        self.second([[*CASE['pages'][0], 'Kopie']])
        with patch.object(self.scan, 'find_duplicate', return_value=''):
            self.assertEqual(self.analysed_again(self.reviews()[0]['pdf'])['grund_code'], 'MOEGLICHES_DUPLIKAT')

    def test_failed_check_of_the_signature_is_no_lock(self) -> None:
        with patch.object(self.scan.pdf_update, 'is_locked', side_effect=RuntimeError('x')):
            self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        [review] = self.reviews()
        self.assertEqual(review['daten']['decision']['reasons'], ['TECHNISCHER_FEHLER'])

    @staticmethod
    def two_parts(original: Path, work: Path, *_: Any) -> list[tuple[Path, str, list[int]]]:
        parts = []
        for number in (1, 2):
            path = work / f'part-{number}.pdf'
            path.write_bytes(original.read_bytes() + b'\n' * number)
            parts.append((path, hashlib.sha256(path.read_bytes()).hexdigest(), [1, 1]))
        return parts

    def test_other_document_of_the_same_day_is_filed(self) -> None:
        [first] = CASE['pages']
        self.second([[line.replace('49.00', '61.35') for line in first]])
        self.assertEqual((len(self.filed()), self.reviews()), (2, []))

    def test_without_text_the_same_name_counts(self) -> None:
        """A signed scan gets no text layer, so there is nothing to compare."""
        duplicates = importlib.import_module('possible_duplicates')
        for texts, name, found in ((('', ''), 'Rechnung', True), (('', 'Text'), 'Rechnung', True),
                                   (('Text', ''), 'Rechnung_002', True), (('', ''), 'Mahnung', False),
                                   (('', ''), 'Rechnung-Mai', False), (('Text', 'Anderes'), 'Rechnung', False)):
            other = self.root / f'2026-05-01_Muster_{name}.pdf'
            with self.subTest(texts=texts, name=name), patch.object(duplicates, '_text', side_effect=texts):
                match = duplicates.find(self.root / 'a.pdf', '2026-05-01_Muster_Rechnung', [(other, other.stem)])
                self.assertEqual(match, other if found else None)

    def test_second_copy_without_text_goes_to_review(self) -> None:
        with patch.object(importlib.import_module('possible_duplicates'), '_text', return_value=''):
            self.second(CASE['pages'])
        self.assertEqual((len(self.filed()), [r['grund_code'] for r in self.reviews()]), (1, ['MOEGLICHES_DUPLIKAT']))

    def test_both_scans_in_one_group(self) -> None:
        files = [self.scanned(name='1.pdf'), self.scanned(name='2.pdf')]
        files[1].write_bytes(files[1].read_bytes() + b'\n')
        self.assertTrue(self.scan.process_group(files, self.root, self.model))
        self.assertEqual((len(self.filed()), [r['grund_code'] for r in self.reviews()]), (1, ['MOEGLICHES_DUPLIKAT']))

    def test_comparison(self) -> None:
        duplicates = importlib.import_module('possible_duplicates')
        letter = 'Rechnung 4711 vom 30.11.2026 ' + 'Leistung laut Vertrag ' * 20 + 'Betrag 120.50'
        for other, same in ((letter, True), (letter.upper(), True), (letter.replace('120.50', '99.95'), False),
                            (letter.replace('Leistung', 'Lieferung'), False), ('', False)):
            with self.subTest(other[:60]):
                self.assertEqual(duplicates.is_same(letter, other), same)
        self.assertFalse(duplicates.is_same('', ''))        # two scans without any text
        self.assertTrue(duplicates.is_same('Brief ohne Zahlen', 'Brief ohne Zahlen'))


class LeftoversTest(FilingCase):

    def found(self, **options: Any) -> list[dict[str, Any]]:
        betrieb = importlib.import_module('ki_scan_betrieb')
        findings = betrieb.startpruefung(self.root, **options)
        self.assertFalse(findings['blockiert'])
        return [f for f in findings['befunde'] if f['code'] == 'RESTE']

    def test_leftovers_are_reported_and_kept(self) -> None:
        self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        self.assertEqual(self.found(), [])                  # nothing is left after success
        left = [self.root / '05_Temp' / '20261230-101112-0123456789-abcd', self.root / '05_Temp' / 'wiederholung-x']
        for folder in left:
            folder.mkdir()
        left.append(self.filed()[0].with_name('.ki-scan-0123.tmp'))
        left[-1].write_bytes(b'half a PDF')
        (self.root / '05_Temp' / 'ocr-0123').mkdir()        # preview in an open window
        [finding] = self.found()
        self.assertEqual((finding['stufe'], finding['anzahl']), ('warnung', 3))
        for path in left:
            self.assertIn(self.mods['k22'].kurz(self.root, path), finding['text'])
            self.assertTrue(path.exists())
        self.assertEqual(self.found(processing=True), [])   # the folder of a running batch is not a leftover


class ReasonTest(FilingCase):

    def test_reason_is_known_to_the_diagnosis(self) -> None:
        diagnose = importlib.import_module('ki_scan_diagnose')
        self.assertIn('REVIEW_DUPLICATE', diagnose.STATUS)      # in review files of an earlier version
        codes = {*self.scan.filing_decision.TEXTS, *self.scan.REASON_CODES.values()}
        self.assertEqual(codes - set(diagnose.CODES), {'KATEGORIE_UNBESTAETIGT'})   # never in review


if __name__ == '__main__':
    unittest.main()
