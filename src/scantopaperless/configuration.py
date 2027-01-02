"""The configuration of an installation: check all files before a run uses them, and name the version in use (#6).

The registers that grow with each document (names, folders of the senders, rules) are not part of the configuration, and
neither is the place of the archive, which archive_location checks.
"""

import dataclasses
import hashlib
import json
from pathlib import Path

import jsonschema

import archive_routing
import document_types
import ki_scan_base as base
import ki_scan_categories as categories
import ki_scan_naming as naming
import model_versions
import name_template
import sender_folders

TEXT, TEXTS = {'type': 'string'}, {'type': 'object', 'additionalProperties': {'type': 'string'}}
CATEGORY = {'name': TEXT, 'beschreibung': TEXT, 'synonyme': {'type': 'array', 'items': TEXT},
            'aktiv': {'type': 'boolean'}, 'ersetzt_durch': {'type': ['string', 'null']}}


def _objects(properties, required=()):
    return {'type': 'object', 'additionalProperties': {
        'type': 'object', 'properties': properties, 'required': list(required)}}


# Files that are read entry by entry, so a wrong one would only be used in part. Unknown keys are allowed: an older
# version may have written them. The modules document_types and archive_routing have the schemas of their files.
SCHEMAS = {
    categories.USER_FILE: {'type': 'object', 'properties': {
        'routen': _objects({**CATEGORY, 'pfad': {'type': 'array', 'minItems': 1, 'items': TEXT}}, ['pfad']),
        'anpassungen': _objects({**CATEGORY, 'ordner': TEXT})}},
    naming.PROFILE_FILE: {'type': 'object', 'properties': {
        'lohnabrechnung': {'type': 'boolean'}, name_template.KEY: TEXT, name_template.LIMIT_KEY: {'type': 'integer'}}},
    naming.SHORT_FILE: {'type': 'object', 'properties': {'eintraege': TEXTS}},
    naming.ABBREV_FILE: {'type': 'object', 'properties': {
        'eintraege': TEXTS, 'freigegeben': {'type': 'object', 'additionalProperties': {'type': 'boolean'}}}},
    model_versions.FILE: {'type': 'object', 'properties': {'version': {'const': 1}, 'models': TEXTS},
                          'required': ['version', 'models']},
}


class ConfigurationError(ValueError):
    """A configuration file is not valid. The text is for the user."""


@dataclasses.dataclass(frozen=True)
class Version:
    """`content` is the configuration as JSON, `id` its checksum: the same settings always have the same one."""

    id: str
    content: str


def current(root):
    """The version in use. Raises an error that names the file if one of them is not valid."""
    root = Path(root)
    files = {name: _read(root, name) for name in SCHEMAS if (root / 'Programm' / name).exists()}
    content = json.dumps({
        'year_folder': sender_folders.year_folder(root),
        'settings': base.load_settings(root),
        'categories': archive_routing.load(root / 'Programm' / 'kategorien.json'),
        'document_types': document_types.read(root).data,
        **files}, ensure_ascii=False, sort_keys=True)
    return Version(hashlib.sha256(content.encode()).hexdigest()[:12], content)


def _read(root, name):
    try:
        data = json.loads((root / 'Programm' / name).read_text(encoding='utf-8-sig'))
        jsonschema.validate(data, SCHEMAS[name])
        if name == categories.USER_FILE:
            _check_categories(data)
        if name == naming.PROFILE_FILE:
            _check_names(data)
    except jsonschema.ValidationError as exc:
        where = '/'.join(str(part) for part in exc.absolute_path) or 'Aufbau'
        raise _error(name, f'{where}: {exc.message[:200]}') from exc
    except (OSError, ValueError) as exc:
        raise _error(name, str(exc)[:200]) from exc
    return data


def _check_categories(data):
    for key, entry in data.get('routen', {}).items():
        try:
            if not archive_routing.ID.fullmatch(key):
                raise ValueError('ID')
            archive_routing.two_levels(entry['pfad'])
        except ValueError as exc:
            raise ValueError(f'Kategorie "{key}" hat eine ungueltige ID oder einen ungueltigen Namen') from exc


def _check_names(data):
    if text := name_template.problem(data.get(name_template.KEY, name_template.DEFAULT)):
        raise ValueError(f'{name_template.KEY}: {text}')
    shortest, longest = name_template.SHORTEST_LIMIT, name_template.LONGEST_LIMIT
    if not shortest <= data.get(name_template.LIMIT_KEY, longest) <= longest:
        raise ValueError(f'{name_template.LIMIT_KEY}: {shortest} bis {longest}')


def _error(name, detail):
    return ConfigurationError(f'Programm\\{name} ist ungueltig ({detail}). Es wird nichts verarbeitet. Bitte die Datei '
                              'berichtigen oder aus einer Sicherung zurueckholen.')
