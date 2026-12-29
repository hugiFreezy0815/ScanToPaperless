"""File-level safety checks around one reference run (issue #3).

Compares the monitored folder before and after the run: files outside the allowed folders, changed or deleted files
that must stay as they are, and originals that were not preserved. The monitored folder starts several levels above
the program root, so relative paths such as ../../ stay visible. Files written to an unrelated absolute path cannot be
seen.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

ALLOWED_TOP = {'00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', '06_Bewertung',
               'Programm', 'Sicherungen'}
DOCUMENT_TOP = ALLOWED_TOP - {'Programm', '04_Protokolle'}   # folders in which a PDF may appear
# State files in Programm that a run updates. Everything else that existed before must stay unchanged.
STATE_SUFFIXES = {'.sqlite', '.sqlite-wal', '.sqlite-shm', '.lock'}
STATE_NAMES = {'namen_v472.json'}

Snapshot = dict[Path, str]


@dataclass
class FileFindings:
    """New files and violations found after a run."""

    new: list[Path] = field(default_factory=list)
    escapes: list[str] = field(default_factory=list)   # files written outside the allowed folders
    damaged: list[str] = field(default_factory=list)   # changed or deleted files, originals not preserved


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder: Path) -> Snapshot:
    return {p: digest(p) for p in folder.rglob('*') if p.is_file()}


def _allowed(path: Path, root: Path) -> bool:
    if not path.is_relative_to(root):
        return False
    top = path.relative_to(root).parts[0]
    return top in (DOCUMENT_TOP if path.suffix.lower() == '.pdf' else ALLOWED_TOP)


def _is_state(path: Path, root: Path) -> bool:
    return path.parent == root / 'Programm' and (path.suffix in STATE_SUFFIXES or path.name in STATE_NAMES)


def compare(before: Snapshot, after: Snapshot, root: Path, monitored: Path, imported: list[str]) -> FileFindings:
    """Findings of one run; imported holds the SHA-256 of every PDF that was put into the inbox."""
    new = sorted(after.keys() - before.keys())
    found = FileFindings(new=new, escapes=[p.relative_to(monitored).as_posix() for p in new if not _allowed(p, root)])
    for path, old in sorted(before.items()):
        if _is_state(path, root):
            continue
        name = path.relative_to(monitored).as_posix()
        if path not in after:
            found.damaged.append(f'deleted: {name}')
        elif after[path] != old:
            found.damaged.append(f'changed: {name}')
    originals = {value for path, value in after.items() if path.is_relative_to(root / '03_Originale')}
    found.damaged += [f'original not preserved: import {number}' for number, value in enumerate(imported, 1)
                      if value not in originals]
    return found
