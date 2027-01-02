"""Backup of the installation and the filed documents with earlier states, and the way back (#11).

Folder on the backup drive:
    Dateien/ab/abcdef….pdf      every content once, named after its SHA-256
    Staende/2027-01-31_180000.json      one file per backup: which path had which content

A document that was damaged or encrypted on the computer gets a new content, and the earlier states stay as they were.
All states of the last days are kept, and of the time before that one per month. Everything can be read without this
program.
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import archive_location
import folder_access
import ki_scan_base as base
import ki_scan_betrieb as operation
import ki_scan_db as database

VERSION = 1
FOLDER, CONTENTS, STATES, README = 'ScanToPaperless-Sicherung', 'Dateien', 'Staende', 'LIESMICH.txt'
TEMPORARY = 'In-Arbeit'             # unfinished copies, emptied by each backup
LOCK = 'backup.lock'                # one backup at a time; the installer takes it too
KEEP_DAYS = 30
UNUSUAL_COUNT, UNUSUAL_SHARE = 20, 0.1
DOCUMENTS = (f'{archive_location.DEFAULT}/', '03_Originale/')
LOCK_S = 600
BLOCK = 1024 * 1024
LOCATION = f'Programm/{archive_location.FILE}'
DIFFERENCES = ('DATEI_FEHLT', 'INDEX_SHA_ABWEICHEND', 'INDEX_XMP_ABWEICHEND')
README_TEXT = """Sicherung von ScanToPaperless

Nichts in diesem Ordner aendern oder loeschen.
Staende: eine Datei je Sicherung. Sie nennt zu jedem Pfad den Inhalt (sha256).
Dateien: die Inhalte. Die ersten zwei Zeichen von sha256 sind der Unterordner, sha256 ist der Dateiname.
01_Fertig steht fuer den Archivordner.
Zurueckholen: Install_KI_Scan.py --zurueckholen (legt alles in leere Ordner und prueft jede Datei).
"""


class BackupError(RuntimeError):
    """The text is for the user."""


class BackupRunningError(BackupError):
    """Another process is making a backup."""


class Result(NamedTuple):
    """`note` is a text for the user if the backup is complete, but something needs attention."""

    path: Path
    note: str


# ---------------------------------------------------------------- backup
def run(root, drive, progress=lambda done, total: None, keep_all=False):
    """Add the present state to the backup on `drive`. The program can be in use meanwhile.

    Old states are removed afterwards, but not with `keep_all` or when unusually many documents changed.
    """
    root = Path(root).resolve()
    lock = base._sperre_versuchen(root / 'Programm' / LOCK, anlegen=True)
    if lock is None:
        raise BackupRunningError('Es laeuft bereits eine Sicherung oder Installation.')
    try:
        return _run(root, drive, progress, keep_all)
    finally:
        base._sperre_loesen(lock)


def _run(root, drive, progress, keep_all):
    store = Path(drive) / FOLDER
    if text := target_problem(root, drive):
        raise BackupError(text)
    check = operation.startpruefung(root, abweichungen=False)
    if check['blockiert']:      # for example an archive that is not connected: it must not count as empty
        reasons = [found['text'] for found in check['befunde'] if found['stufe'] == 'blockiert']
        raise BackupError('Keine Sicherung: ' + '; '.join(reasons))
    last = newest(store)
    if last and last['installation'] != str(root):
        raise BackupError(f'In {store} liegt die Sicherung einer anderen Installation ({last["installation"]}). '
                          'Bitte einen anderen Ordner waehlen.')
    if not store.exists():
        store.mkdir()
        try:
            folder_access.restrict(store)       # before the first document is there
        except (OSError, subprocess.SubprocessError):
            pass        # for example a disk without access rights; the installer tells it
    shutil.rmtree(store / TEMPORARY, ignore_errors=True)
    for name in (CONTENTS, STATES, TEMPORARY):
        (store / name).mkdir(exist_ok=True)
    (store / README).write_text(README_TEXT, encoding='utf-8')
    known = last['files'] if last else {}
    _check_space(store, root, known)
    known = {**known, **_store_files(root, store, known, progress)}       # takes long, but blocks nobody
    with base.write_lock(root, LOCK_S):
        files = _store_files(root, store, known, lambda *_: None)
        if database.path(root).is_file():
            files[f'Programm/{database.path(root).name}'] = _store_database(root, store)
        time = dt.datetime.now().astimezone().isoformat(timespec='seconds')
        path = _write_state(store, {'version': VERSION, 'build': base.BUILD, 'time': time, 'installation': str(root),
                                    'archive': str(archive_location.folder(root)), 'files': files})
    note = unusual_changes(last['files'], files) if last else ''
    if not note and not keep_all:
        try:
            prune(store)
        except (BackupError, OSError) as exc:
            note = f'Die Sicherung ist vollstaendig, aber alte Staende wurden nicht aufgeraeumt: {exc}'
    return Result(path, note)


def unusual_changes(before, now):
    """A text if many documents of the last backup are gone or have another content, as after an encryption."""
    present = {entry['sha256'] for entry in now.values()}
    documents = [entry for name, entry in before.items()
                 if name.startswith(DOCUMENTS) and name.lower().endswith('.pdf')]
    gone = sum(entry['sha256'] not in present for entry in documents)
    if gone < UNUSUAL_COUNT or gone < UNUSUAL_SHARE * len(documents):
        return ''
    return (f'{gone} von {len(documents)} Dokumenten sind seit der letzten Sicherung geaendert oder verschwunden. '
            'Falls das nicht beabsichtigt war, den PC nicht weiter benutzen. '
            'Die frueheren Staende sind noch in der Sicherung.')


def prune(store):
    """Remove old states and the contents that no other state needs. Never after finding a state that is damaged."""
    kept, needed, months = [], set(), set()
    limit = (dt.datetime.now() - dt.timedelta(days=KEEP_DAYS)).strftime('%Y-%m-%d')
    found = states(store)
    for path in found:
        if path.name >= limit or path.name[:7] not in months:
            kept.append(path)
            needed |= {_content(store, name, entry['sha256']) for name, entry in read_state(path)['files'].items()}
        months.add(path.name[:7])
    for path in found:
        if path not in kept:
            path.unlink()
    for path in (store / CONTENTS).glob('*/*'):
        if path not in needed:
            path.unlink()


def target_problem(root, drive):
    """Why `drive` cannot hold the backup, or ''."""
    drive = Path(drive)
    if not drive.is_absolute() or not drive.is_dir():
        return f'Der Sicherungsordner {drive} ist nicht erreichbar. Laufwerk anschliessen oder den Ordner anlegen.'
    if _same_drive(root, drive):
        return f'{drive} liegt auf demselben Laufwerk wie die Installation. Die Sicherung braucht ein anderes.'
    return ''


def _same_drive(root, drive):
    return Path(root).stat().st_dev == Path(drive).stat().st_dev


def _check_space(store, root, known):
    needed = database.path(root).stat().st_size if database.path(root).is_file() else 0
    for path, name in operation.files_to_back_up(root):
        size = path.stat().st_size
        if known.get(name, {}).get('size') != size:
            needed += size
    if shutil.disk_usage(store).free < needed:
        raise BackupError(f'Zu wenig Platz fuer die Sicherung: noetig sind {needed // BLOCK + 1} MB.')


def _store_files(root, store, known, progress):
    """{path: content} of all files. Only files with another size or time than in `known` are read."""
    files, sources = {}, list(operation.files_to_back_up(root))
    for number, (path, name) in enumerate(sources, 1):
        try:
            state = path.stat()
            entry = known.get(name)
            if not entry or (entry['size'], entry['time_ns']) != (state.st_size, state.st_mtime_ns) \
                    or not _is_stored(store, name, entry):
                entry = {**_store(path, store, name), 'time_ns': state.st_mtime_ns}
        except FileNotFoundError:       # moved or finished since the folder was read
            if path.exists():
                raise
            continue
        files[name] = entry
        progress(number, len(sources))
    return files


def _content(store, name, sha):
    return store / CONTENTS / sha[:2] / (sha + PurePosixPath(name).suffix.lower())


def _is_stored(store, name, entry):
    path = _content(store, name, entry['sha256'])
    return path.is_file() and path.stat().st_size == entry['size']


def _store(path, store, name):
    """Copy one file into the store, if its content is new. The copy is read again before it counts."""
    temporary = store / TEMPORARY / 'copy'
    try:
        sha, size = _copy(path, temporary)
        entry = {'sha256': sha, 'size': size}
        if not _is_stored(store, name, entry):
            if base.sha256(temporary) != sha:
                raise BackupError(f'Die Kopie von {name} ist fehlerhaft. Das Laufwerk der Sicherung pruefen.')
            target = _content(store, name, sha)
            target.parent.mkdir(exist_ok=True)
            os.replace(temporary, target)
        return entry
    finally:
        temporary.unlink(missing_ok=True)


def _copy(source, target):
    """Checksum and size of what was copied. The source, for example a log, can grow at the same time."""
    digest, size = hashlib.sha256(), 0
    with open(base.lang(source), 'rb') as read, open(base.lang(target), 'wb') as write:
        while block := read.read(BLOCK):
            digest.update(block)
            size += len(block)
            write.write(block)
        write.flush()
        os.fsync(write.fileno())
    return digest.hexdigest(), size


def _store_database(root, store):
    copy = database.backup(root, 'sicherung', dest=store / TEMPORARY)
    entry = {**_store(copy, store, copy.name), 'time_ns': copy.stat().st_mtime_ns}
    copy.unlink()
    return entry


# ---------------------------------------------------------------- states
def _checksum(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def _write_state(store, state):
    path = store / STATES / (dt.datetime.now().strftime('%Y-%m-%d_%H%M%S_%f') + '.json')
    base.atomic_json(path, {**state, 'checksum': _checksum(state)})
    return path


def states(store):
    """The files of all states, newest first."""
    return sorted((Path(store) / STATES).glob('[0-9]*.json'), reverse=True)


def read_state(path):
    try:
        state = json.loads(Path(path).read_text(encoding='utf-8'))
        checksum, version = state.pop('checksum'), state['version']
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BackupError(f'Der Stand {Path(path).name} ist nicht lesbar.') from exc
    if version != VERSION:
        raise BackupError(f'Der Stand {Path(path).name} stammt von einer anderen Programmversion.')
    if checksum != _checksum(state):
        raise BackupError(f'Der Stand {Path(path).name} ist beschaedigt.')
    return state


def newest(store):
    """The newest state that can be read, or None if there is no backup yet."""
    found = states(store)
    for path in found:
        try:
            return read_state(path)
        except BackupError:
            continue
    if found:
        raise BackupError(f'Kein Stand in {store} ist lesbar.')
    return None


# ---------------------------------------------------------------- the way back
def restore(drive, root, archive, name='', progress=lambda done, total: None):
    """Bring back the newest state, or the one called `name`, into two empty folders.

    Returns what is missing, damaged or contradictory. Nothing that exists is overwritten. The program can only start
    in `root` after the end, because the file that names the archive folder is written last.
    """
    root, archive, store = Path(root), Path(archive), Path(drive) / FOLDER
    found = [path for path in states(store) if not name or path.stem == name]
    if not found:
        raise BackupError(f'In {store} gibt es ' + (f'den Stand {name} nicht.' if name else 'keine Sicherung.'))
    state = read_state(found[0])
    if root.exists() and any(root.iterdir()):
        raise BackupError(f'Der Ordner {root} ist nicht leer.')
    archive.mkdir(parents=True, exist_ok=True)
    if text := archive_location.problem_for_new(root, archive):
        raise BackupError(text)
    if shutil.disk_usage(archive).free < sum(entry['size'] for entry in state['files'].values()):
        raise BackupError(f'Zu wenig Platz auf dem Laufwerk von {archive}.')
    for folder in operation.VOLL_ORDNER:
        if folder != archive_location.DEFAULT:
            (root / folder).mkdir(parents=True, exist_ok=True)
    problems = []
    for number, (path, entry) in enumerate(state['files'].items(), 1):
        if path not in (LOCATION, f'{archive_location.DEFAULT}/{archive_location.OWNER}'):
            problems += _bring_back(store, path, entry, _target(root, archive, path))
        progress(number, len(state['files']))
    archive_location.write(root, archive)
    return problems + _contradictions(root)


def _target(root, archive, path):
    top, *rest = PurePosixPath(path).parts
    if top not in operation.VOLL_ORDNER or not rest or '..' in rest or any(c in path for c in ':\\'):
        raise BackupError(f'Der Stand enthaelt einen ungueltigen Pfad: {path}')
    return archive.joinpath(*rest) if top == archive_location.DEFAULT else root.joinpath(top, *rest)


def _bring_back(store, path, entry, target):
    """The problem with one file as a list. A damaged file is not kept."""
    os.makedirs(base.lang(target.parent), exist_ok=True)
    try:
        sha, _ = _copy(_content(store, path, entry['sha256']), target)
    except FileNotFoundError:
        return [f'Fehlt in der Sicherung: {path}']
    if sha != entry['sha256']:
        os.unlink(base.lang(target))
        return [f'In der Sicherung beschaedigt: {path}']
    os.utime(base.lang(target), ns=(entry['time_ns'], entry['time_ns']))
    return []


def _contradictions(root):
    """Differences between the database and the documents, also in their metadata."""
    problems = [f'Datenbank: {text}' for text in database.check(root, full=True)]
    if problems or not database.path(root).is_file():
        return problems
    for path in database.documents(root, with_text=False):
        codes = [code for code in operation.dokument_pruefen(root, path) if code.startswith(DIFFERENCES)]
        problems += [f'{path}: {", ".join(codes)}'] if codes else []
    return problems
