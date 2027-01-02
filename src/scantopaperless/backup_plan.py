"""Regular backups: on which drives, when the last one was, and what the user has to know about them (#11).

The window and the processing start this file as a process of its own once an hour. It makes a backup on each connected
drive that has none from today. So a long backup blocks nobody, and closing the window does not interrupt it.
"""

import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

import jsonschema

import backup
import ki_scan_base as base

FILE, STATUS = 'backup_targets.json', 'backup_status.json'
INTERVAL_S = 3600
NOW = '--now'
LONGEST_DAYS = 366
TARGET = {'name': {'type': 'string', 'pattern': r'\S'}, 'folder': {'type': 'string', 'pattern': r'\S'},
          'max_age_days': {'type': 'integer', 'minimum': 1, 'maximum': LONGEST_DAYS}, 'off_site': {'type': 'boolean'}}
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['version', 'targets'], 'properties': {
    'version': {'const': 1}, 'targets': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False, 'required': list(TARGET), 'properties': TARGET}}}}
NOTHING = 'Es ist keine Sicherung eingerichtet. Faellt die Festplatte aus, sind alle Dokumente verloren.'
TOO_FEW = 'Empfohlen sind mindestens zwei Sicherungslaufwerke, eines davon ausser Haus.'


class PlanError(RuntimeError):
    """The text is for the user."""


# ---------------------------------------------------------------- targets
def targets(root):
    path = Path(root) / 'Programm' / FILE
    if not path.exists():
        return []
    data = base.read_json(path)
    _check(data)
    return data['targets']


def save(root, new):
    data = {'version': 1, 'targets': new}
    _check(data)
    with base.write_lock(root):
        base.atomic_json(Path(root) / 'Programm' / FILE, data)


def _check(data):
    try:
        jsonschema.validate(data, SCHEMA)
    except jsonschema.ValidationError as exc:
        place = '/'.join(str(part) for part in exc.absolute_path) or 'Aufbau'
        raise PlanError(f'Programm\\{FILE} ist ungueltig ({place}: {exc.message[:200]}). '
                        'Es wird nichts gesichert.') from exc
    for target in data['targets']:
        folder = Path(target['folder'])
        # Another disk can get the same drive letter. Only a folder of its own shows which disk is connected.
        if not folder.is_absolute() or folder.parent == folder:
            raise PlanError(f'{folder}: Bitte einen Ordner auf dem Laufwerk angeben, nicht das Laufwerk selbst.')
    for key, text in (('name', 'Name'), ('folder', 'Ordner')):
        if len({os.path.normcase(os.path.normpath(target[key])) for target in data['targets']}) < len(data['targets']):
            raise PlanError(f'Zwei Sicherungsziele haben denselben {text}. Zwei Platten brauchen verschiedene Ordner, '
                            'zum Beispiel E:\\Sicherung-A und E:\\Sicherung-B.')


# ---------------------------------------------------------------- what happened
def _status(root):
    """{folder: {last, error, note}}. Without a readable file the backups count as missing, which the user then sees."""
    data = base.read_json(Path(root) / 'Programm' / STATUS)
    return data['targets'] if isinstance(data, dict) and isinstance(data.get('targets'), dict) else {}


def _record(root, folder, **changes):
    status = _status(root)
    status[folder] = {**status.get(folder, {}), **changes}
    base.atomic_json(Path(root) / 'Programm' / STATUS, {'version': 1, 'targets': status})


def _last(entry):
    try:
        return dt.datetime.fromisoformat(entry['last'])
    except (KeyError, TypeError, ValueError):
        return None


def confirm(root):
    """The user has read the notes. Old states are removed again from the next backup on."""
    for folder, entry in _status(root).items():
        if entry.get('note'):
            _record(root, folder, note='')


def notes(root):
    return [entry['note'] for entry in _status(root).values() if entry.get('note')]


def problems(root, now=None):
    """What the user has to do, as texts. Empty if all backups are recent."""
    now = now or dt.datetime.now().astimezone()
    try:
        found = targets(root)
    except PlanError as exc:
        return [str(exc)]
    if not found:
        return [NOTHING]
    status, texts = _status(root), []
    for target in found:
        entry = status.get(target['folder'], {})
        last, missing = _last(entry), ''
        if last is None:
            missing = 'noch keine Sicherung.'
        elif now - last > dt.timedelta(days=target['max_age_days']):
            missing = f'letzte Sicherung vor {(now - last).days} Tagen.'
        if missing:
            reason = entry.get('error') or f'Bitte das Laufwerk mit dem Ordner {target["folder"]} anschliessen.'
            texts.append(f'{target["name"]}: {missing} {reason}')
        if entry.get('note'):
            texts.append(f'{target["name"]}: {entry["note"]}')
    return texts


def summary(root):
    """Text for the window."""
    lines = [f'ACHTUNG - {text}' for text in problems(root)]
    try:
        found = targets(root)
    except PlanError:
        return '\n'.join(lines)
    status = _status(root)
    for target in found:
        if last := _last(status.get(target['folder'], {})):
            lines.append(f'{target["name"]}: zuletzt {last:%d.%m.%Y %H:%M}')
    if found and (len(found) == 1 or not any(target['off_site'] for target in found)):
        lines.append(TOO_FEW)
    return '\n'.join(lines)


# ---------------------------------------------------------------- run
def back_up(root, folder, progress=lambda done, total: None):
    """Backup on one drive, and remember the result if the drive is one of the targets."""
    folder = str(folder)
    known = folder in {target['folder'] for target in targets(root)}
    note = _status(root).get(folder, {}).get('note', '')
    try:
        result = backup.run(root, folder, progress, keep_all=bool(note))
    except backup.BackupRunningError:
        raise
    except Exception as exc:
        if known:
            text = str(exc) if isinstance(exc, (backup.BackupError, base.Locked)) else f'Fehler {type(exc).__name__}.'
            _record(root, folder, error=text)
        raise
    if known:
        _record(root, folder, last=dt.datetime.now().astimezone().isoformat(timespec='seconds'), error='',
                note=result.note or note)
    return result


def run_due(root, now=False):
    """Back up on all connected drives without a backup from today, or on all connected ones if `now`."""
    status, today = _status(root), dt.datetime.now().astimezone().date()
    for target in targets(root):
        folder = target['folder']
        last = _last(status.get(folder, {}))
        if not Path(folder).is_dir() or last and last.date() == today and not now:
            continue
        try:
            back_up(root, folder)
        except backup.BackupRunningError:
            return
        except Exception:  # noqa: BLE001, S112 - the reason is remembered, and the next drive gets its backup
            continue


def launch(root, now=False):
    """Start `run_due` in the background. Returns the process, or None if there is nothing to do."""
    try:
        if not targets(root) or base.install_locked(root):
            return None
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == 'nt' else 0
        return subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), *([NOW] if now else [])],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env={**os.environ, 'KI_SCAN_ROOT': str(root)}, creationflags=flags)
    except (PlanError, OSError):        # the window shows an invalid file, and a backup that is missing
        return None


if __name__ == '__main__':
    run_due(base.ROOT, NOW in sys.argv[1:])
