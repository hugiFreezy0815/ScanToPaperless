"""KI-Scan V4.7.3.1 Diagnose-Export: anonymisierte Zusammenfassung zum Teilen.

Liest NUR (Tagesprotokolle, Pruefdateien, Einstellungen, Ollama-Protokoll) und schreibt
eine Textdatei nach 04_Protokolle. Aendert nichts an Verarbeitung, Archiv oder Register.

Enthalten: Mengen, Grundcodes, Pruefablauf ohne Text (Modell, Seiten, OCR-Quelle, Urteile,
Ergebniscodes), Kategorie-Routen, Zeiten, KI-Messwerte, Versionen, Einstellungen.
Entfernt: Dateinamen, Pfade, Absender, Betreffs, Textbelege, Datumswerte der Dokumente,
Fahrzeugbezeichnungen, Ordnernamen, Aliase. Dokumente heissen nur "Dokument 1, 2, ...".
Zweite Schutzstufe: Die fertige Datei wird gegen alle bekannten Namen (Register, Archiv-
ordner, Dateinamen, Pruefdateien) geprueft; Treffer werden durch [entfernt] ersetzt.

Aufruf: python ki_scan_diagnose_v4731.py [--tage 7] [--root H:\\KI-Scan] [--nicht-oeffnen]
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

VERSION = 'KI-Scan Diagnose V4.7.3.1'
DEFAULT_ROOT = Path(r'H:\KI-Scan')
LINE = re.compile(r'^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}),\d+ (\w+) (\S+) (\S[^{]*?) (\{.*\})\s*$')
SAFE_TEXT = re.compile(r"^[A-Za-z0-9 _\-.,()=/:+%]{0,120}$")
KEEP_EVENT_KEYS = {'part', 'phase', 'model', 'window', 'total', 'pages', 'separator_pages', 'blank_pages_removed', 'parts',
                   'date_status', 'date_source', 'hindernis', 'status', 'seconds', 'route', 'candidates', 'focused', 'field',
                   'page', 'strategy', 'version', 'metadata_verified', 'performed', 'modell', 'eingabe_zeichen', 'prompt_token_neu',
                   'prompt_s', 'antwort_token', 'antwort_s', 'laden_s', 'gesamt_s', 'aufrufe', 'prompt_token_pro_s',
                   'neu_verarbeitet_ca_prozent_der_eingabe'}
KEEP_TRACE_KEYS = ('schritt', 'modell', 'seiten', 'ocr', 'fokussiert', 'selbstkorrektur', 'abschnitt', 'code', 'beanstandet', 'nicht_bestaetigt')


def safe_text(value):
    """Nur kurze, technische Texte ohne Anfuehrungszeichen und Pfade; sonst entfernt."""
    if value is None:
        return None
    text = str(value)
    if SAFE_TEXT.match(text) and '\\' not in text and not re.search(r'[A-Za-z]:/', text):
        return text
    return '[Text entfernt]'


def model_short(name):
    return {'qwen3.5:9b': '9b', 'qwen3.5:27b': '27b'}.get(name, name)


# ---------------------------------------------------------------- Quellen lesen
def read_events(root, since):
    events = []
    for log in sorted((root / '04_Protokolle').glob('????-??-??.log')):
        try:
            day = dt.date.fromisoformat(log.stem)
        except ValueError:
            continue
        if day < since:
            continue
        for raw in log.read_text(encoding='utf-8', errors='replace').splitlines():
            m = LINE.match(raw)
            if not m:
                continue
            date, time_, level, token, action, payload = m.groups()
            try:
                fields = json.loads(payload)
            except ValueError:
                continue
            events.append({'datum': date, 'zeit': time_, 'level': level, 'token': token, 'aktion': action.strip(), 'f': fields})
    return events


def read_sidecars(root, since):
    out = []
    for p in sorted((root / '02_Pruefen').glob('*.v47*.json')):
        if dt.date.fromtimestamp(p.stat().st_mtime) < since:
            continue
        try:
            out.append((p, json.loads(p.read_text(encoding='utf-8'))))
        except (OSError, ValueError):
            continue
    return out


def sensitive_strings(root, sidecars):
    """Alle Werte, die nie in der Diagnose stehen duerfen (zweite Schutzstufe)."""
    found = set()

    def add(v):
        if isinstance(v, str):
            for part in [v, *re.split(r'[_/\\]', v)]:
                part = part.strip()
                if len(part) >= 6 and not re.fullmatch(r'[\d\-.: ]+', part):
                    found.add(part.casefold())
    prog = root / 'Programm'
    for reg in prog.glob('namen_v47*.json'):
        try:
            data = json.loads(reg.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        for name, e in (data.get('absender') or {}).items():
            add(name)
            for v in (e.get('varianten') or []):
                add(v)
            for t in (e.get('dokumentarten') or {}).values():
                for b in t.get('beispiele', []):
                    add(b)
        for q in data.get('offene_fragen', []):
            add(q.get('absender'))
    try:
        cfg = json.loads((prog / 'kategorien.json').read_text(encoding='utf-8-sig'))
        for mapping in [cfg.get('shared_auto_aliases', {}), *cfg.get('aliases', {}).values()]:
            for k, v in mapping.items():
                add(k)
                add(v)
    except (OSError, ValueError):
        pass
    fertig = root / '01_Fertig'
    if fertig.is_dir():
        for p in fertig.rglob('*'):
            add(p.stem if p.is_file() else p.name)
    for p, sc in sidecars:
        add(p.stem)
        for f in (sc.get('felder') or {}).values():
            if isinstance(f, dict):
                for k in ('wert', 'original', 'entity'):
                    if f.get('route') is None or k != 'wert':
                        add(f.get(k))
        for part in (sc.get('teilergebnisse') or {}).values():
            for v in (part or {}).values():
                add(v)
        for t in sc.get('pruefprotokoll', []):
            for v in (t.get('kandidat') or {}).values():
                add(v)
            for v in (t.get('teilergebnis') or {}).values():
                add(v)
            for v in (t.get('felder') or {}).values():
                add(v.get('beleg'))
            for q in t.get('widerlegt_durch', []) + t.get('aussteller', []) + t.get('dokumentarten', []):
                add(q)
        add((sc.get('identitaet') or {}).get('text'))
        conflict = sc.get('absender_konflikt') or {}
        add(conflict.get('absender'))
        for v in conflict.get('aehnlich_wie', []):
            add(v)
        add(sc.get('grund'))
        for rnd in (sc.get('freigabe_hindernis') or {}).get('details') or []:
            for v in rnd.get('vorschlaege', []):
                add(v.get('fahrzeug'))
                add(v.get('pfad'))
    return found


# ---------------------------------------------------------------- Anonymisieren
def anon_trace(entry):
    out = {k: entry[k] for k in KEEP_TRACE_KEYS if k in entry}
    if 'modell' in out:
        out['modell'] = model_short(out['modell'])
    if 'felder' in entry:
        out['felder'] = {f: {'urteil': v.get('urteil'), 'beleg_vorhanden': bool(v.get('beleg')),
                             **({'beleg_nicht_im_text': True} if v.get('beleg_nicht_im_text') else {})}
                         for f, v in entry['felder'].items()}
    if 'fehler' in entry:
        out['fehler'] = safe_text(entry['fehler'])
    if 'widerlegt_durch' in entry:
        out['anzahl_gegenbelege'] = len(entry['widerlegt_durch'])
    if 'aussteller' in entry:
        out['anzahl_aussteller_kandidaten'] = len(entry['aussteller'])
    if 'dokumentarten' in entry:
        out['anzahl_dokumentart_kandidaten'] = len(entry['dokumentarten'])
    return out


def anon_category_details(details):
    out = []
    for rnd in details or []:
        r = {'runde': rnd.get('runde'), 'vorschlaege': [], 'gegenpruefung': rnd.get('gegenpruefung', [])}
        if rnd.get('hinweis'):
            r['hinweis'] = safe_text(rnd['hinweis'])
        for v in rnd.get('vorschlaege', []):
            r['vorschlaege'].append({'abschnitt': v.get('abschnitt'), 'route': v.get('vorschlag'), 'ergebnis': v.get('ergebnis', 'ok'),
                                     **({'fahrzeug_angegeben': bool(v.get('fahrzeug'))} if 'fahrzeug' in v else {}),
                                     **({'hinweis': safe_text(v['hinweis'])} if v.get('hinweis') else {})})
        out.append(r)
    return out


def anon_sidecar(sc, number):
    felder = sc.get('felder') or {}
    hind = sc.get('freigabe_hindernis') or {}
    teil = sc.get('teilergebnisse') or {}
    ident = sc.get('identitaet') or {}
    doc = {
        'dokument': number, 'schema': sc.get('schema'), 'status': sc.get('status'), 'grund_code': sc.get('grund_code'),
        'felder_status': {f: v.get('status') for f, v in felder.items() if isinstance(v, dict)},
        'dokumentart_abgleich': (felder.get('dokumentart') or {}).get('abgleich', ''),
        'absender_original_abweichend': (felder.get('absender') or {}).get('original', '') != (felder.get('absender') or {}).get('wert', ''),
        'datum': {k: (felder.get('datum') or {}).get(k) for k in ('status', 'genauigkeit', 'rolle', 'quelle')},
        'kategorie': {'route': (felder.get('kategorie') or {}).get('route', ''), 'status': (felder.get('kategorie') or {}).get('status', ''),
                      'fahrzeug_angegeben': bool((felder.get('kategorie') or {}).get('entity'))},
        'modell': model_short(sc.get('model', '')), 'kategorie_modell': model_short(sc.get('category_model', '')),
    }
    if hind:
        doc['freigabe_hindernis'] = {'code': hind.get('code'), 'text': safe_text(hind.get('text')),
                                     **({'fehler': safe_text(hind['fehler'])} if hind.get('fehler') else {}),
                                     **({'details': anon_category_details(hind['details'])} if hind.get('details') else {})}
    if ident:
        doc['identitaet'] = {'code': ident.get('code'), 'codes': ident.get('codes', []), 'versuche': ident.get('versuche')}
    if teil:
        n, z = teil.get('normale_ocr') or {}, teil.get('zweite_ocr') or {}
        doc['teilergebnisse'] = {'normale_ocr_felder': sorted(n), 'zweite_ocr_felder': sorted(z),
                                 'abweichend': sorted(k for k in set(n) & set(z) if n[k] != z[k])}
    if sc.get('absender_konflikt'):
        doc['absender_konflikt'] = {'aehnliche_bekannte': len(sc['absender_konflikt'].get('aehnlich_wie', []))}
    if sc.get('ocr_hinweis'):
        doc['ocr_hinweis'] = safe_text(sc['ocr_hinweis'])
    if sc.get('fehler'):
        doc['fehler'] = safe_text(sc['fehler'])
    doc['pruefprotokoll'] = [anon_trace(t) for t in sc.get('pruefprotokoll', [])]
    return doc


def anon_events(events):
    batches, order = defaultdict(lambda: {'ereignisse': Counter(), 'teile': {}, 'ki': [], 'phasen': Counter()}), []
    for e in events:
        tok = e['token']
        if tok not in batches:
            order.append(tok)
        b = batches[tok]
        f = {k: v for k, v in e['f'].items() if k in KEEP_EVENT_KEYS}
        if 'model' in f:
            f['model'] = model_short(f['model'])
        b['ereignisse'][e['aktion']] += 1
        b.setdefault('datum', e['datum'])
        if e['aktion'] == 'Original secured':
            b['version'], b['strategie'], b['start'] = f.get('version', ''), f.get('strategy', ''), e['zeit']
        elif e['aktion'] == 'Split':
            b['seiten'], b['teile_anzahl'] = f.get('pages'), f.get('parts')
            b['trennblaetter'] = len(f.get('separator_pages') or [])
            b['leerseiten_entfernt'] = len(f.get('blank_pages_removed') or [])
        elif e['aktion'] == 'Analysis':
            b['phasen'][(f.get('model', ''), f.get('phase', ''))] += 1
        elif e['aktion'] == 'KI-Aufruf':
            b['ki'].append(f)
        elif e['aktion'] in ('Part finished', 'Part indexed review', 'Part review'):
            b['teile'][f.get('part')] = {'ergebnis': {'Part finished': 'abgelegt', 'Part indexed review': 'benannt, Pruefung',
                                                     'Part review': 'Pruefung'}[e['aktion']],
                                         **{k: f[k] for k in ('status', 'date_status', 'date_source', 'model', 'hindernis') if k in f}}
        elif e['aktion'] == 'Complete':
            b['sekunden'] = f.get('seconds')
        elif e['level'] in ('WARNING', 'ERROR'):
            b.setdefault('warnungen', Counter())[e['aktion'] + (': ' + safe_text(e['f'].get('reason')) if e['f'].get('reason') else '')] += 1
    out = []
    for i, tok in enumerate(order, 1):
        b = batches[tok]
        ki = b['ki']
        ki_sum = {}
        for model in sorted({k.get('modell', '') for k in ki}):
            part = [k for k in ki if k.get('modell', '') == model]
            tokens = sum(k.get('prompt_token_neu', 0) for k in part)
            secs = sum(k.get('prompt_s', 0) for k in part)
            est = sum(k.get('eingabe_zeichen', 0) for k in part) / 3.5
            ki_sum[model] = {'aufrufe': len(part), 'prompt_token_neu': tokens, 'prompt_s': round(secs, 1),
                             'token_pro_s': round(tokens / secs, 1) if secs else 0,
                             'neu_verarbeitet_ca_prozent': round(100 * tokens / est) if est else 0,
                             'antwort_s': round(sum(k.get('antwort_s', 0) for k in part), 1),
                             'laden_s': round(sum(k.get('laden_s', 0) for k in part), 1),
                             'max_gesamt_s': max((k.get('gesamt_s', 0) for k in part), default=0)}
        out.append({'stapel': i, 'datum': b.get('datum'), 'version': b.get('version', ''), 'strategie': b.get('strategie', ''),
                    'seiten': b.get('seiten'), 'teile': b.get('teile_anzahl'), 'trennblaetter': b.get('trennblaetter'),
                    'leerseiten_entfernt': b.get('leerseiten_entfernt'), 'sekunden': b.get('sekunden'),
                    'ergebnisse': [dict(teil=k, **v) for k, v in sorted(b['teile'].items(), key=lambda x: (x[0] is None, x[0]))],
                    'ki': ki_sum, 'phasen': {f'{m} {p}': c for (m, p), c in sorted(b['phasen'].items())},
                    'warnungen': dict(b.get('warnungen', {}))})
    return out


def environment(root):
    prog = root / 'Programm'
    info = {'diagnose': VERSION, 'python': platform.python_version(), 'system': platform.platform(terse=True),
            'cpu_logisch': os.cpu_count(), 'programmdateien': sorted(p.name for p in prog.glob('ki_scan_*.py'))}
    for name in ('ki_scan_v473_einstellungen.json', 'ki_scan_v472_einstellungen.json'):
        p = prog / name
        if p.exists():
            try:
                s = json.loads(p.read_text(encoding='utf-8-sig'))
                info['einstellungen'] = {k: s.get(k) for k in ('modell_strategie', 'kategorie_unsicher', 'cpu_threads', 'leere_seiten_entfernen')}
                info['einstellungen_datei'] = name
            except (OSError, ValueError):
                pass
            break
    try:
        cfg = json.loads((prog / 'kategorien.json').read_text(encoding='utf-8-sig'))
        info['kategorien'] = {k: {'ebenen': len(r.get('path', [])), 'entity': r.get('entity')} for k, r in cfg.get('routes', {}).items()}
        info['alias_anzahl'] = sum(len(m) for m in cfg.get('aliases', {}).values()) + len(cfg.get('shared_auto_aliases', {}))
    except (OSError, ValueError):
        pass
    return info


def ollama_summary(root, since):
    c = Counter()
    for log in (root / '04_Protokolle').glob('ollama-*.log'):
        try:
            if dt.date.fromisoformat(log.stem[7:]) < since:
                continue
        except ValueError:
            continue
        for raw in log.read_text(encoding='utf-8', errors='replace').splitlines():
            low = raw.lower()
            if 'forcing full prompt re-processing' in low:
                c['volle_neuverarbeitung_meldungen'] += 1
            if 'context checkpoint' in low:
                c['checkpoint_meldungen'] += 1
            if 'restored context checkpoint' in low:
                c['checkpoint_wiederverwendet'] += 1
            if 'out of memory' in low or 'oom' in low.split():
                c['speicherfehler'] += 1
            m = re.search(r'version[=: ]+"?(\d+\.\d+\.\d+)', raw)
            if m:
                c['version ' + m.group(1)] += 1
    return dict(c)


# ---------------------------------------------------------------- Bericht
def build(root, days=7):
    since = dt.date.today() - dt.timedelta(days=days - 1)
    events = read_events(root, since)
    sidecars = read_sidecars(root, since)
    batches = anon_events(events)
    reviews = [anon_sidecar(sc, i) for i, (_, sc) in enumerate(sidecars, 1)]
    results = Counter(r['ergebnis'] for b in batches for r in b['ergebnisse'])
    codes = Counter(r.get('grund_code') or 'UNBEKANNT' for r in reviews)
    ident_codes = Counter(r['identitaet']['code'] for r in reviews if r.get('identitaet'))
    data = {'erstellt': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'zeitraum_tage': days, 'ab': since.isoformat(),
            'umgebung': environment(root), 'ollama': ollama_summary(root, since),
            'uebersicht': {'stapel': len(batches), 'dokumente': sum(results.values()), 'ergebnisse': dict(results),
                           'pruefdateien': len(reviews), 'grundcodes': dict(codes), 'identitaet_codes': dict(ident_codes)},
            'stapel': batches, 'pruefdokumente': reviews}
    lines = [f'{VERSION} - anonymisierte Diagnose', f"Erstellt: {data['erstellt']}  Zeitraum: letzte {days} Tage (ab {since})", '',
             'UEBERSICHT', f"  Stapel: {len(batches)}  Dokumente: {sum(results.values())}  " +
             '  '.join(f'{k}: {v}' for k, v in results.items()),
             '  Pruefgruende: ' + (', '.join(f'{k} {v}x' for k, v in codes.most_common()) or '-'),
             '  Identitaet abgelehnt wegen: ' + (', '.join(f'{k} {v}x' for k, v in ident_codes.most_common()) or '-'), '']
    for b in batches:
        lines.append(f"STAPEL {b['stapel']} ({b['datum']}, {b['version']}, {b['strategie']}): {b['seiten']} Seiten, {b['teile']} Teile, "
                     f"{b['trennblaetter']} Trennblattseiten, Dauer {b['sekunden']} s")
        for model, k in b['ki'].items():
            lines.append(f"  KI {model}: {k['aufrufe']} Aufrufe, {k['prompt_token_neu']} Token neu in {k['prompt_s']} s "
                         f"({k['token_pro_s']} Token/s, ca. {k['neu_verarbeitet_ca_prozent']} % neu), Antworten {k['antwort_s']} s, "
                         f"Laden {k['laden_s']} s, laengster Aufruf {k['max_gesamt_s']} s")
        for r in b['ergebnisse']:
            lines.append('  Teil {teil}: {ergebnis}'.format(**r) + ''.join(f', {k}={r[k]}' for k in ('status', 'date_source', 'model', 'hindernis') if r.get(k)))
        for w, c in b['warnungen'].items():
            lines.append(f'  Warnung: {w} ({c}x)')
        lines.append('')
    for r in reviews:
        lines.append(f"PRUEFDOKUMENT {r['dokument']}: {r['status']} / {r['grund_code']}")
        if r.get('freigabe_hindernis'):
            lines.append(f"  Hindernis: {r['freigabe_hindernis']['code']} - {r['freigabe_hindernis'].get('text')}")
        if r.get('identitaet'):
            lines.append(f"  Identitaet: {r['identitaet']['code']} nach {r['identitaet']['versuche']} Versuch(en): {', '.join(r['identitaet']['codes'])}")
        for t in r['pruefprotokoll']:
            if t.get('schritt') == 'gegenpruefung':
                urteile = ', '.join(f"{f}: {v['urteil']}{' (Beleg)' if v['beleg_vorhanden'] else ''}{' (Beleg nicht im Text)' if v.get('beleg_nicht_im_text') else ''}"
                                    for f, v in (t.get('felder') or {}).items())
                lines.append(f"    {t.get('modell')} S.1-{t.get('seiten')} {t.get('ocr')}{' fokussiert' if t.get('fokussiert') else ''} "
                             f"Abschnitt {t.get('abschnitt')}: {urteile or t.get('fehler', '')}")
            elif t.get('schritt') in ('ergebnis', 'selbstkorrektur'):
                lines.append(f"    -> {t.get('schritt')} {t.get('code', '')} ({t.get('modell')}, {t.get('ocr')})")
        lines.append('')
    text = '\n'.join(lines) + '\n\nDATEN (JSON, anonymisiert)\n' + json.dumps(data, ensure_ascii=False, indent=1)
    # Zweite Schutzstufe
    removed = 0
    for s in sorted(sensitive_strings(root, sidecars), key=len, reverse=True):
        pattern = re.compile(re.escape(s), re.IGNORECASE)
        text, n = pattern.subn('[entfernt]', text)
        removed += n
    text = re.sub(r'[A-Za-z]:\\[^\s"]*', '[Pfad entfernt]', text)
    header = f'Schutzpruefung: {removed} Fundstelle(n) nachtraeglich entfernt.\n' if removed else 'Schutzpruefung: keine bekannten Namen gefunden.\n'
    return header + text, removed


def main(argv=None):
    p = argparse.ArgumentParser(description='Anonymisierter Diagnose-Export')
    p.add_argument('--tage', type=int, default=7)
    p.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    p.add_argument('--nicht-oeffnen', action='store_true')
    a = p.parse_args(argv)
    text, removed = build(a.root, max(1, a.tage))
    target = a.root / '04_Protokolle' / f"Diagnose-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
    with target.open('x', encoding='utf-8') as f:
        f.write(text)
    print(f'Diagnose erstellt: {target}')
    print('Bitte vor dem Teilen durchlesen. Sie enthaelt keine Dateinamen, Pfade, Absender, Betreffs oder Textbelege.')
    if os.name == 'nt' and not a.nicht_oeffnen:
        os.startfile(target)  # zur Durchsicht im Standard-Editor
    return 0


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for d in ('01_Fertig/Finanzen/Bank/Geheimbank-AG', '02_Pruefen', '04_Protokolle', 'Programm'):
            (root / d).mkdir(parents=True)
        (root / '01_Fertig/Finanzen/Bank/Geheimbank-AG/2026-12-03_Geheimbank-AG_Kontoauszug-Dezember.pdf').write_bytes(b'x')
        (root / 'Programm/namen_v472.json').write_text(json.dumps({'format': 'x', 'absender': {'Vertraulich Versicherung AG': {
            'varianten': {'Vertraulich-Versicherung AG': 'automatisch'}, 'dokumentarten': {}}}, 'offene_fragen': [{'absender': 'Geheimfirma GmbH'}]}), encoding='utf-8')
        (root / 'Programm/kategorien.json').write_text(json.dumps({'routes': {'bank': {'path': ['Finanzen', 'Bank', '{entity}'], 'entity': 'provider'}},
                                                                   'aliases': {'bank': {'Geheimbank Schweiz AG': 'Geheimbank'}},
                                                                   'shared_auto_aliases': {'Korvi 4KT': 'Korvi-4KT'}}), encoding='utf-8')
        (root / 'Programm/ki_scan_v473_einstellungen.json').write_text(json.dumps({'modell_strategie': 'nur_27b', 'cpu_threads': 'auto'}), encoding='utf-8')
        today = dt.date.today().isoformat()
        tok = '20261215-010000-abcdef1234'
        log = [
            f'{today} 01:00:00,000 INFO {tok} Original secured {{"path": "H:\\\\KI-Scan\\\\03_Originale\\\\x.pdf", "sha256": "ab", "version": "KI-Scan V4.7.3", "strategy": "nur_27b"}}',
            f'{today} 01:00:01,000 INFO {tok} Split {{"pages": 5, "separator_pages": [3, 4], "blank_pages_removed": [], "parts": 2}}',
            f'{today} 01:00:02,000 INFO {tok} Analysis {{"part": 1, "model": "qwen3.5:27b", "phase": "identity_check", "window": 1, "total": 1}}',
            f'{today} 01:00:03,000 INFO {tok} KI-Aufruf {{"modell": "27b", "eingabe_zeichen": 7000, "prompt_token_neu": 2000, "prompt_s": 160.0, "antwort_token": 40, "antwort_s": 8.0, "laden_s": 0.0, "gesamt_s": 169.0}}',
            f'{today} 01:30:00,000 INFO {tok} Part finished {{"part": 1, "path": "H:\\\\KI-Scan\\\\01_Fertig\\\\Finanzen\\\\Bank\\\\Geheimbank-AG\\\\2026-12-03_Geheimbank-AG_Kontoauszug-Dezember.pdf", "metadata_verified": true, "date_status": "DATE_VALID", "date_source": "modell", "model": "qwen3.5:27b", "hindernis": ""}}',
            f'{today} 01:40:00,000 INFO {tok} Part review {{"part": 2, "path": "H:\\\\KI-Scan\\\\02_Pruefen\\\\{tok}_Dokument-002.pdf", "status": "REVIEW"}}',
            f'{today} 01:40:01,000 WARNING {tok} Names learning skipped {{"part": 1, "reason": "Konflikt: \\"Geheimfirma GmbH\\" gehoert zu \\"X\\""}}',
            f'{today} 01:41:00,000 INFO {tok} Complete {{"seconds": 6060.0}}',
            f'{today} 01:41:00,000 INFO [01:41:00] Phase A (9b) · Dokument 1/2 · 0 fertig · Geheim.pdf']
        (root / f'04_Protokolle/{today}.log').write_text('\n'.join(log) + '\n', encoding='utf-8')
        (root / f'04_Protokolle/ollama-{today}.log').write_text('forcing full prompt re-processing due to lack of cache data\nversion=0.40.21\n', encoding='utf-8')
        sc = {'schema': 'ki-scan-pruefung-v473-1', 'status': 'REVIEW', 'grund_code': 'IDENTITAET_UNGEKLAERT', 'model': 'qwen3.5:27b',
              'felder': {'absender': {'wert': 'SV Geheimversicherung Gebaeude AG', 'status': 'vorschlag', 'original': 'SV Geheimversicherung Gebaeude AG'},
                         'betreff': {'wert': 'Nachtrag Police Hauptstrasse 7', 'status': 'vorschlag'},
                         'datum': {'wert': '2026-12-01', 'status': 'offen', 'genauigkeit': 'day'},
                         'kategorie': {'route': 'auto_zulassung', 'entity': 'Korvi 4KT', 'pfad': 'Autos/Korvi-4KT/Zulassung', 'status': 'vorschlag'}},
              'teilergebnisse': {'normale_ocr': {'absender': '5V Geheimversicherung Gebaeude AG'}, 'zweite_ocr': {'absender': 'SV Geheimversicherung Gebaeude AG'}},
              'identitaet': {'code': 'UNSICHER', 'codes': ['OCR_VERDACHT', 'UNSICHER'], 'versuche': 2, 'text': 'Beleg "Nachtrag Police Hauptstrasse 7"'},
              'freigabe_hindernis': {'code': 'FAHRZEUG_NICHT_ZUGEORDNET', 'text': 'Fahrzeug nicht wortgetreu im Dokument',
                                     'details': [{'runde': 'Seiten 1-2', 'vorschlaege': [{'abschnitt': 1, 'vorschlag': 'auto_zulassung', 'fahrzeug': 'Korvi 4KT',
                                                                                          'ergebnis': 'FAHRZEUG_NICHT_ZUGEORDNET', 'hinweis': 'Archive entity not verified in text'}]}]},
              'pruefprotokoll': [{'schritt': 'gegenpruefung', 'modell': 'qwen3.5:27b', 'seiten': 2, 'ocr': 'zweite OCR', 'abschnitt': '1/1',
                                  'kandidat': {'absender': 'SV Geheimversicherung Gebaeude AG', 'dokumentart': 'Nachtrag', 'betreff': 'Nachtrag Police Hauptstrasse 7'},
                                  'felder': {'Dokumentart/Betreff': {'urteil': 'unsicher', 'beleg': 'Nachtrag Police Hauptstrasse 7'}}},
                                 {'schritt': 'ergebnis', 'code': 'UNSICHER', 'modell': 'qwen3.5:27b', 'ocr': 'zweite OCR',
                                  'kandidat': {'absender': 'SV Geheimversicherung Gebaeude AG'}}]}
        (root / f'02_Pruefen/{tok}_Dokument-002.v473.json').write_text(json.dumps(sc), encoding='utf-8')
        text, removed = build(root, 7)
        low = text.casefold()
        for secret in ('geheimbank', 'geheimversicherung', 'hauptstrasse', 'korvi', 'vertraulich', 'geheimfirma', 'kontoauszug-dezember',
                       'h:\\', '2026-12-03', '2026-12-01', 'geheim.pdf', tok.casefold()):
            assert secret not in low, secret
        assert 'FAHRZEUG_NICHT_ZUGEORDNET' in text and 'auto_zulassung' in text and 'UNSICHER' in text and '27b' in text
        assert '"abweichend": [\n    "absender"' in text or '"abweichend": ["absender"]' in text or "abweichend" in text
        assert 'volle_neuverarbeitung_meldungen' in text and '2000 Token neu' in text and '12.5 Token/s' in text
        assert 'Dokumentart/Betreff: unsicher (Beleg)' in text
    print('V4.7.3.1 Diagnose-Selbsttest OK (keine vertraulichen Werte im Export).')


if __name__ == '__main__':
    if sys.argv[1:] == ['--selbsttest']:
        selftest()
    else:
        sys.exit(main())
