"""Backup of the installation and the filed documents with all earlier states, and the way back (#11).

Folder on the backup drive:
    Dateien/ab/abcdef….pdf      every content once, named after its SHA-256
    Staende/2027-01-31_180000.json      one file per backup: which path had which content

A backup only adds files. A document that was damaged or encrypted on the computer therefore gets a new content, and the
earlier states stay as they were. Everything can be read without this program.
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

import archive_location
import folder_access
import ki_scan_base as base
import ki_scan_betrieb as operation
import ki_scan_db as database

VERSION = 1
FOLDER, CONTENTS, STATES, README = 'ScanToPaperless-Sicherung', 'Dateien', 'Staende', 'LIESMICH.txt'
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


# ---------------------------------------------------------------- backup
def run(root, drive, progress=lambda done, total: None):
    """Add the present state to the backup on `drive` and return its file. The program can be in use meanwhile."""
    root, store = Path(root).resolve(), Path(drive) / FOLDER
    if text := target_problem(root, drive):
        raise BackupError(text)
    check = operation.startpruefung(root, abweichungen=False)
    if check['blockiert']:      # for example an archive that is not connected: it must not count as empty
        reasons = [found['text'] for found in check['befunde'] if found['stufe'] == 'blockiert']
        raise BackupError('Keine Sicherung: ' + '; '.join(reasons))
    last = newest(store)
    if last and last['installation'] != str(root):
        raise BackupError(f'In {store} liegt die Sicherung einer anderen Installation ({last["installation"]}).')
    if not store.exists():
        store.mkdir()
        try:
            folder_access.restrict(store)       # before the first document is there
        except (OSError, subprocess.SubprocessError):
            pass        # for example a disk without access rights; the installer tells it
    for name in (CONTENTS, STATES):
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
        return _write_state(store, {'version': VERSION, 'build': base.BUILD, 'time': time, 'installation': str(root),
                                    'archive': str(archive_location.folder(root)), 'files': files})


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
    handle, temporary = tempfile.mkstemp(dir=store / CONTENTS, suffix='.tmp')
    os.close(handle)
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
        Path(temporary).unlink(missing_ok=True)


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
    with tempfile.TemporaryDirectory(dir=store) as folder:
        copy = database.backup(root, 'sicherung', dest=folder)
        return {**_store(copy, store, copy.name), 'time_ns': copy.stat().st_mtime_ns}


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
