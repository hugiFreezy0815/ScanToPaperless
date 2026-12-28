"""KI-Scan V4.8.0 - lokale Ursachenanalyse der realen Verarbeitung (Zusatzwerkzeug zu K9, aendert keine Verarbeitung).

Fuehrt fuer die Testkopien in 06_Bewertung die unveraenderte K9-Verarbeitung (wie der Vergleichstest) und optional den
V4.7.3-Analysekern aus und zeichnet dabei auf:
  - die tatsaechlich verwendeten Texte je Seite (K9-Analysetext raeumlich, zweite Lesart, Scannertext,
    Tesseract-Blockfolge, V4.7.3-Text),
  - Datums-, Fahrzeug- und Dokumentart-Kandidaten mit den deterministischen Zwischenergebnissen,
  - jede KI-Anfrage mit Eingabe, Antwort und Dauer,
  - je Feld, an welcher Stufe die Referenzinformation verloren geht (V4.7.3 und K9 nebeneinander).

Datenschutz:
  * Alles mit Dokumentinhalt bleibt LOKAL in 04_Protokolle/Ursachenanalyse-<Zeit>/ (nicht im Diagnoseexport;
    nach der Auswertung loeschen).
  * Zum Weitergeben ist nur 04_Protokolle/Ursachenanalyse-anonym-<Zeit>.json bestimmt: nur Codes, Zahlen und
    Wahrheitswerte. Vor dem Schreiben wird automatisch geprueft, dass kein Wort aus den Dokumenttexten oder
    Referenzwerten darin vorkommt; sonst wird die Datei nicht geschrieben.
  * Originale und Testkopien werden nicht veraendert (Pruefsumme vorher/nachher), kein Lernen, keine Ablage.

Aufruf (im Programmordner, mit der Python-Umgebung von KI-Scan):
  python ki_scan_ursache_v480.py --ohne-ki [Ordner]        nur Texte und Regeln, ohne Ollama (wenige Minuten)
  python ki_scan_ursache_v480.py [Ordner] [--mit-v473]     zusaetzlich KI (K9; mit --mit-v473 auch V4.7.3-Kern)
  python ki_scan_ursache_v480.py --details <V480-...-Details.json | neueste> [Ordner]   K10: vorhandene Vergleichstest-Details
        gegen erwartet.csv und Namensregister auswerten (ohne KI, Sekunden)
  python ki_scan_ursache_v480.py --selbsttest
"""
import csv
import datetime as dt
import json
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ki_scan_base_v480 as base           # noqa: E402
import ki_scan_v480 as scan                # noqa: E402
import ki_scan_core_v480 as core           # noqa: E402
import ki_scan_core_v473 as core73         # noqa: E402
import ki_scan_rules_v480 as rules         # noqa: E402
import ki_scan_model_v480 as model         # noqa: E402
import ki_scan_naming_v480 as naming       # noqa: E402
import ki_scan_names_v472 as names         # noqa: E402
import ki_scan_ocr_v480 as ocr             # noqa: E402
from ki_scan_ocr_repair_v46 import recover_pages, recognise   # noqa: E402
from ki_scan_date_v46 import normalize     # noqa: E402

FIELDS = ('datum', 'absender', 'dokumentart', 'betreff', 'archivpfad')
MONTHS = ('januar', 'februar', 'maerz', 'april', 'mai', 'juni', 'juli', 'august', 'september', 'oktober', 'november', 'dezember')
VERSION_TOOL = 'ursachenanalyse-1'


# ---------------------------------------------------------------- Aufzeichnung der KI-Aufrufe
class Tracer:
    """Zeichnet jede KI-Anfrage auf (Weg, Dokument, Zweck, Eingabe, Antwort, Dauer). Nur lokal."""

    def __init__(self):
        self.calls, self.path, self.doc = [], '', ''
        self._orig = None

    def _record(self, m, system, payload, schema, fn):
        rec = {'weg': self.path, 'dokument': self.doc, 'modell': m, 'zweck': model.purpose_of(system), 'aufgabe': system,
               'eingabe': payload, 'felder': sorted((schema or {}).get('properties', {}))}
        t = time.monotonic()
        try:
            rec['antwort'] = fn()
            return rec['antwort']
        except Exception as exc:
            rec['fehler'] = type(exc).__name__
            raise
        finally:
            rec['sekunden'] = round(time.monotonic() - t, 2)
            self.calls.append(rec)

    def install(self):
        """Echtes Modell: Klassenmethode umhuellen (isinstance-Pruefungen der Verarbeitung bleiben gueltig)."""
        if self._orig is not None:
            return
        orig, tracer = model.Model.__call__, self
        self._orig = orig

        def traced(self_, m, system, payload, schema):
            return tracer._record(m, system, payload, schema, lambda: orig(self_, m, system, payload, schema))
        model.Model.__call__ = traced

    def uninstall(self):
        if self._orig is not None:
            model.Model.__call__ = self._orig
            self._orig = None

    def wrap(self, call):
        """Test-/Ersatzmodell (Funktion) umhuellen."""
        if call is None or isinstance(call, model.Model):
            return call
        return lambda m, system, payload, schema: self._record(m, system, payload, schema, lambda: call(m, system, payload, schema))


# ---------------------------------------------------------------- Hilfen
def read_expected(folder):
    p = Path(folder) / 'erwartet.csv'
    if not p.exists():
        return {}
    with p.open(encoding='utf-8-sig', newline='') as f:
        return {r['datei']: r for r in csv.DictReader(f, delimiter=';')}


def date_forms(iso):
    """Schreibweisen eines Referenzdatums fuer die Suche im Text (normalisiert)."""
    try:
        d = dt.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return []
    return [f'{d.day:02d}.{d.month:02d}.{d.year}', f'{d.day}.{d.month}.{d.year}', f'{d.day:02d}.{d.month:02d}.{d.year % 100:02d}',
            f'{d.day}. {MONTHS[d.month - 1]} {d.year}', f'{d.day}.{MONTHS[d.month - 1]} {d.year}',
            f'{d.day}. {MONTHS[d.month - 1].replace("ae", "a")} {d.year}', f'{d.day:02d}/{d.month:02d}/{d.year}']


def find_lines(pages, forms):
    """(seite, zeile) aller Zeilen, die eine der Schreibweisen enthalten."""
    out = []
    for p, text in enumerate(pages or [], 1):
        for i, ln in enumerate((text or '').split('\n'), 1):
            n = ' '.join(normalize(ln).split())
            if any(f in n for f in forms):
                out.append((p, i))
    return out


def label_near(lines, i):
    """Beschriftung zum Datum in Zeile i (0-basiert): gleiche Zeile / Abstand zur naechsten Beschriftungszeile oberhalb."""
    words = [w for w in core.LABELS if len(w) > 4]
    same = any(w in normalize(lines[i]) for w in words)
    dist, blanks = None, 0
    for j in range(i - 1, max(-1, i - 15), -1):
        if not lines[j].strip():
            blanks += 1
            continue
        if any(w in normalize(lines[j]) for w in words):
            dist = i - j
            break
    return same, dist, blanks


def expected_vehicle(cfg, archivpfad):
    """Erwartetes Fahrzeug aus dem Referenz-Archivpfad (Autos/<Ordner>/...): Ordner und bekannte Bezeichnungen."""
    parts = (archivpfad or '').strip('/').split('/')
    if len(parts) < 2 or parts[0] != 'Autos':
        return None, []
    folder = parts[1]
    keys = [k for k, v in rules.known_vehicles(cfg).items() if v == folder]
    return folder, sorted(keys, key=len)


def vehicle_lines(pages, key):
    """Struktur der Zeilen, die das Basismodell (letztes Wort der kuerzesten bekannten Bezeichnung) enthalten."""
    tk = rules.tokens(key)
    if len(tk) < 2:
        return []
    brand, code = tk[:-1], tk[-1]
    out = []
    for p, text in enumerate(pages or [], 1):
        lines = (text or '').split('\n')
        for i, ln in enumerate(lines):
            if code not in rules.tokens(ln):
                continue
            brand_rows = [j for j in range(max(0, i - 6), min(len(lines), i + 7)) if rules.tokens(lines[j])[:0] == []
                          and any(rules.tokens(lines[j])[k:k + len(brand)] == brand for k in range(len(rules.tokens(lines[j]))))]
            nearest = min((abs(j - i) for j in brand_rows), default=None)
            between = lines[min(i, i - (nearest or 0)):max(i, i + (nearest or 0)) + 1] if nearest is not None else []
            out.append({'seite': p, 'zeile': i + 1, 'text': ln, 'zellen': len(rules._cells(ln)),
                        'feld_rolle': next((r for r, _v in rules._line_fields(ln)), ''),
                        'marke_gleiche_zeile': nearest == 0, 'marke_abstand_zeilen': nearest,
                        'leerzeilen_dazwischen': sum(1 for x in between if not x.strip()),
                        'beilage_zeile': 'beilage' in rules.fold(ln) or 'anhang' in rules.fold(ln)})
    return out


def tok_overlap(want, got):
    w = {t for t in rules.tokens(want) if len(t) >= 3}
    g = set(rules.tokens(got))
    return len(w), len(w & g)


def classify_answer(rec, ref_date, exp):
    """Ergebnisklasse einer KI-Antwort bezogen auf die Referenz (nur Codes)."""
    a, z = rec.get('antwort'), rec['zweck']
    if 'fehler' in rec:
        return 'fehler_' + rec['fehler']
    if not isinstance(a, dict):
        return 'unbekannt'
    if 'selection' in a:
        try:
            data = json.loads(rec['eingabe'])
            opt = {o['id']: o['value'] for o in data.get('options', [])}
        except (ValueError, TypeError, KeyError):
            opt = {}
        if not a.get('selection'):
            return 'keine_auswahl'
        v = opt.get(a['selection'])
        return ('referenz' if v == ref_date else 'anderes_datum') + ':' + str(a.get('role', ''))
    if 'sender_ref' in a:
        return ('absender_' + ('gleich' if scan_same(a.get('absender'), exp.get('absender')) else 'anders') +
                '|art_' + ('gleich' if scan_same(a.get('dokumentart'), exp.get('dokumentart')) else 'anders'))
    if 'issuer' in a:
        return f"issuer_{a.get('issuer')}|subject_{a.get('subject')}"
    if 'route' in a:
        return 'route_' + ('gesetzt' if a.get('route') else 'keine') + '|fahrzeug_' + ('ja' if a.get('entity') else 'nein')
    if 'verdict' in a:
        return 'verdict_' + str(a['verdict'])
    if 'subject' in a:
        return 'subject_' + str(a['subject'])
    if 'auswahl' in a:
        return 'registerauswahl_' + ('ja' if a['auswahl'] else 'nein')
    return z


def scan_same(a, b):
    return ' '.join(rules.tokens(a or '')) == ' '.join(rules.tokens(b or '')) and bool(b)


# ---------------------------------------------------------------- Laeufe
def run_k9(root, paths, call, tracer, settings, tmp):
    config = scan.runtime_config(root, settings)
    registry = names.Registry.load(root / 'Programm' / scan.NAMES_FILE).copy()
    reporter = scan.Reporter(scan.LOG, root / 'Programm' / scan.STATUS_FILE)
    items = scan.prepare_batch(paths, Path(tmp), settings, root, 'ursachenanalyse', reporter, base.StepTimer(), registry, config)
    for item, path in zip(items, paths):
        item.update(path=path, name=path.name, pages_vor_ki=list(item.get('pages') or []), alt_vor_ki=list(item.get('alt_pages') or []))
    if call is not None:
        tracer.path = 'k9'
        names_by_n = {it['n']: it['name'] for it in items}
        if isinstance(call, model.Model):
            orig_begin = call.begin_document

            def begin(**ctx):
                tracer.doc = names_by_n.get(ctx.get('teil'), '')
                return orig_begin(**ctx)
            call.begin_document = begin
        else:  # Ersatzmodell ohne Dokumentkontext: Zuordnung nur bei einem Dokument eindeutig
            tracer.doc = items[0]['name'] if len(items) == 1 else '(Ersatzmodell)'
        scan.analyse_items(items, config, call, registry, settings, lambda it: reporter.event, reporter, None, 'ursachenanalyse')
        if isinstance(call, model.Model):
            call.begin_document = orig_begin
    return items, config


def run_v473(root, paths, call73, tracer, config):
    """V4.7.3-Analysekern: Scannertext, Tesseract nur fuer leere/auffaellige Seiten (recover_pages), Stufen wie V4.7.3."""
    registry = names.Registry.load(root / 'Programm' / scan.NAMES_FILE).copy()
    try:
        exe = ocr.tesseract_exe()
    except (OSError, FileNotFoundError):
        exe = None
    out = []
    for n, p in enumerate(paths, 1):
        item = {'n': n, 'name': p.name, 'sha256': base.sha256(p)}
        try:
            texts, report = recover_pages(p, ocr=(lambda page: recognise(page, exe=exe)) if exe else recognise)
        except Exception as exc:   # Werkzeug: jeder Fehler wird festgehalten, nichts bricht die Analyse ab
            item['fehler_text'] = type(exc).__name__
            out.append(item)
            continue
        item.update(pages=texts, report=report, pages_vor_ki=list(texts))
        if call73 is not None:
            tracer.path, tracer.doc = 'v473', p.name
            if isinstance(call73, model.Model):
                call73.begin_document(teil=n, phase='V4.7.3')
            try:
                core73.stage_small(item, config, call73, registry, core73.quiet)
                if item.get('todo'):
                    core73.stage_large(item, p, config, call73, registry, core73.quiet)
            except Exception as exc:
                item['fehler_ki'] = type(exc).__name__
                item['fehler_ki_detail'] = traceback.format_exc(limit=3)
        out.append(item)
    return out


# ---------------------------------------------------------------- Auswertung je Dokument
def analyse_doc(item, item73, exp, cfg, calls, xmp):
    """Feldweise Verlustspur. Rueckgabe (lokal, anonym)."""
    res = item.get('ocr_result')
    variants = {'k9_analyse': item.get('pages_vor_ki') or [], 'k9_zweite_lesart': item.get('alt_vor_ki') or [],
                'scanner': [p.scanner_text for p in res.pages] if res else [],
                'tesseract_block': [getattr(p, 'ocr_block_text', '') or '' for p in res.pages] if res else [],
                'v473': (item73 or {}).get('pages_vor_ki') or []}
    loc, anon = {'texte': variants}, {}
    anon['seiten'] = [{'quelle': p.source, 'grund': p.reason, 'zeilen_scanner': len(p.scanner_text.splitlines()),
                       'zeilen_k9': len((p.ocr_text or '').splitlines()), 'zeilen_mit_spalten_k9': sum(
                           1 for x in (p.ocr_text or '').splitlines() if len(rules._cells(x)) >= 2)} for p in res.pages] if res else []
    row, row73 = item.get('row') or {}, (item73 or {}).get('row') or {}
    idx, idx73 = row.get('index') or {}, row73.get('index') or {}

    # ---- Datum
    ref = (exp.get('datum') or '').strip()
    forms = date_forms(ref)
    dl, da = {}, {}
    for name, pages in variants.items():
        hits = find_lines(pages, forms)
        e = {'im_text': bool(hits), 'fundstellen': len(hits)}
        el = {'zeilen': []}
        if pages:
            try:
                opts = core.date_candidates(pages)
            except Exception:
                opts = []
            cand = [o for o in opts if o['value'] == ref]
            e.update(kandidaten=len(opts), kandidaten_tag=sum(o['precision'] == 'day' for o in opts), referenz_kandidat=bool(cand),
                     referenz_hinweis=(cand[0].get('hinweis') or 'keiner') if cand else '',
                     referenz_hinweisquelle=(cand[0].get('hinweis_quelle') or '') if cand else '')
            try:
                r = core.rule_date(pages, opts)
            except Exception:
                r = None
            e['regel_k9'] = ('referenz' if r and r.get('datum') == ref else 'anderes' if r and r.get('datum') else 'keine') + \
                (':' + r.get('date_rule', '') if r and r.get('date_rule') else '')
            try:
                r73 = core73.rule_date(pages, core73.calendar_options(pages))
            except Exception:
                r73 = None
            e['regel_v473'] = 'referenz' if r73 and r73.get('datum') == ref else 'anderes' if r73 else 'keine'
            for p, z in hits[:4]:
                lines = pages[p - 1].split('\n')
                same, dist, blanks = label_near(lines, z - 1)
                e.setdefault('beschriftung', []).append({'gleiche_zeile': same, 'abstand_zeilen': dist, 'leerzeilen': blanks,
                                                         'zellen': len(rules._cells(lines[z - 1]))})
                el['zeilen'].append({'seite': p, 'zeile': z, 'davor': lines[max(0, z - 4):z - 1], 'text': lines[z - 1],
                                     'danach': lines[z:z + 2]})
            el['kandidaten'] = [{k: o.get(k) for k in ('page', 'zeile', 'value', 'precision', 'hinweis', 'hinweis_quelle')} for o in opts[:40]]
        dl[name], da[name] = el, e
    for path, ix in (('k9', idx), ('v473', idx73)):
        da['ergebnis_' + path] = {'referenz': ix.get('datum') == ref, 'status': ix.get('date_status', ''), 'quelle': ix.get('date_source', ''),
                                  'grund': ix.get('date_grund', ''), 'vorhanden': bool(ix)}
    da['xmp_v473_historisch'] = {'referenz': (xmp.get('documentdate') or '') == ref, 'quelle': xmp.get('documentDateSource', '')}
    loc['datum'], anon['datum'] = dl, da

    # ---- Fahrzeug
    folder, keys = expected_vehicle(cfg, exp.get('archivpfad'))
    if folder:
        fl, fa = {}, {'erwartet_fahrzeug': True, 'bekannte_bezeichnungen': len(keys)}
        props = {('k9' if c['weg'] == 'k9' else 'v473'): [] for c in calls}
        for c in calls:
            if isinstance(c.get('antwort'), dict) and 'route' in c['antwort'] and c['antwort'].get('entity'):
                props.setdefault(c['weg'], []).append(c['antwort']['entity'])
        for name in ('k9_analyse', 'k9_zweite_lesart', 'scanner', 'v473'):
            pages = variants[name]
            if not pages:
                continue
            structure = vehicle_lines(pages, keys[0]) if keys else []
            fl[name] = {'zeilen': structure}
            fa[name] = {'zeilen_mit_modell': len(structure),
                        'struktur': [{k: v for k, v in s.items() if k != 'text'} for s in structure[:6]],
                        'pruefung_basis': rules.vehicle_check(keys[0], '\n\n'.join(pages), cfg)['code'] if keys else ''}
        full = '\n\n'.join(variants['k9_analyse'])
        alt = '\n\n'.join(variants['k9_zweite_lesart']) if variants['k9_zweite_lesart'] != variants['k9_analyse'] else None
        checks = []
        for path, ents in props.items():
            for ent in dict.fromkeys(ents):
                r = rules.vehicle_check(ent, full if path == 'k9' else '\n\n'.join(variants['v473']), cfg,
                                        alt_text=alt if path == 'k9' else None)
                tl, th = tok_overlap(keys[0] if keys else '', ent)
                checks.append({'weg': path, 'vorschlag_enthaelt_basis': th == tl and tl > 0, 'code': r['code'], 'belegart': r.get('art', ''),
                               'basis': bool(r.get('basis')), 'variante': r.get('variante')})
                fl.setdefault('vorschlaege', []).append({'weg': path, 'vorschlag': ent, 'ergebnis': {k: v for k, v in r.items() if k != 'teile'}})
        fa['vorschlaege'] = checks
        fa['ergebnis_k9'] = {'pfad_referenz': (row.get('proposed_path') or (row.get('category_proposal') or {}).get('pfad') or '') ==
                             exp.get('archivpfad'), 'code': (row.get('fahrzeug_pruefung') or {}).get('code', '') or
                             (row.get('freigabe') or {}).get('code', '')}
        fa['ergebnis_v473'] = {'pfad_referenz': (row73.get('proposed_path') or '') == exp.get('archivpfad'),
                               'code': (row73.get('freigabe') or {}).get('code', ''), 'vorhanden': bool(row73)}
        loc['fahrzeug'], anon['fahrzeug'] = fl, fa

    # ---- Dokumentart und Betreff
    da2, dl2 = {}, {}
    for name in ('k9_analyse', 'scanner', 'v473'):
        pages = variants[name]
        if not pages:
            continue
        ev = rules.doctype_evidence(pages, exp.get('dokumentart', ''), exp.get('betreff', ''))
        heads = [{'seite': p, 'zeile': i, 'zelle': t} for p, i, t, _n in rules._headings(pages)][:25]
        tl, th = tok_overlap(exp.get('dokumentart', '') + ' ' + exp.get('betreff', ''), '\n'.join(pages))
        da2[name] = {'urteil_referenzart': ev['urteil'], 'ueberschriften': len(heads), 'referenzwoerter': tl, 'davon_im_text': th}
        dl2[name] = {'beleg': ev, 'ueberschriften': heads}
    for path, r, ix in (('k9', row, idx), ('v473', row73, idx73)):
        tl, th = tok_overlap(exp.get('betreff', ''), ix.get('betreff', ''))
        da2['ergebnis_' + path] = {'art_gleich': scan_same(ix.get('dokumentart'), exp.get('dokumentart')),
                                   'betreff_woerter': tl, 'betreff_woerter_erhalten': th,
                                   'ueberschrift_urteil': (r.get('dokumentart_beleg') or {}).get('urteil', ''), 'vorhanden': bool(ix),
                                   'art_vom_register_geaendert': bool(ix) and ix.get('dokumentart') != ix.get('dokumentart_original', ix.get('dokumentart'))}
        if ix.get('dokumentart') and ix.get('betreff'):
            try:
                words, _info = naming.subject_part(ix['dokumentart'], ix['betreff'], ix.get('absender', ''))
                kind = set(rules.tokens(ix['dokumentart']))
                da2['ergebnis_' + path]['dateiname_wiederholung'] = any(
                    any(k in rules.fold(w) and k != rules.fold(w) for k in kind if len(k) >= 5) for w in words[len(rules.tokens(ix['dokumentart'])):])
            except ValueError:
                da2['ergebnis_' + path]['dateiname_wiederholung'] = None
    loc['dokumentart'], anon['dokumentart'] = dl2, da2

    # ---- Feldvergleich und KI-Verlauf
    cmp = {}
    for f in FIELDS:
        want = exp.get(f, '')
        k9 = (row.get('proposed_path') or (row.get('category_proposal') or {}).get('pfad', '')) if f == 'archivpfad' else idx.get(f, '')
        v73 = row73.get('proposed_path', '') if f == 'archivpfad' else idx73.get(f, '')
        x = {'datum': 'documentdate', 'absender': 'provider', 'dokumentart': 'documentType', 'betreff': 'subjectFull'}.get(f)
        hist = (xmp.get(x) or (xmp.get('subject') if f == 'betreff' else '')) if x else xmp.get('archivePath', '')
        cmp[f] = {'k9_exakt': scan_same(k9, want), 'v473_neu_exakt': scan_same(v73, want) if row73 else None,
                  'v473_historisch_exakt': scan_same(hist, want) if hist else None}
        loc.setdefault('feldvergleich', {})[f] = {'erwartet': want, 'k9': k9, 'v473_neu': v73, 'v473_historisch': hist}
    anon['feldvergleich'] = cmp
    anon['ki'] = [{'weg': c['weg'], 'modell': prog_model(c['modell']), 'zweck': c['zweck'], 'sekunden': c['sekunden'],
                   'ergebnis': classify_answer(c, ref, exp)} for c in calls]
    loc['ki'] = calls
    return loc, anon


def prog_model(m):
    return {'qwen3.5:9b': '9b', 'qwen3.5:27b': '27b'}.get(m, 'anderes')


# ---------------------------------------------------------------- Datenschutzpruefung des anonymen Exports
# K10: feste Bestandteile der Codes der Details-Auswertung (Programmvokabular, kein Dokumentinhalt)
CODE_PARTS = {'leer', 'erste', 'zweite', 'orthografisch', 'inhalt', 'geprueft', 'aenderung', 'nicht', 'bestaetigt', 'offen',
              'register', 'vertraeglich', 'abgelehnt', 'kandidat', 'begrenzt', 'lesart', 'gewaehlt', 'registerabkuerzung',
              'kandidatenliste', 'anders', 'anderes', 'referenz', 'keiner', 'modell', 'gegenpruefung', 'auswahl',
              'beide', 'gewaehlte', 'ohne', 'zweite', 'unbekannt', 'unsicher', 'uncertain', 'contradiction',
              'abschnittsueberschrift', 'abschnitt'}
SAFE = re.compile(r'^[A-Za-z0-9_:|\.\-+]{0,60}$')
FIXED_PATHS = ('/build', '/erstellt', '/werkzeug')   # Programm- und Erstellungsangaben, kein Dokumentinhalt


def privacy_check(anon, texts):
    """Kein Wort (>= 4 Zeichen) aus Dokumenttexten oder Referenzwerten im Export; nur einfache Codes als Zeichenketten."""
    words = set()
    for t in texts:
        words.update(w for w in re.findall(r'[A-Za-zÄÖÜäöüß0-9]{4,}', t or ''))
    folded = {w.casefold() for w in words}
    allowed = {'referenz', 'anderes', 'keine', 'keiner', 'scanner', 'tesseract', 'gleich', 'anders', 'erkennung', 'auswahl',
               'gegenpruefung', 'datum', 'kategorie', 'zeile', 'zelle', 'vorzeile', 'spalte', 'wortfolge', 'feld', 'tabelle',
               'belegt', 'abweichend', 'unbelegt', 'unbekannt', 'issue', 'modell', 'marke', 'variante', 'regel', 'nur_text',
               'ausstellung', 'zahlungsfrist', 'periode', 'beginn', 'ablauf', 'druck', 'beilage', 'leistung'} | CODE_PARTS
    bad = []

    def walk(o, path):
        if isinstance(o, dict):
            for k, v in o.items():
                if not SAFE.match(str(k)):
                    bad.append(path + '/' + str(k))
                walk(v, path + '/' + str(k))
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f'{path}[{i}]')
        elif isinstance(o, str):
            if path in FIXED_PATHS:
                return
            if not SAFE.match(o):
                bad.append(path)
            for part in re.split(r'[_:|\.\-+]', o):
                if len(part) >= 4 and part.casefold() in folded and part.casefold() not in allowed and not part.isupper():
                    bad.append(path)
    walk(anon, '')
    return bad


# ---------------------------------------------------------------- Strukturabbild (Punkt 5: reale Textstruktur ohne Inhalt)
GENERIC = {'der', 'die', 'das', 'den', 'dem', 'des', 'und', 'oder', 'fuer', 'fur', 'von', 'vom', 'bis', 'mit', 'am', 'an', 'im', 'in',
           'zu', 'zur', 'zum', 'per', 'nr', 'nummer', 'seite', 'total', 'betrag', 'chf', 'eur', 'mwst', 'datum', 'preis', 'kaufpreis',
           'ihre', 'ihr', 'unser', 'unsere', 'sehr', 'geehrte', 'geehrter', 'damen', 'herren', 'freundlichen', 'gruessen', 'grussen',
           'herr', 'herrn', 'frau', 'familie', 'firma', 'kunde', 'kundennummer', 'telefon', 'tel', 'fax', 'email', 'www', 'ag', 'gmbh',
           'sa', 'beilage', 'beilagen', 'anhang', 'betreff', 'fahrzeug', 'fahrgestellnummer', 'farbe', 'zahlbar', 'innert', 'tagen',
           'steuerjahr', 'steuerperiode', 'periode', 'gemeinde', 'kanton', 'stadt', 'steueramt', 'rechnungsnummer', 'referenz', 'ref'}
_DATE_TOKEN = re.compile(r'^(\d{1,2})([./])(\d{1,2})\2(\d{2,4})([.,;:]?)$')


def _vocab(exp, cfg):
    v = set(GENERIC) | set(MONTHS) | {m.replace('ae', 'a') for m in MONTHS}
    for w in core.LABELS:
        v.update(w.split())
    for _role, words in core.ROLE_HINTS:
        for w in words:
            v.update(w.split())
    for _role, words in rules.VEHICLE_FIELDS:
        v.update(words)
    v.update(rules.DOC_NOUNS)
    v.update(rules.ADDRESS_WORDS)
    for key, val in exp.items():                  # Referenzwerte sind dem Auftrag ohnehin bekannt (Datum separat)
        if key not in ('datum', 'datei', 'visuell_bestaetigt'):
            v.update(rules.tokens(val))
    for k in rules.known_vehicles(cfg):
        v.update(rules.tokens(k))
    return {rules.fold(x) for x in v}


def structure_image(pages, exp, cfg):
    """Analysetext mit unveraenderter Zeilen-/Spaltenstruktur. Erhalten: allgemeine Beschriftungs- und Funktionswoerter,
    Referenzwerte, bekannte Fahrzeugbezeichnungen, das Referenzdatum. Ersetzt: alle anderen Woerter (Form Xxxx),
    Ziffern (9), andere Daten (Ersatzdatum gleicher Schreibweise, Reihenfolge erhalten)."""
    vocab = _vocab(exp, cfg)
    ref = (exp.get('datum') or '').strip()
    refs = set(date_forms(ref))
    fake, out = {}, []

    def word(w):
        core_ = re.sub(r'^[^\wÄÖÜäöü]+|[^\wÄÖÜäöü]+$', '', w)
        if not core_:
            return w
        lead, trail = w[:w.index(core_)], w[w.index(core_) + len(core_):]
        if normalize(w).strip('.,;:') in refs or normalize(core_) in refs:
            return w
        m = _DATE_TOKEN.match(core_ + trail) if not trail else _DATE_TOKEN.match(core_)
        if m:
            key = core_
            if key not in fake:
                k = len(fake) + 1
                dd, mm = (k % 28) + 1, (k % 12) + 1
                yy = '2025' if len(m.group(4)) == 4 else '25'
                fake[key] = f'{dd:0{len(m.group(1))}d}{m.group(2)}{mm:0{len(m.group(3))}d}{m.group(2)}{yy}'
            return lead + fake[key] + trail
        parts = re.split(r'([-/])', core_)
        res = []
        for pt in parts:
            if pt in '-/' or not pt:
                res.append(pt)
            elif rules.fold(pt) in vocab or all(t in vocab for t in rules.tokens(pt)) and rules.tokens(pt):
                res.append(pt)
            elif pt.isalpha() and rules._noun_in(rules.canon(pt)):   # Dokumentart-Kompositum (z.B. ...rechnung)
                res.append(pt)
            elif pt.isdigit() or re.fullmatch(r'[\d\'.,]+', pt):
                res.append(re.sub(r'\d', '9', pt))
            else:
                res.append(''.join(('X' if c.isupper() else 'x') if c.isalpha() else ('9' if c.isdigit() else c) for c in pt))
        return lead + ''.join(res) + trail
    for p, text in enumerate(pages or [], 1):
        out.append(f'=== Seite {p} ===')
        for ln in (text or '').split('\n'):
            out.append(''.join(word(t) if not t.isspace() else t for t in re.split(r'(\s+)', ln)))
    return '\n'.join(out)


def structure_check(image, texts, exp, cfg):
    """Kein Wort (>= 4 Zeichen) aus den Dokumenttexten im Strukturabbild ausser Vokabular und Referenzwerten."""
    vocab = _vocab(exp, cfg)
    doc_words = {rules.fold(w) for t in texts for w in re.findall(r'[A-Za-zÄÖÜäöüß]{4,}', t or '')}
    img_words = {rules.fold(w) for w in re.findall(r'[A-Za-zÄÖÜäöüß]{4,}', image)}
    return sorted(w for w in img_words & doc_words if w not in vocab and not re.fullmatch(r'x+', w)
                  and not rules._noun_in(rules.canon(w)))


# ---------------------------------------------------------------- Ablauf
def analyse(root, folder, call=None, with_v473=False, out=print, tracer=None):
    root, folder = Path(root), Path(folder)
    settings = scan.load_settings(root)
    paths = sorted(p for p in folder.glob('*.pdf') if p.is_file())
    if not paths:
        raise SystemExit('Keine PDF im Ordner ' + str(folder))
    expected = read_expected(folder)
    before = {p: base.sha256(p) for p in paths}
    xmps = {p: scan.read_xmp(p) for p in paths}
    tracer = tracer or Tracer()
    call = tracer.wrap(call)
    if isinstance(call, model.Model):
        tracer.install()
    started = time.monotonic()
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    local = root / '04_Protokolle' / f'Ursachenanalyse-{stamp}'
    local.mkdir(parents=True)
    try:
        with tempfile.TemporaryDirectory(prefix='v480-ursache-', dir=root / '05_Temp') as tmp:
            out('K9-Verarbeitung (wie Vergleichstest)' + (' mit KI' if call is not None else ' ohne KI') + ' ...')
            items, config = run_k9(root, paths, call, tracer, settings, tmp)
            items73 = []
            if with_v473 or call is None:
                out('V4.7.3-Analysekern' + (' mit KI' if (with_v473 and call is not None) else ' (nur Texte und Regeln)') + ' ...')
                call73 = None
                if with_v473 and call is not None:
                    call73 = model.Model(getattr(call, 'threads', None), 'v473') if isinstance(call, model.Model) else call
                items73 = run_v473(root, paths, call73, tracer, config)
            by73 = {it['name']: it for it in items73}
            report_anon = {'werkzeug': VERSION_TOOL, 'build': base.BUILD, 'erstellt': dt.date.today().isoformat(),
                           'mit_ki': call is not None, 'mit_v473_ki': bool(with_v473 and call is not None),
                           'sekunden': None, 'dokumente': []}
            all_texts, lines_md = [], ['# Ursachenanalyse lokal (enthaelt Dokumentinhalt - nicht weitergeben)', '']
            for n, item in enumerate(items, 1):
                name = item['name']
                exp = expected.get(name, {})
                calls = [c for c in tracer.calls if c.get('dokument') == name]
                loc, anon = analyse_doc(item, by73.get(name), exp, config, calls, xmps[item['path']])
                anon = {'nr': n, 'referenz_vorhanden': bool(exp), **anon}
                report_anon['dokumente'].append(anon)
                for pages in loc['texte'].values():
                    all_texts.extend(pages)
                all_texts.extend(str(v) for v in exp.values())
                all_texts.extend(str(v) for v in xmps[item['path']].values())
                sub = local / f'Dokument-{n}'
                sub.mkdir()
                (sub / 'quelle.txt').write_text(name + '\n', encoding='utf-8')
                for var, pages in loc['texte'].items():
                    for i, t in enumerate(pages, 1):
                        (sub / f'text-{var}-seite-{i}.txt').write_text(t or '', encoding='utf-8')
                (sub / 'analyse.json').write_text(json.dumps({k: v for k, v in loc.items() if k not in ('texte', 'ki')},
                                                             ensure_ascii=False, indent=1, default=str), encoding='utf-8')
                with (sub / 'ki-aufrufe.jsonl').open('w', encoding='utf-8') as f:
                    for c in loc['ki']:
                        f.write(json.dumps(c, ensure_ascii=False, default=str) + '\n')
                lines_md += [f'## Dokument {n}: {name}', '', '| Feld | erwartet | K9 | V4.7.3 neu | V4.7.3 historisch |', '|---|---|---|---|---|']
                for f_, v in loc['feldvergleich'].items():
                    lines_md.append(f"| {f_} | {v['erwartet']} | {v['k9']} | {v['v473_neu']} | {v['v473_historisch']} |")
                lines_md += ['', '```', json.dumps(anon, ensure_ascii=False, indent=1), '```', '']
            for item in items:
                if base.sha256(item['path']) != before[item['path']]:
                    raise RuntimeError('Testkopie veraendert')
            report_anon['sekunden'] = round(time.monotonic() - started, 1)
            report_anon['ki_gesamt'] = {f'{w}_{m}': {'aufrufe': sum(1 for c in tracer.calls if c['weg'] == w and prog_model(c['modell']) == m),
                                                     'sekunden': round(sum(c['sekunden'] for c in tracer.calls
                                                                           if c['weg'] == w and prog_model(c['modell']) == m), 1)}
                                        for w in ('k9', 'v473') for m in ('9b', '27b')}
            (local / 'Bericht-lokal.md').write_text('\n'.join(lines_md), encoding='utf-8')
            (local / 'LIESMICH.txt').write_text(
                'Dieser Ordner enthaelt Dokumenttexte und KI-Eingaben/-Antworten. Nur lokal verwenden, nicht weitergeben,\n'
                'nach der Auswertung loeschen. Zum Weitergeben ist nur ../Ursachenanalyse-anonym-' + stamp + '.json bestimmt.\n',
                encoding='utf-8')
            # Strukturabbild je Dokument (K9-Analysetext, Scannertext, V4.7.3-Text), separat geprueft
            images, img_bad = [], []
            for n, item in enumerate(items, 1):
                exp = expected.get(item['name'], {})
                texts = [t for v in ('k9_analyse', 'scanner') for t in ((item.get('pages_vor_ki') if v == 'k9_analyse' else
                                                                          [p.scanner_text for p in item['ocr_result'].pages]) or [])]
                for var, pages in (('k9_analyse', item.get('pages_vor_ki') or []),
                                   ('scanner', [p.scanner_text for p in item['ocr_result'].pages]),
                                   ('v473', (by73.get(item['name']) or {}).get('pages_vor_ki') or [])):
                    if not pages:
                        continue
                    img = structure_image(pages, exp, config)
                    img_bad += structure_check(img, texts + list(pages), exp, config)
                    images.append(f'##### Dokument {n} - {var}\n{img}\n')
            struct_path = root / '04_Protokolle' / f'Ursachenanalyse-struktur-{stamp}.txt'
            if img_bad:
                (local / 'struktur-NICHT-geschrieben.txt').write_text('\n'.join(img_bad[:50]), encoding='utf-8')
                struct_path = None
            else:
                struct_path.write_text('Strukturabbild (vor dem Weitergeben ansehen): Zeilen- und Spaltenstruktur der Analysetexte;\n'
                                       'andere Woerter als Beschriftungen/Referenzwerte durch Xxxx ersetzt, Ziffern durch 9.\n\n' +
                                       '\n'.join(images), encoding='utf-8')
            bad = privacy_check(report_anon, all_texts)
            anon_path = root / '04_Protokolle' / f'Ursachenanalyse-anonym-{stamp}.json'
            if bad:
                (local / 'anonym-NICHT-geschrieben.txt').write_text('Datenschutzpruefung: verdaechtige Stellen\n' + '\n'.join(bad[:50]),
                                                                  encoding='utf-8')
                out('Datenschutzpruefung: anonymer Export NICHT geschrieben (siehe lokaler Ordner).')
                anon_path = None
            else:
                anon_path.write_text(json.dumps(report_anon, ensure_ascii=False, indent=1), encoding='utf-8')
            out(f'Lokal (vertraulich): {local}')
            if anon_path:
                out(f'Zum Weitergeben (nur Codes/Zahlen, vorher ansehen): {anon_path}')
            if struct_path:
                out(f'Strukturabbild zum Weitergeben (vorher ansehen): {struct_path}')
            else:
                out('Strukturabbild NICHT geschrieben (Datenschutzpruefung, siehe lokaler Ordner).')
            return local, anon_path, report_anon
    finally:
        tracer.uninstall()


# ---------------------------------------------------------------- K10: Auswertung vorhandener Vergleichstest-Details
LESARTEN = ('beide', 'nur_gewaehlte')   # Werte aus core.date_candidates; leer = keine zweite Lesart vorhanden


def _lesart_of(hits):
    """K13-04: OCR-Lesart der Referenzstellen durch explizite Wertvergleiche (nicht ueber den Wahrheitswert der
    Zeichenkette): 'beide' (mindestens eine Stelle in beiden Lesarten), 'nur_gewaehlte' (alle Stellen nur in der
    gewaehlten Lesart), 'ohne_zweite_lesart' (keine zweite Lesart), sonst 'unbekannt'."""
    values = [x.get('lesart') if isinstance(x.get('lesart'), str) else None for x in hits]
    if any(v == 'beide' for v in values):
        return 'beide'
    if values and all(v == 'nur_gewaehlte' for v in values):
        return 'nur_gewaehlte'
    if values and all(v == '' for v in values):
        return 'ohne_zweite_lesart'
    return 'unbekannt'


def _ref_in_candidates(cands, ref, hints=None):
    hits = [c for c in cands or [] if c.get('wert') == ref]
    if not hits:
        other = any(isinstance(h, dict) and h.get('wert') == ref for h in hints or [])
        return {'vorhanden': False, 'liste_begrenzt': len(cands or []) >= 20, 'nur_zweite_lesart': other}
    h = hits[0]
    return {'vorhanden': True, 'anzahl_stellen': len(hits), 'seite': h.get('seite'), 'zeile': h.get('zeile'),
            'lesart': _lesart_of(hits), 'rollenhinweis': (h.get('hinweis') or 'keiner')}


def _date_cause(idx, ref):
    got = idx.get('datum') or ''
    cand = _ref_in_candidates(idx.get('datum_kandidaten'), ref, idx.get('datum_hinweise'))
    rej = idx.get('datum_abgelehnt') or {}
    rrej = idx.get('datum_regel_abgelehnt') or {}
    out = {'ergebnis': 'referenz' if got == ref else ('leer' if got in ('', '0000-00-00') else 'anderes'),
           'status': idx.get('date_status') or 'keiner', 'grund': idx.get('date_grund') or 'keiner',
           'regel': 'ja' if idx.get('date_rule') else 'nein', 'kandidaten': len(idx.get('datum_kandidaten') or []),
           'referenz_kandidat': cand,
           'modell_abgelehnt': {'grund': rej.get('grund', 'keiner'), 'modell': prog_model(rej.get('modell', '')),
                                'wert_referenz': rej.get('wert') == ref} if rej else None,
           'regel_abgelehnt': {'grund': rrej.get('grund', 'keiner'), 'modell': prog_model(rrej.get('modell', '')),
                               'wert_referenz': rrej.get('wert') == ref} if rrej else None}
    if got == ref:
        stufe = 'ok'
    elif not cand['vorhanden'] and cand.get('nur_zweite_lesart'):
        stufe = 'referenz_nur_zweite_lesart'   # K13-04: nur ueber die Hinweise der anderen Lesart belegt
    elif not cand['vorhanden']:
        stufe = 'kandidatenliste_begrenzt' if cand.get('liste_begrenzt') else 'referenz_kein_kandidat'   # Muster/OCR
    elif rrej and rrej.get('wert') == ref:
        stufe = 'regel_abgelehnt'
    elif rej and rej.get('wert') == ref:
        stufe = 'modell_abgelehnt'
    elif got and got != '0000-00-00':
        stufe = 'anderes_datum_gewaehlt'
    else:
        stufe = 'kandidat_nicht_gewaehlt'
    out['verlust_stufe'] = stufe
    return out


def _type_cause(idx, exp, registry, det):
    got, raw = idx.get('dokumentart') or '', idx.get('dokumentart_original') or idx.get('dokumentart') or ''
    want = exp.get('dokumentart') or ''
    f = names.fold
    sender, how, _ = registry.match_sender(idx.get('absender') or '') if registry else (None, None, None)
    known = registry.types(sender) if sender else []
    out = {'ergebnis': 'referenz' if f(got) == f(want) else 'anderes', 'erkannt_referenz': f(raw) == f(want),
           'abgleich': idx.get('dokumentart_abgleich') or 'keiner', 'absender_im_register': bool(sender),
           'absender_treffer': how or 'keiner', 'bekannte_arten': len(known),
           'referenz_registriert': any(f(k) == f(want) for k in known),
           'referenz_vertraeglich': bool(want and raw and names.compatible_types(raw, want)),
           'gegenbeleg': bool(((det.get('herkunft') or {}).get('dokumentart') or {}).get('gegenbeleg'))}
    if out['ergebnis'] == 'referenz':
        stufe = 'ok'
    elif rules.section_like(got):
        stufe = 'abschnittsueberschrift'          # K13-02: Abschnitt statt Hauptdokumentart erkannt
    elif out['abgleich'] == 'orthografisch' and out['referenz_registriert'] and out['referenz_vertraeglich']:
        stufe = 'k7_registerabkuerzung'          # in K10 behoben (Registerabgleich wie V4.7.3)
    elif out['referenz_registriert'] and not out['referenz_vertraeglich']:
        stufe = 'register_nicht_vertraeglich'
    elif out['abgleich'] == 'aenderung_nicht_bestaetigt':
        stufe = 'gegenpruefung_abgelehnt'
    elif not out['referenz_registriert']:
        stufe = 'referenz_nicht_im_register'
    else:
        stufe = 'modell_auswahl_anders'
    out['verlust_stufe'] = stufe
    return out


def _subject_cause(idx, exp):
    want = [w for w in re.findall(r'[A-Za-zÄÖÜäöü0-9]{2,}', exp.get('betreff') or '')]
    got = {names.fold(w) for w in re.findall(r'[A-Za-zÄÖÜäöü0-9]{2,}', idx.get('betreff') or '')}
    hit = sum(names.fold(w) in got for w in want)
    kind = names.fold(idx.get('dokumentart') or '')
    rep = any(names.fold(w) != kind and len(kind) >= 5 and names.fold(w).endswith(kind)
              for w in re.findall(r'[A-Za-zÄÖÜäöü]{6,}', idx.get('betreff') or ''))
    return {'referenzwoerter': len(want), 'davon_enthalten': hit, 'anteil': round(hit / len(want), 2) if want else None,
            'dokumentart_im_betreffwort_wiederholt': rep}


def details_report(root, details_path, folder, out=print):
    """Wertet eine vorhandene V480-...-Details.json (Vergleichstest) gegen erwartet.csv und das Namensregister aus.
    Keine KI, keine Verarbeitung, keine Aenderung. Ausgabe: anonymer Bericht (nur Codes/Zahlen, Datenschutzpruefung)
    und lokaler Klartextbericht (vertraulich)."""
    root, details_path, folder = Path(root), Path(details_path), Path(folder)
    details = json.loads(details_path.read_text(encoding='utf-8'))
    expected = read_expected(folder)
    reg_path = root / 'Programm' / base.NAMES_FILE
    registry = names.Registry.load(reg_path) if reg_path.exists() else None
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    docs, local_lines, texts = [], [], []
    for n, det in enumerate(details, 1):
        exp = expected.get(det.get('datei')) or {}
        idx = det.get('index') or {}
        texts += [str(v) for v in exp.values()] + [det.get('datei') or '']
        texts += [json.dumps(idx, ensure_ascii=False), json.dumps(det.get('herkunft') or {}, ensure_ascii=False)]
        hind = det.get('freigabe_hindernis') or {}
        d = {'dokument': n, 'referenz_vorhanden': bool(exp), 'status': det.get('status') or 'keiner',
             'automatisch': bool(det.get('automatisch')), 'hindernis': hind.get('code') or 'keiner'}
        if exp:
            d['datum'] = _date_cause(idx, exp.get('datum') or '')
            d['dokumentart'] = _type_cause(idx, exp, registry, det)
            d['betreff'] = _subject_cause(idx, exp)
        docs.append(d)
        local_lines.append(f"Dokument-{n} = {det.get('datei')}")
        if exp:
            local_lines.append(f"  Datum      erwartet {exp.get('datum')}  K9 {idx.get('datum')}  Stufe {d['datum']['verlust_stufe']}  "
                               f"Grund {idx.get('date_grund')}")
            local_lines.append(f"  Dokumentart erwartet {exp.get('dokumentart')!r}  erkannt {idx.get('dokumentart_original')!r}  "
                               f"K9 {idx.get('dokumentart')!r}  Abgleich {idx.get('dokumentart_abgleich')}  Stufe {d['dokumentart']['verlust_stufe']}")
            local_lines.append(f"  Betreff    erwartet {exp.get('betreff')!r}  K9 {idx.get('betreff')!r}")
    summary = {}
    for field in ('datum', 'dokumentart'):
        for d in docs:
            if field in d:
                k = field + ':' + d[field]['verlust_stufe']
                summary[k] = summary.get(k, 0) + 1
    report = {'werkzeug': VERSION_TOOL + '-details', 'build': base.BUILD, 'dokumente': docs, 'zusammenfassung': summary,
              'register_geladen': registry is not None}
    bad = privacy_check(report, texts)
    local = root / '04_Protokolle' / f'Details-Auswertung-{stamp}'
    local.mkdir(parents=True, exist_ok=False)
    (local / 'bericht-vertraulich.txt').write_text('\n'.join(local_lines) + '\n', encoding='utf-8')
    anon_path = None
    if bad:
        (local / 'anonym-NICHT-geschrieben.txt').write_text('\n'.join(bad[:50]), encoding='utf-8')
        out('Datenschutzpruefung: anonymer Bericht NICHT geschrieben (siehe lokaler Ordner).')
    else:
        anon_path = root / '04_Protokolle' / f'Details-Auswertung-anonym-{stamp}.json'
        with anon_path.open('x', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        out('Zusammenfassung: ' + ', '.join(f'{k}={v}' for k, v in sorted(summary.items())))
        out(f'Zum Weitergeben (nur Codes/Zahlen, vorher ansehen): {anon_path}')
    out(f'Lokal (vertraulich): {local}')
    return report, anon_path, local


# ---------------------------------------------------------------- Start
def run_with_ollama(folder, with_v473):
    """Ollama-Start, Sperre und Modellpruefung wie der Vergleichstest (ki_scan_control_v480); statt der Bewertung laeuft
    die Ursachenanalyse. Die Verarbeitung selbst ist unveraendert."""
    import ki_scan_control_v480 as control
    holder = {}

    def replacement(root, eval_folder, call, stop=None, strategy=None, label=None, **_kw):
        holder['result'] = analyse(root, eval_folder, call, with_v473)
        return holder['result']
    scan.evaluate = replacement
    sys.argv = [sys.argv[0], '--vergleichstest', str(folder)]
    rc = control.main()
    if 'result' not in holder:
        print('Analyse nicht ausgefuehrt (siehe Protokoll 04_Protokolle). Rueckgabe', rc)
        return rc or 1
    return 0


def selftest():
    """Werkzeug mit Ersatzmodell auf synthetischen PDFs: Ablauf, lokale Dateien, Datenschutzpruefung, Testkopien unveraendert."""
    import pymupdf
    import shutil
    with tempfile.TemporaryDirectory() as t:
        root = Path(t) / 'root'
        for d in ('Programm', '04_Protokolle', '05_Temp', '06_Bewertung'):
            (root / d).mkdir(parents=True)
        shutil.copy(HERE / 'Selbsttest_Kategorien_V480.json', root / 'Programm' / 'kategorien.json')
        folder = root / '06_Bewertung'
        lines = ['Autohaus Geheimname AG', 'Herr Vertraulich Person', 'Kontakt Geheimwort, Bahnhofstrasse 12',
                 'Rechnungsdatum   30.11.2026', 'Neufahrzeugrechnung',
                 'Marke: Korvi', 'Modell: 4KT', 'Ausfuehrung: Privilege Launch Edition AWD']
        with pymupdf.open() as d:
            pg = d.new_page()
            for i, ln in enumerate(lines):
                pg.insert_text((60, 80 + 20 * i), ln, fontsize=11)
            d.save(folder / 'a.pdf')
        (folder / 'erwartet.csv').write_text('datei;datum;absender;dokumentart;betreff;archivpfad;visuell_bestaetigt\n'
                                             'a.pdf;2026-11-30;Autohaus Geheimname AG;Rechnung;Korvi 4KT Privilege Launch Edition AWD;'
                                             'Autos/Korvi-4KT/Kauf;ja\n', encoding='utf-8')
        sha = base.sha256(folder / 'a.pdf')

        def fake(m, system, payload, schema):
            data = json.loads(payload)
            src = data.get('source', data) if isinstance(data, dict) else {}
            key = next(iter(src)) if isinstance(src, dict) and src else ''
            p = schema['properties']
            if 'sender_ref' in p:
                return {'absender': 'Autohaus Geheimname AG', 'sender_ref': key, 'dokumentart': 'Rechnung',
                        'betreff': 'Neufahrzeugrechnung Korvi 4KT', 'subject_ref': key}
            if 'issuer' in p:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            if 'selection' in p:
                return {'selection': '', 'role': 'uncertain'}
            if 'route' in p:
                return {'route': 'auto_kauf', 'entity': 'Korvi 4KT Privilege Launch Edition AWD'}
            if 'verdict' in p:
                return {'verdict': 'confirmed'}
            return {k: '' for k in p}
        local, anon_path, rep = analyse(root, folder, fake, with_v473=True, out=lambda *a: None)
        assert base.sha256(folder / 'a.pdf') == sha
        assert anon_path and anon_path.exists() and (local / 'Dokument-1' / 'ki-aufrufe.jsonl').exists()
        txt = anon_path.read_text(encoding='utf-8')
        for secret in ('Geheimname', 'Vertraulich', 'Geheimwort', 'Korvi', '30.11.2026', 'Neufahrzeugrechnung', 'a.pdf'):
            assert secret not in txt, secret
        d1 = rep['dokumente'][0]
        assert d1['datum']['k9_analyse']['im_text'] and d1['datum']['k9_analyse']['regel_k9'].startswith('referenz')
        assert d1['fahrzeug']['erwartet_fahrzeug'] and d1['dokumentart']['ergebnis_k9']['dateiname_wiederholung'] is False   # K10: behoben
        assert {c['weg'] for c in d1['ki']} == {'k9', 'v473'}
        assert (local / 'Dokument-1' / 'text-k9_analyse-seite-1.txt').read_text(encoding='utf-8').startswith('Autohaus')
        st = next((local.parent).glob('Ursachenanalyse-struktur-*.txt')).read_text(encoding='utf-8')
        assert 'Rechnungsdatum   30.11.2026' in st and 'Marke: Korvi' in st and 'Neufahrzeugrechnung' in st, st
        assert 'Herr Xxxxxxxxxxx Xxxxxx' in st and 'Xxxxxxx Xxxxxxxxxx, Xxxxxxxxxxxxxx 99' in st, st
        assert 'Vertraulich' not in st and 'Geheimwort' not in st and 'Bahnhofstrasse' not in st
        # Datenschutzpruefung greift: eingeschleuster Dokumenttext verhindert den Export
        assert privacy_check({'x': 'Geheimname'}, ['Autohaus Geheimname AG'])
        assert not privacy_check({'x': 'referenz:issue', 'n': 3}, ['Autohaus Geheimname AG'])
        # K10: Details-Auswertung (ohne KI) auf synthetischen Vergleichstest-Details
        reg = names.Registry.load(root / 'Programm' / base.NAMES_FILE)
        reg.senders['Gemeinde Geheimdorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
            'Steuerveranlagung': {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []},
            'Steuerveranlagung Liegenschaften': {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []}}}
        reg.save(backup=False)
        ev = root / '06_Details'
        ev.mkdir()
        (ev / 'erwartet.csv').write_text('datei;datum;absender;dokumentart;betreff;archivpfad;visuell_bestaetigt\n'
                                         'z.pdf;2026-11-30;Autohaus Geheimname AG;Rechnung;Neufahrzeug Korvi;Autos/Korvi-4KT/Kauf;ja\n'
                                         's.pdf;2026-06-25;Gemeinde Geheimdorf;Steuerveranlagung Liegenschaften;'
                                         'Steuerveranlagung Liegenschaften Parzelle Geheimweg 2025;Finanzen/Steuern;ja\n'
                                         'o.pdf;2026-01-05;Muster AG;Rechnung;Rechnung Januar;Finanzen;ja\n', encoding='utf-8')
        det = [{'datei': 'z.pdf', 'status': 'REVIEW', 'automatisch': False, 'freigabe_hindernis': {'code': 'FAHRZEUG_NICHT_IM_TEXT'},
                'index': {'datum': '0000-00-00', 'date_grund': 'DATUM_KEINE_KANDIDATEN', 'datum_kandidaten': [],
                          'absender': 'Autohaus Geheimname AG', 'dokumentart': 'Rechnung', 'betreff': 'Neufahrzeugrechnung Korvi'}},
               {'datei': 's.pdf', 'status': 'REVIEW', 'automatisch': False, 'freigabe_hindernis': None,
                'index': {'datum': '0000-00-00', 'date_grund': 'DATUM_NUR_ZWEITE_LESART', 'datum_kandidaten': [],
                          'datum_hinweise': [{'seite': 1, 'wert': '2026-06-25'}],
                          'absender': 'Gemeinde Geheimdorf', 'dokumentart': 'Steuerveranlagung', 'dokumentart_original': 'Steuerveranlagung',
                          'dokumentart_abgleich': 'orthografisch', 'betreff': 'Steuerveranlagung 2025'}},
               {'datei': 'o.pdf', 'status': 'VALID', 'automatisch': True, 'index': {
                   'datum': '2026-01-05', 'date_rule': 'zelle', 'datum_kandidaten': [{'seite': 1, 'zeile': 2, 'wert': '2026-01-05',
                                                                                    'lesart': '', 'hinweis': 'ausstellung'}],
                   'absender': 'Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Januar'}}]
        dpath = root / '04_Protokolle' / 'V480-vergleichstest-x-Details.json'
        dpath.write_text(json.dumps(det, ensure_ascii=False), encoding='utf-8')
        rep, anon2, local2 = details_report(root, dpath, ev, out=lambda *a: None)
        assert anon2 and (local2 / 'bericht-vertraulich.txt').exists()
        txt = anon2.read_text(encoding='utf-8')
        for secret in ('Geheimname', 'Geheimdorf', 'Geheimweg', 'Korvi', 'Liegenschaften', 'Parzelle', 'z.pdf', '2026-06-25', '2026-11-30'):
            assert secret not in txt, secret
        z, st_, o = rep['dokumente']
        assert z['datum']['verlust_stufe'] == 'referenz_kein_kandidat' and z['betreff']['dokumentart_im_betreffwort_wiederholt']
        assert st_['datum']['verlust_stufe'] == 'referenz_nur_zweite_lesart'
        assert st_['dokumentart']['verlust_stufe'] == 'k7_registerabkuerzung' and st_['betreff']['davon_enthalten'] == 2
        assert o['datum']['verlust_stufe'] == 'ok' and o['dokumentart']['verlust_stufe'] == 'ok'
        assert o['datum']['referenz_kandidat']['lesart'] == 'ohne_zweite_lesart'
        # K13-04: Lesart nur durch explizite Wertvergleiche; 'beide' und 'nur_gewaehlte' nie als zweite Lesart
        cases = [([{'wert': 'x', 'lesart': 'beide'}], 'beide'), ([{'wert': 'x', 'lesart': 'nur_gewaehlte'}], 'nur_gewaehlte'),
                 ([{'wert': 'x', 'lesart': 'nur_gewaehlte'}, {'wert': 'x', 'lesart': 'beide'}], 'beide'),
                 ([{'wert': 'x', 'lesart': ''}], 'ohne_zweite_lesart'), ([{'wert': 'x'}], 'unbekannt'),
                 ([{'wert': 'x', 'lesart': 'zweite'}], 'unbekannt'), ([{'wert': 'x', 'lesart': None}], 'unbekannt')]
        for cands, want in cases:
            assert _ref_in_candidates(cands, 'x')['lesart'] == want, (cands, want)
        real = _date_cause({'datum': '0000-00-00', 'date_grund': 'DATUM_ROLLE_MEHRDEUTIG',
                            'datum_kandidaten': [{'seite': 1, 'zeile': 19, 'wert': '2026-06-25', 'lesart': 'beide', 'hinweis': ''}],
                            'datum_abgelehnt': {'wert': '2026-06-25', 'grund': 'GEGENPRUEFUNG_UNCERTAIN', 'modell': 'qwen3.5:9b'}},
                           '2026-06-25')
        assert real['referenz_kandidat']['lesart'] == 'beide' and real['verlust_stufe'] == 'modell_abgelehnt', real
        assert real['modell_abgelehnt'] == {'grund': 'GEGENPRUEFUNG_UNCERTAIN', 'modell': '9b', 'wert_referenz': True}
        sec = _type_cause({'dokumentart': 'Details zu den Liegenschaften', 'absender': 'Gemeinde Geheimdorf'},
                          {'dokumentart': 'Steuerveranlagung Liegenschaften'}, reg, {})
        assert sec['verlust_stufe'] == 'abschnittsueberschrift', sec
        assert rep['zusammenfassung']['dokumentart:k7_registerabkuerzung'] == 1
    print('V4.8.0 Ursachenanalyse Selbsttest OK.')


def write_cmds():
    """Startdateien mit derselben Python-Umgebung wie der Aufruf (keine fest hinterlegten Pfade)."""
    py = Path(sys.executable)
    me = Path(__file__).resolve()
    folder = base.ROOT / '06_Bewertung'
    for name, extra in (('KI-Scan-V480-Ursachenanalyse-ohne-KI.cmd', f'--ohne-ki "{folder}"'),
                        ('KI-Scan-V480-Ursachenanalyse-mit-KI.cmd', f'"{folder}" --mit-v473'),
                        ('KI-Scan-V480-Details-Auswertung.cmd', f'--details neueste "{folder}"')):
        body = f'@echo off\r\nchcp 65001 >nul\r\nset PYTHONUTF8=1\r\ncd /d "{me.parent}"\r\n"{py}" -B "{me}" {extra}\r\npause\r\n'
        (me.parent / name).write_bytes(body.encode('utf-8'))
        print('geschrieben:', me.parent / name)


def main():
    args = sys.argv[1:]
    if args == ['--selbsttest']:
        selftest()
        return 0
    if args == ['--startdateien']:
        write_cmds()
        return 0
    if args[:1] == ['--details'] and len(args) in (2, 3):
        src = args[1]
        if src == 'neueste':
            found = sorted((base.ROOT / '04_Protokolle').glob('V480-*-Details.json'), key=lambda p: p.stat().st_mtime)
            if not found:
                print('Keine V480-...-Details.json in 04_Protokolle gefunden.')
                return 1
            src = found[-1]
            print('Ausgewertet:', Path(src).name)
        details_report(base.ROOT, src, args[2] if len(args) == 3 else base.ROOT / '06_Bewertung')
        return 0
    with_v473 = '--mit-v473' in args
    no_ai = '--ohne-ki' in args
    rest = [a for a in args if not a.startswith('--')]
    folder = Path(rest[0]) if rest else base.ROOT / '06_Bewertung'
    if no_ai:
        analyse(base.ROOT, folder, None, False)
        return 0
    return run_with_ollama(folder, with_v473)


if __name__ == '__main__':
    sys.exit(main())
