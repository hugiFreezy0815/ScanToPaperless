"""Assemble the flat program folder of the current build from the repository layout.

The repository keeps product code, regression tests, measurement tools and the installer in separate folders
(refactoring step 2a, ADR-0010). The installed program, the release ZIP and the regression tests still work with one
flat folder, so this script copies the files of all source folders into one target folder, file names unchanged.

Usage (from anywhere):

    python -B tools/assemble_package.py <target-directory>

The target must not exist or must be empty. Two files with the same name (ignoring case, as on Windows) stop the
assembly, so nothing is overwritten silently. Hidden files and unexpected file types stop it too, so local files such
as `.env` or a scratch database never get into a package.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
SOURCES = (
    REPOSITORY / 'src' / 'scantopaperless',   # product modules and default configuration
    REPOSITORY / 'tests' / 'regression',      # self-tests shipped with and run by the installer
    REPOSITORY / 'tools' / 'measurement',     # measurement and check scripts of the build
    REPOSITORY / 'installer',                 # installer and Windows control script
)
SKIPPED = {'__pycache__', '.DS_Store'}
PACKAGED_TYPES = {'.py', '.json', '.ps1'}


def package_files() -> dict[str, Path]:
    """Return {file name: source path} for every file of the flat program folder."""
    files: dict[str, Path] = {}
    seen: dict[str, Path] = {}
    for folder in SOURCES:
        if not folder.is_dir():
            raise SystemExit(f'Source folder missing: {folder}')
        for path in sorted(folder.iterdir()):
            if path.name in SKIPPED or path.suffix == '.pyc':
                continue
            if not path.is_file():
                raise SystemExit(f'Unexpected subfolder in a package source: {path}')
            if path.name.startswith('.') or path.suffix not in PACKAGED_TYPES:
                raise SystemExit(f'Unexpected file in a package source: {path}')
            key = path.name.casefold()
            if key in seen:
                raise SystemExit(f'Duplicate file name {path.name}: {seen[key]} and {path}')
            files[path.name] = seen[key] = path
    return files


def assemble(target: Path) -> list[str]:
    """Copy all package files into `target` (created if missing, must be empty) and return their names."""
    target = Path(target)
    if target.exists() and not target.is_dir():
        raise SystemExit(f'Target is not a folder: {target}')
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f'Target is not empty: {target}')
    files = package_files()
    target.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        shutil.copy2(source, target / name)
    return sorted(files)


def main(argv: list[str]) -> int:
    """Command line entry point; see the module docstring."""
    if len(argv) != 1:
        print(__doc__)
        return 2
    names = assemble(Path(argv[0]))
    print(f'Assembled {len(names)} files into {argv[0]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
