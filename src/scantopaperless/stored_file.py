"""Compare a file that was just stored with the approved folder and name (#8)."""

import os
import re
import unicodedata
from pathlib import Path


class MismatchError(RuntimeError):
    """The file is not where the preview said. This is never recorded as a success."""


def check(path, folder, stem):
    """Raise MismatchError unless `path` is in `folder` with the name `stem`, or with the number of a copy (_002)."""
    path, folder = Path(path), Path(folder)
    if path.name not in os.listdir(path.parent):        # the real spelling; exists() ignores upper and lower case
        raise MismatchError(f'Die abgelegte Datei {path.name} fehlt oder heisst anders')
    if _key(path.resolve().parent) != _key(folder.resolve()):
        raise MismatchError(f'Die Datei liegt in {path.parent} statt in {folder}')
    if not re.fullmatch(re.escape(stem) + r'(_\d{3,4})?\.pdf', path.name):
        raise MismatchError(f'Die Datei heisst {path.name} statt {stem}.pdf')


def _key(folder):
    return os.path.normcase(unicodedata.normalize('NFC', str(folder)))
