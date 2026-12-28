"""KI-Scan V4.8.0 K15 - Kategorien (A01, A02, A03).

Grundsaetze
- kategorien.json bleibt unveraendert (gemeinsam mit V4.7.3 und vom Benutzer gepflegt). Benutzer-Unterkategorien,
  Anpassungen bestehender Routen und Vorschlaege liegen in Programm\\kategorien_benutzer_v480.json und werden erst zur
  Laufzeit hinzugefuegt (effective_config). Die Gesamtzahl der Routen ist damit nicht auf 60 begrenzt; der KI werden
  nur aktive Routen angeboten, bei grossen Katalogen eine lokal vorausgewaehlte Kandidatenliste mit Rueckfall auf alle.
- Stabile ID (Routenschluessel) getrennt von Anzeigename und Ordnername. Umbenennen aendert nur den betroffenen Teil;
  fruehere Ordnernamen bleiben fuer bestehende Dokumente zuordenbar. Deaktivieren/Zusammenfuehren loescht nichts.
- Bestehende Hauptkategorien und Sonderstrukturen (Autos/<Fahrzeug>/..., Arbeit/<Arbeitgeber>/...) bleiben; eine neue
  Unterkategorie uebernimmt die Struktur ihrer Hauptkategorie.
- Vorschlaege aus der Analyse haben keinen Schreibzugriff auf das Archiv; Modelltexte werden nie ungeprueft als Pfad
  verwendet (segment(): Umlaute, Gross-/Kleinschreibung, Leerzeichen, Windows-Namen, Pfadgrenzen, Ausbrueche).
"""
import copy
import datetime as dt
import difflib
import re
import unicodedata
import uuid
from pathlib import Path

import archive_v4 as archive
import ki_scan_base_v480 as base

USER_FILE = 'kategorien_benutzer_v480.json'
MAX_FOLDER = 40
MAX_PATH = 150          # relativer Ordner unter 01_Fertig inkl. Platzhalter fuer den Aussteller (40 Zeichen)
KI_MAX_DEFAULT = 45     # Kataloggroesse, ab der lokal vorausgewaehlt wird (Einstellung ki_kandidaten_max)

PK_ID = 'pensionskasse'
PK_EQUIVALENT = {'pensionskasse', 'pensionskassen', 'vorsorgeeinrichtung', 'bvg', 'berufliche-vorsorge', '2-saeule',
                 'zweite-saeule', 'personalvorsorge'}
PK_DESCRIPTION = ('Pensionskasse/BVG (2. Saeule): Vorsorgeausweis, Pensionskassenausweis, Vorsorgereglement, Einkauf, '
                  'Eintritt, Austritt, Renten- und Kapitalbezugsabrechnung; nicht Lohnabrechnung mit BVG-Abzug')
# A03: weitere bei Bedarf anlegbare Unterkategorien (nie automatisch)
TEMPLATES = {
    'saeule_3a': ('Finanzen', 'Saeule 3a', 'Saeule-3a', 'Gebundene Vorsorge 3a: Bescheinigung, Kontoauszug, Einzahlung'),
    'saeule_3b': ('Finanzen', 'Saeule 3b', 'Saeule-3b', 'Freie Vorsorge 3b, Lebens- und Rentenversicherung als Vorsorge'),
    'ahv_iv': ('Versicherungen', 'AHV/IV', 'AHV-IV', 'AHV, IV, Ausgleichskasse: Beitragsverfuegung, Rentenverfuegung, Auszug'),
    'freizuegigkeit': ('Finanzen', 'Freizuegigkeit', 'Freizuegigkeit', 'Freizuegigkeitskonto und -police: Ausweis, Auszug'),
    'hypothek': ('Finanzen', 'Hypotheken', 'Hypotheken', 'Hypothekarvertrag, Zinsabrechnung, Amortisation'),
    'kredit': ('Finanzen', 'Kredite', 'Kredite', 'Privatkredit, Kreditvertrag, Ratenplan'),
    'leasing': ('Finanzen', 'Leasing', 'Leasing', 'Leasingvertraege ohne konkretes Fahrzeug'),
}
MAIN_HINTS = {
    'Finanzen': ('steuer', 'bank', 'konto', 'kredit', 'hypothek', 'vorsorge', 'pensionskasse', 'saeule', 'depot', 'zins',
                 'wertschrift', 'dividende', 'leasing', 'freizuegigkeit'),
    'Versicherungen': ('versicherung', 'police', 'praemie', 'schaden', 'krankenkasse', 'unfall', 'ahv', 'invalid'),
    'Wohnen': ('miete', 'wohnung', 'nebenkosten', 'strom', 'energie', 'heizung', 'gebaeude', 'hauswart', 'internet'),
    'Gesundheit': ('arzt', 'spital', 'klinik', 'apotheke', 'therapie', 'zahnarzt', 'labor', 'befund', 'rezept'),
    'Arbeit': ('lohn', 'gehalt', 'zeugnis', 'arbeitsvertrag', 'salaer', 'arbeitgeber'),
    'Behoerden': ('gemeinde', 'amt', 'behoerde', 'bewilligung', 'verfuegung', 'einwohner'),
    'Einkaeufe': ('bestellung', 'lieferung', 'quittung', 'kassenbon', 'garantie'),
}


class CategoryError(ValueError):
    pass


def fold(value):
    value = (value or '').translate(str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'Ä': 'ae', 'Ö': 'oe', 'Ü': 'ue', 'ß': 'ss'}))
    value = ''.join(c for c in unicodedata.normalize('NFKD', value) if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', '-', value.casefold()).strip('-')


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


# ---------------------------------------------------------------- Laden und effektive Konfiguration
def user_path(root):
    return Path(root) / 'Programm' / USER_FILE


def empty_user():
    return {'version': 1, 'routen': {}, 'anpassungen': {}, 'vorschlaege': {}}


def load_user(root):
    data = base.read_json(user_path(root), None) if root else None
    if not isinstance(data, dict):
        return empty_user()
    for k, v in empty_user().items():
        if not isinstance(data.get(k), type(v)):
            data[k] = copy.deepcopy(v)
    return data


def _sub_of(path):
    return next((x for x in path[1:] if x != '{entity}'), '')


def main_categories(cfg):
    out = []
    for r in cfg['routes'].values():
        if r['path'][0] not in out:
            out.append(r['path'][0])
    return out


def _structure(base_cfg, haupt, entity):
    """Pfadvorlage einer neuen Unterkategorie nach der Struktur ihrer Hauptkategorie."""
    if entity == 'text' or haupt == 'Autos':
        return [haupt, '{entity}', None], 'text'
    same = [r for r in base_cfg['routes'].values() if r['path'][0] == haupt]
    entity_first = any(len(r['path']) > 2 and r['path'][1] == '{entity}' for r in same)
    if entity is None:
        return [haupt, None], None
    return ([haupt, '{entity}', None] if entity_first else [haupt, None, '{entity}']), 'provider'


def effective_config(root, base_cfg, settings=None):
    """kategorien.json + Benutzerdatei. Ergebnis wie archive.load (routes/aliases/shared_auto_aliases) plus
    _meta (Anzeige), _inaktiv (nicht mehr fuer neue Zuordnungen), _ersetzt (Zusammenfuehrungen)."""
    cfg = copy.deepcopy(base_cfg)
    user = load_user(root)
    meta, inactive, replaced = {}, set(), {}
    for rid, r in cfg['routes'].items():
        adj = user['anpassungen'].get(rid) or {}
        path = list(r['path'])
        if adj.get('ordner'):
            i = next((n for n, x in enumerate(path) if n > 0 and x != '{entity}'), None)
            if i is not None:
                path[i] = adj['ordner']
        r['path'] = path
        if adj.get('beschreibung'):
            r['description'] = adj['beschreibung'][:200]
        meta[rid] = {'name': adj.get('name') or _sub_of(path) or path[0], 'haupt': path[0], 'unter': _sub_of(path),
                     'synonyme': list(adj.get('synonyme') or []), 'quelle': 'standard', 'pfad': path,
                     'fruehere_ordner': list(adj.get('fruehere_ordner') or [])}
        if adj.get('aktiv') is False:
            inactive.add(rid)
        if adj.get('ersetzt_durch'):
            replaced[rid] = adj['ersetzt_durch']
    for rid, u in user['routen'].items():
        try:
            path = [x for x in u['pfad']]
            if not archive.ID.fullmatch(rid) or rid in cfg['routes'] or not 2 <= len(path) <= 3 or path[0] == '{entity}':
                continue
            if any(archive.segment(x) != x for x in path if x != '{entity}'):
                continue
        except (KeyError, TypeError, archive.ArchiveError):
            continue
        mode = u.get('entity')
        cfg['routes'][rid] = {'path': path, 'description': (u.get('beschreibung') or u.get('name') or rid)[:200], 'entity': mode}
        meta[rid] = {'name': u.get('name') or _sub_of(path), 'haupt': path[0], 'unter': _sub_of(path),
                     'synonyme': list(u.get('synonyme') or []), 'quelle': u.get('quelle', 'benutzer'), 'pfad': path,
                     'fruehere_ordner': list(u.get('fruehere_ordner') or [])}
        if u.get('aktiv') is False:
            inactive.add(rid)
        if u.get('ersetzt_durch'):
            replaced[rid] = u['ersetzt_durch']
    cfg['_meta'], cfg['_inaktiv'], cfg['_ersetzt'] = meta, sorted(inactive), replaced
    cfg['_ki_max'] = int((settings or {}).get('ki_kandidaten_max', KI_MAX_DEFAULT))
    return cfg


def load_config(root, settings=None):
    base_cfg = archive.load(Path(root) / 'Programm' / 'kategorien.json')
    cfg = effective_config(root, base_cfg, settings)
    cfg['_root'] = Path(root)
    return cfg


def active_routes(cfg):
    return [k for k in cfg['routes'] if k not in set(cfg.get('_inaktiv', ()))]


def resolve(cfg, rid):
    """Route nach Zusammenfuehrungen; None, wenn unbekannt oder inaktiv ohne Nachfolger."""
    seen = set()
    while rid in cfg.get('_ersetzt', {}) and rid not in seen:
        seen.add(rid)
        rid = cfg['_ersetzt'][rid]
    if rid not in cfg['routes'] or rid in set(cfg.get('_inaktiv', ())):
        return None
    return rid


def label(cfg, rid):
    m = cfg.get('_meta', {}).get(rid) or {}
    return f"{m.get('haupt', '')} / {m.get('name', rid)}" + (' (inaktiv)' if rid in set(cfg.get('_inaktiv', ())) else '')


def route_for_folder(cfg, rel):
    """Ordner (relativ zu 01_Fertig) -> (route, entity) oder (None, Grund). Aktuelle und fruehere Ordnernamen."""
    parts = [p for p in Path(rel).parts if p]
    hits = []
    for rid, r in cfg['routes'].items():
        paths = [r['path']]
        for old in (cfg.get('_meta', {}).get(rid) or {}).get('fruehere_ordner', []):
            p = list(r['path'])
            i = next((n for n, x in enumerate(p) if n > 0 and x != '{entity}'), None)
            if i is not None:
                p[i] = old
                paths.append(p)
        for p in paths:
            if len(p) != len(parts):
                continue
            entity, ok = None, True
            for seg, actual in zip(p, parts):
                if seg == '{entity}':
                    entity = actual
                elif seg.casefold() != actual.casefold():
                    ok = False
                    break
            if ok:
                hits.append((rid, entity))
                break
    if len(hits) == 1:
        return hits[0]
    return None, ('mehrdeutig' if hits else 'unbekannt')


# ---------------------------------------------------------------- KI-Kandidaten (Nachtrag 3: Katalog != Kandidaten)
def candidates(cfg, idx, pages, extra=()):
    """Aktive Routen fuer die Modellauswahl. Bis _ki_max Routen: alle. Darueber lokale Vorauswahl nach Wortnaehe zu
    Dokumentart, Betreff und Ueberschrift; enthaelt immer Regel-/Hinweisrouten. Ist die Vorauswahl unsicher (kein
    klarer Abstand), werden alle aktiven Routen angeboten (Rueckfall)."""
    act = active_routes(cfg)
    limit = cfg.get('_ki_max', KI_MAX_DEFAULT)
    if len(act) <= limit:
        return act, 'alle'
    words = set(fold(' '.join([idx.get('dokumentart', ''), idx.get('betreff', ''), (pages[0] if pages else '')[:600]])).split('-'))
    scored = []
    for rid in act:
        m = cfg['_meta'].get(rid, {})
        text = ' '.join([m.get('name', ''), m.get('haupt', ''), cfg['routes'][rid]['description'], *m.get('synonyme', [])])
        toks = {t for t in fold(text).split('-') if len(t) > 3}
        score = sum(1 for t in toks if any(w.startswith(t[:6]) for w in words if len(w) > 3))
        scored.append((score, rid))
    scored.sort(reverse=True)
    top = [rid for s, rid in scored[:limit] if s > 0]
    if not top or len(top) < 3 or scored[0][0] - (scored[limit][0] if len(scored) > limit else 0) < 2:
        return act, 'rueckfall_alle'
    keep = list(dict.fromkeys([*[e for e in extra if e in act], *top]))[:limit]
    for rid in act:          # Auffangrouten (Sonstiges) immer anbieten
        if 'sonst' in rid and rid not in keep:
            keep.append(rid)
    return keep, 'vorauswahl'


# ---------------------------------------------------------------- Pruefungen fuer Namen und Pfade
def check_folder(name):
    """Ordnername aus Benutzer- oder Modelltext: Umlaute, Leerzeichen, Gross-/Kleinschreibung, Windows-Namen,
    Laenge, Ausbrueche. Gibt den gueltigen Ordnernamen zurueck oder wirft CategoryError."""
    try:
        seg = archive.segment((name or '').strip())
    except archive.ArchiveError as exc:
        raise CategoryError('Ungueltiger Ordnername (keine Pfadzeichen, keine reservierten Windows-Namen)') from exc
    if len(seg) > MAX_FOLDER:
        raise CategoryError(f'Ordnername hoechstens {MAX_FOLDER} Zeichen')
    if fold(seg) in {fold(x) for x in ('01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', '06_Bewertung',
                                       '00_Eingang', 'Programm', 'Unsortiert', 'Sicherungen', 'Software')}:
        raise CategoryError('Reservierter Ordnername')
    return seg


def similar_entries(cfg, haupt, name, threshold=0.78):
    """Aehnliche bestehende Unterkategorien (Name, Ordner, Synonyme) in derselben Hauptkategorie."""
    f = fold(name)
    out = []
    for rid, m in cfg.get('_meta', {}).items():
        if haupt and m.get('haupt') != haupt:
            continue
        for cand in [m.get('name', ''), m.get('unter', ''), *m.get('synonyme', [])]:
            c = fold(cand)
            if not c:
                continue
            score = 1.0 if c == f else difflib.SequenceMatcher(None, c, f).ratio()
            if c in f or f in c:
                score = max(score, 0.85)
            if score >= threshold:
                out.append({'route': rid, 'name': m.get('name', ''), 'aehnlichkeit': round(score, 2)})
                break
    return sorted(out, key=lambda x: -x['aehnlichkeit'])


# ---------------------------------------------------------------- Aenderungen (Transaktionen)
def _write(root, kind, description, mutate, extra=None):
    """Benutzerdatei als Transaktion aendern (rueckgaengig ueber Korrekturen). mutate(data) -> Ergebnis.
    extra(tx) fuer weitere Schritte derselben Transaktion (z.B. Regeln umleiten)."""
    base.assert_writable(root)
    path = user_path(root)
    holder = {}
    with base.CorrectionJournal(root).transaction(kind, description) as tx:
        data = load_user(root)
        holder['result'] = mutate(data)
        tx.json_file(path, lambda: base.atomic_json(path, data))
        load_config(root)            # Gueltigkeit pruefen; Fehler -> Rueckstellung
        if extra:
            extra(tx)
        holder['tx'] = tx.id
    return holder['result'], holder['tx']


def create(root, haupt, name, ordner=None, entity='provider', beschreibung='', synonyme=(), quelle='benutzer',
           aehnliche_bestaetigt=False, rid=None):
    cfg = load_config(root)
    if haupt not in main_categories(cfg):
        raise CategoryError('Unbekannte Hauptkategorie')
    name = ' '.join((name or '').split())
    if not 2 <= len(name) <= 60:
        raise CategoryError('Name 2-60 Zeichen')
    seg = check_folder(ordner or name)
    template, mode = _structure(cfg, haupt, entity)
    path = [seg if x is None else x for x in template]
    rel = '/'.join('X' * 40 if x == '{entity}' else x for x in path)
    if len(rel) > MAX_PATH:
        raise CategoryError('Zielpfad zu lang')
    for other, m in cfg['_meta'].items():
        if m['haupt'] == haupt and (fold(m['unter']) == fold(seg) or fold(m['name']) == fold(name)):
            raise CategoryError(f"Unterkategorie existiert bereits: {label(cfg, other)}")
    sim = [s for s in similar_entries(cfg, haupt, name) if s['aehnlichkeit'] < 1.0]
    if sim and not aehnliche_bestaetigt:
        raise CategoryError('Aehnliche Unterkategorie vorhanden: ' + ', '.join(s['name'] for s in sim[:3])
                            + ' - bestehende verwenden oder Anlage ausdruecklich bestaetigen')
    rid = rid or 'u_' + uuid.uuid4().hex[:8]
    if not archive.ID.fullmatch(rid) or rid in cfg['routes']:
        raise CategoryError('Ungueltige oder vergebene ID')
    entry = {'name': name, 'pfad': path, 'entity': mode, 'beschreibung': (beschreibung or name)[:200],
             'synonyme': [s.strip() for s in synonyme if s.strip()][:20], 'aktiv': True, 'ersetzt_durch': None,
             'quelle': quelle, 'erstellt': now(), 'fruehere_ordner': []}

    def mutate(data):
        data['routen'][rid] = entry
        return rid
    return _write(root, 'kategorie_neu', f'{haupt} / {name}', mutate)


def create_from_template(root, key):
    haupt, name, ordner, desc = TEMPLATES[key]
    return create(root, haupt, name, ordner, 'provider', desc, quelle='vorlage', aehnliche_bestaetigt=True)


def _target(data, cfg, rid):
    if rid in data['routen']:
        return data['routen'][rid]
    if rid in cfg['routes']:
        return data['anpassungen'].setdefault(rid, {})
    raise CategoryError('Unbekannte Kategorie')


def rename(root, rid, name=None, ordner=None):
    """Nur den betroffenen Teil aendern: Anzeigename und/oder Ordnername. Der bisherige Ordnername bleibt fuer bereits
    abgelegte Dokumente zuordenbar; bestehende Dateien werden nicht verschoben."""
    cfg = load_config(root)
    seg = check_folder(ordner) if ordner else None
    m = cfg['_meta'].get(rid)
    if not m:
        raise CategoryError('Unbekannte Kategorie')
    if seg and any(o != rid and x['haupt'] == m['haupt'] and fold(x['unter']) == fold(seg) for o, x in cfg['_meta'].items()):
        raise CategoryError('Ordnername in dieser Hauptkategorie bereits vergeben')

    def mutate(data):
        t = _target(data, cfg, rid)
        if name:
            t['name'] = ' '.join(name.split())[:60]
        if seg and seg != m['unter']:
            olds = t.setdefault('fruehere_ordner', [])
            if m['unter'] and m['unter'] not in olds:
                olds.append(m['unter'])
            if rid in data['routen']:
                t['pfad'] = [seg if x == m['unter'] else x for x in t['pfad']]
            else:
                t['ordner'] = seg
        return rid
    return _write(root, 'kategorie_umbenannt', f"{label(cfg, rid)} -> {name or m['name']} ({seg or m['unter']})", mutate)


def set_active(root, rid, active):
    cfg = load_config(root)
    if rid not in cfg['routes']:
        raise CategoryError('Unbekannte Kategorie')
    if not active and len(active_routes(cfg)) <= 1:
        raise CategoryError('Mindestens eine aktive Kategorie noetig')

    def mutate(data):
        t = _target(data, cfg, rid)
        t['aktiv'] = bool(active)
        if active:
            t['ersetzt_durch'] = None
        return rid
    return _write(root, 'kategorie_aktiv' if active else 'kategorie_deaktiviert', label(cfg, rid), mutate)


def merge(root, source, target, rules_module=None):
    """source wird inaktiv und verweist auf target. Regeln auf source werden in derselben Transaktion auf target
    umgestellt (A06: veraltete Routen aufloesen). Bestehende Dokumente bleiben, wo sie sind; Verschieben ist eine
    getrennte Sammelkorrektur."""
    cfg = load_config(root)
    if source == target or source not in cfg['routes'] or resolve(cfg, target) != target:
        raise CategoryError('Ziel muss eine andere aktive Kategorie sein')
    if cfg['routes'][source]['entity'] != cfg['routes'][target]['entity']:
        raise CategoryError('Nur Kategorien gleicher Struktur zusammenfuehren (Fahrzeug/Aussteller)')

    def mutate(data):
        t = _target(data, cfg, source)
        t['aktiv'] = False
        t['ersetzt_durch'] = target
        tt = _target(data, cfg, target)
        syn = tt.setdefault('synonyme', [])
        for s in [cfg['_meta'][source]['name'], *cfg['_meta'][source]['synonyme']]:
            if s and s not in syn:
                syn.append(s)
        return target
    extra = (lambda tx: rules_module.redirect_rules(tx, root, source, target)) if rules_module else None
    return _write(root, 'kategorie_zusammengefuehrt', f'{label(cfg, source)} -> {label(cfg, target)}', mutate, extra)


def set_synonyms(root, rid, synonyme):
    cfg = load_config(root)

    def mutate(data):
        _target(data, cfg, rid)['synonyme'] = [s.strip() for s in synonyme if s.strip()][:20]
        return rid
    return _write(root, 'kategorie_synonyme', label(cfg, rid), mutate)


# ---------------------------------------------------------------- A03 Pensionskasse
def pk_equivalent(cfg):
    """Vorhandene gleichwertige Route (Standard- oder Benutzerroute)."""
    for rid, r in cfg['routes'].items():
        if any(fold(x) in PK_EQUIVALENT for x in r['path'] if x != '{entity}'):
            return rid
    return None


def ensure_pension_route(data, base_cfg, root=None):
    """Migration: Standardroute Finanzen/Pensionskasse/<Aussteller> ergaenzen, wenn keine gleichwertige Route besteht.
    Aendert nur die Benutzerdatei (data); Rueckgabe: Route-ID (neu oder vorhanden)."""
    cfg = effective_config(root, base_cfg) if root else effective_config(None, base_cfg)
    for rid, u in data['routen'].items():
        if any(fold(x) in PK_EQUIVALENT for x in u.get('pfad', []) if x != '{entity}'):
            return rid
    existing = pk_equivalent(cfg)
    if existing:
        return existing
    if 'Finanzen' not in main_categories(cfg):
        return None
    data['routen'][PK_ID] = {'name': 'Pensionskasse', 'pfad': ['Finanzen', 'Pensionskasse', '{entity}'], 'entity': 'provider',
                             'beschreibung': PK_DESCRIPTION, 'synonyme': ['Vorsorgeausweis', 'Pensionskassenausweis', 'BVG'],
                             'aktiv': True, 'ersetzt_durch': None, 'quelle': 'standard', 'erstellt': now(), 'fruehere_ordner': []}
    return PK_ID


PK_TYPES = ('vorsorgeausweis', 'pensionskassenausweis', 'vorsorgereglement', 'pensionskassenreglement', 'einkauf',
            'eintritt', 'austritt', 'rentenabrechnung', 'rentenbescheinigung', 'kapitalbezug', 'kapitalauszahlung',
            'kapitalabfindung', 'altersrente', 'invalidenrente', 'leistungsausweis', 'vorsorgeplan', 'versicherungsausweis-bvg',
            'bvg-ausweis', 'austrittsabrechnung', 'freizuegigkeitsabrechnung', 'wohneigentumsfoerderung', 'vorbezug')
PK_NOT = ('lohn', 'salaer', 'gehalt', 'steuer', 'rechnung', 'mahnung', 'quittung')


def pension_evidence(idx, main_heading):
    """A03/Nachtrag 2: Pensionskasse nur mit Pensionskassen-Dokumentart in Dokumentart oder Hauptueberschrift (Seite 1).
    Das blosse Wort 'Pensionskasse', ein BVG-Abzug auf der Lohnabrechnung, eine Steuerbescheinigung oder ein
    beiliegender Vorsorgeausweis (Beilage, nicht Hauptueberschrift) genuegen nie. Gibt (belegt, code) zurueck."""
    doc = fold(idx.get('dokumentart', ''))
    head = fold(main_heading or '')
    # K22-09: 'Abrechnung' ist keine 'Rechnung' (Renten-, Austritts-, Eintrittsabrechnung sind Vorsorgedokumente)
    ausschluss = doc.replace('abrechnung', ' ')
    if any(n in ausschluss for n in PK_NOT):
        return False, 'dokumentart_keine_vorsorge'
    for src, text in (('dokumentart', doc), ('hauptueberschrift', head)):
        if any(t in text for t in PK_TYPES):
            if src == 'hauptueberschrift' and any(n in ausschluss for n in PK_NOT):
                return False, 'dokumentart_keine_vorsorge'
            return True, 'beleg_' + src
    return False, 'kein_vorsorgedokument'


# ---------------------------------------------------------------- A02 Vorschlaege aus der Analyse
def propose(cfg, idx, heading_ok=False):
    """Vorschlag fuer ein Dokument ohne passende Route. Zuerst vorhandene Kategorien und Synonyme; sonst neue
    Unterkategorie mit Hauptkategorie, Begruendung, aehnlichen Eintraegen und Zielpfad. Kein Schreibzugriff."""
    doc = idx.get('dokumentart', '') or ''
    f = fold(doc)
    for rid in active_routes(cfg):
        m = cfg['_meta'].get(rid, {})
        if f and any(fold(s) == f for s in [m.get('name', ''), *m.get('synonyme', [])]):
            return {'art': 'bestehende', 'route': rid, 'name': m.get('name', ''), 'begruendung': ['synonym_oder_name'],
                    'zielpfad': '/'.join(m['pfad'])}
    words = f.split('-')
    scores = {h: sum(1 for w in words for k in keys if k in w) for h, keys in MAIN_HINTS.items() if h in main_categories(cfg)}
    best = sorted(scores.items(), key=lambda kv: -kv[1])
    haupt = best[0][0] if best and best[0][1] > 0 and (len(best) == 1 or best[0][1] > best[1][1]) else ''
    name = ' '.join(doc.split())[:60]
    try:
        seg = check_folder(name)
    except CategoryError:
        seg = ''
    reasons = ['keine_passende_route'] + (['dokumentart_als_ueberschrift_belegt'] if heading_ok else [])
    if not haupt:
        reasons.append('hauptkategorie_offen')
    if not seg:
        reasons.append('name_ungueltig')
    target = ''
    if haupt and seg:
        tpl, _ = _structure(cfg, haupt, 'provider')
        target = '/'.join(seg if x is None else ('<Aussteller>' if x == '{entity}' else x) for x in tpl)
    return {'art': 'neu', 'haupt': haupt, 'name': name, 'ordner': seg, 'begruendung': reasons,
            'aehnliche': similar_entries(cfg, haupt, name, 0.6)[:3] if name else [], 'zielpfad': target,
            'eindeutig': bool(haupt and seg and heading_ok and not similar_entries(cfg, haupt, name, 0.6))}


def remember_proposal(root, idx, proposal):
    """Offenen Vorschlag merken (Liste im Reiter Kategorien). Kein Archivzugriff."""
    def mutate(data):
        key = fold(proposal.get('haupt', '') + '-' + proposal.get('name', ''))[:60] or uuid.uuid4().hex[:8]
        e = data['vorschlaege'].setdefault(key, dict(proposal, anzahl=0, erstellt=now(), status='offen'))
        e['anzahl'] = e.get('anzahl', 0) + 1
        e['zuletzt'] = now()
        return key
    path = user_path(root)
    with base.write_lock(root, 5):
        data = load_user(root)
        key = mutate(data)
        base.atomic_json(path, data)
    return key


def close_proposal(root, key, status):
    def mutate(data):
        if key in data['vorschlaege']:
            data['vorschlaege'][key]['status'] = status
        return key
    return _write(root, 'kategorievorschlag_' + status, key, mutate)


def auto_create_allowed(settings, proposal):
    """A02: optionale automatische Anlage nur bei klarer, konfliktfreier Zuordnung innerhalb einer freigegebenen
    Hauptkategorie (Einstellungen). Standard: aus."""
    return bool(settings.get('unterkategorien_automatisch')) and proposal.get('art') == 'neu' and proposal.get('eindeutig') \
        and proposal.get('haupt') in (settings.get('freigegebene_hauptkategorien') or [])
