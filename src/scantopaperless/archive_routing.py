"""Validated local archive routing. Model returns IDs and evidence, never paths."""
import copy
import json
import re
import stat
import unicodedata


class ArchiveError(ValueError):
    pass


RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1,10)), *(f'LPT{i}' for i in range(1,10))}
SEG = re.compile(r'[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\Z')
ID = re.compile(r'[a-z][a-z0-9_]{0,40}\Z')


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


def load(path):
    try:
        cfg = json.loads(path.read_text(encoding='utf-8-sig'))
        routes = cfg['routes']; aliases = cfg['aliases']; shared = cfg['shared_auto_aliases']
        if not isinstance(routes,dict) or not 1<=len(routes)<=60 or not isinstance(aliases,dict) or not isinstance(shared,dict):
            raise ValueError()
        for key,r in routes.items():
            if not ID.fullmatch(key) or set(r) != {'path','description','entity'}: raise ValueError()
            p=r['path']; mode=r['entity']
            if not isinstance(p,list) or not 1<=len(p)<=3 or p[0]=='{entity}' or mode not in (None,'provider','text'): raise ValueError()
            if p.count('{entity}') != (0 if mode is None else 1): raise ValueError()
            if any(segment(x)!=x for x in p if x!='{entity}'): raise ValueError()
            if not isinstance(r['description'],str) or not 1<=len(r['description'])<=200: raise ValueError()
        for key, mapping in aliases.items():
            if key not in routes or not isinstance(mapping,dict): raise ValueError()
        for mapping in [shared,*aliases.values()]:
            seen=set()
            for k,v in mapping.items():
                if not isinstance(k,str) or not normalize(k) or len(k)>100 or normalize(k) in seen: raise ValueError()
                seen.add(normalize(k)); segment(v)
        return cfg
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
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


def selection(obj,text,cfg):
    key=obj.get('route')
    if key not in cfg['routes']:
        raise ArchiveError('Archive category uncertain')
    r=cfg['routes'][key]; mode=r['entity']
    raw=obj.get('entity') if mode=='text' else obj['absender'] if mode=='provider' else None
    if mode=='text':
        if not isinstance(raw,str) or not normalize(raw) or normalize(raw) not in normalize(text):
            raise ArchiveError('Archive entity not verified in text')
    if mode is None: return r, None
    segment(raw)
    aliases={}
    if r['path'][0]=='Autos': aliases.update(cfg['shared_auto_aliases'])
    aliases.update(cfg['aliases'].get(key,{}))
    canonical={normalize(k):v for k,v in aliases.items()}.get(normalize(raw),raw)
    return r, segment(canonical)


def plain_dir(path):
    # Reject symlinks and Windows junctions/reparse points.
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or stat.S_ISLNK(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:
        raise ArchiveError('Unsafe archive directory')

