"""KI-Scan V4.8.0 Regeln ohne KI (AP3.03, AP4, R01).

- Voranalyse: bekannte Aussteller aus dem Register, Ueberschriften, Dokumenttyp-Hinweise, Fahrzeugbezeichnungen.
  Die Ergebnisse sind nur Hinweise (Seitenwahl, Protokoll); sie geben nie ein Feld frei.
- Datumskandidaten: zusammenfassen und nach wahrscheinlicher Relevanz ordnen statt grosse Inventare zu verwerfen.
- Fahrzeug: getrennte Codes (nicht erkannt / nicht im Text / unbekannte Variante), Abgleich tolerant gegenueber
  Satzzeichen und Bindestrichen, Varianten bestaetigter Fahrzeuge nach Wortpraefix.
- Kategorie-Gedaechtnis (R01): Aussteller + Dokumentart -> Route nur, wenn eindeutig und ausreichend bestaetigt.
  Manuelle und automatische Bestaetigungen getrennt; jede Korrektur entzieht die Regel. Eine wiederverwendete
  Kategorie wird trotzdem mit einer Gegenpruefung am Dokument bestaetigt; sonst regulaere Kategorisierung.
"""
import datetime as dt
import re
import unicodedata
from pathlib import Path
import archive_location
import ki_scan_base as base

DOC_TYPES = ('rechnung', 'monatsrechnung', 'gutschrift', 'mahnung', 'offerte', 'vertrag', 'police', 'versicherungsschein', 'kontoauszug',
             'lohnabrechnung', 'veranlagungsverfuegung', 'steuererklaerung', 'verfuegung', 'bescheid', 'quittung', 'beleg',
             'zeugnis', 'arztbericht', 'befund', 'kuendigung', 'bestaetigung', 'nachtrag', 'beitragsrechnung', 'abrechnung')
ROLE_WORDS = {'issue': ('rechnungsdatum', 'datum', 'ausstellungsdatum', 'briefdatum', 'date', 'data', 'verfuegungsdatum'),
              'deadline': ('zahlbar', 'faellig', 'frist', 'bis', 'spaetestens', 'echeance'),
              'period': ('zeitraum', 'periode', 'vom', 'gueltig', 'laufzeit', 'beginn', 'ab')}


def fold(s):
    s = unicodedata.normalize('NFKD', s or '').translate(str.maketrans({'ß': 'ss'}))
    s = ''.join(c for c in s if not unicodedata.combining(c)).casefold()
    return s


def tokens(s):
    return re.findall(r'[a-z0-9]+', fold(s))


# ---------------------------------------------------------------- Voranalyse (AP3.03)
def preanalysis(pages, registry=None, vehicles=()):
    first = pages[0] if pages else ''
    lines = [ln.strip() for ln in first.splitlines() if ln.strip()]
    text_tokens = ' '.join(tokens('\n'.join(pages[:2])))
    hints = {'seiten': len(pages), 'zeichen_seite1': sum(c.isalnum() for c in first),
             'ueberschrift': next((ln for ln in lines[:15] if 4 <= len(ln) <= 60 and ln.upper() == ln and any(c.isalpha() for c in ln)), ''),
             'dokumenttyp_hinweise': sorted({t for t in DOC_TYPES if re.search(r'\b' + t + r'\b', text_tokens)}),
             'bekannte_aussteller': [], 'fahrzeuge': []}
    if registry is not None:
        for name in (registry.senders() if callable(registry.senders) else registry.senders):
            if len(name) >= 4 and re.search(r'\b' + re.escape(' '.join(tokens(name))) + r'\b', text_tokens):
                hints['bekannte_aussteller'].append(name)
    for v in vehicles:
        if contains_tolerant('\n'.join(pages), v):
            hints['fahrzeuge'].append(v)
    # Seitenwahl (F48): Seite 1 genuegt als Erkennungsgrundlage, wenn sie ausreichend Text hat
    hints['seite1_genuegt'] = hints['zeichen_seite1'] >= 400
    return hints


# ---------------------------------------------------------------- Datumskandidaten (AP4.01, AP4.02)
def prioritize_dates(options, limit=35):
    """Doppelte Kandidaten zusammenfassen, nach Rolle und Seite ordnen; nichts Relevantes verwerfen,
    nur bei sehr grossen Inventaren die am wenigsten wahrscheinlichen zuletzt. Gibt (liste, verworfen) zurueck."""
    merged = {}
    for o in options:
        key = (o['value'], o['precision'], o['page'])
        if key not in merged:
            merged[key] = dict(o)
    def rank(o):
        ctx = ' '.join(tokens(o.get('context', '')))
        issue = any(re.search(r'\b' + w + r'\b', ctx) for w in ROLE_WORDS['issue'])
        other = any(re.search(r'\b' + w + r'\b', ctx) for w in ROLE_WORDS['deadline'] + ROLE_WORDS['period'])
        prec = {'day': 0, 'month': 1, 'year': 2}.get(o['precision'], 3)
        return (0 if issue and not other else 1 if not other else 2, o['page'] > 2, o['page'], prec)
    ordered = sorted(merged.values(), key=rank)
    kept, dropped = ordered[:limit], ordered[limit:]
    for i, o in enumerate(kept, 1):
        o['id'] = str(i)
    return kept, len(dropped)


# ---------------------------------------------------------------- Fahrzeug (AP4.06)
def contains_tolerant(text, name):
    t = ' '.join(tokens(name))
    return bool(t) and re.search(r'(?<![a-z0-9])' + re.escape(t) + r'(?![a-z0-9])', ' '.join(tokens(text))) is not None


SPACE_CHARS = {'\u00a0', '\u2000', '\u2001', '\u2002', '\u2003', '\u2004', '\u2005', '\u2006', '\u2007', '\u2008', '\u2009',
               '\u200a', '\u202f', '\u205f', '\u3000', '\t', '\r', '\x0b', '\x0c'}
SEP_PUNCT = set('-_/.,:;·()')
MAX_SEP = 12      # Leerraum zwischen zwei Woertern derselben Bezeichnung (Tabellen, Blocksatz)


def _fold_map(text):
    """Gefalteter Text (Kleinschreibung, ohne Akzente, Unicode-Leerzeichen -> ' ') mit Rueckabbildung auf das Original."""
    chars, pos = [], []
    for i, ch in enumerate(text or ''):
        if ch in SPACE_CHARS:
            ch = ' '
        for c in unicodedata.normalize('NFKD', ch.translate(str.maketrans({'ß': 'ss'}))).casefold():
            if not unicodedata.combining(c):
                chars.append(c)
                pos.append(i)
    return ''.join(chars), pos


def _sep_ok(sep):
    """Trennung innerhalb desselben lokalen Textblocks: Leerraum, hoechstens ein Zeilenumbruch, hoechstens zwei
    Satzzeichen, keine Buchstaben/Ziffern, keine Leerzeile."""
    if len(sep) > MAX_SEP or sep.count('\n') > 1:
        return False
    rest = [c for c in sep if not c.isspace()]
    return len(rest) <= 2 and all(c in SEP_PUNCT for c in rest)


def _text_tokens(folded):
    return [(m.group(), m.start(), m.end()) for m in re.finditer(r'[a-z0-9]+', folded)]


def _match_at(ttoks, folded, i, want):
    """Wortfolge want ab Texttoken i. Eine getrennt geschriebene Modellbezeichnung ('4 KT' fuer '4KT') zaehlt nur,
    wenn das gesuchte Token Ziffern und Buchstaben mischt und die Teile direkt (ein Leerzeichen/Bindestrich) folgen.
    Rueckgabe: Index nach dem letzten Texttoken oder None."""
    j = i
    for k, w in enumerate(want):
        if j >= len(ttoks):
            return None
        if k and not _sep_ok(folded[ttoks[j - 1][2]:ttoks[j][1]]):
            return None
        if ttoks[j][0] == w:
            j += 1
            continue
        mixed = any(c.isdigit() for c in w) and any(c.isalpha() for c in w)
        if mixed and w.startswith(ttoks[j][0]):
            acc, jj = ttoks[j][0], j
            if jj + 1 < len(ttoks) and folded[ttoks[jj][2]:ttoks[jj + 1][1]] in (' ', '-'):  # hoechstens zwei Teile
                jj += 1
                acc += ttoks[jj][0]
            if acc == w:
                j = jj + 1
                continue
        return None
    return j


def literal_span(text, name):
    """K5-02: Fundstelle der Bezeichnung als Wortfolge mit Wortgrenzen (Texttokens), tolerant gegen Mehrfach- und
    Unicode-Leerzeichen, einen Zeilenumbruch und einzelne Satzzeichen innerhalb desselben Textblocks. Keine
    unscharfe Aehnlichkeit: jedes Wort muss exakt vorkommen. Rueckgabe (Start, Ende) im Original oder None."""
    want = tokens(name)
    if not want:
        return None
    folded, pos = _fold_map(text)
    ttoks = _text_tokens(folded)
    for i in range(len(ttoks)):
        end = _match_at(ttoks, folded, i, want)
        if end is not None:
            return pos[ttoks[i][1]], pos[ttoks[end - 1][2] - 1] + 1
    return None


def literal_in_text(text, name):
    """Findet die Bezeichnung (siehe literal_span) und gibt die woertliche Textstelle des Originals zurueck
    (tatsaechlicher Beleg, nie der Vorschlag als Ersatz)."""
    span = literal_span(text, name)
    return text[span[0]:span[1]] if span else None


def known_vehicles(config, root=None):
    """Bestaetigte Fahrzeuge: Alias -> Ordnername (kategorien.json) und vorhandene Autoordner."""
    known = {k: v for k, v in (config.get('shared_auto_aliases') or {}).items()}
    if root:
        autos = archive_location.folder(root) / 'Autos'
        if autos.is_dir():
            for p in autos.iterdir():
                if p.is_dir():
                    known.setdefault(p.name.replace('-', ' '), p.name)
    return known


# K8 (R21): Ein Fahrzeugbeleg muss zu EINEM Fahrzeugeintrag gehoeren. Raeumliche Naehe allein genuegt nicht.
# Zulaessig: (1) zusammenhaengende Wortfolge (literal_span), (2) eine Tabellenzeile unter Spaltenkoepfen mit Marke/Modell/
# Variante, (3) ein Feldblock aus aufeinanderfolgenden Zeilen 'Marke: ..', 'Modell: ..', 'Ausfuehrung: ..' ohne Leerzeile.
# Leerzeilen und Seitengrenzen trennen Eintraege; Beilagenzeilen zaehlen nicht.
VEHICLE_FIELDS = (
    ('marke', ('marke', 'fabrikat', 'hersteller', 'make', 'brand', 'marque', 'marca')),
    ('modell', ('modell', 'model', 'modele', 'modello', 'modellbezeichnung', 'fahrzeugmodell')),
    ('typ', ('typ', 'type', 'fahrzeugtyp', 'tipo')),
    ('variante', ('ausfuehrung', 'ausfuhrung', 'variante', 'version', 'ausstattung', 'ausstattungslinie', 'edition', 'trim',
                  'motorisierung', 'linie')),
)


def _parts(entity, base_key):
    """Marke(n), Basismodell, Variante als Token-Listen. Basis = bestaetigtes Fahrzeug (z.B. 'korvi 4kt'); ohne
    bekannte Basis: erstes Wort Marke, zweites Modell. Variante = Rest der Bezeichnung."""
    et = tokens(entity)
    bt = tokens(base_key) if base_key else et[:2]
    if len(bt) < 2 or et[:len(bt)] != bt:
        return None
    return bt[:-1], bt[-1], et[len(bt):]


def _field_role(label):
    t = canon(label.strip().rstrip(':').strip())
    for role, words in VEHICLE_FIELDS:
        if t in {canon(w) for w in words}:
            return role
    return ''


def _vehicle_lines(text):
    """Zeilen ohne Beilagen-/Anhangzeilen (bleiben als Leerzeile erhalten, Zeilennummern unveraendert)."""
    out = []
    for ln in (text or '').split('\n'):
        f = fold(ln)
        out.append('' if ('beilage' in f or 'anhang' in f) else ln)
    return out


def _line_fields(line):
    """Felder einer Zeile: [(rolle, wert, zellentext)]. Formen 'Label: Wert', 'Label   Wert' (Zellen) und
    'Label Wert' am Zeilenanfang."""
    out = []
    cells = _cells(line)
    k = 0
    while k < len(cells):
        c = cells[k]
        m = re.match(r'^([^:]{2,30}):\s*(.+)$', c)
        if m and _field_role(m.group(1)):
            out.append((_field_role(m.group(1)), m.group(2).strip()))
        elif _field_role(c) and k + 1 < len(cells) and not _field_role(cells[k + 1]):
            out.append((_field_role(c), cells[k + 1]))
            k += 1
        elif len(cells) == 1:
            w = c.split(None, 1)
            if len(w) == 2 and _field_role(w[0]):
                out.append((_field_role(w[0]), w[1].strip()))
        k += 1
    return out


def _conflicting(alle):
    """K9 (R21): Ein Eintrag ist widerspruechlich, wenn eine Rolle (Marke, Modell, Typ, Variante) mehrere
    verschiedene Werte hat ('Modell: 7X' und 'Modell: 4KT'; 'Variante: Basis' und 'Variante: Premium')."""
    return any(len({' '.join(tokens(v)) for v in vals}) > 1 for vals in alle.values())


def vehicle_ambiguity(text, brand, model):
    """K9 (R21): Mehrdeutigkeit unabhaengig von der Belegart (auch bei direktem Wortfolgetreffer): weiteres Modell
    derselben Marke im Text oder ein widerspruechlicher Eintrag dieser Marke bzw. dieses Modells."""
    if other_models(text, brand, model):
        return True
    for e in vehicle_entries(text):
        if not e['mehrdeutig']:
            continue
        marken = [tokens(v)[:len(brand)] for v in e['alle'].get('marke', [])]
        modelle = [tokens(v)[:1] for v in e['alle'].get('modell', []) + e['alle'].get('typ', [])]
        if brand in marken or [model] in modelle:
            return True
    return False


def vehicle_entries(text):
    """Fahrzeugeintraege eines Textes: Liste von {'teile': {rolle: (zeile, wert)}, 'mehrdeutig': bool, 'art'}.
    Feldblock = aufeinanderfolgende Zeilen mit Feldern ohne Leerzeile; Tabelle = Kopfzeile mit mindestens zwei
    Fahrzeugspalten und Datenzeilen gleicher Zellenzahl darunter (jede Zeile ein Eintrag)."""
    lines = _vehicle_lines(text)
    entries, block = [], None
    i = 0
    while i < len(lines):
        line = lines[i]
        head = _cells(line)
        roles = [_field_role(c) for c in head]
        if len(head) >= 2 and sum(bool(r) for r in roles) >= 2 and not any(re.search(r'\d', c) for c in head):
            block = None
            j = i + 1
            while j < len(lines) and lines[j].strip() and len(_cells(lines[j])) == len(head):
                cells = _cells(lines[j])
                teile, alle = {}, {}
                for r, c in zip(roles, cells):
                    if r:
                        teile[r] = (j, c)
                        alle.setdefault(r, []).append(c)
                entries.append({'teile': teile, 'alle': alle, 'mehrdeutig': _conflicting(alle), 'art': 'tabelle'})
                j += 1
            i = j
            continue
        fields = _line_fields(line) if line.strip() else []
        # Treat a single brand token as a brand only immediately above a model field.
        if not fields and i + 1 < len(lines):
            label = re.fullmatch(r'\s*Fahrzeug\s*:\s*([^\s:]+)\s*', line, re.I)
            below = _line_fields(lines[i + 1])
            if label and below and below[0][0] == 'modell' and label[1].isalpha():
                fields = [('marke', label[1])]
        if fields:
            if block is None:
                block = {'teile': {}, 'alle': {}, 'mehrdeutig': False, 'art': 'feld'}
                entries.append(block)
            for r, v in fields:
                block['teile'].setdefault(r, (i, v))
                block['alle'].setdefault(r, []).append(v)
            block['mehrdeutig'] = _conflicting(block['alle'])
        elif not line.strip():
            block = None
        else:
            block = None  # Fliesstext beendet den Feldblock
        i += 1
    return entries


def _entry_match(entry, brand, model, variant):
    """Passt der Eintrag zur Bezeichnung? -> (basis, variante|None, teile) ; Teile nur aus diesem Eintrag."""
    t = entry['teile']
    mk = t.get('marke')
    md = t.get('modell') or (t.get('typ') if 'modell' not in t else None)
    var_src = [t[r] for r in ('variante',) if r in t] + ([t['typ']] if 'typ' in t and 'modell' in t else [])
    if not mk or not md:
        return False, None, {}
    if tokens(mk[1])[:len(brand)] != brand:
        return False, None, {}
    mt = tokens(md[1])
    fm = _fold_map(md[1])[0]
    code_ok = (mt[:1] == [model]) or (len(mt) >= 2 and mt[0] + mt[1] == model
                                      and re.match(r'^\s*' + re.escape(mt[0]) + r'[ -]' + re.escape(mt[1]) + r'(?![a-z0-9])', fm))
    if not code_ok:
        return False, None, {}
    used = {'marke': mk, 'modell': md}
    if not variant:
        return True, None, used
    rest_in_model = mt[1:] if mt[:1] == [model] else mt[2:]
    for src in var_src:
        if tokens(src[1])[:len(variant)] == variant:
            used['variante'] = src
            return True, True, used
    if rest_in_model[:len(variant)] == variant:
        return True, True, used
    return True, False, used


def other_models(text, brand, model):
    """Weitere Modelle derselben Marke im Text (Marke direkt gefolgt von einer anderen Modellbezeichnung, z.B.
    'Korvi 7X' neben 'Korvi 4KT'), auch in Feldbloecken und Tabellen. Beilagenzeilen zaehlen nicht."""
    found = set()
    for ln in _vehicle_lines(text):
        tk = tokens(ln)
        for i in range(len(tk) - len(brand)):
            if tk[i:i + len(brand)] == brand:
                nxt = tk[i + len(brand)]
                if nxt != model and (any(ch.isdigit() for ch in nxt) or len(nxt) <= 3) and not model.startswith(nxt):
                    found.add(nxt)
    for e in vehicle_entries(text):
        if not any(tokens(v)[:len(brand)] == brand for v in e['alle'].get('marke', [])):
            continue
        for v in e['alle'].get('modell', []):
            mt = tokens(v)
            if mt and mt[0] != model and not (len(mt) >= 2 and mt[0] + mt[1] == model):
                found.add(mt[0])
    return sorted(found)


def vehicle_evidence(text, entity, base_key=None):
    """K8 (R21): Beleg einer Fahrzeugangabe aus EINEM Eintrag. Rueckgabe {'basis', 'variante', 'art', 'beleg',
    'teile', 'bezeichnung', 'mehrdeutig'}. 'teile' sind tatsaechliche Belegstellen {rolle: {'zeile', 'text'}};
    'bezeichnung' ist die Schreibweise des Dokuments (nie der KI-Vorschlag)."""
    masked = '\n'.join(_vehicle_lines(text))
    none = {'basis': False, 'variante': False, 'art': '', 'beleg': None, 'teile': {}, 'bezeichnung': None, 'mehrdeutig': False}
    span = literal_span(masked, entity)
    if span is not None:
        lit = masked[span[0]:span[1]]
        return dict(none, basis=True, variante=True, art='wortfolge', beleg=lit, bezeichnung=' '.join(lit.split()))
    parts = _parts(entity, base_key)
    if not parts:
        return none
    brand, model, variant = parts
    best = None
    for e in vehicle_entries(masked):
        mk = e['teile'].get('marke')
        if e['mehrdeutig'] and mk and tokens(mk[1])[:len(brand)] == brand:
            return dict(none, mehrdeutig=True, art=e['art'])  # doppelte Felder im Eintrag dieser Marke
        basis, var, used = _entry_match(e, brand, model, variant)
        if not basis:
            continue
        cand = {'basis': True, 'variante': var if variant else None, 'art': e['art'],
                'teile': {r: {'zeile': z + 1, 'text': v} for r, (z, v) in used.items()}}
        names = [used[r][1] for r in ('marke', 'modell', 'variante') if r in used]
        cand['bezeichnung'] = ' '.join(' '.join(names).split()) if (var or not variant) else \
            ' '.join(' '.join(names[:2]).split())
        cand['beleg'] = ' / '.join(' '.join(masked.split('\n')[z].split()) for _, (z, _v) in sorted(used.items(), key=lambda x: x[1][0]))
        if cand['variante'] or not variant:
            return dict(none, **cand)
        best = best or cand
    if best:
        return dict(none, **best)
    # Basismodell als zusammenhaengende Wortfolge (z.B. 'Korvi 4KT Basisausstattung'); Variante dann NICHT belegt
    bspan = literal_span(masked, ' '.join(brand + [model]))
    if bspan is not None and variant:
        lit = masked[bspan[0]:bspan[1]]
        return dict(none, basis=True, variante=False, art='wortfolge', beleg=lit, bezeichnung=' '.join(lit.split()))
    return none


def vehicle_check(entity, text, config, root=None, mode='pruefen', alt_text=None):
    """Vollstaendiges Ergebnis der Fahrzeugpruefung: code, kanonisch (Ordner), bezeichnung (Schreibweise des Dokuments),
    beleg, teile (Belegstellen), art, basis, variante. Codes:
    OK                       Bezeichnung (bzw. bestaetigte Variante oder nur Basismodell) aus einem Eintrag belegt
    FAHRZEUG_NICHT_ERKANNT   kein Fahrzeug vorgeschlagen
    FAHRZEUG_NICHT_IM_TEXT   weder Bezeichnung noch Basismodell in einem Eintrag belegt
    FAHRZEUG_MEHRDEUTIG      mehrere Modelle derselben Marke oder doppelte Felder im Eintrag (keine automatische Freigabe)
    FAHRZEUG_OCR_WIDERSPRUCH Beleg nur in einer der beiden OCR-Lesarten (symmetrisch, R20)
    FAHRZEUG_UNBEKANNT       Basismodell und Variante belegt, Variante noch nicht bestaetigt (einmalige Bestaetigung)
    NEU                      unbekanntes Fahrzeug, belegt"""
    if not entity or not str(entity).strip():
        return {'code': 'FAHRZEUG_NICHT_ERKANNT', 'kanonisch': None, 'bezeichnung': None, 'beleg': None, 'art': '', 'teile': {}}
    known = known_vehicles(config, root)
    folded = {' '.join(tokens(k)): v for k, v in known.items()}
    et = ' '.join(tokens(entity))
    base_key = et if et in folded else max((k for k in folded if et.startswith(k + ' ')), key=len, default=None)
    # Zerlegung in Marke/Modell/Variante: bekanntes Basisfahrzeug als echtes Praefix (auch wenn die ganze Bezeichnung
    # schon als Variante gelernt ist), sonst erstes Wort Marke, zweites Modell
    parts_key = max((k for k in folded if et.startswith(k + ' ')), key=len, default=None)
    ev = vehicle_evidence(text, entity, parts_key)
    full = ev['basis'] and ev['variante'] is not False
    out = {'kanonisch': folded.get(base_key) if base_key else None, 'beleg': ev['beleg'], 'art': ev['art'],
           'basis': ev['basis'], 'variante': ev['variante'], 'teile': ev['teile']}
    parts = _parts(entity, parts_key)
    ev_alt = vehicle_evidence(alt_text, entity, parts_key) if alt_text else None
    if ev['mehrdeutig']:
        return dict(out, code='FAHRZEUG_MEHRDEUTIG', bezeichnung=None)
    if alt_text:  # R20: Beleg nur in einer Lesart (spezifischere Diagnose, ebenfalls ohne Freigabe)
        full_alt = ev_alt['basis'] and ev_alt['variante'] is not False
        if full != full_alt or (not full and base_key and base_key != et and ev['basis'] != ev_alt['basis']):
            return dict(out, code='FAHRZEUG_OCR_WIDERSPRUCH', bezeichnung=ev['bezeichnung'] if full else None)
    # K9 (R21): Mehrdeutigkeit in BEIDEN Lesarten pruefen, auch bei direktem Wortfolgetreffer
    amb = bool(parts) and (vehicle_ambiguity(text, parts[0], parts[1])
                           or bool(alt_text and vehicle_ambiguity(alt_text, parts[0], parts[1])))
    if amb and (ev['basis'] or (ev_alt or {}).get('basis')):
        return dict(out, code='FAHRZEUG_MEHRDEUTIG', bezeichnung=None)
    if not full:
        if base_key and base_key != et and ev['basis']:
            return dict(out, code='OK', bezeichnung=ev['bezeichnung'], variante=False)
        return dict(out, code='FAHRZEUG_NICHT_IM_TEXT', kanonisch=None, bezeichnung=None)
    # A proposal naming only the base must not silently approve additional trim text.
    if ev['art'] == 'feld' and et in folded and mode != 'automatisch':
        observed = ' '.join(tokens(ev['bezeichnung']))
        if observed.startswith(et + ' ') and folded.get(observed) != folded[et]:
            return dict(out, code='FAHRZEUG_UNBEKANNT', bezeichnung=ev['bezeichnung'])
    if et in folded:
        return dict(out, code='OK', kanonisch=folded[et], bezeichnung=ev['bezeichnung'])
    if base_key:
        return dict(out, code='OK' if mode == 'automatisch' else 'FAHRZEUG_UNBEKANNT', bezeichnung=ev['bezeichnung'])
    return dict(out, code='NEU', bezeichnung=ev['bezeichnung'])


def verify_vehicle_parts(text, teile):
    """K8 (R21): Belegstellen bis zur Archivpruefung - jede Stelle muss unveraendert in ihrer Zeile des Quelltexts
    stehen. Rueckgabe: Text nur aus diesen Stellen (Reihenfolge Marke, Modell, Variante) oder None."""
    lines = (text or '').split('\n')
    vals = []
    for r in ('marke', 'modell', 'variante'):
        if r in (teile or {}):
            z, v = teile[r]['zeile'], teile[r]['text']
            if not (1 <= z <= len(lines)) or v not in lines[z - 1]:
                return None
            vals.append(v)
    return ' '.join(' '.join(vals).split()) if vals else None


def vehicle_status(entity, text, config, root=None, mode='pruefen', alt_text=None):
    """Kurzform von vehicle_check: (code, kanonisch, bezeichnung)."""
    r = vehicle_check(entity, text, config, root, mode, alt_text)
    return r['code'], r['kanonisch'], r['bezeichnung']


# ---------------------------------------------------------------- Dokumentart-Beleg (K5-03)
DOC_NOUNS = ('rechnung', 'verfugung', 'verfuegung', 'veranlagung', 'mitteilung', 'police', 'versicherungsschein', 'vertrag', 'bescheid',
             'auszug', 'bestatigung', 'bestaetigung', 'offerte', 'angebot', 'mahnung', 'abrechnung', 'erklarung', 'erklaerung',
             'ausweis', 'kundigung', 'kuendigung',
             'quittung', 'protokoll', 'zertifikat', 'bericht', 'gutschrift', 'einladung', 'nachtrag', 'vereinbarung',
             'auftrag', 'bestellung', 'lieferschein', 'zahlungserinnerung', 'schreiben', 'brief', 'information', 'anzeige',
             'antrag', 'beschluss', 'urteil', 'zahlungsbefehl', 'steuerausweis', 'lohnausweis', 'dokument', 'unterlagen',
             'facture', 'invoice', 'polizza', 'fattura', 'contratto', 'contrat', 'avis', 'statement')
GENERIC_NOUNS = ('mitteilung', 'schreiben', 'brief', 'information', 'anzeige', 'dokument', 'unterlagen', 'avis', 'statement')
HEADING_LINES = 25
HEADING_MAX_CHARS = 70


# K7 (K6-R01/R02): Die Ueberschrift ist ein BELEG, keine Korrekturquelle. Sie aendert nie eine vom Modell bestaetigte
# Dokumentart und loest keinen KI-Aufruf aus. Nur ein klarer Gegenbeleg (Ueberschrift nennt eine andere spezifische Art,
# die erkannte Art steht nirgends im Text) fuehrt zur Pruefung mit Vorschlag. Ursache K6: Adresszeile 'Herr' aus der
# Nachbarspalte wurde Teil der Bezeichnung ('Herr Neufahrzeugrechnung') und ein fehlender 'Zusatz' galt als Abweichung.
PHRASE_STOP = {'ihre', 'ihr', 'unsere', 'unser', 'die', 'der', 'das', 'den', 'dem', 'des', 'und', 'u', 'zur', 'zum', 'im', 'in',
               'de', 'du', 'la', 'le', 'et', 'the', 'of'}
PHRASE_CUT = {'nr', 'no', 'nummer', 'vom', 'per', 'betreffend', 'betr', 'ab', 'bis', 'fur', 'fuer', 'gultig', 'datum', 'seite',
              'an', 'pour', 'for', 'au'}
ADDRESS_WORDS = {'herr', 'herrn', 'frau', 'familie', 'firma', 'fa', 'an', 'zh', 'z', 'c', 'co', 'madame', 'monsieur', 'mr', 'mrs',
                 'ms', 'signor', 'signora', 'eheleute', 'erben'}
PHRASE_MAX_WORDS = 5
CELL_SPLIT = re.compile(r'\t+|\s{2,}')


def canon(w):
    """Vergleichsform: gefaltet, ae/oe/ue wie Umlaut (Verfuegung = Verfügung)."""
    return fold(w).replace('ae', 'a').replace('oe', 'o').replace('ue', 'u')


_DOC_CANON = sorted({canon(n) for n in DOC_NOUNS}, key=len, reverse=True)
_GENERIC_CANON = {canon(n) for n in GENERIC_NOUNS}


def _noun_in(tok):
    """Dokumentnomen als GRUNDWORT des (Kompositum-)Worts, sonst ''. Im Deutschen steht das Grundwort am Ende:
    'Neufahrzeugrechnung' und 'Steuerveranlagung' sind Dokumentarten, 'Rechnungsnummer' und 'Verfuegungsdatum'
    sind Feldbeschriftungen (K7, K6-R02). Pluralendungen -en/-n/-s erlaubt."""
    return next((n for n in _DOC_CANON if tok.endswith((n, n + 'en', n + 'n', n + 's'))), '')


def _ctokens(s):
    return [t for t in (canon(x) for x in re.findall(r'[A-Za-z0-9ÄÖÜäöüÉÈÀéèàçß]+', s or '')) if t]


def _words(line):
    return [w.strip(':;,.()"\'') for w in line.split() if w.strip(':;,.()"\'')]


def _cells(line):
    return [c.strip() for c in CELL_SPLIT.split(line.strip()) if c.strip()]


def _is_heading_cell(t):
    f = fold(t)
    first = canon(_words(t)[0]) if _words(t) else ''
    return not (len(t) > HEADING_MAX_CHARS or len(t.split()) > 6 or 'beilage' in f or 'anhang' in f or t.endswith(('.', ','))
                or not (t[0].isupper() or t[0].isdigit()) or first in ADDRESS_WORDS
                or f.startswith(('sehr geehrte', 'liebe', 'guten tag', 'mit freundlichen', 'z.h', 'c/o')))


def _phrase(cell, cont=None):
    """Dokumentart-Bezeichnung einer Ueberschriftszelle: das Wort mit dem Dokumentnomen und seine Zusaetze in
    DERSELBEN Zelle bis Nummer, Jahr, Datum oder Schnittwort. Keine Woerter davor (Adresse/Anrede der Nachbarspalte).
    cont = direkt folgende kurze Zeile, nur wenn sie selbst eine einzelne Zelle ist ('STEUERVERANLAGUNG'/'Liegenschaften').
    Rueckgabe (Text, Kopfwort-Vergleichsform, Zusaetze, Folgezeile genutzt) oder None."""
    words = _words(cell)
    k = next((n for n, w in enumerate(words) if _noun_in(canon(w))), None)
    if k is None:
        return None
    post = []
    for w in words[k + 1:]:
        c = canon(w.strip('-'))
        if c in PHRASE_CUT or c in ADDRESS_WORDS or any(ch.isdigit() for ch in w) or len(post) >= PHRASE_MAX_WORDS - 1:
            break
        post.append(w)
    if not post and len(words) == k + 1 and cont and len(_cells(cont)) == 1:
        cw = _words(cont)
        if (1 <= len(cw) <= 3 and cont.strip()[:1].isupper() and ':' not in cont and not any(_noun_in(canon(w)) for w in cw)
                and canon(cw[0]) not in ADDRESS_WORDS
                and all(w.isalpha() or w.endswith('-') or (re.fullmatch(r'(19|20)\d\d', w) and n == len(cw) - 1) for n, w in enumerate(cw))
                and not fold(cont).startswith(('sehr geehrte', 'liebe', 'guten tag'))):
            for w in cw:
                if any(ch.isdigit() for ch in w) or canon(w) in PHRASE_CUT:
                    break
                post.append(w)
    while post and canon(post[-1].strip('-')) in PHRASE_STOP:
        post.pop()
    used_cont = bool(post) and len(words) == k + 1
    shown = [w.capitalize() if w.isupper() and len(w) > 1 else w for w in [words[k]] + post]
    quals = [c for c in (canon(w.strip('-')) for w in post) if c and c not in PHRASE_STOP]
    return ' '.join(shown), canon(words[k]), quals, used_cont


def _headings(pages):
    """Titelartige Zellen der Seiten 1-2: kurz, frueh auf der Seite; jede Zelle einer Zeile mit Spaltenluecken einzeln
    (Adresse links, Titel rechts). (Seite, Zeile, Zelltext, Folgezeile oder None)."""
    out = []
    for p, text in enumerate(pages[:2], 1):
        lines = text.splitlines()
        n = 0
        for i, line in enumerate(lines, 1):
            if not line.strip():
                continue
            n += 1
            if n > HEADING_LINES:
                break
            cells = _cells(line)
            nxt = lines[i].strip() if i < len(lines) and lines[i].strip() else None
            if nxt and ('beilage' in fold(nxt) or 'anhang' in fold(nxt)):
                nxt = None
            for cell in cells:
                if _is_heading_cell(cell):
                    out.append((p, i, cell, nxt if len(cells) == 1 else None))
    return out


def _same_head(dtok, htok):
    """Gleiche Art: gleiches Kopfwort, Kompositum enthaelt das andere (Rechnung / Neufahrzeugrechnung,
    Veranlagung / Steuerveranlagung) oder gleiches spezifisches Dokumentnomen (Veranlagungsverfuegung /
    Steuerveranlagung). Ein generisches Nomen (Mitteilung) ist nie dieselbe Art wie ein spezifisches (R18)."""
    if dtok == htok or (len(dtok) >= 5 and dtok in htok) or (len(htok) >= 5 and htok in dtok and _noun_in(htok)):
        return True
    hn = _noun_in(htok)
    if hn and hn not in _GENERIC_CANON and hn in dtok:
        return True
    dn = _noun_in(dtok)
    return bool(dn and dn not in _GENERIC_CANON and dn in htok)


def doctype_evidence(pages, doctype, subject=None):
    """Beleg der Dokumentart in Ueberschriften (Seite, Zeile, Zelle). Entscheidet NIE ueber eine Aenderung.
    urteil: belegt (gleiche Art in einer Ueberschrift; fehlende Zusaetze nur vermerkt)
    | nur_text (Art nur im Fliesstext) | unbelegt | unbekannt
    | abweichend (Gegenbeleg: Ueberschrift auf Seite 1 nennt eine andere spezifische Art UND das Dokumentnomen der
      erkannten Art steht nirgends auf den Seiten 1-2, oder die erkannte Art ist generisch; vorschlag = vollstaendige
      Ueberschriftsbezeichnung). Folge im Ablauf: Pruefung mit Vorschlag, keine automatische Aenderung."""
    dts = [t for t in _ctokens(doctype) if t not in PHRASE_STOP and not t.isdigit()]
    if not dts:
        return {'urteil': 'unbekannt'}
    head = next((t for t in reversed(dts) if _noun_in(t)), '') or (dts[-1] if len(dts[-1]) >= 5 else '')
    if not head:
        return {'urteil': 'unbekannt'}
    pool = set(dts) | set(_ctokens(subject or ''))
    body_lines = [ln for pg in pages[:2] for ln in pg.splitlines() if 'beilage' not in fold(ln) and 'anhang' not in fold(ln)]
    body = set(_ctokens('\n'.join(body_lines)))
    specific = []
    for p, i, t, nxt in _headings(pages):
        ph = _phrase(t, nxt)
        if not ph:
            continue
        text, htok, hquals, used_cont = ph
        beleg = t[:80] + (' / ' + nxt[:40] if used_cont else '')
        if _same_head(head, htok):
            out = {'urteil': 'belegt', 'seite': p, 'zeile': i, 'beleg': beleg, 'ueberschrift': text}
            missing = [q for q in hquals if not any(q == x or (len(q) >= 4 and (q in x or x in q)) for x in pool)]
            if missing:
                out['zusaetze_nicht_uebernommen'] = len(missing)  # nur Hinweis, keine Abweichung (K7)
            return out
        if _noun_in(htok) not in _GENERIC_CANON and p == 1:
            specific.append((p, i, beleg, text))
    hn = _noun_in(head)
    head_generic = bool(hn) and hn in _GENERIC_CANON
    head_in_body = any((hn or head) in b for b in body)
    if specific and (head_generic or not head_in_body):
        p, i, t, text = specific[0]
        return {'urteil': 'abweichend', 'seite': p, 'zeile': i, 'beleg': t, 'vorschlag': text,
                'gegenbeleg': 'generisch' if head_generic else 'art_nicht_im_text'}
    if head_in_body:
        return {'urteil': 'nur_text'}
    return {'urteil': 'unbelegt'}


# ---------------------------------------------------------------- K13-02/03: Hauptdokumentart und Abschnittsueberschrift
# Abschnittswoerter: eine 'Dokumentart', die mit einem dieser Woerter beginnt, ist eine Abschnitts- oder
# Tabellenueberschrift innerhalb eines Dokuments ('Details zu den Liegenschaften', 'Uebersicht ...', 'Berechnung ...'),
# keine Hauptdokumentart. Allgemeine Sprachregel, kein Dokumentbezug.
SECTION_HEADS = {canon(w) for w in (
    'details', 'detail', 'detailangaben', 'uebersicht', 'zusammenstellung', 'aufstellung', 'berechnung', 'berechnungen',
    'erlaeuterung', 'erlaeuterungen', 'angaben', 'bemerkungen', 'hinweise', 'informationen', 'fortsetzung',
    'zusammenfassung', 'auflistung', 'aufschluesselung', 'positionen', 'total', 'zwischentotal', 'seite', 'anmerkungen',
    'grundlagen', 'ermittlung', 'herleitung')}
SUBJECT_JOIN = {canon(w) for w in ('fuer', 'fur', 'zu', 'zur', 'zum', 'der', 'des', 'von', 'vom', 'betreffend', 'per', 'pro', 'im', 'in')}


def section_like(doctype):
    """K13-02: Bezeichnung ist eine Abschnittsueberschrift (erstes Wort ist ein Abschnittswort)."""
    t = _ctokens(doctype)
    return bool(t) and t[0] in SECTION_HEADS


def _seq_in(needle, hay):
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def phrase_in_pages(pages, phrase):
    """Bezeichnung als zusammenhaengende Wortfolge irgendwo im Dokument (alle Seiten, zeilenweise)."""
    needle = _ctokens(phrase)
    return bool(needle) and any(_seq_in(needle, _ctokens(ln)) for pg in pages for ln in pg.splitlines())


def phrase_contains(longer, shorter):
    return _seq_in(_ctokens(shorter), _ctokens(longer)) and len(_ctokens(longer)) > len(_ctokens(shorter))


def main_type_headings(pages):
    """Ueberschriften der Seite 1 mit spezifischem Dokumentnomen, die keine Abschnittsueberschrift sind (Vorschlag)."""
    out = []
    for p, i, t, nxt in _headings(pages):
        ph = _phrase(t, nxt)
        if p != 1 or not ph or section_like(t) or section_like(ph[0]) or _noun_in(ph[1]) in _GENERIC_CANON:
            continue
        out.append({'seite': p, 'zeile': i, 'beleg': t[:80], 'vorschlag': ph[0]})
    return out


def heading_has_type(pages, doctype):
    """K13-03: die vollstaendige Dokumentart steht als Ueberschrift(szelle) auf Seite 1-2 (nicht nur ein Zusatzwort)."""
    need = _ctokens(doctype)
    return bool(need) and any(_seq_in(need, _ctokens(t)) for _p, _i, t, _n in _headings(pages))


def types_agree(a, b):
    """K14 (R23): zwei Bezeichnungen widersprechen sich nicht - die eine ist als Wortfolge in der anderen enthalten
    ('Steuerveranlagung' / 'Steuerveranlagung Liegenschaften')."""
    ta, tb = _ctokens(a), _ctokens(b)
    return bool(ta and tb) and (_seq_in(ta, tb) or _seq_in(tb, ta))


def complete_subject(pages, subject, limit=120):
    """K13-02: Betreff, der nur der Anfang einer Dokumentzeile ist ('Details zu den Liegenschaften'), aus derselben
    Zelle bzw. einer direkt anschliessenden Fortsetzungszeile ('fuer Staats- und Gemeindesteuern 2025') ergaenzen.
    Nur woertlicher Dokumenttext; sonst None."""
    st = _ctokens(subject)
    if not st:
        return None
    for pg in pages:
        lines = pg.splitlines()
        for i, line in enumerate(lines):
            for cell in _cells(line):
                ct = _ctokens(cell)
                if ct[:len(st)] != st:
                    continue
                text = cell.strip().rstrip(':').strip()
                if len(ct) == len(st) and i + 1 < len(lines):
                    nxt = lines[i + 1].strip()
                    nt = _ctokens(nxt)
                    if nxt and len(_cells(nxt)) == 1 and nt and (nt[0] in SUBJECT_JOIN or nxt[:1].islower()):
                        text = text + ' ' + nxt.rstrip(':').strip()
                text = ' '.join(text.split())
                if len(_ctokens(text)) > len(st) and len(text) <= limit:
                    return text
                return None
    return None


# ---------------------------------------------------------------- Kategorie-Gedaechtnis (R01, AP4.05, AP7.06)
class CategoryMemory:
    def __init__(self, root):
        self.path = Path(root) / 'Programm' / base.CATEGORY_MEMORY
        data = base.read_json(self.path, {}) or {}
        self.data = data if isinstance(data, dict) and isinstance(data.get('eintraege'), dict) else {'version': 1, 'eintraege': {}}

    @staticmethod
    def key(sender, doc_type):
        return ' '.join(tokens(sender)) + ' | ' + ' '.join(tokens(doc_type))

    def _entry(self, sender, doc_type):
        return self.data['eintraege'].setdefault(self.key(sender, doc_type), {'routen': {}, 'korrigiert': False, 'aussteller': sender,
                                                                              'dokumentart': doc_type})

    def record(self, sender, doc_type, route, entity, source):
        """source: 'automatisch' (verifizierte Ablage) oder 'manuell' (Benutzerbestaetigung)."""
        e = self._entry(sender, doc_type)
        r = e['routen'].setdefault(route + '|' + (entity or ''), {'automatisch': 0, 'manuell': 0, 'zuletzt': ''})
        r[source] += 1
        r['zuletzt'] = dt.date.today().isoformat()
        if source == 'manuell':
            e['korrigiert'] = False if len(e['routen']) == 1 else e['korrigiert']

    def correct(self, sender, doc_type, wrong_route, wrong_entity, right_route, right_entity):
        """Korrektur durch den Benutzer: Regel entzogen, falscher Eintrag entfernt, richtiger manuell bestaetigt."""
        e = self._entry(sender, doc_type)
        e['routen'].pop(wrong_route + '|' + (wrong_entity or ''), None)
        e['korrigiert'] = True
        self.record(sender, doc_type, right_route, right_entity, 'manuell')

    def suggestion(self, sender, doc_type, config):
        """Route/Entity, wenn eindeutig: genau eine Route, keine Korrektur offen, und manuell bestaetigt
        oder mindestens 2 automatische Ablagen. Fahrzeugrouten nie aus dem Gedaechtnis (neue Fahrzeuge, R01)."""
        e = self.data['eintraege'].get(self.key(sender, doc_type))
        if not e or len(e['routen']) != 1:
            return None
        (key, r), = e['routen'].items()
        route, entity = key.split('|', 1)
        if route not in config.get('routes', {}) or config['routes'][route].get('entity') == 'text':
            return None
        if e['korrigiert'] and not r['manuell']:
            return None
        if r['manuell'] >= 1 or r['automatisch'] >= 2:
            return {'route': route, 'entity': entity or None, 'quelle': 'manuell' if r['manuell'] else 'automatisch'}
        return None

    def record_persist(self, sender, doc_type, route, entity, source):
        """Lesen-Aendern-Schreiben eines einzelnen Eintrags: aendert nie gleichzeitig vorgenommene andere Eintraege (R08)."""
        fresh = CategoryMemory(self.path.parents[1])
        fresh.record(sender, doc_type, route, entity, source)
        key = self.key(sender, doc_type)
        data = base.read_json(self.path, {}) or {}
        data.setdefault('version', 1)
        data.setdefault('eintraege', {})[key] = fresh.data['eintraege'][key]
        base.atomic_json(self.path, data)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        base.atomic_json(self.path, self.data)


def selftest():
    import tempfile
    pages = ['MUSTER VERSICHERUNG\nVersicherungsschein Nr. 12\nMuster AG\n' + 'Text ' * 200, 'Seite 2']
    h = preanalysis(pages, vehicles=['Korvi 4KT'])
    assert h['ueberschrift'] == 'MUSTER VERSICHERUNG' and 'versicherungsschein' in h['dokumenttyp_hinweise'] and h['seite1_genuegt']
    opts = [{'id': '1', 'value': '2026-12-31', 'precision': 'day', 'page': 1, 'context': 'zahlbar bis 31.12.2026'},
            {'id': '2', 'value': '2026-12-01', 'precision': 'day', 'page': 1, 'context': 'Rechnungsdatum 01.12.2026'},
            {'id': '3', 'value': '2026-12-01', 'precision': 'day', 'page': 1, 'context': 'Rechnungsdatum 01.12.2026 (Kopie)'}]
    kept, dropped = prioritize_dates(opts)
    assert [o['value'] for o in kept] == ['2026-12-01', '2026-12-31'] and dropped == 0 and kept[0]['id'] == '1'
    big = [{'value': f'2025-{m:02d}-{d:02d}', 'precision': 'day', 'page': 3, 'context': 'Position'} for m in range(1, 13) for d in (1, 15, 28)]
    big.append({'value': '2026-01-05', 'precision': 'day', 'page': 1, 'context': 'Datum 05.01.2026'})
    kept, dropped = prioritize_dates(big)
    assert kept[0]['value'] == '2026-01-05' and len(kept) == 35 and dropped == 2
    config = {'shared_auto_aliases': {'Korvi 4KT': 'Korvi-4KT', 'Korvi 4KT Privilege AWD': 'Korvi-4KT'},
              'routes': {'auto_kauf': {'path': ['Autos', '{entity}', 'Kauf'], 'entity': 'text'},
                         'vers_haftpflicht': {'path': ['Versicherungen', 'Haftpflicht', '{entity}'], 'entity': 'provider'}}}
    text = 'Rechnung fuer KORVI 4KT Privilege, Launch-Edition AWD\nKaufpreis'
    assert vehicle_status('Korvi 4KT Privilege Launch Edition AWD', text, config)[:2] == ('FAHRZEUG_UNBEKANNT', 'Korvi-4KT')
    assert vehicle_status('Korvi 4KT Privilege Launch Edition AWD', text, config, mode='automatisch')[:2] == ('OK', 'Korvi-4KT')
    assert vehicle_status('Korvi 4KT', text, config)[:2] == ('OK', 'Korvi-4KT')
    assert vehicle_status('Korvi 7X', text, config)[0] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert vehicle_status('', text, config)[0] == 'FAHRZEUG_NICHT_ERKANNT'
    assert vehicle_status('QX Kolt', 'Service QX Kolt', config)[0] == 'NEU'
    assert literal_in_text(text, 'Korvi 4KT Privilege Launch Edition AWD') == 'KORVI 4KT Privilege, Launch-Edition AWD'
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / 'Programm').mkdir()
        mem = CategoryMemory(tmp)
        mem.record('Muster Versicherung AG', 'Beitragsrechnung', 'vers_haftpflicht', None, 'automatisch')
        assert mem.suggestion('Muster Versicherung AG', 'Beitragsrechnung', config) is None  # erst 1x automatisch
        mem.record('Muster Versicherung AG', 'Beitragsrechnung', 'vers_haftpflicht', None, 'automatisch')
        assert mem.suggestion('Muster Versicherung AG', 'Beitragsrechnung', config)['quelle'] == 'automatisch'
        mem.record('Muster Versicherung AG', 'Beitragsrechnung', 'auto_kauf', 'Korvi 4KT', 'automatisch')
        assert mem.suggestion('Muster Versicherung AG', 'Beitragsrechnung', config) is None  # mehrdeutig
        mem.correct('Muster Versicherung AG', 'Beitragsrechnung', 'auto_kauf', 'Korvi 4KT', 'vers_haftpflicht', None)
        assert mem.suggestion('muster versicherung ag', 'BEITRAGSRECHNUNG', config)['quelle'] == 'manuell'
        mem.save()
        assert CategoryMemory(tmp).suggestion('Muster Versicherung AG', 'Beitragsrechnung', config)
        mem.record('Garage AG', 'Rechnung', 'auto_kauf', 'Korvi 4KT', 'manuell')
        assert mem.suggestion('Garage AG', 'Rechnung', config) is None  # Fahrzeugrouten nie aus dem Gedaechtnis
    print('V4.8.0 Regeln Selbsttest OK.')


if __name__ == '__main__':
    selftest()
