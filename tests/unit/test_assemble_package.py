"""Tests of tools/assemble_package.py and of the rules for the files it packages (ADR-0010).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import ast
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tools'))
import assemble_package  # noqa: E402 - found through the path added above

PRODUCT = REPOSITORY / 'src' / 'scantopaperless'
INSTALLER = REPOSITORY / 'installer' / 'Install_KI_Scan_V480.py'
# Product files the V4.8.0 installer deliberately does not list in NEW_FILES or BASE_FILES.
NOT_LISTED = {
    'kategorien.json',            # user configuration, handled separately
    'ki_scan_control_v473.py',    # installed by the V4.7.3 installer
    'ki_scan_diagnose_v4732.py',  # installed by the V4.7.3.2 installer
    'ki_scan_analysis_v46.py',    # these three only import each other; removed in refactoring step 3
    'ki_scan_category_v46.py',
    'ki_scan_retry_v46.py',
}


def _installer_files() -> set[str]:
    """File names in NEW_FILES and BASE_FILES, read without running the installer."""
    names: set[str] = set()
    for node in ast.parse(INSTALLER.read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', '') in ('NEW_FILES', 'BASE_FILES'):
            names.update(ast.literal_eval(node.value))
    return names


class AssembleTest(unittest.TestCase):
    """Behaviour of the assembly on small source folders."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.sources = (self.root / 'a', self.root / 'b')
        for source in self.sources:
            source.mkdir()
        (self.sources[0] / 'one.py').write_bytes(b'x = 1\r\n')
        (self.sources[1] / 'two.json').write_bytes(b'{}\n')
        self.target = self.root / 'target'
        patcher = patch.object(assemble_package, 'SOURCES', self.sources)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_stops(self, message: str) -> None:
        with self.assertRaisesRegex(SystemExit, message):
            assemble_package.assemble(self.target)

    def test_copies_all_files_unchanged(self) -> None:
        (self.sources[0] / '__pycache__').mkdir()
        self.assertEqual(assemble_package.assemble(self.target), ['one.py', 'two.json'])
        self.assertEqual({p.name: p.read_bytes() for p in self.target.iterdir()},
                         {'one.py': b'x = 1\r\n', 'two.json': b'{}\n'})

    def test_stops_on_duplicate_name_even_with_other_case(self) -> None:
        (self.sources[1] / 'One.py').touch()
        self.assert_stops('Duplicate file name')
        self.assertFalse(self.target.exists())

    def test_stops_on_stray_file(self) -> None:
        for name in ('.env', 'scratch.db', '.hidden.py'):
            with self.subTest(name):
                stray = self.sources[0] / name
                stray.touch()
                self.assert_stops('Unexpected file')
                stray.unlink()

    def test_stops_on_subfolder(self) -> None:
        (self.sources[0] / 'sub').mkdir()
        self.assert_stops('Unexpected subfolder')

    def test_stops_on_missing_source(self) -> None:
        (self.sources[1] / 'two.json').unlink()
        self.sources[1].rmdir()
        self.assert_stops('Source folder missing')

    def test_never_writes_into_a_used_target(self) -> None:
        self.target.mkdir()
        (self.target / 'keep.txt').write_text('user data', encoding='utf-8')
        self.assert_stops('Target is not empty')
        self.assertEqual([p.name for p in self.target.iterdir()], ['keep.txt'])

    def test_stops_if_target_is_a_file(self) -> None:
        self.target.touch()
        self.assert_stops('Target is not a folder')


class RepositoryTest(unittest.TestCase):
    """Rules for the real source folders."""

    def test_assembled_files_equal_their_sources(self) -> None:
        files = assemble_package.package_files()
        with tempfile.TemporaryDirectory() as folder:
            assemble_package.assemble(Path(folder))
            self.assertEqual({p.name: p.read_bytes() for p in Path(folder).iterdir()},
                             {name: path.read_bytes() for name, path in files.items()})

    def test_every_product_file_is_known_to_the_installer(self) -> None:
        product = {p.name for p in PRODUCT.iterdir() if p.is_file()}
        self.assertEqual(product - _installer_files(), NOT_LISTED)

    def test_installer_lists_only_existing_files(self) -> None:
        self.assertEqual(_installer_files() - set(assemble_package.package_files()), set())

    def test_lint_exclusions_name_single_existing_files(self) -> None:
        config = tomllib.loads((REPOSITORY / 'pyproject.toml').read_text(encoding='utf-8'))
        for name in config['tool']['ruff']['extend-exclude']:
            with self.subTest(name):
                self.assertTrue((REPOSITORY / name).is_file())


if __name__ == '__main__':
    unittest.main()
