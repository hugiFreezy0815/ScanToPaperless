"""Settings for file names: how document type and subject form the last part, and how long a path may get (#8).

Date and sender always come first and the parts stay separated by `_`, because the program reads them from the name, for
example to find duplicates. A change applies to future names only.
"""

import json
import re
from pathlib import Path

import ki_scan_base as base

KEY = 'name_template'       # in the file for name profiles, which K23 reads without this key
TYPE, SUBJECT = '{Art}', '{Betreff}'
DEFAULT = f'{TYPE}-{SUBJECT}'
MAX_FIXED = 20
LIMIT_KEY = 'path_limit'
SHORTEST_LIMIT, LONGEST_LIMIT = 120, 240      # many Windows programs fail above 260, and a backup adds a longer folder


def problem(template):
    """Why this template cannot be used, or ''."""
    if any(template.count(part) != 1 for part in (TYPE, SUBJECT)):
        return f'Die Vorlage muss {TYPE} und {SUBJECT} je einmal enthalten.'
    if not re.fullmatch(r'[A-Za-z0-9]+(-[A-Za-z0-9]+)*', template.replace(TYPE, 'x').replace(SUBJECT, 'x')) or \
            re.search(r'[^-]\{|\}[^-]', template):
        return 'Teile der Vorlage mit Bindestrich trennen; feste Woerter ohne Umlaute und Sonderzeichen.'
    if fixed_length(template) > MAX_FIXED:
        return f'Feste Woerter der Vorlage: zusammen hoechstens {MAX_FIXED} Zeichen.'
    return ''


def fixed_length(template):
    """Characters that the template adds to a name built with the default template."""
    return len(template) - len(DEFAULT)


def load(root):
    """The template of this installation. A missing or unusable one never stops filing: the default is used."""
    stored = _read(root).get(KEY) if root else None
    return stored if isinstance(stored, str) and not problem(stored) else DEFAULT


def save(root, template):
    """Set the template for future names. It can be undone in the tab for corrections."""
    if text := problem(template):
        raise ValueError(text)
    update(root, {KEY: template}, f'Vorlage fuer Dateinamen: {template}')


def path_limit(root):
    """The longest path of a stored document, in characters."""
    stored = _read(root).get(LIMIT_KEY) if root else None
    return stored if type(stored) is int and SHORTEST_LIMIT <= stored <= LONGEST_LIMIT else LONGEST_LIMIT


def save_path_limit(root, text):
    """Set the limit for documents filed from now on. It can be undone like the template."""
    if not re.fullmatch('[0-9]{1,4}', text) or not SHORTEST_LIMIT <= int(text) <= LONGEST_LIMIT:
        raise ValueError(f'Pfadlaenge: {SHORTEST_LIMIT} bis {LONGEST_LIMIT} Zeichen.')
    update(root, {LIMIT_KEY: int(text)}, f'Hoechste Pfadlaenge: {text}')


def update(root, values, description):
    """Change some values of the file for name profiles and keep the others."""
    base.assert_writable(root)
    path = _path(root)
    if path.exists() and not isinstance(base.read_json(path), dict):
        raise ValueError(f'Programm\\{path.name} ist nicht lesbar. Bitte die Datei aus einer Sicherung zurueckholen.')
    with base.CorrectionJournal(root).transaction('einstellungen', description) as tx:
        tx.json_file(path, lambda: base.atomic_json(path, {**_read(root), **values}))


def arrange(template, kind, rest):
    """The words of the last name part. Without a subject, its place stays empty."""
    places = {TYPE: kind, SUBJECT: rest}
    return [word for part in template.split('-') for word in places.get(part, [part])]


def _path(root):
    return Path(root) / 'Programm' / 'namensprofile_v480.json'


def _read(root):
    try:
        data = json.loads(_path(root).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
