"""Where the filed documents are: in a folder of their own, outside the installation (#8, D-06).

The file archive_location.json names the archive folder and the installation that it belongs to. A copy of an
installation, for example for a test, therefore refuses to work instead of writing into the real archive.
"""

import functools
import json
import os
from pathlib import Path

import local_environment

FILE = 'archive_location.json'
OWNER = 'ScanToPaperless.txt'      # in the archive folder; names the installation that files documents there
DEFAULT = '01_Fertig'     # how logs, messages and backups name the archive folder


class ArchiveLocationError(RuntimeError):
    """The archive folder is not known for certain. The text is for the user."""


def folder(root):
    """The folder that holds all filed documents. Whether it can be reached is checked at the start of the program."""
    root = Path(root)
    path = root / 'Programm' / FILE
    try:
        state = path.stat()
    except FileNotFoundError as exc:
        raise ArchiveLocationError('Diese Installation hat keinen Archivordner. Eine neue Installation in einem '
                                   'eigenen Ordner anlegen.') from exc
    except OSError as exc:
        raise ArchiveLocationError(f'Programm\\{FILE} ist nicht lesbar ({type(exc).__name__})') from exc
    return _read(root, state.st_mtime_ns, state.st_size)


@functools.lru_cache(maxsize=8)
def _read(root, _changed, _size):
    try:
        data = json.loads((root / 'Programm' / FILE).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise ArchiveLocationError(f'Programm\\{FILE} ist nicht lesbar ({type(exc).__name__})') from exc
    if not isinstance(data, dict) or set(data) != {'version', 'installation', 'archive'} or data['version'] != 1 \
            or not all(isinstance(data[k], str) and Path(data[k]).is_absolute() for k in ('installation', 'archive')):
        raise ArchiveLocationError(f'Programm\\{FILE} ist ungueltig: noetig sind version 1 und vollstaendige Pfade '
                                   'fuer installation und archive')
    if _real(data['installation']) != _real(root):
        raise ArchiveLocationError(f'Der Archivordner gehoert zu einer anderen Installation ({data["installation"]}). '
                                   'Es wird nichts veraendert.')
    _check(root, data['archive'])
    return Path(data['archive'])


def _check(root, archive):
    archive, installation = _real(archive), _real(root)
    if archive.parent == archive or archive.is_relative_to(installation) or installation.is_relative_to(archive):
        raise ArchiveLocationError('Der Archivordner muss ein eigener Ordner ausserhalb der Installation sein')


def problem(root):
    """Why documents cannot be filed safely in the archive folder, or ''."""
    try:
        archive = folder(root)
        if text := _unusable(root, archive):
            return text
        if any((Path(root) / DEFAULT).rglob('*.[pP][dD][fF]')):      # no search, check or backup would see them
            return (f'Im Ordner {DEFAULT} der Installation liegen noch Dokumente, das Archiv ist aber {archive}. '
                    'Diese Dokumente zuerst in denselben Unterordner des Archivs verschieben.')
    except (ArchiveLocationError, OSError) as exc:
        return str(exc)
    return ''


def _unusable(root, archive):
    if not archive.is_dir():
        return f'Der Archivordner {archive} ist nicht erreichbar. Laufwerk pruefen oder den Ordner anlegen.'
    if archive.stat().st_dev != Path(root).stat().st_dev:
        return f'Der Archivordner {archive} muss auf demselben Laufwerk liegen wie die Installation.'
    return local_environment.drive_problem(archive)


def problem_for_new(root, archive):
    """Why a new installation in `root` cannot use the folder `archive`, or ''. Changes nothing."""
    root, archive = Path(root), Path(archive)
    if not root.is_absolute() or not archive.is_absolute():
        return 'Installation und Archivordner brauchen vollstaendige Pfade'
    try:
        _check(root, archive)
        existing = next(p for p in (root, *root.parents) if p.exists())
        if text := _unusable(existing, archive):
            return text
        if any((root / DEFAULT).rglob('*.[pP][dD][fF]')):
            return (f'Im Ordner {root / DEFAULT} liegen schon Dokumente. '
                    'Fuer eine neue Installation ein anderes Ziel waehlen.')
        return _not_empty(root, archive)
    except StopIteration:
        return f'Das Laufwerk von {root} ist nicht erreichbar.'
    except (ArchiveLocationError, OSError) as exc:
        return str(exc)


def _not_empty(root, archive):
    found = {p.name for p in archive.iterdir()}
    if OWNER in found:
        owner = (archive / OWNER).read_text(encoding='utf-8-sig', errors='replace').strip()
        if not owner or _real(owner) != _real(root):
            return (f'Der Archivordner {archive} gehoert zu einer anderen Installation '
                    f'({owner or "unbekannt"}, siehe {OWNER}).')
    if others := sorted(found - {OWNER}):
        return (f'Der Archivordner {archive} ist nicht leer (zum Beispiel {others[0]}); '
                'eine neue Installation braucht einen leeren.')
    return ''


def write(root, archive):
    """Name the archive folder of a new installation, and the installation in that folder.

    `problem_for_new` has checked both.
    """
    (Path(archive) / OWNER).write_text(f'{root}\n', encoding='utf-8')
    data = {'version': 1, 'installation': str(root), 'archive': str(archive)}
    path = Path(root) / 'Programm' / FILE
    temporary = path.with_name(FILE + '.new')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(temporary, path)


def short_path(root, path):
    """A path for logs and the user: relative to the installation; filed documents always start with 01_Fertig."""
    archive = folder(root)
    for form in (Path, os.path.realpath):       # as given, then without short names and links
        found, inside = Path(form(path)), Path(form(archive))
        if found.is_relative_to(inside):
            return (Path(DEFAULT) / found.relative_to(inside)).as_posix()
        if found.is_relative_to(form(root)):
            return found.relative_to(form(root)).as_posix()
    raise ValueError(f'{path} belongs neither to the installation nor to its archive')


def _real(path):
    return Path(os.path.normcase(os.path.realpath(path)))
