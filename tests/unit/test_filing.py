"""Tests of the filing helpers that moved from ki_scan_v45 and ki_scan_v46 (refactoring step 3b, item 3).

An existing file must never be overwritten and an interrupted write must leave nothing behind. On Windows the real file
functions run; elsewhere os.rename is replaced by one that refuses an existing target, as Windows does.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import errno
import importlib
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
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
    scan = importlib.import_module('ki_scan_v480')
naming = scan.naming

INDEX = {'datum': '2026-11-30', 'precision': 'day', 'absender': 'Muster AG',
         'dokumentart': 'Rechnung', 'betreff': 'Strom'}
CONFIG = {'shared_auto_aliases': {}, 'aliases': {},
          'routes': {'strom': {'path': ['Wohnen', 'Strom'], 'entity': None},
                     'firma': {'path': ['Firmen', '{entity}'], 'entity': 'provider'}}}


def _exclusive_rename(source: Path, target: Path) -> None:
    os.link(source, target)
    os.unlink(source)


def windows_files(**replaced: object) -> object:
    """Replace the os module of ki_scan_v480 by one with the Windows rename rule; `replaced` injects faults."""
    functions = {name: getattr(os, name) for name in dir(os) if not name.startswith('__')}
    if os.name != 'nt':
        functions.update(name='nt', rename=_exclusive_rename)
    return patch.object(scan, 'os', SimpleNamespace(**{**functions, **replaced}))


def _disk_full(*_arguments: object) -> None:
    raise OSError(errno.ENOSPC, 'disk full')


class FolderCase(unittest.TestCase):

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def contents(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.root.iterdir()}


class PublishTest(FolderCase):
    """Copy of a PDF into the archive."""

    def setUp(self) -> None:
        super().setUp()
        self.source = self.root / 'source.pdf'
        self.source.write_bytes(b'new')

    def test_existing_files_are_kept_and_the_next_free_name_is_used(self) -> None:
        for name in ('a.pdf', 'a_002.pdf'):
            (self.root / name).write_bytes(b'old')
        with windows_files():
            self.assertEqual(scan.publish(self.source, self.root, 'a').name, 'a_003.pdf')
        self.assertEqual(self.contents(),
                         {'source.pdf': b'new', 'a.pdf': b'old', 'a_002.pdf': b'old', 'a_003.pdf': b'new'})

    def test_interrupted_copy_leaves_nothing_behind(self) -> None:
        with windows_files(fsync=_disk_full), self.assertRaises(OSError):
            scan.publish(self.source, self.root, 'a')
        self.assertEqual(self.contents(), {'source.pdf': b'new'})

    def test_damaged_copy_is_not_published(self) -> None:
        with (windows_files(), patch.object(scan, 'digest', side_effect=['expected', 'damaged']),
              self.assertRaisesRegex(RuntimeError, 'integrity')):
            scan.publish(self.source, self.root, 'a')
        self.assertEqual(self.contents(), {'source.pdf': b'new'})

    @unittest.skipIf(os.name == 'nt', 'Windows is the supported system')
    def test_refused_where_rename_would_overwrite(self) -> None:
        with self.assertRaisesRegex(RuntimeError, 'Windows required'):
            scan.publish(self.source, self.root, 'a')
        with self.assertRaisesRegex(RuntimeError, 'Windows required'):
            scan.create_json(self.root / 'a.json', {})
        self.assertEqual(self.contents(), {'source.pdf': b'new'})


class CreateJsonTest(FolderCase):
    """Review files next to a document."""

    def test_new_file_is_complete(self) -> None:
        with windows_files():
            scan.create_json(self.root / 'a.json', {'grund': 'Prüfen'})
        self.assertEqual(list(self.contents()), ['a.json'])
        self.assertEqual(json.loads((self.root / 'a.json').read_text(encoding='utf-8')), {'grund': 'Prüfen'})

    def test_existing_file_is_not_replaced(self) -> None:
        (self.root / 'a.json').write_bytes(b'old')
        with windows_files(), self.assertRaises(FileExistsError):
            scan.create_json(self.root / 'a.json', {})
        self.assertEqual(self.contents(), {'a.json': b'old'})

    def test_interrupted_write_leaves_nothing_behind(self) -> None:
        with windows_files(fsync=_disk_full), self.assertRaises(OSError):
            scan.create_json(self.root / 'a.json', {})
        self.assertEqual(self.contents(), {})


class ArchiveFolderTest(FolderCase):
    """Choice between archive and review folder."""

    def setUp(self) -> None:
        super().setUp()
        for name in ('01_Fertig', '02_Pruefen'):
            (self.root / name).mkdir()
        self.row = {'status': 'IDENTITY_VALID', 'index': INDEX, '_source': 'Muster AG Rechnung Strom',
                    'classified': {**INDEX, 'route': 'strom', 'entity': None}}

    def test_planning_creates_nothing_and_filing_uses_the_planned_folder(self) -> None:
        planned = scan.planned_folder(self.root, self.row, CONFIG)
        self.assertEqual(planned, self.root / '01_Fertig' / 'Wohnen' / 'Strom')
        self.assertFalse(planned.exists())
        folder, fields = scan.archive_or_review_folder(self.root, self.row, CONFIG)
        self.assertEqual((folder, fields['archiveStatus'], fields['archivePath']),
                         (planned, 'assigned', 'Wohnen/Strom'))
        self.assertTrue(planned.is_dir())

    def plan_provider(self, *existing: str) -> Path:
        for name in existing:
            (self.root / '01_Fertig' / 'Firmen' / name).mkdir(parents=True)
        self.row['classified'].update(route='firma')
        return scan.planned_folder(self.root, self.row, CONFIG)

    def test_existing_folder_is_reused_in_its_own_spelling(self) -> None:
        self.assertEqual(self.plan_provider('MUSTER-AG').name, 'MUSTER-AG')

    def test_similar_folder_needs_a_decision(self) -> None:
        with self.assertRaisesRegex(scan.archive.ArchiveError, 'provider legal form|Similar archive entity'):
            self.plan_provider('Muster-GmbH')

    @unittest.skipIf(os.name == 'nt', 'creating links needs special rights on Windows')
    def test_link_out_of_the_archive_is_refused(self) -> None:
        (self.root / '01_Fertig' / 'Wohnen').symlink_to(self.root / '02_Pruefen', target_is_directory=True)
        with self.assertRaises(scan.archive.ArchiveError):
            scan.planned_folder(self.root, self.row, CONFIG)

    def test_changed_archive_goes_to_review(self) -> None:
        with patch.object(scan, 'planned_folder', return_value=self.root / 'other'):
            result = scan.archive_or_review_folder(self.root, self.row, CONFIG)
        self.assertEqual(result, (self.root / '02_Pruefen', scan.pending_fields()))

    def test_unconfirmed_category_goes_to_review(self) -> None:
        del self.row['classified']
        with self.assertRaises(ValueError):
            scan.planned_folder(self.root, self.row, CONFIG)
        self.assertEqual(scan.archive_or_review_folder(self.root, self.row, CONFIG),
                         (self.root / '02_Pruefen', scan.pending_fields()))

    def test_unconfirmed_identity_is_refused(self) -> None:
        self.row['status'] = 'REVIEW'
        for function in (scan.planned_folder, scan.archive_or_review_folder):
            with self.subTest(function.__name__), self.assertRaises(ValueError):
                function(self.root, self.row, CONFIG)


class NameTest(unittest.TestCase):
    """Parts of the file name and of the XMP metadata."""

    def test_date_follows_the_precision(self) -> None:
        for date, precision, expected in (('2026-11-30', 'day', '2026-11-30'), ('2026-11-00', 'month', '2026-11'),
                                          ('2026-00-00', 'year', '2026'), ('0000-00-00', 'unknown', '')):
            with self.subTest(precision):
                self.assertEqual(naming.date_value({'datum': date, 'precision': precision}), expected)
        for date, precision in (('2026-02-30', 'day'), ('2026-11-30', 'month'), ('30.11.2026', 'day')):
            with self.subTest(date), self.assertRaises(ValueError):
                naming.date_value({'datum': date, 'precision': precision})

    def test_title_does_not_repeat_the_document_type(self) -> None:
        self.assertEqual(naming.title(INDEX), 'Rechnung - Strom')
        self.assertEqual(naming.title({**INDEX, 'betreff': 'Rechnung Strom'}), 'Rechnung Strom')
        with self.assertRaisesRegex(ValueError, 'Missing identity'):
            naming.title({**INDEX, 'betreff': ' '})

    def test_clean_keeps_ascii_letters_and_digits(self) -> None:
        self.assertEqual(naming.clean('Müller & Söhne: 1/2', 90), 'Mueller-und-Soehne-1-2')
        self.assertEqual(naming.clean('abc def', 4), 'abc')
        with self.assertRaisesRegex(ValueError, 'Empty filename field'):
            naming.clean('../', 90)

    def test_name_check_refuses_long_paths_and_empty_parts(self) -> None:
        self.assertIsNone(naming.check_name(INDEX, 'x' * 100))
        with self.assertRaisesRegex(ValueError, 'Path budget exceeded'):
            naming.check_name(INDEX, 'x' * naming.WINDOWS_MAX)
        with self.assertRaisesRegex(ValueError, 'Empty filename field'):
            naming.check_name({**INDEX, 'absender': '---'}, 'x')


class DailyLogTest(FolderCase):

    def test_events_go_to_the_log_file_of_the_day(self) -> None:
        handler = scan.DailyLog(self.root)

        def write(message: str, *values: object) -> None:
            handler.emit(logging.LogRecord('ki_scan', logging.INFO, '', 0, message, values, None))

        with patch.object(scan.LOG, 'info', write):
            scan.event('token', 'Prüfung', n=1)
            scan.event('token', 'Ende')
        [log] = self.root.iterdir()
        self.assertRegex(log.name, r'^\d{4}-\d{2}-\d{2}\.log$')
        self.assertEqual(log.read_text(encoding='utf-8').splitlines(), ['token Prüfung {"n": 1}', 'token Ende {}'])


class ErrorReasonTest(unittest.TestCase):

    def test_reasons_never_show_document_text(self) -> None:
        for error, expected in ((jsonschema.ValidationError('secret'), 'JSON schema validation failed'),
                                (json.JSONDecodeError('secret', 'secret', 0), 'Invalid JSON response'),
                                (urllib.error.URLError('secret'), 'Local Ollama connection failed'),
                                (subprocess.CalledProcessError(3, 'secret'), 'OCR exit code 3'),
                                (subprocess.TimeoutExpired('secret', 1), 'OCR timeout'),
                                (OSError(errno.ENOSPC, 'secret'), f'OSError errno={errno.ENOSPC} winerror=None'),
                                (ValueError('Empty PDF'), 'Empty PDF'), (ValueError('secret'), 'ValueError')):
            with self.subTest(expected):
                self.assertEqual(scan.error_reason(error), expected)


if __name__ == '__main__':
    unittest.main()
