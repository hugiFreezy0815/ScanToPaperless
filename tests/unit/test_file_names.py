"""Tests of the program file names and of what the installer does with other versions (refactoring step 4, #3, D-14).

ci/new_installation.py runs the installer completely.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPOSITORY / 'tools'), str(REPOSITORY / 'installer'), str(REPOSITORY / 'src' / 'scantopaperless')]
import assemble_package  # noqa: E402 - found through the path added above

installer = importlib.import_module('Install_KI_Scan')
VERSION_IN_NAME = re.compile(r'_v\d|_K\d\d_V|[_-]V?4\d\d', re.IGNORECASE)


class NameListTest(unittest.TestCase):

    def test_no_file_name_has_a_version(self) -> None:
        self.assertEqual([n for n in assemble_package.package_files() if VERSION_IN_NAME.search(n)], [])


class OtherVersionTest(unittest.TestCase):

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'KI-Scan'
        self.program = self.root / 'Programm'
        self.program.mkdir(parents=True)

    def write(self, name: str, text: str = '') -> None:
        (self.program / name).write_text(text, encoding='utf-8')

    def errors(self) -> list[str]:
        return installer.preflight(self.root, require_models=False)[0]

    def test_version_and_build(self) -> None:
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('neu', ''))
        self.write('ki_scan.py')
        self.write('ki_scan_base.py', "BUILD = 'V480-K25-20270101'\n")
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)),
                         ('V4.8.0', 'V480-K25-20270101'))

    def test_old_version_is_refused_and_not_touched(self) -> None:
        for name in ('ki_scan_v46.py', 'ki_scan_v473.py', 'ki_scan_v480.py'):
            with self.subTest(name):
                self.write(name)
                self.assertIn(installer.OLDER, self.errors())
                for action in (installer.install, installer.rollback):
                    with self.assertRaisesRegex(installer.InstallError, 'aeltere Version'):
                        action(self.root, str)
                self.assertEqual([p.name for p in self.root.rglob('*')], ['Programm', name])
                (self.program / name).unlink()

    def test_old_version_next_to_the_new_one_is_refused(self) -> None:
        self.write('ki_scan.py')
        self.write('ki_scan_v480.py')
        self.assertIn(installer.OLDER, self.errors())

    def test_newer_build_is_not_replaced(self) -> None:
        self.write('ki_scan.py')
        for build, refused in ((installer.BUILD, False), ('V480-K24-20200101', False), ('V480-K30-20991231', True)):
            with self.subTest(build):
                self.write('ki_scan_base.py', f"BUILD = '{build}'\n")
                self.assertEqual(any('neuerer Stand' in e for e in self.errors()), refused)

    def test_installation_needs_its_own_archive_folder(self) -> None:
        self.write('ki_scan.py')
        self.assertTrue([e for e in self.errors() if 'keinen eigenen Archivordner' in e])
        archive = self.root.parent / 'DigitalDocuments'
        archive.mkdir()
        installer.location().write(self.root, archive)
        self.assertFalse([e for e in self.errors() if 'Archivordner' in e])


if __name__ == '__main__':
    unittest.main()
