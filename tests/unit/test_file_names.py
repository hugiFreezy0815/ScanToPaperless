"""Tests of the update from file names with a version (up to K23) to names without one (refactoring step 4, #3).

ci/upgrade_paths.py runs the complete update with real installations of K14, K22 and K23.
Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPOSITORY / 'tools'), str(REPOSITORY / 'installer')]
import assemble_package  # noqa: E402 - found through the path added above

installer = importlib.import_module('Install_KI_Scan')
VERSION_IN_NAME = re.compile(r'_v\d|_K\d\d_V|[_-]V?4\d\d', re.IGNORECASE)


class NameListTest(unittest.TestCase):

    def test_no_file_name_has_a_version(self) -> None:
        self.assertEqual([n for n in assemble_package.package_files() if VERSION_IN_NAME.search(n)], [])

    def test_every_new_name_is_installed_and_no_old_one(self) -> None:
        installed = set(installer.NEW_FILES + installer.BASE_FILES)
        self.assertLessEqual(set(installer.RENAMED.values()), installed)
        self.assertEqual(installed & set(installer.OLD_FILES), set())
        self.assertEqual(len(set(installer.RENAMED.values())), len(installer.RENAMED))

    def test_no_user_data_is_removed(self) -> None:
        """Data files keep their names until the data migration."""
        data = {*installer.DATA_FILES, *installer.V48_DATA, installer.DB_FILE}
        self.assertEqual(set(installer.OLD_FILES) & data, set())


class InstallationTest(unittest.TestCase):

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'KI-Scan'
        self.program = self.root / 'Programm'
        self.program.mkdir(parents=True)
        package = Path(folder.name) / 'package'                   # the installer works next to the files it installs
        assemble_package.assemble(package)
        patcher = patch.multiple(installer, HERE=package)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name: str, text: str) -> None:
        (self.program / name).write_text(text, encoding='utf-8')

    def test_version_and_build_are_found_under_both_names(self) -> None:
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('neu', ''))
        self.write('ki_scan.py', '')
        self.write('ki_scan_base.py', "BUILD = 'new'\n")
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('V4.8.0', 'new'))
        (self.program / 'ki_scan.py').rename(self.program / 'ki_scan_v480.py')
        self.write('ki_scan_base_v480.py', "BUILD = 'old'\n")     # an older package was installed over the newer one
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('V4.8.0', 'old'))

    def test_files_left_by_an_older_package_do_not_hide_v473(self) -> None:
        """The K23 package goes back to V4.7.3 without removing the new names, which it does not know."""
        self.write('ki_scan.py', '')
        self.write('ki_scan_base.py', "BUILD = 'new'\n")
        self.write('ki_scan_v473.py', '')
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('V4.7.3-veraendert', ''))
        self.write('ki_scan_v480.py', '')                         # K14 to K23 keep the V4.7.3 modules
        self.write('ki_scan_base_v480.py', "BUILD = 'old'\n")
        self.assertEqual((installer.detect(self.root), installer.installed_build(self.root)), ('V4.8.0', 'old'))

    def test_rollback_takes_files_the_older_backup_lacks_from_a_later_one(self) -> None:
        self.write('ki_scan_v473.py', 'pipeline')
        first = installer.backup(self.root, ['ki_scan_v473.py'], str)     # as K14: does not list the control module
        self.write('ki_scan_control_v473.py', 'control')
        self.write('ki_scan_v480.py', '')
        later = installer.backup(self.root, ['ki_scan_control_v473.py', 'ki_scan_v480.py'], str)
        for name in ('ki_scan_control_v473.py', 'ki_scan_v480.py'):
            (self.program / name).unlink()
        installer.restore_unlisted(self.root, first, str)
        self.assertEqual((self.program / 'ki_scan_control_v473.py').read_text(encoding='utf-8'), 'control')
        self.assertFalse((self.program / 'ki_scan_v480.py').exists(), 'a V4.8 module does not belong to V4.7.3')

        (self.program / 'ki_scan_control_v473.py').unlink()
        (later / 'ki_scan_control_v473.py').write_text('damaged', encoding='utf-8')
        with self.assertRaises(installer.InstallError):
            installer.restore_unlisted(self.root, first, str)
        self.assertFalse((self.program / 'ki_scan_control_v473.py').exists())

    def test_preview_names_old_files_and_the_backup_contains_them(self) -> None:
        for name in ('ki_scan_v480.py', 'ki_scan_v45.py', 'archive_v4.py', 'my_own_script.py'):
            self.write(name, name)
        plan = installer.plan(self.root)
        self.assertEqual(set(plan['entfernt']), {'ki_scan_v480.py', 'ki_scan_v45.py', 'archive_v4.py'})
        self.assertLessEqual(set(plan['entfernt']), set(plan['sicherung']))

    def test_changed_base_file_stops_the_update_under_its_old_name(self) -> None:
        """As before: the update refuses to replace a routing file that was changed on this computer."""
        delivered = (installer.HERE / 'archive_routing.py').read_text(encoding='utf-8')
        for text, refused in ((delivered, False), ('# changed', True)):
            self.write('archive_v4.py', text)
            errors = installer.preflight(self.root, require_models=False)[0]
            self.assertEqual(any(e.startswith('archive_v4.py weicht') for e in errors), refused, errors)


class MeasurementTest(unittest.TestCase):

    def test_old_package_is_measured_not_the_one_of_the_script(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            package, old = Path(folder) / 'new', Path(folder) / 'old'
            assemble_package.assemble(package)
            old.mkdir()
            (old / 'ki_scan_base_v480.py').write_text("BUILD = 'old package'\n", encoding='utf-8')
            (old / 'ki_scan_v480.py').write_text('import ki_scan_base_v480 as base\n', encoding='utf-8')
            code = ('import sys; sys.path[:0] = sys.argv[1:]; import Messlauf; '
                    'sys.meta_path.insert(0, Messlauf.AlteNamen(sys.argv[1])); '
                    'import ki_scan_base, ki_scan; print(ki_scan_base.BUILD, ki_scan.base is ki_scan_base)')
            for first, expected in ((old, 'old package True'), (package, installer.BUILD + ' True')):
                run = subprocess.run([sys.executable, '-B', '-c', code, str(first), str(package)], capture_output=True,
                                     text=True, check=False)
                self.assertEqual(run.stdout.strip(), expected, run.stderr)


if __name__ == '__main__':
    unittest.main()
