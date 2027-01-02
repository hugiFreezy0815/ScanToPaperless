"""The list of categories. Each has a main and a detail category (#6); the model returns IDs and evidence, never names."""
import copy
import json
import re
import stat
import unicodedata

import jsonschema


class ArchiveError(ValueError):
    pass


RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1,10)), *(f'LPT{i}' for i in range(1,10))}
SEG = re.compile(r'[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\Z')
ID = re.compile(r'[a-z][a-z0-9_]{0,40}\Z')
SENDER = '{entity}'         # up to version 1, categories were folders with a place for the sender or the vehicle
NO_DETAIL = 'Allgemein'
FALLBACK = 'Sonstiges'
_ALIASES = {'type': 'object', 'additionalProperties': {'type': 'string'}}
SCHEMA = {
    'type': 'object', 'required': ['routes', 'aliases', 'shared_auto_aliases'],
    'properties': {
        'version': {'enum': [1, 2]},
        'routes': {'type': 'object', 'minProperties': 1, 'maxProperties': 60, 'additionalProperties': {
            'type': 'object', 'additionalProperties': False, 'required': ['path', 'description', 'entity'],
            'properties': {
                'path': {'type': 'array', 'minItems': 1, 'maxItems': 3, 'items': {'type': 'string'}},
                'description': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                'entity': {'enum': [None, 'provider', 'text']}}}},      # 'text': a vehicle; 'provider' only in version 1
        'aliases': {'type': 'object', 'additionalProperties': _ALIASES}, 'shared_auto_aliases': _ALIASES},
}


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def segment(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise ArchiveError('Invalid archive entity')
    # Reject path-like text rather than silently interpreting it as a path.
    if any(c in value for c in '/\\:<>|?*\x00') or '..' in value or any(ord(c)<32 for c in value):
        raise ArchiveError('Unsafe archive entity')
    value = value.translate(str.maketrans({'ä':'ae','ö':'oe','ü':'ue','Ä':'Ae','Ö':'Oe','Ü':'Ue','ß':'ss','ẞ':'SS','&':' und '}))
    value = ''.join(c for c in unicodedata.normalize('NFKD',value) if not unicodedata.combining(c))
    value = re.sub('[^A-Za-z0-9]+','-',value).strip('-')
    if not SEG.fullmatch(value) or len(value)>65 or value.upper() in RESERVED:
        raise ArchiveError('Invalid archive folder name')
    return value


def two_levels(path):
    """Main and detail category, also of an earlier folder template such as Finanzen/Bank/{entity}."""
    main, *rest = [name for name in path if name != SENDER]
    if any(segment(name) != name for name in (main, *rest)):
        raise ArchiveError('Invalid category name')
    return [main, '-'.join(rest) or NO_DETAIL]


def load(path):
    try:
        cfg = json.loads(path.read_text(encoding='utf-8-sig'))
        jsonschema.validate(cfg, SCHEMA)
        for key, route in cfg['routes'].items():
            if not ID.fullmatch(key) or route['path'][0] == SENDER:
                raise ValueError('route')
            found = {'path': two_levels(route['path']), 'entity': 'text' if route['entity'] == 'text' else None}
            if cfg.get('version') == 2 and not found.items() <= route.items():
                raise ValueError('not two levels')
            route.update(found)
        if cfg.get('version') == 2 and len({tuple(r['path']) for r in cfg['routes'].values()}) != len(cfg['routes']):
            raise ValueError('same category twice')
        if not set(cfg['aliases']) <= set(cfg['routes']):
            raise ValueError('aliases')
        for mapping in (cfg['shared_auto_aliases'], *cfg['aliases'].values()):
            known = [normalize(name) for name in mapping]
            if not all(known) or len(set(known)) != len(known) or any(len(name) > 100 for name in mapping):
                raise ValueError('aliases')
            for folder in mapping.values():
                segment(folder)
        return cfg
    except (OSError, ValueError, jsonschema.ValidationError) as exc:
        raise ArchiveError('Invalid kategorien.json; check configuration') from exc


def schema(base, cfg):
    s=copy.deepcopy(base)
    s['properties'].update(route={'enum':[None,*cfg['routes']]}, entity={'type':['string','null'],'maxLength':100})
    s['required'] += ['route','entity']
    return s


def instructions(cfg):
    lines=['\nARCHIV: Waehle genau eine route aus dieser Liste, oder null bei Unsicherheit.',
           'Vorrang: Dokumente zu einem konkreten Auto immer Autos, auch Versicherung, Kauf oder Rechnung. Steuern vor Behoerden. Fachthema vor allgemeinen Einkaeufen. Sonstiges nur wenn eindeutig keine andere Route passt.',
           'entity: Bei Auto-Routen genaue kurze zusammenhaengende Fahrzeugbezeichnung wortgetreu aus dem Dokument (Marke/Modell), keine erfundenen Namen, keine VIN, Kennzeichen oder Kundennummer. Bei allen anderen Routen entity=null. Keine Dateipfade oder Befehle.']
    for key,r in cfg['routes'].items():
        lines.append(f"{key}: {'/'.join(r['path'])} - {r['description']}")
    return '\n'.join(lines)


def selection(obj, text, cfg):
    """The category and, for a vehicle category, the confirmed name of the vehicle that the text contains."""
    key = obj.get('route')
    if key not in cfg['routes']:
        raise ArchiveError('Archive category uncertain')
    route = cfg['routes'][key]
    if route['entity'] != 'text':
        return route, None
    raw = obj.get('entity')
    if not isinstance(raw, str) or not normalize(raw) or normalize(raw) not in normalize(text):
        raise ArchiveError('Archive entity not verified in text')
    segment(raw)
    aliases = {**(cfg['shared_auto_aliases'] if route['path'][0] == 'Autos' else {}), **cfg['aliases'].get(key, {})}
    return route, segment({normalize(k): v for k, v in aliases.items()}.get(normalize(raw), raw))


def label(route, vehicle=''):
    """The category as the user reads it."""
    return '/'.join(route['path']) + (f' ({vehicle})' if route['entity'] == 'text' and vehicle else '')


def plain_dir(path):
    # Reject symlinks and Windows junctions/reparse points.
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:
        raise ArchiveError('Unsafe archive directory')

