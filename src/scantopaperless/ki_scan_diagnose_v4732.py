"""KI-Scan V4.7.3.2 Diagnose-Export (Positivliste).

Grundsatz (F37/F38): Es wird ausschliesslich exportiert, was ausdruecklich erlaubt ist.
- Jede Exportstruktur wird explizit neu aufgebaut. Quelldaten werden nie uebernommen.
- Erlaubt sind nur: bekannte Feldnamen, definierte Codes/Statuswerte (Aufzaehlungen),
  zugelassene Modellbezeichnungen, Kategorie-Schluessel aus kategorien.json (nur
  Kleinbuchstaben/Ziffern/_), Programmdateinamen ki_scan_*.py, Zahlen und Wahrheitswerte.
- Unbekannte Werte werden durch Platzhalter ersetzt (z.B. "UNBEKANNT"), Freitexte nie exportiert.
- Ein rekursiver Validator prueft das fertige Ergebnis; jeder Verstoss wird ersetzt und gezaehlt.
- Der Namensabgleich gegen Register/Archiv bleibt als ZUSAETZLICHE Absicherung auf
  Datenebene (JSON bleibt gueltig), ist aber kein Nachweis vollstaendiger Anonymisierung (F39).
- Datumsangaben der Verarbeitung nur relativ ("Tag -3"), keine Dokumentdaten.
Liest nur; aendert nichts an Verarbeitung, Archiv, Register oder Pruefdateien.

Aufruf: python ki_scan_diagnose_v4732.py [--tage N] [--root PFAD] [--nicht-oeffnen]
Ohne --tage wird der Zeitraum abgefragt und als positive Ganzzahl geprueft (F42).
"""
import argparse
import datetime as dt
import json
import os
import platform
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

VERSION = 'KI-Scan Diagnose V4.7.3.2'
SCHEMA = 'ki-scan-diagnose-v4732-1'
DEFAULT_ROOT = Path(r'H:\KI-Scan')
REPLACED = '[entfernt]'

# ---------------------------------------------------------------- Positivlisten
MODELS = {'qwen3.5:9b': '9b', 'qwen3.5:27b': '27b', '9b': '9b', '27b': '27b'}
STATUS = {'IDENTITY_VALID', 'IDENTITY_VALID_DATE_PENDING', 'REVIEW', 'REVIEW_SENDER', 'REVIEW_OCR', 'REVIEW_VISUAL_OCR', 'REVIEW_TECHNICAL'}
CODES = {'ABSENDER_BESTAETIGEN', 'ANTWORT_UNGUELTIG', 'BESTANDEN', 'FAHRZEUG_NICHT_ZUGEORDNET', 'IDENTITAET_UNGEKLAERT', 'KANDIDATEN_UNEINIG',
         'KATEGORIE_GEGENPRUEFUNG_ABGELEHNT', 'KATEGORIE_NICHT_BESTAETIGT', 'KATEGORIE_OFFEN', 'KEINE_BESTAETIGUNG', 'KEINE_PASSENDE_KATEGORIE',
         'KEIN_TEXT', 'KEIN_VORSCHLAG', 'MEHRDEUTIGER_ARCHIVORDNER', 'NAMENSKONFLIKT_ORDNER', 'OCR_ALTERNATIVE_SICHTPRUEFUNG',
         'OCR_FEHLGESCHLAGEN', 'OCR_VERDACHT', 'PFAD_ZU_LANG', 'TECHNISCHER_FEHLER', 'UNSICHER', 'UNSICHERE_KATEGORIE',
         'WIDERSPRUCH_BELEGT', 'UNBEKANNT', 'OK'}
FIELD_STATUS = {'geprueft', 'vorschlag', 'konflikt', 'offen'}
VERDICTS = {'bestaetigt', 'neutral', 'unsicher', 'Widerspruch', 'ungueltige Antwort'}
FIELDS_DE = {'Aussteller', 'Dokumentart/Betreff'}
OCR = {'normal', 'zweite OCR'}
STEPS = {'gegenpruefung', 'ergebnis', 'selbstkorrektur'}
ROUNDS = {'Seiten 1-2', 'alle Seiten'}
PRECISION = {'day', 'month', 'year', 'unknown'}
ROLES = {'issue', 'version', 'revision', 'transmission', 'uncertain'}
DATE_SOURCE = {'regel+modell', 'modell', ''}
DATE_STATUS = {'DATE_VALID', 'DATE_PENDING'}
MATCH = {'neu', 'orthografisch', 'modell_inhalt_geprueft', 'aenderung_nicht_bestaetigt', 'unveraendert', 'offen', ''}
STRATEGIES = {'9b_dann_27b', 'nur_27b'}
CAT_FALLBACK = {'pruefen', 'absender_ordner'}
PHASES = {'category_valid', 'date_pending', 'date_rule_ambiguous', 'date_rule_candidate', 'date_rule_confirmed', 'identity_attempt',
          'identity_check', 'identity_extract', 'identity_self_correction', 'names_sender_confirmation_required', 'names_type_blocked_by_rule',
          'names_type_change_rejected', 'names_type_change_verified', 'names_type_checked', 'names_type_unavailable',
          'type_change_check_blocked', 'type_change_check_invalid', 'visual_ocr_retry'}
ACTIONS = {'Analysis', 'Complete', 'KI-Aufruf', 'KI-Messung', 'Names learning skipped', 'Original secured', 'Part finished',
           'Part indexed review', 'Part review', 'Split', 'Split failed'}
RESULTS = {'abgelegt', 'benannt_pruefung', 'pruefung'}
BATCH_STATE = {'abgeschlossen', 'abgebrochen', 'moeglicherweise_laufend', 'unterbrochen_oder_unvollstaendig', 'unvollstaendig_protokolliert'}
VERSION_RE = re.compile(r'^KI-Scan V4\.\d+(\.\d+)?$')
ROUTE_RE = re.compile(r'^[a-z][a-z0-9_]{0,40}$')
PROGRAM_RE = re.compile(r'^(ki_scan_[a-z0-9_]{1,40}|archive_v\d+)\.py$')
NUMBER_VERSION_RE = re.compile(r'^\d{1,3}\.\d{1,3}(\.\d{1,4})?$')
PHASE_KEY = re.compile(r'^(9b|27b|anderes|-) (' + '|'.join(sorted(PHASES)) + r'|UNBEKANNT)$')
LINE = re.compile(r'^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2}),\d+ (\w+) (\S+) (.+?) (\{.*\})\s*$')


def enum(value, allowed, fallback='UNBEKANNT'):
    return value if isinstance(value, str) and value in allowed else fallback


def num(value, lo=0, hi=10 ** 9):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if lo <= value <= hi else None


def flag(value):
    return bool(value) if isinstance(value, (bool, int)) else False


def model(value):
    return MODELS.get(value, 'anderes') if value else ''


class Routes:
    def __init__(self, keys):
        self.keys = {k for k in keys if isinstance(k, str) and ROUTE_RE.match(k)}

    def __call__(self, value):
        if value in (None, ''):
            return ''
        return value if value in self.keys else 'UNBEKANNTE_ROUTE'


# ---------------------------------------------------------------- rekursiver Validator (F38)
def allowed_strings(routes):
    base = (set(MODELS.values()) | {'anderes', 'UNBEKANNTE_ROUTE', REPLACED, 'UNBEKANNT', 'Teil', 'auto'} | STATUS | CODES | FIELD_STATUS
            | VERDICTS | FIELDS_DE | OCR | STEPS | ROUNDS | PRECISION | ROLES | DATE_SOURCE | DATE_STATUS | MATCH | STRATEGIES
            | CAT_FALLBACK | PHASES | ACTIONS | RESULTS | BATCH_STATE | routes.keys | {SCHEMA, VERSION, 'ANDERES', 'provider', 'text', 'absender', 'dokumentart', 'betreff'})
    return base


def validate(obj, allowed, path='', stats=None):
    """Ersetzt jeden nicht erlaubten String; Schluessel muessen bekannt sein (unbekannte werden entfernt)."""
    stats = stats if stats is not None else Counter()
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str) or not (k in ALLOWED_KEYS or k in allowed or PHASE_KEY.match(k)):
                stats['schluessel_entfernt'] += 1
                continue
            out[k] = validate(v, allowed, path + '/' + k, stats)
        return out
    if isinstance(obj, list):
        return [validate(v, allowed, path, stats) for v in obj]
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, float)):
        return obj if abs(obj) < 10 ** 12 else None
    if isinstance(obj, str):
        if (obj in allowed or re.fullmatch(r'Tag -\d+', obj) or VERSION_RE.match(obj) or NUMBER_VERSION_RE.match(obj)
                or PROGRAM_RE.match(obj) or re.fullmatch(r'Python \d+\.\d+\.\d+', obj) or re.fullmatch(r'(Windows|Linux|Darwin) [\w.-]{1,24}', obj)
                or re.fullmatch(r'\d{1,2}:\d{2}', obj)):
            return obj
        stats['werte_ersetzt'] += 1
        return REPLACED
    stats['werte_ersetzt'] += 1
    return REPLACED


ALLOWED_KEYS = {
    'schema', 'version', 'erstellt', 'zeitraum_tage', 'hinweis_schutz', 'umgebung', 'python', 'system', 'cpu_logisch', 'programmdateien',
    'einstellungen', 'modell_strategie', 'kategorie_unsicher', 'cpu_threads', 'leere_seiten_entfernen', 'kategorien', 'ebenen', 'entity_art',
    'alias_anzahl', 'quellen', 'tagesprotokolle_gelesen', 'tagesprotokolle_unlesbar', 'zeilen_unlesbar', 'pruefdateien_gelesen',
    'pruefdateien_unlesbar', 'pruefdateien_unvollstaendig', 'einstellungen_gefunden', 'kategorien_gefunden', 'ollama_protokolle_gelesen',
    'fehlende_quellen', 'ollama', 'volle_neuverarbeitung_meldungen', 'checkpoint_erstellt', 'checkpoint_wiederverwendet', 'speicherfehler',
    'versionen', 'uebersicht', 'stapel_anzahl', 'stapel_status', 'dokumente', 'ergebnisse', 'historische_pruefungen', 'aktuelle_pruefdateien',
    'grundcodes', 'identitaet_codes', 'stapel', 'nr', 'tag', 'status', 'strategie', 'seiten', 'teile', 'trennblattseiten', 'leerseiten_entfernt',
    'dauer_s', 'teil', 'ergebnis', 'datum_status', 'datumsquelle', 'modell', 'hindernis', 'analysezeit_naeherung_s', 'ki', 'aufrufe',
    'prompt_token_neu', 'prompt_s', 'antwort_s', 'laden_s', 'ki_summe_s', 'laengster_aufruf_s', 'modell_geladen', 'token_pro_s',
    'schaetzung_anteil_neu_verarbeitet_prozent', 'modellwechsel', 'phasen', 'ereignisse', 'warnungen', 'pruefdokumente', 'dokument',
    'grund_code', 'felder_status', 'absender', 'dokumentart', 'betreff', 'datum', 'kategorie', 'dokumentart_abgleich',
    'absender_original_abweichend', 'genauigkeit', 'rolle', 'quelle', 'route', 'fahrzeug_angegeben', 'kategorie_modell',
    'freigabe_hindernis', 'code', 'details', 'runde', 'vorschlaege', 'abschnitt', 'gegenpruefung', 'urteil', 'widerspruechliche_vorschlaege',
    'identitaet', 'codes', 'versuche', 'teilergebnisse', 'normale_ocr_felder', 'zweite_ocr_felder', 'abweichende_felder',
    'absender_konflikt', 'aehnliche_bekannte', 'ocr_hinweis_vorhanden', 'fehler_vorhanden', 'pruefprotokoll', 'schritt', 'ocr', 'fokussiert',
    'selbstkorrektur', 'beanstandet', 'nicht_bestaetigt', 'felder', 'beleg_vorhanden', 'beleg_nicht_im_text', 'anzahl_gegenbelege',
    'anzahl_aussteller_kandidaten', 'anzahl_dokumentart_kandidaten', 'ungueltige_antwort', 'feld', 'anzahl', 'zusatz_namensabgleich',
    'validator', 'schluessel_entfernt', 'werte_ersetzt', 'Aussteller', 'Dokumentart/Betreff', 'abgelegt', 'benannt_pruefung', 'pruefung',
    'abgeschlossen', 'abgebrochen', 'moeglicherweise_laufend', 'unterbrochen_oder_unvollstaendig', 'unvollstaendig_protokolliert', '9b', '27b',
    'anderes', 'stunde'}


# ---------------------------------------------------------------- Quellen
def day_label(date_str, today):
    try:
        return f'Tag -{(today - dt.date.fromisoformat(date_str)).days}'
    except ValueError:
        return 'Tag -0'


def read_logs(root, since, src):
    events = []
    folder = root / '04_Protokolle'
    if not folder.is_dir():
        src['fehlende_quellen'].append('Tagesprotokolle')
        return events
    for log in sorted(folder.glob('????-??-??.log')):
        try:
            day = dt.date.fromisoformat(log.stem)
        except ValueError:
            continue
        if day < since:
            continue
        try:
            lines = log.read_text(encoding='utf-8', errors='strict').splitlines()
        except (OSError, UnicodeDecodeError):
            src['tagesprotokolle_unlesbar'] += 1
            continue
        src['tagesprotokolle_gelesen'] += 1
        for raw in lines:
            m = LINE.match(raw)
            if not m:
                if raw.strip() and not re.match(r'^\d{4}-\d{2}-\d{2} [\d:,]+ \w+ \[', raw):
                    src['zeilen_unlesbar'] += 1
                continue
            date, hh, mm, ss, level, token, action, payload = m.groups()
            try:
                fields = json.loads(payload)
            except ValueError:
                src['zeilen_unlesbar'] += 1
                continue
            if not isinstance(fields, dict):
                continue
            seconds = (dt.date.fromisoformat(date) - since).days * 86400 + int(hh) * 3600 + int(mm) * 60 + int(ss)
            events.append({'date': date, 't': seconds, 'level': level, 'token': token, 'action': action.strip(), 'f': fields})
    if src['tagesprotokolle_gelesen'] == 0:
        src['fehlende_quellen'].append('Tagesprotokolle im Zeitraum')
    return events


def read_sidecars(root, since, src):
    out = []
    folder = root / '02_Pruefen'
    if not folder.is_dir():
        src['fehlende_quellen'].append('Pruefordner')
        return out
    for p in sorted(folder.glob('*.v47*.json')):
        try:
            if dt.date.fromtimestamp(p.stat().st_mtime) < since:
                continue
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeDecodeError):
            src['pruefdateien_unlesbar'] += 1
            continue
        if not isinstance(data, dict) or not isinstance(data.get('felder'), dict):
            src['pruefdateien_unvollstaendig'] += 1
            continue
        src['pruefdateien_gelesen'] += 1
        out.append((p, data))
    return out


def read_config(root, src):
    prog = root / 'Programm'
    settings, routes, aliases = {}, [], 0
    for name in ('ki_scan_v473_einstellungen.json', 'ki_scan_v472_einstellungen.json'):
        try:
            settings = json.loads((prog / name).read_text(encoding='utf-8-sig'))
            src['einstellungen_gefunden'] = True
            break
        except (OSError, ValueError):
            continue
    else:
        src['fehlende_quellen'].append('Einstellungen')
    try:
        cfg = json.loads((prog / 'kategorien.json').read_text(encoding='utf-8-sig'))
        routes = cfg.get('routes', {})
        aliases = sum(len(m) for m in cfg.get('aliases', {}).values() if isinstance(m, dict)) + len(cfg.get('shared_auto_aliases', {}) or {})
        src['kategorien_gefunden'] = True
    except (OSError, ValueError, AttributeError):
        src['fehlende_quellen'].append('kategorien.json')
    return settings if isinstance(settings, dict) else {}, routes if isinstance(routes, dict) else {}, aliases


# ---------------------------------------------------------------- explizit neu aufbauen
def build_trace(entry):
    t = {'schritt': enum(entry.get('schritt'), STEPS), 'modell': model(entry.get('modell')), 'seiten': num(entry.get('seiten'), 0, 10000),
         'ocr': enum(entry.get('ocr'), OCR), 'fokussiert': flag(entry.get('fokussiert')), 'selbstkorrektur': flag(entry.get('selbstkorrektur'))}
    if isinstance(entry.get('abschnitt'), str) and re.fullmatch(r'\d{1,3}/\d{1,3}', entry['abschnitt']):
        t['abschnitt'] = int(entry['abschnitt'].split('/')[0])
    if 'code' in entry:
        t['code'] = enum(entry.get('code'), CODES)
    if isinstance(entry.get('felder'), dict):
        t['felder'] = {f: {'urteil': enum((v or {}).get('urteil'), VERDICTS), 'beleg_vorhanden': bool((v or {}).get('beleg')),
                           'beleg_nicht_im_text': flag((v or {}).get('beleg_nicht_im_text'))}
                       for f, v in entry['felder'].items() if f in FIELDS_DE and isinstance(v, dict)}
    if 'fehler' in entry:
        t['ungueltige_antwort'] = True
    for k in ('beanstandet', 'nicht_bestaetigt'):
        if isinstance(entry.get(k), list):
            t[k] = len(entry[k])
    for src_key, dst_key in (('widerlegt_durch', 'anzahl_gegenbelege'), ('aussteller', 'anzahl_aussteller_kandidaten'),
                             ('dokumentarten', 'anzahl_dokumentart_kandidaten')):
        if isinstance(entry.get(src_key), list):
            t[dst_key] = len(entry[src_key])
    return t


def build_category_details(details, route):
    out = []
    for rnd in details if isinstance(details, list) else []:
        if not isinstance(rnd, dict):
            continue
        r = {'runde': enum(rnd.get('runde'), ROUNDS), 'vorschlaege': [], 'gegenpruefung': [],
             'widerspruechliche_vorschlaege': rnd.get('hinweis') == 'widerspruechliche Vorschlaege'}
        for v in rnd.get('vorschlaege', []) if isinstance(rnd.get('vorschlaege'), list) else []:
            if isinstance(v, dict):
                r['vorschlaege'].append({'abschnitt': num(v.get('abschnitt'), 0, 1000), 'route': route(v.get('vorschlag')),
                                         'ergebnis': enum(v.get('ergebnis', 'OK'), CODES), 'fahrzeug_angegeben': bool(v.get('fahrzeug'))})
        for g in rnd.get('gegenpruefung', []) if isinstance(rnd.get('gegenpruefung'), list) else []:
            if isinstance(g, dict):
                r['gegenpruefung'].append({'abschnitt': num(g.get('abschnitt'), 0, 1000), 'urteil': enum(g.get('urteil'), VERDICTS)})
        out.append(r)
    return out


def build_review(sc, number, route):
    f = sc.get('felder') or {}

    def fs(name):
        v = f.get(name)
        return enum(v.get('status'), FIELD_STATUS, 'offen') if isinstance(v, dict) else 'offen'
    a, d, k = f.get('absender') or {}, f.get('datum') or {}, f.get('kategorie') or {}
    doc = {'dokument': number, 'status': enum(sc.get('status'), STATUS), 'grund_code': enum(sc.get('grund_code'), CODES),
           'felder_status': {n: fs(n) for n in ('absender', 'dokumentart', 'betreff', 'datum', 'kategorie')},
           'dokumentart_abgleich': enum((f.get('dokumentart') or {}).get('abgleich', '') if isinstance(f.get('dokumentart'), dict) else '', MATCH),
           'absender_original_abweichend': isinstance(a, dict) and a.get('original', '') != a.get('wert', ''),
           'datum': {'genauigkeit': enum(d.get('genauigkeit'), PRECISION) if isinstance(d, dict) else 'UNBEKANNT',
                     'rolle': enum(d.get('rolle', ''), ROLES | {''}) if isinstance(d, dict) else 'UNBEKANNT',
                     'quelle': enum(d.get('quelle', ''), DATE_SOURCE) if isinstance(d, dict) else 'UNBEKANNT'},
           'kategorie': {'route': route(k.get('route')) if isinstance(k, dict) else '', 'fahrzeug_angegeben': isinstance(k, dict) and bool(k.get('entity'))},
           'modell': model(sc.get('model')), 'kategorie_modell': model(sc.get('category_model')),
           'ocr_hinweis_vorhanden': bool(sc.get('ocr_hinweis')), 'fehler_vorhanden': bool(sc.get('fehler'))}
    h = sc.get('freigabe_hindernis')
    if isinstance(h, dict):
        doc['freigabe_hindernis'] = {'code': enum(h.get('code'), CODES), 'details': build_category_details(h.get('details'), route)}
    i = sc.get('identitaet')
    if isinstance(i, dict):
        doc['identitaet'] = {'code': enum(i.get('code'), CODES), 'versuche': num(i.get('versuche'), 0, 1000),
                             'codes': [enum(c, CODES) for c in i.get('codes', [])][:50] if isinstance(i.get('codes'), list) else []}
    t = sc.get('teilergebnisse')
    if isinstance(t, dict):
        n = t.get('normale_ocr') if isinstance(t.get('normale_ocr'), dict) else {}
        z = t.get('zweite_ocr') if isinstance(t.get('zweite_ocr'), dict) else {}
        known = ('absender', 'dokumentart', 'betreff')
        doc['teilergebnisse'] = {'normale_ocr_felder': [x for x in known if x in n], 'zweite_ocr_felder': [x for x in known if x in z],
                                 'abweichende_felder': [x for x in known if x in n and x in z and n[x] != z[x]]}
    c = sc.get('absender_konflikt')
    if isinstance(c, dict):
        doc['absender_konflikt'] = {'aehnliche_bekannte': len(c.get('aehnlich_wie') or [])}
    trace = sc.get('pruefprotokoll')
    doc['pruefprotokoll'] = [build_trace(e) for e in trace if isinstance(e, dict)][:200] if isinstance(trace, list) else []
    return doc


def build_batches(events, today, since, route):
    groups, order = defaultdict(list), []
    for e in events:
        if e['token'] not in groups:
            order.append(e['token'])
        groups[e['token']].append(e)
    now_s = (today - since).days * 86400 + dt.datetime.now().hour * 3600 + dt.datetime.now().minute * 60
    out = []
    for nr, tok in enumerate(order, 1):
        evs = sorted(groups[tok], key=lambda x: x['t'])
        actions = Counter(e['action'] if e['action'] in ACTIONS else 'ANDERES' for e in evs)
        b = {'nr': nr, 'tag': day_label(evs[0]['date'], today), 'strategie': '', 'version': '', 'seiten': None, 'teile': None,
             'trennblattseiten': None, 'leerseiten_entfernt': None, 'dauer_s': None, 'ergebnisse': [], 'ki': {}, 'phasen': {},
             'warnungen': {}, 'ereignisse': {k: v for k, v in actions.items() if k in ACTIONS}}
        parts, part_time, ki = {}, Counter(), []
        last_t = evs[0]['t']
        current = None
        for e in evs:
            f = e['f']
            # Naeherung: Zeit seit dem vorherigen Ereignis gehoert zum zuletzt genannten Teil
            if current is not None:
                part_time[current] += e['t'] - last_t
            if num(f.get('part'), 0, 100000) is not None and e['action'] in ('Analysis', 'Part finished', 'Part indexed review', 'Part review'):
                current = f['part'] if e['action'] == 'Analysis' else None
            if e['action'] == 'Original secured':
                b['strategie'] = enum(f.get('strategy'), STRATEGIES, '')
                b['version'] = f.get('version') if isinstance(f.get('version'), str) and VERSION_RE.match(f['version']) else ''
            elif e['action'] == 'Split':
                b['seiten'], b['teile'] = num(f.get('pages'), 0, 100000), num(f.get('parts'), 0, 100000)
                b['trennblattseiten'] = len(f['separator_pages']) if isinstance(f.get('separator_pages'), list) else None
                b['leerseiten_entfernt'] = len(f['blank_pages_removed']) if isinstance(f.get('blank_pages_removed'), list) else None
            elif e['action'] == 'Analysis':
                key = f"{model(f.get('model')) or '-'} {enum(f.get('phase'), PHASES)}"
                b['phasen'][key] = b['phasen'].get(key, 0) + 1
            elif e['action'] == 'KI-Aufruf':
                ki.append(f)
            elif e['action'] in ('Part finished', 'Part indexed review', 'Part review'):
                p = num(f.get('part'), 0, 100000)
                parts[p] = {'teil': p, 'ergebnis': {'Part finished': 'abgelegt', 'Part indexed review': 'benannt_pruefung', 'Part review': 'pruefung'}[e['action']],
                            'status': enum(f.get('status'), STATUS, '') if 'status' in f else '',
                            'datum_status': enum(f.get('date_status'), DATE_STATUS, '') if 'date_status' in f else '',
                            'datumsquelle': enum(f.get('date_source', ''), DATE_SOURCE, '') if 'date_source' in f else '',
                            'modell': model(f.get('model')), 'hindernis': enum(f.get('hindernis'), CODES, '') if f.get('hindernis') else ''}
            elif e['action'] == 'Complete':
                b['dauer_s'] = num(f.get('seconds'), 0, 10 ** 7)
            if e['level'] in ('WARNING', 'ERROR'):
                key = e['action'] if e['action'] in ACTIONS else 'ANDERES'
                b['warnungen'][key] = b['warnungen'].get(key, 0) + 1
            last_t = e['t']
        for p, r in parts.items():
            r['analysezeit_naeherung_s'] = part_time.get(p)
        b['ergebnisse'] = [parts[p] for p in sorted(parts, key=lambda x: (x is None, x or 0))]
        # F40: gemessene Werte; Schaetzung ausdruecklich gekennzeichnet
        seq = [model(k.get('modell')) for k in ki]
        b['modellwechsel'] = sum(1 for x, y in zip(seq, seq[1:]) if x != y)
        for m in sorted(set(seq)):
            part = [k for k in ki if model(k.get('modell')) == m]

            def total(key):
                return round(sum(num(k.get(key), 0, 10 ** 7) or 0 for k in part), 1)
            tokens, psec = total('prompt_token_neu'), total('prompt_s')
            chars = total('eingabe_zeichen')
            b['ki'][m] = {'aufrufe': len(part), 'prompt_token_neu': int(tokens), 'prompt_s': psec, 'antwort_s': total('antwort_s'),
                          'laden_s': total('laden_s'), 'ki_summe_s': total('gesamt_s'),
                          'laengster_aufruf_s': max((num(k.get('gesamt_s'), 0, 10 ** 7) or 0 for k in part), default=0),
                          'modell_geladen': sum(1 for k in part if (num(k.get('laden_s'), 0, 10 ** 7) or 0) > 1),
                          'token_pro_s': round(tokens / psec, 1) if psec else None,
                          'schaetzung_anteil_neu_verarbeitet_prozent': round(100 * tokens / (chars / 3.5)) if chars else None}
        # F41: Stapelstatus
        last = evs[-1]['t']
        if actions.get('Split failed'):
            state = 'abgebrochen'
        elif actions.get('Complete'):
            state = 'abgeschlossen'
        elif not actions.get('Original secured'):
            state = 'unvollstaendig_protokolliert'
        elif now_s - last < 2 * 3600:
            state = 'moeglicherweise_laufend'
        else:
            state = 'unterbrochen_oder_unvollstaendig'
        b['status'] = state
        out.append(b)
    return out


def ollama_summary(root, since, src):
    c, versions = Counter(), Counter()
    for log in (root / '04_Protokolle').glob('ollama-*.log') if (root / '04_Protokolle').is_dir() else []:
        try:
            if dt.date.fromisoformat(log.stem[7:]) < since:
                continue
            text = log.read_text(encoding='utf-8', errors='replace')
        except (ValueError, OSError):
            continue
        src['ollama_protokolle_gelesen'] += 1
        for raw in text.splitlines():
            low = raw.lower()
            c['volle_neuverarbeitung_meldungen'] += 'forcing full prompt re-processing' in low
            c['checkpoint_erstellt'] += 'created context checkpoint' in low
            c['checkpoint_wiederverwendet'] += 'restored context checkpoint' in low
            c['speicherfehler'] += 'out of memory' in low
            m = re.search(r'version[=: ]+"?(\d{1,3}\.\d{1,3}\.\d{1,4})\b', raw)
            if m:
                versions[m.group(1)] += 1
    return {**{k: int(v) for k, v in c.items()}, 'versionen': sorted(versions)}


def environment(root, settings, routes, aliases):
    prog = root / 'Programm'
    st = {'modell_strategie': enum(settings.get('modell_strategie'), STRATEGIES, ''),
          'kategorie_unsicher': enum(settings.get('kategorie_unsicher'), CAT_FALLBACK, ''),
          'cpu_threads': settings.get('cpu_threads') if settings.get('cpu_threads') == 'auto' else num(settings.get('cpu_threads'), 1, 256),
          'leere_seiten_entfernen': flag(settings.get('leere_seiten_entfernen'))}
    return {'python': 'Python ' + platform.python_version(), 'system': f'{platform.system()} {platform.release()}'[:32],
            'cpu_logisch': os.cpu_count(),
            'programmdateien': sorted(p.name for p in prog.glob('*.py') if PROGRAM_RE.match(p.name)) if prog.is_dir() else [],
            'einstellungen': st,
            'kategorien': {k: {'ebenen': len(r.get('path', [])) if isinstance(r, dict) else None,
                               'entity_art': enum(r.get('entity') or '', {'provider', 'text', ''}) if isinstance(r, dict) else ''}
                           for k, r in routes.items() if isinstance(k, str) and ROUTE_RE.match(k)},
            'alias_anzahl': aliases}


# ---------------------------------------------------------------- zusaetzlicher Namensabgleich (F39, nur Absicherung)
def known_names(root, sidecars):
    names = set()

    def add(v):
        if isinstance(v, str):
            for part in {v, *re.split(r'[_/\\]', v)}:
                part = part.strip()
                if len(part) >= 3:
                    names.add(part.casefold())
    prog = root / 'Programm'
    for reg in prog.glob('namen_v47*.json') if prog.is_dir() else []:
        try:
            data = json.loads(reg.read_text(encoding='utf-8-sig'))
            for n, e in (data.get('absender') or {}).items():
                add(n)
                for v in (e.get('varianten') or []):
                    add(v)
        except (OSError, ValueError, AttributeError):
            continue
    fertig = root / '01_Fertig'
    if fertig.is_dir():
        for p in fertig.rglob('*'):
            add(p.stem if p.is_file() else p.name)
    for p, sc in sidecars:
        f = sc.get('felder') or {}
        for v in f.values():
            if isinstance(v, dict):
                add(v.get('wert'))
                add(v.get('original'))
    return names


def apply_name_check(obj, names, stats):
    """Ersetzt erlaubte Strings, die einen bekannten Namen enthalten. Struktur und JSON bleiben gueltig."""
    if isinstance(obj, dict):
        return {k: apply_name_check(v, names, stats) for k, v in obj.items()}
    if isinstance(obj, list):
        return [apply_name_check(v, names, stats) for v in obj]
    if isinstance(obj, str) and obj not in (REPLACED,):
        low = obj.casefold()
        if any(n in low for n in names if len(n) >= 4) or low in names:
            stats['zusatz_namensabgleich'] += 1
            return REPLACED
    return obj


# ---------------------------------------------------------------- Bericht
def build(root, days):
    today = dt.date.today()
    since = today - dt.timedelta(days=days - 1)
    src = Counter()
    src['fehlende_quellen'] = []
    settings, routes_cfg, aliases = read_config(root, src)
    route = Routes(routes_cfg.keys())
    events = read_logs(root, since, src)
    sidecars = read_sidecars(root, since, src)
    batches = build_batches(events, today, since, route)
    reviews = [build_review(sc, i, route) for i, (_, sc) in enumerate(sidecars, 1)]
    all_results = Counter(r['ergebnis'] for b in batches for r in b['ergebnisse'])
    data = {
        'schema': SCHEMA, 'version': VERSION, 'zeitraum_tage': days,
        'hinweis_schutz': 'Positivliste',
        'umgebung': environment(root, settings, routes_cfg, aliases),
        'ollama': ollama_summary(root, since, src),
        'uebersicht': {'stapel_anzahl': len(batches), 'stapel_status': dict(Counter(b['status'] for b in batches)),
                       'dokumente': sum(all_results.values()), 'ergebnisse': dict(all_results),
                       'historische_pruefungen': all_results.get('pruefung', 0) + all_results.get('benannt_pruefung', 0),
                       'aktuelle_pruefdateien': len(reviews),
                       'grundcodes': dict(Counter(r['grund_code'] for r in reviews)),
                       'identitaet_codes': dict(Counter(r['identitaet']['code'] for r in reviews if r.get('identitaet')))},
        'stapel': batches, 'pruefdokumente': reviews}
    data['quellen'] = {k: (list(v) if isinstance(v, list) else int(v)) for k, v in src.items()}
    stats = Counter()
    allowed = allowed_strings(route) | {'Tagesprotokolle', 'Tagesprotokolle im Zeitraum', 'Pruefordner', 'Einstellungen', 'kategorien.json',
                                        'Positivliste'}
    clean = validate(data, allowed, stats=stats)
    clean = apply_name_check(clean, known_names(root, sidecars), stats)
    clean['validator'] = {'schluessel_entfernt': stats['schluessel_entfernt'], 'werte_ersetzt': stats['werte_ersetzt'],
                          'zusatz_namensabgleich': stats['zusatz_namensabgleich']}
    return clean


def render(d):
    u = d['uebersicht']
    lines = [f"{VERSION} - Diagnose nach Positivliste (nur Codes, Zahlen, feste Bezeichnungen)",
             f"Zeitraum: letzte {d['zeitraum_tage']} Tage. Validator: {d['validator']['werte_ersetzt']} Werte ersetzt, "
             f"{d['validator']['schluessel_entfernt']} Schluessel entfernt; zusaetzlicher Namensabgleich: {d['validator']['zusatz_namensabgleich']} "
             "(nur Absicherung, keine Garantie).", '',
             'QUELLEN: ' + ', '.join(f'{k}={v}' for k, v in d['quellen'].items()),
             f"UEBERSICHT: {u['stapel_anzahl']} Stapel {u['stapel_status']}, {u['dokumente']} Dokumente {u['ergebnisse']}",
             f"  Pruefungen laut Protokoll (historisch): {u['historische_pruefungen']}  aktuell vorhandene Pruefdateien: {u['aktuelle_pruefdateien']}",
             f"  Grundcodes: {u['grundcodes']}  Identitaet: {u['identitaet_codes']}",
             f"OLLAMA: {d['ollama']}", '']
    for b in d['stapel']:
        lines.append(f"STAPEL {b['nr']} ({b['tag']}, {b['version']}, {b['strategie']}, {b['status']}): {b['seiten']} Seiten, {b['teile']} Teile, "
                     f"Dauer {b['dauer_s']} s, Modellwechsel {b.get('modellwechsel')}")
        for m, k in b['ki'].items():
            lines.append(f"  KI {m}: {k['aufrufe']} Aufrufe | Prompt {k['prompt_s']} s ({k['prompt_token_neu']} Token, {k['token_pro_s']} Token/s) | "
                         f"Antwort {k['antwort_s']} s | Laden {k['laden_s']} s ({k['modell_geladen']}x) | Summe {k['ki_summe_s']} s | "
                         f"laengster {k['laengster_aufruf_s']} s | SCHAETZUNG neu verarbeitet ~{k['schaetzung_anteil_neu_verarbeitet_prozent']} %")
        for r in b['ergebnisse']:
            lines.append(f"  Teil {r['teil']}: {r['ergebnis']} {r.get('status', '')} {r.get('hindernis', '')} Analyse ca. {r.get('analysezeit_naeherung_s')} s")
        if b['warnungen']:
            lines.append(f"  Warnungen: {b['warnungen']}")
    for r in d['pruefdokumente']:
        lines.append(f"PRUEFDOKUMENT {r['dokument']}: {r['status']} / {r['grund_code']} Felder {r['felder_status']}")
        if r.get('freigabe_hindernis'):
            lines.append(f"  Hindernis {r['freigabe_hindernis']['code']}: " + '; '.join(
                f"{x['runde']}: " + ', '.join(f"{v['route']}->{v['ergebnis']}" for v in x['vorschlaege']) +
                (' | Gegenpruefung ' + ', '.join(g['urteil'] for g in x['gegenpruefung']) if x['gegenpruefung'] else '')
                for x in r['freigabe_hindernis']['details']))
        if r.get('identitaet'):
            lines.append(f"  Identitaet {r['identitaet']['code']} ({r['identitaet']['versuche']} Versuche): {r['identitaet']['codes']}")
        for t in r['pruefprotokoll']:
            if t['schritt'] == 'gegenpruefung':
                lines.append(f"    {t['modell']} S.1-{t['seiten']} {t['ocr']}{' fokussiert' if t['fokussiert'] else ''} Abschnitt {t.get('abschnitt')}: " +
                             ', '.join(f"{f}={v['urteil']}{' (Beleg)' if v['beleg_vorhanden'] else ''}" for f, v in t.get('felder', {}).items()))
            elif t['schritt'] in ('ergebnis', 'selbstkorrektur'):
                lines.append(f"    -> {t['schritt']} {t.get('code', '')} ({t['modell']}, {t['ocr']})")
    return '\n'.join(lines) + '\n\nDATEN (JSON)\n' + json.dumps(d, ensure_ascii=False, indent=1) + '\n'


def ask_days():
    """F42: Eingabe in Python, nur positive Ganzzahl 1..366."""
    while True:
        raw = input('Zeitraum in Tagen (Enter = 7): ').strip()
        if not raw:
            return 7
        if raw.isdigit() and 1 <= int(raw) <= 366:
            return int(raw)
        print('Bitte eine ganze Zahl zwischen 1 und 366 eingeben.')


def main(argv=None):
    p = argparse.ArgumentParser(description='Diagnose-Export (Positivliste)')
    p.add_argument('--tage', type=int)
    p.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    p.add_argument('--nicht-oeffnen', action='store_true')
    a = p.parse_args(argv)
    days = a.tage if a.tage is not None else ask_days()
    if not 1 <= days <= 366:
        print('Zeitraum muss zwischen 1 und 366 Tagen liegen.')
        return 2
    text = render(build(a.root, days))
    target = a.root / '04_Protokolle' / f"Diagnose-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
    with target.open('x', encoding='utf-8') as f:
        f.write(text)
    print(f'Diagnose erstellt: {target}')
    print('Bitte vor dem Teilen durchlesen.')
    if os.name == 'nt' and not a.nicht_oeffnen:
        os.startfile(target)
    return 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--selbsttest']:
        import Selbsttest_Diagnose_V4732
        Selbsttest_Diagnose_V4732.run()
    else:
        sys.exit(main())
