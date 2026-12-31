"""Validated local archive routing. Model returns IDs and evidence, never paths."""
import copy
from difflib import SequenceMatcher
import json
import re
import stat
import unicodedata
from pathlib import Path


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


def similar_entity(a, b):
    # Similarity is a review signal, never proof of identity.
    a, b = a.casefold().split('-'), b.casefold().split('-')
    if a == b: return True
    n = min(len(a), len(b))
    if n and a[:n] == b[:n]: return True
    x, y = ''.join(a), ''.join(b)
    return x == y or (min(len(x), len(y)) >= 5 and
                      SequenceMatcher(None, x, y).ratio() >= 0.84)


def legal_name(name):
    tokens = tuple(name.casefold().split('-'))
    for suffix in ('gmbh-und-co-kg', 'gmbh-co-kg', 'gmbh', 'sarl', 'sagl', 'ag', 'sa', 'kg', 'ltd', 'inc'):
        ending = tuple(suffix.split('-'))
        if len(tokens) > len(ending) and tokens[-len(ending):] == ending:
            return tokens[:-len(ending)], suffix
    return tokens, None


def provider_match(part, candidates):
    base, form = legal_name(part)
    same = [(p, legal_name(p.name)[1]) for p in candidates
            if legal_name(p.name)[0] == base]
    if not same:
        return []
    if len(same) != 1:
        raise ArchiveError('Ambiguous provider legal form; verify and configure alias')
    candidate, other = same[0]
    if form and other and form != other:
        raise ArchiveError('Conflicting provider legal form; verify and configure alias')
    plain_dir(candidate)
    return [candidate]


def destination(root,obj,text,cfg):
    r,entity=selection(obj,text,cfg)
    parts=[entity if x=='{entity}' else x for x in r['path']]
    plain_dir(root)
    anchor=root.resolve(strict=True); current=root
    for index, part in enumerate(parts):
        matches=[p for p in current.iterdir() if p.name.casefold()==part.casefold()]
        if len(matches)>1: raise ArchiveError('Ambiguous existing archive folder')
        if not matches and r['path'][index] == '{entity}':
            candidates = [p for p in current.iterdir() if SEG.fullmatch(p.name)]
            if r['entity'] == 'provider':
                matches = provider_match(part, candidates)
            if not matches:
                for candidate in candidates:
                    if similar_entity(part, candidate.name):
                        raise ArchiveError('Similar archive entity; verify and configure alias')
        child=matches[0] if matches else current/part
        if not matches:
            try: child.mkdir()
            except FileExistsError: pass
        plain_dir(child)
        if not child.resolve(strict=True).is_relative_to(anchor): raise ArchiveError('Archive path outside root')
        current=child
        if r['path'][index] == '{entity}': entity=child.name
    actual=current.relative_to(root).parts
    fields={'category':actual[0],'subcategory':actual[1] if len(actual)>1 else '',
            'entity':entity or '', 'archivePath':'/'.join(actual),'archiveRoute':obj['route']}
    return current,fields
