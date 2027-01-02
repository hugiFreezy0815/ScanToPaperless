"""KI-Scan V4.8.0 Dateinamen (AP5, F76-F84). Regelbasiert, ohne KI-Aufruf (AP5.07).

Muster unveraendert: JJJJ-MM-TT_Aussteller_Betreff.pdf (Betreff beginnt mit der Dokumentart).
- Die Dokumentart am Anfang wird nie gekuerzt oder abgewandelt.
- Danach entfallen: Wiederholungen (auch Wortteile der Dokumentart, z.B. "Veranlagung" nach
  "Veranlagungsverfuegung"), der Ausstellername, Fuellwoerter, Anreden mit Namen, Begriffe wie
  "Steuerperiode" direkt vor einer Jahreszahl, abgebrochene Wortreste am Ende.
- K11: Laenge gilt fuer den GANZEN Dateinamen inkl. '.pdf' (ohne Kollisionsnummer _002): Ziel 60 Zeichen
  (dateiname_ziellaenge), regulaere Obergrenze 80 (dateiname_obergrenze).
  Stufe 1 (immer): Kurzname aus dem Kurznamensregister (nur Dateiname) bzw. Rechtsform entfernen
  (rechtsform_entfernen), Fuellwoerter, Wiederholungen, Anreden.
  Stufe 2 (ueber dem Ziel): inhaltsarme Woerter (z.B. "Dokument", "Mitteilung").
  Stufe 3 (nur ueber der Obergrenze): weitere Betreffwoerter nach fester Rangfolge, von hinten: zuerst
  kleingeschriebene Woerter, dann Grossgeschriebene ohne Substantivendung, dann Substantive. Datum, Absender,
  Dokumentart, Jahre, Monate, Woerter mit Ziffern (Nummern) und das Fahrzeug bleiben immer.
  K12: fahrzeug_im_dateinamen = 'basismodell' (Standard): im Dateinamen nur Marke + Basismodell (z.B. Korvi-4KT),
  die Ausstattungsvariante entfaellt; 'vollstaendig': ganze Bezeichnung wie K11. XMP, Pruefung, Fahrzeugregister und
  Analyse behalten immer die vollstaendige Bezeichnung.
  Reicht das nicht, bleibt der Name laenger (ueber_obergrenze). Nie wird ein Wort abgeschnitten.
  Reicht der Windows-Pfad dennoch nicht: Pruefung (PFAD_ZU_LANG).
- Abkuerzungsregister: eingebaut, standardmaessig aus und leer (Entscheid Auftraggeber).
- Vollstaendiger Absender, Dokumentart und Betreff bleiben in den XMP-Metadaten (F81).
"""
import datetime as dt
import json
import re
import unicodedata
from pathlib import Path
import ki_scan_base as base
import name_template
from analysis_basics import norm

ABBREV_FILE = 'abkuerzungen_v480.json'
FILLERS = {'fuer', 'fur', 'und', 'zum', 'zur', 'der', 'die', 'das', 'des', 'dem', 'den', 'von', 'vom', 'mit', 'im', 'in', 'an', 'am',
           'auf', 'betreffend', 'betr', 'bezueglich', 'bzgl', 'ihre', 'ihr', 'ihren', 'unser', 'unsere', 'sowie', 'ueber', 'uber',
           'de', 'la', 'le', 'les', 'du', 'pour', 'et', 'of', 'the', 'and', 'for', 'per', 'il', 'di', 'e'}
SALUTATIONS = {'herr', 'frau', 'herrn', 'familie', 'monsieur', 'madame', 'signor', 'signora', 'mr', 'mrs', 'ms'}
BEFORE_YEAR = {'steuerperiode', 'steuerjahr', 'periode', 'jahr', 'geschaeftsjahr', 'abrechnungsjahr'}
NOUN_ENDINGS = ('ung', 'vertrag', 'schein', 'bescheid', 'heit', 'keit', 'schaft', 'nis', 'tion', 'ment', 'rechnung', 'police',
                'auszug', 'abrechnung', 'bericht', 'mahnung', 'offerte', 'beleg', 'quittung', 'antrag', 'schreiben')
LOW_INFO = {'dokument', 'dokumente', 'schreiben', 'mitteilung', 'information', 'informationen', 'unterlagen', 'angaben',
            'details', 'detail', 'uebersicht', 'allgemein', 'allgemeine', 'diverse', 'betreffend', 'hinweis', 'hinweise',
            'anschreiben', 'begleitschreiben', 'zustellung', 'versand', 'kopie', 'betreff', 'betrifft', 'bezug'}
SHORT_FILE = 'kurznamen_v480.json'
MONTHS = {'januar', 'februar', 'maerz', 'marz', 'april', 'mai', 'juni', 'juli', 'august', 'september', 'oktober', 'november',
          'dezember', 'janvier', 'fevrier', 'mars', 'avril', 'juin', 'juillet', 'aout', 'septembre', 'octobre', 'novembre',
          'decembre', 'gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre', 'ottobre',
          'dicembre'}
# Rechtsformen (gefaltete Wortfolgen am Namensende); '&' und Punkte sind keine Woerter
LEGAL_FORMS = sorted([('ag',), ('gmbh',), ('sa',), ('sarl',), ('s', 'a'), ('s', 'a', 'r', 'l'), ('sagl',), ('kg',), ('ohg',),
                      ('gmbh', 'co', 'kg'), ('ag', 'co', 'kg'), ('gmbh', 'und', 'co', 'kg'), ('ag', 'und', 'co', 'kg'), ('kgaa',),
                      ('se',), ('ltd',), ('inc',), ('llc',), ('plc',), ('bv',), ('nv',), ('spa',), ('srl',), ('ug',),
                      ('e', 'v'), ('ev',), ('gbr',), ('aktiengesellschaft',)], key=len, reverse=True)
TOLERANCE = 5


def clean(s, limit):
    """File name part: ASCII letters and digits joined by hyphens, at most `limit` characters."""
    s = s.translate(str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'Ä': 'Ae', 'Ö': 'Oe', 'Ü': 'Ue', 'ß': 'ss', 'ẞ': 'SS', '&': ' und '}))
    s = unicodedata.normalize('NFKD', s)
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r'[^A-Za-z0-9]+', '-', s).strip('-')[:limit].rstrip('-')
    if not s:
        raise ValueError('Empty filename field')
    return s


def date_value(a):
    """Document date as stored in XMP: YYYY-MM-DD, YYYY-MM, YYYY or empty, depending on the known precision."""
    d = a.get('datum', '0000-00-00')
    precision = a.get('precision', 'unknown')
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', d):
        raise ValueError('Invalid date prefix')
    y, m, day = map(int, d.split('-'))
    if precision == 'unknown' and d == '0000-00-00':
        return ''
    if precision == 'year' and y and m == day == 0:
        return d[:4]
    if precision == 'month' and y and 1 <= m <= 12 and day == 0:
        return d[:7]
    if precision == 'day':
        return dt.date(y, m, day).isoformat()
    raise ValueError('Date precision mismatch')


# File name: date (YYYY-MM-DD; YYYY-MM or YYYY if the document gives no more), sender, document type with subject.
STEM_RE = re.compile(r'([0-9]{4}(?:-[0-9]{2}){0,2})_[A-Za-z0-9\-]+_[A-Za-z0-9\-]+')


def partial_dates(root):
    """True if a name shows only the known part of a date: 2026-03 instead of 2026-03-00 (D-02)."""
    import document_types       # uses this module
    return bool(root) and document_types.in_use(root)


def date_prefix(a, root):
    """The date at the start of a file name: `name_date`, if this name starts with the period, or the document date.
    A document whose date the user left open keeps the zeros."""
    return a.get('name_date') or partial_dates(root) and date_value(a) or a['datum']


def name_date(name):
    """The date at the start of a file name as YYYY-MM-DD, with zeros for unknown parts; '' if there is none."""
    found = re.match(r'([0-9]{4}(?:-[0-9]{2}){0,2})_', name)
    return (found[1] + '-00-00')[:10] if found else ''


def date_status(precision, root):
    """Status of a date entered by the user: a month or a year is only complete if names can show it."""
    complete = precision == 'day' or precision != 'unknown' and partial_dates(root)
    return 'DATE_VALID' if complete else 'DATE_PENDING'


def title(a):
    """Document type and subject; the type is not repeated when the subject already contains it."""
    kind = a['dokumentart'].strip()
    subject = a['betreff'].strip()
    if not kind or not subject:
        raise ValueError('Missing identity')
    return subject if norm(kind) in norm(subject) else kind + ' - ' + subject


def fold(s):
    s = (s or '').translate(str.maketrans({'ä': 'ae', 'ö': 'oe', 'ü': 'ue', 'Ä': 'Ae', 'Ö': 'Oe', 'Ü': 'Ue', 'ß': 'ss'}))
    s = unicodedata.normalize('NFKD', s)
    return ''.join(c for c in s if not unicodedata.combining(c)).casefold()


def words(s):
    return [w for w in re.split(r'[^0-9A-Za-zÀ-ÿĀ-žß]+', s or '') if w]


def load_abbreviations(root):
    p = Path(root) / 'Programm' / ABBREV_FILE
    try:
        data = json.loads(p.read_text(encoding='utf-8-sig'))
        return {str(k): str(v) for k, v in data.get('eintraege', {}).items() if data.get('freigegeben', {}).get(k)}
    except (OSError, ValueError, AttributeError):
        return {}


# ---------------------------------------------------------------- K23 (F17/F18/F20): einheitliches Profil Lohnabrechnung
PROFILE_FILE = 'namensprofile_v480.json'   # eigene Datei: aeltere Versionen ignorieren sie (Rueckstellung bleibt moeglich)
PAYROLL_TYPES = {'lohnabrechnung', 'gehaltsabrechnung', 'salaerabrechnung', 'salarabrechnung', 'lohnzettel'}
MONTH_NAMES = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November',
               'Dezember')
MONTH_NUMBERS = {**{m.lower(): n for n, m in enumerate(MONTH_NAMES, 1)}, 'maerz': 3, 'marz': 3, 'jänner': 1}
_M = '(' + '|'.join(sorted(MONTH_NUMBERS, key=len, reverse=True)) + ')'
_Y = r'(20\d\d)'
_HEAD = r'(?:lohnabrechnung|gehaltsabrechnung|sal(?:ä|ae|a)rabrechnung|lohnzettel|lohn|gehalt|sal(?:ä|ae|a)r)'
_LABEL = r'(?:abrechnungsmonat|abrechnungsperiode|abrechnungszeitraum|lohnperiode|lohnmonat|periode|zeitraum|monat)'
_NOT_PERIOD = ('korrektur', 'nachzahlung', 'rueckrechnung', 'rückrechnung', 'vormonat', 'vorperiode')


def load_profiles(root):
    """Eingeschaltete Namensprofile. Fehlt oder defekt: keines (bisheriges Verhalten)."""
    try:
        data = json.loads((Path(root) / 'Programm' / PROFILE_FILE).read_text(encoding='utf-8-sig'))
        return {'lohnabrechnung': data.get('lohnabrechnung') is True}
    except (OSError, ValueError, AttributeError):
        return {'lohnabrechnung': False}


def document_periods(pages, types=()):
    """Alle ausdruecklich genannten Abrechnungsmonate (Jahr, Monat) der ersten beiden Seiten. Ein Ausstellungs- oder
    Zahlungsdatum zaehlt nie; Zeilen zu Korrekturen und Vormonaten werden uebergangen. `types`: Dokumentarten, nach denen
    der Monat unmittelbar folgen darf ('Kontoauszug Maerz 2026'); ohne Angabe die Lohnabrechnung."""
    heads = [re.escape(' '.join(t.lower().split())) for t in types]
    if not types or any(fold(t) in PAYROLL_TYPES for t in types):
        heads.append(_HEAD)
    head = r'\b(?:' + '|'.join(heads) + ')'
    found = set()
    for page in pages[:2]:
        for line in page.splitlines():
            low = ' '.join(line.lower().split())
            if not low or any(w in low for w in _NOT_PERIOD):
                continue
            for m in re.finditer(head + r'\b\s*(?:für |fuer |per |vom |- |– |: )?' + _M + r'\s+' + _Y + r'\b', low):
                found.add((int(m.group(2)), MONTH_NUMBERS[m.group(1)]))
            for m in re.finditer(r'\b' + _LABEL + r'\b\s*:?\s*' + _M + r'\s+' + _Y + r'\b', low):
                found.add((int(m.group(2)), MONTH_NUMBERS[m.group(1)]))
            for m in re.finditer(r'\b' + _LABEL + r'\b\s*:?\s*(0?[1-9]|1[0-2])\s*[./]\s*' + _Y + r'\b', low):
                found.add((int(m.group(2)), int(m.group(1))))
            for m in re.finditer(r'\b' + _LABEL + r'\b\s*:?\s*(?:vom )?0?1\.\s*(0?[1-9]|1[0-2])\.\s*' + _Y
                                 + r'?\s*(?:-|–|bis)\s*(?:28|29|30|31)\.\s*(0?[1-9]|1[0-2])\.\s*' + _Y + r'\b', low):
                if int(m.group(1)) == int(m.group(3)) and (not m.group(2) or m.group(2) == m.group(4)):
                    found.add((int(m.group(4)), int(m.group(1))))
    return sorted(found)


def reversed_period(pages):
    """A stated period that ends before it starts ('Zeitraum 31.03.2026 - 01.03.2026'), or ''."""
    day = r'(\d{1,2})\.\s*(?:(\d{1,2})\.|' + _M + r')\s*(20\d\d|\d\d)'
    for page in pages[:2]:
        for m in re.finditer(r'\b' + _LABEL + r'\b\s*:?\s*(?:vom )?(' + day + r'\s*(?:-|–|bis(?: zum)?)\s*' + day + r')\b', page.lower()):
            start, end = ((int(y) % 100, int(month or MONTH_NUMBERS[name]), int(d))
                          for d, month, name, y in (m.groups()[1:5], m.groups()[5:9]))
            if start > end:
                return ' '.join(m.group(1).split())
    return ''


def payroll_profile(doctype, pages):
    """None = Profil nicht zustaendig; sonst {'status': 'angewendet'|'ohne_periode'|'widerspruch', ...}."""
    if fold(doctype) not in PAYROLL_TYPES:
        return None
    periods = document_periods(pages)
    if not periods:
        return {'status': 'ohne_periode'}           # nichts erfinden: Betreff bleibt wie erkannt
    if len(periods) > 1:
        return {'status': 'widerspruch', 'perioden': [f'{MONTH_NAMES[m - 1]} {y}' for y, m in periods]}
    year, month = periods[0]
    return {'status': 'angewendet', 'periode': f'{year:04d}-{month:02d}',
            'betreff': f'{doctype} {MONTH_NAMES[month - 1]} {year}'}


def load_short_names(root):
    """K11: Kurznamensregister (nur Dateiname). {gefalteter voller Absender: Kurzname}. Fehlt/defekt -> leer."""
    if not root:
        return {}
    try:
        data = json.loads((Path(root) / 'Programm' / SHORT_FILE).read_text(encoding='utf-8-sig'))
        return {fold(' '.join(words(k))): str(v) for k, v in (data.get('eintraege') or {}).items() if str(v).strip()}
    except (OSError, ValueError, AttributeError):
        return {}


def validate_short_names(entries):
    """K11: Eintraege {voller Absender: Kurzname} pruefen. Gibt Fehlerliste zurueck (leer = gueltig)."""
    errors, seen = [], {}
    if not isinstance(entries, dict):
        return ['eintraege muss ein Objekt sein']
    for full, short in entries.items():
        if not isinstance(full, str) or not isinstance(short, str) or not full.strip():
            errors.append('Eintrag ungueltig')
            continue
        try:
            c = clean(short, 10_000)
        except ValueError:
            errors.append(f'Kurzname leer: {full}')
            continue
        if len(c) < 2 or len(c) > 40:
            errors.append(f'Kurzname 2-40 Zeichen: {full}')
        key = c.casefold()
        if key in seen and seen[key] != fold(' '.join(words(full))):
            errors.append(f'Kurzname doppelt vergeben: {c}')
        seen[key] = fold(' '.join(words(full)))
    return errors


def without_legal_form(sender):
    """K11: Rechtsform am Namensende entfernen (mehrfach, z.B. 'GmbH & Co. KG'). Bleibt danach weniger als ein Wort
    mit 3 Zeichen uebrig, bleibt der Name unveraendert."""
    ws = words(sender)
    changed = True
    while changed and ws:
        changed = False
        fw = [fold(w) for w in ws]
        for form in LEGAL_FORMS:
            n = len(form)
            if len(fw) > n and tuple(fw[-n:]) == form:
                ws, changed = ws[:-n], True
                break
    if not ws or not any(len(w) >= 3 for w in ws) or ws == words(sender):
        return sender, False
    return ' '.join(ws), True


def sender_for_name(sender, settings=None, root=None, short_names=None):
    """K11: Absenderteil des Dateinamens. Kurzname (Register) vor Rechtsform-Entfernung. Gibt (teil, art) zurueck,
    art: 'kurzname' | 'rechtsform' | 'voll'."""
    settings = settings or {}
    table = load_short_names(root) if short_names is None else short_names
    short = table.get(fold(' '.join(words(sender))))
    if not short:   # K12: Eintrag auch ohne Rechtsform ('Garage von Moos' fuer 'Garage von Moos AG')
        short = table.get(fold(' '.join(words(without_legal_form(sender)[0]))))
    if short:
        return sender_part(short), 'kurzname'
    if settings.get('rechtsform_entfernen', True):
        name, cut = without_legal_form(sender)
        if cut:
            return sender_part(name), 'rechtsform'
    return sender_part(sender), 'voll'


ADJ_ENDINGS = ('liche', 'lichen', 'licher', 'ische', 'ischen', 'ischer', 'ige', 'igen', 'iger', 'ale', 'alen', 'aler', 'ive',
               'iven', 'kte', 'kten', 'ierte', 'ierten', 'ate', 'aten', 'ante', 'anten', 'ente', 'enten', 'bare', 'baren')


def vehicle_name_parts(full, base, mode='basismodell'):
    """K12: (geschuetzt, entfallend) fuer den Dateinamen aus voller Bezeichnung und Basisbezeichnung (Marke + Basismodell,
    z.B. Fahrzeugordner 'Korvi-4KT'). 'basismodell': Variantenwoerter entfallen, nur wenn die Basis vollstaendig in der
    vollen Bezeichnung enthalten und kuerzer ist; sonst (oder 'vollstaendig') bleibt alles geschuetzt."""
    fw = [fold(w) for w in words(full or '')]
    bw = [fold(w) for w in words(base or '')]
    keep = tuple(x for x in (full, base) if x)
    if mode != 'basismodell' or not fw or not bw or not set(bw) <= set(fw) or len(set(bw)) >= len(set(fw)):
        return keep, frozenset()
    return (base,), frozenset(w for w in fw if w not in set(bw))


TAX_ENDINGS = ('steuer', 'steuern', 'steuerabgabe', 'impot', 'impots', 'imposta', 'imposte')


def is_tax_word(w):
    """K15 (B02): Steuerart (Bundessteuer, Staats- und Gemeindesteuern, Kirchensteuer, Mehrwertsteuer ...)."""
    f = fold(w)
    return len(f) > 4 and f.endswith(TAX_ENDINGS) or f in ('mwst', 'dbst', 'vat')


def _rank(w, protect, weak=frozenset()):
    """K11: Rangfolge fuer Stufe 3 (None = geschuetzt). Kleinster Schluessel wird zuerst entfernt:
    1 kleingeschriebene Woerter, 2 grossgeschriebene Adjektive (Endung), 3 uebrige Woerter,
    K15 (B02): 4 Steuerart - entfaellt erst, wenn alles andere nicht reicht (Steuerjahr ist als Zahl geschuetzt)."""
    f = fold(w)
    if any(c.isdigit() for c in w) or f in MONTHS or f in protect:
        return None
    if is_tax_word(w):
        return 4
    if w[:1].islower():
        return 1
    if f in weak or (not w.isupper() and f.endswith(ADJ_ENDINGS) and not f.endswith(NOUN_ENDINGS)):
        return 2   # Adjektiv oder Ergaenzungsstrich-Wort ('Staats-' in 'Staats- und Gemeindesteuern')
    return 3


def _without_kind_head(w, kind_words):
    """K10: (Wort, gefaltet) ohne die vorne stehende Dokumentart als Grundwort am Ende eines Betreffworts
    ('Rechnung' + 'Neufahrzeugrechnung' -> 'Neufahrzeug'). Nur eindeutige Zerlegungen: Grundwort mind. 5 Buchstaben,
    Bestimmungswort mind. 5 Buchstaben, ohne Ziffern; Fugen-s nur nach eindeutigen Endungen (-ungs, -heits, -keits,
    -schafts, -tions). Alles andere bleibt unveraendert (z.B. 'Monatsrechnung', 'Teilrechnung', 'Jahresrechnung')."""
    f = fold(w)
    if any(c.isdigit() for c in w):
        return w, f
    for kw in kind_words:
        k = fold(kw)
        if len(k) < 5 or f == k or not f.endswith(k) or fold(w[-len(kw):]) != k:
            continue
        head = w[:-len(kw)].rstrip('-')
        if head[-1:] in ('s', 'S'):
            if not fold(head).endswith(('ungs', 'heits', 'keits', 'schafts', 'tions')):
                return w, f
            head = head[:-1]  # Fugen-s: Versicherungs|police -> Versicherung
        if len(head) < 5 or not head.isalpha():
            return w, f
        head = head[0].upper() + head[1:]
        return head, fold(head)
    return w, f


def subject_part(kind, subject, sender='', target=60, budget=90, abbreviations=None, upper=None, protect=(), extra_sender='',
                 drop=frozenset()):
    """Gibt (betreffteil_ohne_bindestriche_als_liste, info) zurueck. info: gekuerzt, pfadbedingt, laenge_voll."""
    kind_words = words(kind)
    if not kind_words:
        raise ValueError('Missing identity')
    rest = words(subject)
    # Dokumentart am Anfang des Betreffs nicht doppelt fuehren
    k = 0
    while k < len(rest) and k < len(kind_words) and fold(rest[k]) == fold(kind_words[k]):
        k += 1
    rest = rest[k:] if k == len(kind_words) else rest
    sender_words = {fold(w) for w in words(sender) + words(extra_sender) if len(w) >= 4}
    kept, info = [], {'gekuerzt': False, 'pfadbedingt': False}
    seen = [fold(w) for w in kind_words]
    skip_names = 0
    for i, w in enumerate(rest):
        f = fold(w)
        nxt = rest[i + 1] if i + 1 < len(rest) else ''
        if skip_names and w[:1].isupper() and not any(c.isdigit() for c in w) and not f.endswith(NOUN_ENDINGS) and len(w) <= 14:
            skip_names -= 1
            continue
        skip_names = 0
        if f in SALUTATIONS:
            skip_names = 2
            continue
        if f in FILLERS or f in sender_words:
            continue
        if f in BEFORE_YEAR and re.fullmatch(r'(19|20)\d{2}', nxt):
            continue
        if f in seen or (len(f) >= 5 and not any(c.isdigit() for c in f) and any(f in s and f != s for s in seen)):
            continue
        # K10 (Befund 3): Kompositum mit der Dokumentart als Grundwort ('Rechnung' + 'Neufahrzeugrechnung') wiederholt die
        # Dokumentart. Das Grundwort entfaellt, der unterscheidende Teil bleibt ('Neufahrzeug'); nur eindeutige Zerlegungen.
        w, f = _without_kind_head(w, kind_words)
        if not w or f in seen or f in sender_words:
            continue
        kept.append(w)
        seen.append(f)
    while kept and len(kept[-1]) <= 2 and not any(c.isdigit() for c in kept[-1]):
        kept.pop()  # abgebrochener Wortrest ("...-Ae")
    info['fahrzeug_variante_entfernt'] = 0
    if drop:   # K12: Ausstattungsvariante nicht im Dateinamen (fahrzeug_im_dateinamen = basismodell)
        before = len(kept)
        kept = [w for w in kept if fold(w) not in drop]
        info['fahrzeug_variante_entfernt'] = before - len(kept)
        info['gekuerzt'] = info['gekuerzt'] or before != len(kept)
    if abbreviations:
        table = {fold(a): b for a, b in abbreviations.items()}
        kept = [table.get(fold(w), w) for w in kept]
    full = kind_words + kept
    info['laenge_voll'] = len(clean(' '.join(full), 10_000))
    # K11: mit `upper` (Gesamtlaenge) gilt das Ziel exakt; ohne `upper` wie bisher Betreffziel mit Toleranz
    limit = min(budget, target if upper is not None else target + TOLERANCE)

    def length(ws):
        return len(clean(' '.join(ws), 10_000))
    # R12: zur Laengenkuerzung entfallen nur inhaltsarme Woerter, nie unterscheidende Angaben
    while length(kind_words + kept) > limit and any(fold(w) in LOW_INFO for w in kept):
        idx = max(i for i, w in enumerate(kept) if fold(w) in LOW_INFO)
        kept.pop(idx)
        info['gekuerzt'] = True
    info['woerter_entfernt'] = 0
    if upper is not None:
        # K11 Stufe 3: nur ueber der Obergrenze; Kern (Dokumentart, Jahre, Monate, Nummern, Fahrzeug) bleibt immer
        prot = {fold(w) for p in protect for w in words(p)}
        # Ergaenzungsstrich ('Staats- und Gemeindesteuern'): Bruchstueck darf nicht allein stehen bleiben
        weak = {fold(m.group(1)) for m in re.finditer(r'([^\W\d_]+)-\s+(?:und|oder|bzw|sowie|u)\b', subject or '')}
        while length(kind_words + kept) > min(upper, budget):
            ranks = [_rank(w, prot, weak) for w in kept]
            cand = [(r, i) for i, r in enumerate(ranks) if r is not None]
            if not cand:
                break
            lim = min(upper, budget)

            def unit(i):
                # Ein Substantiv entfaellt mit den unmittelbar davorstehenden Adjektiven ('Direkte Bundessteuer')
                j = i
                while ranks[i] in (3, 4) and j > 0 and ranks[j - 1] == 2:
                    j -= 1
                return j, i + 1
            # Genuegt ein einzelnes Wort (ohne Beiwoerter): das mit der niedrigsten Stufe, dann das kuerzeste.
            enough = [(r, len(kept[i]), -i) for r, i in cand if unit(i) == (i, i + 1)
                      and length(kind_words + kept[:i] + kept[i + 1:]) <= lim]
            low = min(r for r, _ in cand)
            # Sonst Stufen strikt der Reihe nach, innerhalb der Stufe das hinterste Wort (vorne steht meist das Wichtigere)
            i = -min(enough)[2] if enough else max(i for r, i in cand if r == low)
            a_, b_ = unit(i)
            del kept[a_:b_]
            info['gekuerzt'] = True
            info['woerter_entfernt'] += b_ - a_
        info['ueber_obergrenze'] = length(kind_words + kept) > upper
    info['ueber_ziel'] = length(kind_words + kept) > limit
    if length(kind_words + kept) > budget:
        raise ValueError('Path budget exceeded')  # lieber Pruefung (PFAD_ZU_LANG) als Informationsverlust
    return kind_words + kept, info


def sender_part(sender, limit=65):
    """Ausstellername ganzwortig auf hoechstens `limit` Zeichen (AP5.04). K11: nie ein Wort abschneiden; ist schon das
    erste Wort laenger als das Limit, bleibt es ganz."""
    name = clean(sender, 10_000)
    if len(name) <= limit:
        return name
    head = name[:limit + 1]
    if '-' not in head:
        return name.split('-', 1)[0]
    return head.rsplit('-', 1)[0]


def stem_for(a, folder, settings=None, root=None, protect=(), short_names=None, vehicle=None):
    """Dateiname ohne .pdf. Gibt (stem, info) zurueck. K11: Ziel- und Obergrenze fuer den ganzen Namen inkl. '.pdf';
    `protect`: Bezeichnungen, deren Woerter nie entfallen (z.B. Fahrzeug)."""
    settings = settings or {}
    date_value(a)
    target = int(settings.get('dateiname_ziellaenge', 60))
    upper = max(target, int(settings.get('dateiname_obergrenze', 80)))
    sender, how = sender_for_name(a['absender'], settings, root, short_names)
    prefix = date_prefix(a, root) + '_' + sender + '_'
    template = name_template.load(root)
    added = name_template.fixed_length(template)
    fixed = len(prefix) + added + len('.pdf')
    # Harte Grenze bleibt der Windows-Pfad (inkl. Reserve fuer _002 und .pdf)
    budget = name_template.path_limit(root) - len(str(folder)) - 1 - len(prefix) - added - 9
    if budget < 15:
        raise ValueError('Path budget exceeded')
    abbreviations = load_abbreviations(root) if settings.get('abkuerzungen') and root else None
    drop = frozenset()
    if vehicle:   # K12: (volle Bezeichnung, Basisbezeichnung)
        keep, drop = vehicle_name_parts(vehicle[0], vehicle[1], settings.get('fahrzeug_im_dateinamen', 'basismodell'))
        protect = tuple(protect) + keep
    parts, info = subject_part(a['dokumentart'], a['betreff'], a['absender'], target - fixed, budget, abbreviations,
                               upper=upper - fixed, protect=protect, extra_sender=sender.replace('-', ' '), drop=drop)
    info['pfadbedingt'] = budget < upper - fixed
    kind = len(words(a['dokumentart']))
    subject = clean(' '.join(name_template.arrange(template, parts[:kind], parts[kind:])), 10_000)
    info['betreff_laenge'] = len(subject)
    info['absender_art'] = how
    info['dateiname_laenge'] = len(prefix) + len(subject) + len('.pdf')
    info['ziel'], info['obergrenze'] = target, upper
    return prefix + subject, info


def free_name(folder, stem, own=None):
    """K15 (B02): Name, unter dem die Datei tatsaechlich abgelegt wuerde (Kollisionsnummer _002, _003 ... wie beim
    Veroeffentlichen). `own`: eigene Datei zaehlt nicht als Kollision."""
    folder = Path(folder)
    for i in range(1, 10000):
        name = stem + ('' if i == 1 else f'_{i:03d}') + '.pdf'
        p = folder / name
        if not p.exists() or (own is not None and p.resolve() == Path(own).resolve()):
            return name
    raise ValueError('No free filename')


def exceptions(info):
    """K15 (B02): Ausnahmen der Namensbildung als kurze deutsche Hinweise (fuer Vorschauen)."""
    out = []
    if info.get('ueber_obergrenze'):
        out.append(f"ueber Obergrenze ({info.get('dateiname_laenge')} > {info.get('obergrenze')})")
    elif info.get('dateiname_laenge', 0) > info.get('ziel', 10 ** 6):
        out.append(f"ueber Ziel ({info.get('dateiname_laenge')} > {info.get('ziel')})")
    if info.get('pfadbedingt'):
        out.append('Pfadlaenge begrenzt')
    if info.get('woerter_entfernt'):
        out.append(f"{info['woerter_entfernt']} Wort/Woerter entfallen")
    if info.get('absender_art') == 'kurzname':
        out.append('Kurzname')
    return out


def find_duplicate(folder, part_id, ns=base.NS):
    """AP5.10: Bereits abgelegtes identisches Dokument (gleiche Teilkennung im XMP: Original + Seitenbereich)."""
    import pymupdf
    import xml.etree.ElementTree as ET
    folder = Path(folder)
    if not folder.is_dir() or not part_id:
        return None
    for p in folder.glob('*.pdf'):
        try:
            with pymupdf.open(p) as doc:
                xml = doc.get_xml_metadata()
            if xml and ET.fromstring(xml).findtext(f'.//{{{ns}}}sourcePartId') == part_id:
                return p
        except Exception:
            continue
    return None


def selftest():
    import tempfile
    folder = Path('H:/KI-Scan/01_Fertig/Finanzen/Steuern/Stadt-Ruebendorf')

    def name(kind, subject, sender='Stadt Rübendorf', settings=None, root=None, protect=(), f=folder, datum='2026-06-25',
             short_names=None, vehicle=None):
        return stem_for({'datum': datum, 'precision': 'day', 'absender': sender, 'dokumentart': kind, 'betreff': subject},
                        f, settings, root, protect, short_names, vehicle)

    def no_cut(stem, *sources):   # K11: jedes Wort des Namens ist ein ganzes Wort der Quelle
        src = {fold(w) for x in sources for w in words(clean(x, 10_000).replace('-', ' '))}
        return all(fold(w) in src for w in stem.split('_', 2)[2].split('-') + stem.split('_', 2)[1].split('-'))

    # 1. Gesamtlaenge inkl. '.pdf': unter dem Ziel nichts entfernt; zwischen Ziel und Obergrenze nur Ueberfluessiges
    cases = [('Veranlagungsverfügung', 'Veranlagungsverfügung Direkte Bundessteuer Veranlagung Steuerperiode 2025',
              'Veranlagungsverfuegung-Direkte-Bundessteuer-2025', 0),
             ('Nachtrag', 'Nachtrag zum Versicherungsschein Ae', 'Nachtrag-Versicherungsschein', 0),
             ('Rechnung', 'Rechnung für Herrn Max Muster Hausratversicherung 2026', 'Rechnung-Hausratversicherung-2026', 0),
             ('Schreiben', 'Schreiben an Frau Meier Kündigung Mietvertrag', 'Schreiben-Kuendigung-Mietvertrag', 0),
             ('Rechnung', 'Rechnung Dokument Hausratversicherung Unterlagen 2026', 'Rechnung-Hausratversicherung-2026', 0)]
    for kind, subject, want, removed in cases:
        stem, info = name(kind, subject)
        assert stem.split('_', 2)[2] == want and info['woerter_entfernt'] == removed, (stem, info)
        assert info['dateiname_laenge'] == len(stem) + 4 <= 80 and no_cut(stem, kind, subject, 'Stadt Rübendorf'), stem
    # 2. Ueber 80: Rangfolge (klein, Adjektiv, von hinten; ein einzelnes passendes Wort zuerst); Kern bleibt
    over = [('Veranlagungsverfügung', 'Beiblatt Direkte Bundessteuer Veranlagung Direkte Bundessteuer 2025', 'Stadt Rübendorf',
             'Veranlagungsverfuegung-Direkte-Bundessteuer-2025'),
            ('Police', 'Police Hausrat Haftpflicht Privat Bauherren Gebaeude Wasser Glas Diebstahl auswaerts',
             'Mobiliar Versicherungsgesellschaft AG', 'Police-Hausrat-Haftpflicht'),
            ('Beilage', 'Beilage zur Steuererklaerung Wertschriftenverzeichnis Liegenschaften Unterhalt 2025',
             'Kantonales Steueramt Zürich', 'Beilage-Steuererklaerung-2025'),
            ('Steuerrechnung', 'Steuerrechnung Staats- und Gemeindesteuern Kirchensteuer Personalsteuer provisorisch 2025',
             'Stadt Rübendorf', 'Steuerrechnung-Kirchensteuer-Personalsteuer-2025'),
            ('Nachtrag', 'Nachtrag 2 zur Police Motorfahrzeug Teilkasko Vollkasko Parkschaden', 'AXA Versicherungen AG',
             'Nachtrag-2-Motorfahrzeug-Teilkasko-Vollkasko')]
    for kind, subject, sender, want in over:
        stem, info = name(kind, subject, sender)
        assert stem.split('_', 2)[2] == want and len(stem) + 4 <= 80 and info['gekuerzt'], (stem, info)
        assert not info['ueber_obergrenze'] and no_cut(stem, kind, subject, sender), stem
    # Fahrzeug, Jahre, Monate, Nummern bleiben; Dokumentart unveraendert und vorne
    korvi = 'Korvi 4KT Privilege Launch Edition AWD'
    stem, info = name('Rechnung', 'Neufahrzeugrechnung ' + korvi + ' Ueberfuehrung Zulassung', 'Korvi Switzerland AG',
                      protect=[korvi], datum='2026-11-30')
    assert stem == '2026-11-30_Korvi-Switzerland_Rechnung-4KT-Privilege-Launch-Edition-AWD', stem
    stem, info = name('Rechnung', 'Rechnung Dezember 2026 Mobile Abo Roaming Ausland Kundennummer 2079525 Vertrag', 'Swisscom (Schweiz) AG')
    assert all(w in stem.split('-') for w in ('Dezember', '2026', '2079525')) and len(stem) + 4 <= 80, stem
    # Kern allein ueber 80: Name bleibt laenger (Hinweis), nichts Geschuetztes entfaellt, kein Wort abgeschnitten
    stem, info = name('Steuerausscheidungsbescheid', 'Steuerausscheidungsbescheid 2025 2026 Nr 123456789 Januar Februar Maerz April',
                      'Kantonales Steueramt Zürich')
    assert info['ueber_obergrenze'] and all(w in stem for w in ('2025', '2026', '123456789', 'Januar', 'April')), stem
    assert no_cut(stem, 'Steuerausscheidungsbescheid 2025 2026 Nr 123456789 Januar Februar Maerz April', 'Kantonales Steueramt Zürich')
    # Dokumentart wird nie gekuerzt (Monatsrechnung bleibt), K10: keine wiederholte Dokumentart im Betreff
    assert name('Monatsrechnung', 'Monatsrechnung Dezember 2026', 'Muster AG')[0] == '2026-06-25_Muster_Monatsrechnung-Dezember-2026'
    for kind, subject, want in [('Rechnung', 'Rechnung Neufahrzeug Neufahrzeugrechnung', 'Rechnung-Neufahrzeug'),
                                ('Police', 'Versicherungspolice Hausrat 2027', 'Police-Versicherung-Hausrat-2027'),
                                ('Mitteilung', 'Steuermitteilung 2025', 'Mitteilung-Steuer-2025'),
                                ('Rechnung', 'Monatsrechnung November 2026', 'Rechnung-Monatsrechnung-November-2026'),
                                ('Rechnung', 'Jahresrechnung 2026', 'Rechnung-Jahresrechnung-2026'),
                                ('Rechnung', 'Teilrechnung 2', 'Rechnung-Teilrechnung-2'),
                                ('Steuerveranlagung Liegenschaften', 'Steuerveranlagung Liegenschaften 2025',
                                 'Steuerveranlagung-Liegenschaften-2025')]:
        assert name(kind, subject, 'Muster AG')[0].split('_', 2)[2] == want, (kind, subject)
    # Ergaenzungsstrich-Bruchstueck ('Staats-') und Adjektiv ohne sein Substantiv ('Direkte') bleiben nie allein stehen
    vv = 'Veranlagungsverfügung Direkte Bundessteuer Staats- und Gemeindesteuern Steuerperiode 2025'
    stem, _ = name('Veranlagungsverfügung', vv, 'Kantonales Steueramt Zürich')
    assert stem.split('_', 2)[2] == 'Veranlagungsverfuegung-2025', stem
    stem, _ = name('Veranlagungsverfügung', vv, 'Kantonales Steueramt Zürich', short_names={'kantonales steueramt zuerich': 'Steueramt ZH'})
    assert stem == '2026-06-25_Steueramt-ZH_Veranlagungsverfuegung-Direkte-Bundessteuer-2025', stem
    stem, _ = name('Steuerausscheidungsbescheid', 'Steuerausscheidung Interkantonale und internationale Steuerausscheidung '
                   'Staats- und Gemeindesteuern Periode 2025', 'Kantonales Steueramt Zürich',
                   short_names={'kantonales steueramt zuerich': 'Steueramt ZH'})
    assert stem.split('_', 2)[2] == 'Steuerausscheidungsbescheid-Gemeindesteuern-2025', stem
    # K12: Fahrzeug im Dateinamen - Standard basismodell (Review K11), Variante nur im XMP; 'vollstaendig' wie K11
    autos = Path('H:/KI-Scan/01_Fertig/Autos/Korvi-4KT/Kauf')
    short = {'garage von moos': 'von Moos'}
    for st_ in ({}, {'dateiname_obergrenze': 60}, {'fahrzeug_im_dateinamen': 'basismodell'}):
        stem, info = name('Rechnung', 'Rechnung ' + korvi, 'Garage von Moos AG', st_, f=autos, datum='2026-11-30',
                          short_names=short, vehicle=(korvi, 'Korvi-4KT'))
        assert stem + '.pdf' == '2026-11-30_von-Moos_Rechnung-Korvi-4KT.pdf' and info['fahrzeug_variante_entfernt'] == 4, stem
    stem, _ = name('Rechnung', 'Rechnung ' + korvi, 'Garage von Moos AG', {'fahrzeug_im_dateinamen': 'vollstaendig'}, f=autos,
                   datum='2026-11-30', short_names=short, vehicle=(korvi, 'Korvi-4KT'))
    assert stem == '2026-11-30_von-Moos_Rechnung-Korvi-4KT-Privilege-Launch-Edition-AWD', stem
    # Basis nicht in der vollen Bezeichnung enthalten oder gleich -> nichts entfernt (sicherer Rueckfall)
    assert vehicle_name_parts(korvi, 'Korvi-7X') == ((korvi, 'Korvi-7X'), frozenset())
    assert vehicle_name_parts('Korvi 4KT', 'Korvi-4KT')[1] == frozenset()
    assert vehicle_name_parts('Mercedes-Benz GLC 300 4MATIC', 'Mercedes-Benz GLC')[1] == {'300', '4matic'}
    # Variantenwoerter nur aus der Fahrzeugbezeichnung, uebriger Betreff bleibt
    stem, _ = name('Rechnung', 'Rechnung Service ' + korvi + ' Winterreifen 2026', 'Garage von Moos AG', f=autos,
                   short_names=short, vehicle=(korvi, 'Korvi-4KT'))
    assert stem.split('_', 2)[2] == 'Rechnung-Service-Korvi-4KT-Winterreifen-2026', stem
    # 3. Rechtsformen (Einstellung), nur am Ende, nie bis auf weniger als ein Wort mit 3 Zeichen
    for sender, want in [('Korvi Switzerland AG', 'Korvi-Switzerland'), ('Swisscom (Schweiz) AG', 'Swisscom-Schweiz'),
                         ('Muster Handels GmbH & Co. KG', 'Muster-Handels'), ('Banque Exemple S.A.', 'Banque-Exemple'),
                         ('Atelier Beispiel Sàrl', 'Atelier-Beispiel'), ('AB AG', 'AB-AG'), ('AG', 'AG'),
                         ('Stadt Rübendorf', 'Stadt-Ruebendorf'), ('AG Cinema Zürich', 'AG-Cinema-Zuerich')]:
        assert sender_for_name(sender, {}, None, {})[0] == want, (sender, sender_for_name(sender, {}, None, {}))
    assert sender_for_name('Korvi Switzerland AG', {'rechtsform_entfernen': False}, None, {}) == ('Korvi-Switzerland-AG', 'voll')
    # 4. Kurznamensregister (Datei), nur Dateiname; ungueltige/doppelte Kurznamen erkannt
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / 'Programm').mkdir()
        (Path(t) / 'Programm' / SHORT_FILE).write_text(json.dumps({'version': 1, 'eintraege': {
            'Kantonales Steueramt Zürich': 'Steueramt ZH', 'Korvi Switzerland AG': 'Korvi'}}), encoding='utf-8')
        stem, info = name('Steuerausscheidungsbescheid', 'Steuerausscheidung Interkantonale und internationale '
                          'Steuerausscheidung Staats- und Gemeindesteuern Periode 2025', 'Kantonales Steueramt Zürich', root=t)
        assert info['absender_art'] == 'kurzname' and stem.startswith('2026-06-25_Steueramt-ZH_Steuerausscheidungsbescheid-'), stem
        assert 'Gemeindesteuern' in stem and len(stem) + 4 <= 80, stem
        stem, _ = name('Rechnung', 'Neufahrzeugrechnung ' + korvi, 'Korvi Switzerland AG', root=t, protect=[korvi])
        assert stem == '2026-06-25_Korvi_Rechnung-Neufahrzeug-4KT-Privilege-Launch-Edition-AWD', stem
        assert name('Rechnung', 'Rechnung 2026', 'Kantonales  Steueramt  Zuerich', root=t)[1]['absender_art'] == 'kurzname'
    assert validate_short_names({'A AG': 'Ax', 'B AG': 'AX'}) and validate_short_names({'A AG': 'x'})
    assert not validate_short_names({'Kantonales Steueramt Zürich': 'Steueramt ZH'})
    # 5. Keine abgeschnittenen Woerter auch beim Absender; Pfadgrenze bleibt harte Grenze (Pruefung PFAD_ZU_LANG)
    s = sender_part('ALTE LEIPZIGER Lebensversicherung auf Gegenseitigkeit ALH Gruppe Niederlassung Schweiz Zweigstelle')
    assert len(s) <= 65 and not s.endswith('-') and s.split('-')[-1] in ('Schweiz', 'Niederlassung', 'Gruppe', 'Zweigstelle'), s
    assert sender_part('A' * 80 + ' Beispiel') == 'A' * 80
    try:
        name('Kontoauszug', 'Kontoauszug Privatkonto Januar Februar Maerz April Mai Juni 2026', 'Muster AG', f=Path('H:/' + 'x' * 190))
        raise AssertionError('verlustbehaftete Kuerzung')
    except ValueError as exc:
        assert 'Path budget' in str(exc)
    # 6. Einstellbare Grenzen
    stem, info = name('Rechnung', 'Rechnung Dezember 2026 Mobile Abo Roaming Ausland', 'Swisscom (Schweiz) AG',
                      {'dateiname_ziellaenge': 60, 'dateiname_obergrenze': 120})
    assert stem.endswith('Mobile-Abo-Roaming-Ausland') and info['obergrenze'] == 120, stem
    parts, _ = subject_part('Rechnung', 'Rechnung Direkte Bundessteuer', abbreviations={'Direkte': 'D.'})
    assert parts == ['Rechnung', 'D.', 'Bundessteuer']
    print('V4.8.0 Dateinamen Selbsttest OK.')


if __name__ == '__main__':
    selftest()
