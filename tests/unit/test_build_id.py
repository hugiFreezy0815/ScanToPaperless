"""The build ID and the package name are written in several files; they must agree.

A package with the build ID of an installed version is dangerous: a rollback only considers backups of a different
build and would skip the installed one. Usage (from the repository root):
python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
RELEASED_BUILDS = ('V480-K14-20261220', 'V480-K22-20261222', 'V480-K23-20261223')
CONTROL_SCRIPT = REPOSITORY / 'installer' / 'KI-Scan-K24.ps1'


def read(path: Path) -> str:
    return path.read_text(encoding='utf-8-sig')


def value(path: Path, pattern: str) -> str:
    """The only match of pattern in the file."""
    matches = re.findall(pattern, read(path), re.MULTILINE)
    if len(matches) != 1:
        raise AssertionError(f'{path.name}: {len(matches)} matches for {pattern}')
    return matches[0]


class BuildId(unittest.TestCase):

    def setUp(self) -> None:
        self.build = value(REPOSITORY / 'src' / 'scantopaperless' / 'ki_scan_base_v480.py', r"^BUILD = '([^']+)'")

    def test_same_build_id_everywhere(self) -> None:
        self.assertRegex(self.build, r'^V480-K\d+-\d{8}$')
        self.assertEqual(value(REPOSITORY / 'installer' / 'Install_KI_Scan_V480.py', r"^BUILD = '([^']+)'"), self.build)
        self.assertEqual(value(CONTROL_SCRIPT, r"^\$NeuerBuild = '([^']+)'"), self.build)
        self.assertEqual(value(REPOSITORY / 'ci' / 'acceptance_windows.ps1', r"^\$targetBuild = '([^']+)'"), self.build)
        short = value(REPOSITORY / 'ci' / 'upgrade_paths.py', r"^TARGET_BUILD = '([^']+)'")
        self.assertEqual(short, self.build.rpartition('-')[0])

    def test_build_id_differs_from_released_builds(self) -> None:
        self.assertNotIn(self.build, RELEASED_BUILDS)

    def test_control_script_accepts_released_builds_and_itself(self) -> None:
        allowed = re.findall(r"'([^']+)'", value(CONTROL_SCRIPT, r'^\$Ausgangsbuilds = @\(([^)]*)\)'))
        for build in (*RELEASED_BUILDS, self.build):
            self.assertIn(build, allowed)

    def test_same_package_name_everywhere(self) -> None:
        name = value(CONTROL_SCRIPT, r"^\$Paketname = '([^']+)'")
        self.assertEqual(name, 'KI-Scan-' + self.build.rpartition('-')[0] + '.zip')
        self.assertIn(f"'{name}'", read(REPOSITORY / 'ci' / 'build_packages.py'))
        used = set(re.findall(r'KI-Scan-V480-K\d+[^\'"*]*\.zip', read(REPOSITORY / 'ci' / 'acceptance_windows.ps1')))
        self.assertEqual(used, {name})


if __name__ == '__main__':
    unittest.main()
