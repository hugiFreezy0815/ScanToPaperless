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
        'lohnabrechnung': {'type': 'boolean'}, name_template.KEY: TEXT}},
    naming.SHORT_FILE: {'type': 'object', 'properties': {'eintraege': TEXTS}},
    naming.ABBREV_FILE: {'type': 'object', 'properties': {
        'eintraege': TEXTS, 'freigegeben': {'type': 'object', 'additionalProperties': {'type': 'boolean'}}}},
    model_versions.FILE: {'type': 'object', 'properties': {'version': {'const': 1}, 'models': TEXTS},
                          'required': ['version', 'models']},
}
# Read again for each file name, so a change during a run already applies to the next document.
FOR_NAMES = (naming.PROFILE_FILE, naming.SHORT_FILE, naming.ABBREV_FILE)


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
    parts = {
        'settings': _checked(base.SETTINGS_FILE, base.load_settings, root),
        'categories': _checked('kategorien.json', archive_routing.load, root / 'Programm' / 'kategorien.json'),
        'document_types': _checked(document_types.FILE, document_types.read, root).data,
        **_files(root, [categories.USER_FILE, model_versions.FILE])}
    _checked(categories.USER_FILE, _check_merged, root, parts['categories'])
    return _version({**parts, **_name_parts(root)})


def for_names(root, used):
    """The version for a file name that is made now, if the analysis used the version `used`."""
    parts = {key: part for key, part in json.loads(used.content).items() if key not in FOR_NAMES}
    return _version({**parts, **_name_parts(Path(root))})


def _version(parts):
    content = json.dumps(parts, ensure_ascii=False, sort_keys=True)
    return Version(hashlib.sha256(content.encode()).hexdigest()[:12], content)


def _name_parts(root):
    return {'year_folder': _checked(sender_folders.FILE, sender_folders.year_folder, root), **_files(root, FOR_NAMES)}


def _files(root, names):
    return {name: _read(root, name) for name in names if (root / 'Programm' / name).exists()}


def _checked(name, function, *args):
    try:
        return function(*args)
    except document_types.DocumentTypesError as exc:     # names the file and the way to repair it
        raise ConfigurationError(str(exc)) from exc
    except (OSError, ValueError, RuntimeError) as exc:
        cause = exc.__cause__ if isinstance(exc, archive_routing.ArchiveError) else None
        detail = _place(cause) if isinstance(cause, jsonschema.ValidationError) else str(cause or exc)[:200]
        raise _error(name, detail) from exc


def _read(root, name):
    try:
        data = json.loads((root / 'Programm' / name).read_text(encoding='utf-8-sig'))
        jsonschema.validate(data, SCHEMAS[name])
        if name == categories.USER_FILE:
            _check_categories(data)
        if name == naming.PROFILE_FILE:
            _check_names(data)
        if name == naming.SHORT_FILE:
            _check_short_names(data)
    except jsonschema.ValidationError as exc:
        raise _error(name, _place(exc)) from exc
    except (OSError, ValueError) as exc:
        raise _error(name, str(exc)[:200]) from exc
    return data


def _place(exc):
    return f"{'/'.join(str(part) for part in exc.absolute_path) or 'Aufbau'}: {exc.message[:200]}"


def _check_categories(data):
    for key, entry in data.get('routen', {}).items():
        try:
            if not archive_routing.ID.fullmatch(key):
                raise ValueError('ID')
            archive_routing.two_levels(entry['pfad'])
        except ValueError as exc:
            raise ValueError(f'Kategorie "{key}" hat eine ungueltige ID oder einen ungueltigen Namen') from exc
    for key, entry in data.get('anpassungen', {}).items():
        try:
            if name := entry.get('ordner'):
                archive_routing.two_levels([name])
        except ValueError as exc:
            raise ValueError(f'Der neue Name der Kategorie "{key}" ist ungueltig') from exc


def _check_merged(root, standard):
    """A category that was merged needs an existing one in its place, or its documents would have none."""
    config = categories.effective_config(root, standard)
    for key, target in config['_ersetzt'].items():
        if target not in config['routes']:
            raise ValueError(f'Kategorie "{key}" ist mit der unbekannten Kategorie "{target}" zusammengefuehrt')


def _check_short_names(data):
    """Two senders with the same short name are allowed here: their documents go to review."""
    for sender, short in data.get('eintraege', {}).items():
        try:
            naming.clean(short, 10_000)
        except ValueError as exc:
            raise ValueError(f'Kurzname leer: {sender}') from exc


def _check_names(data):
    if text := name_template.problem(data.get(name_template.KEY, name_template.DEFAULT)):
        raise ValueError(f'{name_template.KEY}: {text}')
    shortest, longest = name_template.SHORTEST_LIMIT, name_template.LONGEST_LIMIT
    limit = data.get(name_template.LIMIT_KEY, longest)
    if type(limit) is not int or not shortest <= limit <= longest:
        raise ValueError(f'{name_template.LIMIT_KEY}: {shortest} bis {longest}')


def _error(name, detail):
    return ConfigurationError(f'Programm\\{name} ist ungueltig ({detail}). Es wird nichts verarbeitet. Bitte die Datei '
                              'berichtigen oder aus einer Sicherung zurueckholen.')
