"""KI-Scan V4.8.0 K16 - Bestandsmigration und kontrollierte Archiv-Neuanalyse (P0).

Drei Verarbeitungstiefen:
  1. Archiv indexieren   - SQLite aufbauen, bestehende XMP-Daten und Textebene einlesen        (ohne KI)
  2. Konsistenzpruefung  - Dateinamen, Ordner, Kategorien und Metadaten vergleichen              (ohne KI)
  3. Fachliche Neuanalyse - Aussteller, Dokumentart, Datum, Betreff, Kategorie neu bestimmen     (KI, nur auf Auswahl)

Schutz des produktiven Archivs:
  - Die Neuanalyse aendert nichts: Ergebnis nur als Vorschlag im Auftrag (Programm\\Wiederholungen).
  - Keine Ablage, keine Trennblattverarbeitung (Einzeldokument), keine automatische Kategorie-Anlage.
  - Vorhandener OCR-Text wird wiederverwendet, sofern ausreichend; erneute OCR auf Wunsch.
  - Manuell bestaetigte Werte sind standardmaessig geschuetzt (nur ausdruecklich ueberschreibbar).
  - Uebernahme feldweise ueber die gemeinsame Aenderungslogik: XMP, Dateiname, Archivpfad und Datenbank zusammen,
    eine Korrektur je Uebernahme, vollstaendig ruecknehmbar. 03_Originale bleibt unveraendert.
  - Unterbrechbar und fortsetzbar: jeder Auftrag hat einen dauerhaften Zustand; KI-Scan bearbeitet je Durchgang ein
    Dokument und laesst neue Scans vor."""
import datetime as dt
import json
import os
import uuid
from collections import Counter
from pathlib import Path

import history
import sender_folders
import ki_scan_actions as actions
import ki_scan_archive as arc
import ki_scan_base as base
import ki_scan_categories as cats
import ki_scan_db as kdb
import ki_scan_learning as learning
import ki_scan_naming as naming

FIELDS = ('absender', 'dokumentart', 'datum', 'betreff', 'kategorie')
FIELD_LABELS = {'absender': 'Aussteller', 'dokumentart': 'Dokumentart', 'datum': 'Datum', 'betreff': 'Betreff',
                'kategorie': 'Kategorie'}
DEFAULT_SECONDS = 360          # bisherige Erfahrung: rund sechs Minuten je Dokument
ART = 'neuanalyse'

# Befunde der Konsistenzpruefung: Code -> (Stufe, Text, gehoert zu "fehlende/widerspruechliche Metadaten")
CODES = {
    'OHNE_ID': ('fehler', 'Keine Dokument-ID im XMP', True),
    'DOPPELTE_ID': ('fehler', 'Dokument-ID mehrfach vorhanden', True),
    'NICHT_LESBAR': ('fehler', 'PDF nicht lesbar', False),
    'NICHT_ZUORDENBAR': ('fehler', 'XMP ohne Aussteller oder Dokumentart', True),
    'PFAD_ABWEICHEND': ('fehler', 'XMP-Archivpfad passt nicht zum Ordner', True),
    'ROUTE_FEHLT': ('fehler', 'Kategorie im XMP fehlt oder ist unbekannt', True),
    'ROUTE_INAKTIV': ('hinweis', 'Kategorie deaktiviert oder zusammengefuehrt', False),
    'ORDNER_KATEGORIE_ABWEICHEND': ('fehler', 'Ordner gehoert zu einer anderen Kategorie als das XMP', True),
    'KATEGORIE_UNBESTAETIGT': ('hinweis', 'Kategorie noch nicht bestaetigt', False),
    'ORDNER_AUSSTELLER_ABWEICHEND': ('fehler', 'Ordner gehoert nicht zum Aussteller', True),
    'ORDNER_SIGNIERT': ('hinweis', 'Signiertes Dokument liegt noch im frueheren Ordner des Ausstellers', False),
    'ORDNER_UNBEKANNT': ('fehler', 'Ordner entspricht keiner Kategorie', True),
    'AUSSTELLER_FEHLT': ('fehler', 'Aussteller fehlt', True),
    'DOKUMENTART_FEHLT': ('fehler', 'Dokumentart fehlt', True),
    'BETREFF_FEHLT': ('fehler', 'Betreff fehlt', True),
    'DATUM_FEHLT': ('fehler', 'Datum offen', True),
    'DATUM_BEWUSST_UNBEKANNT': ('hinweis', 'Datum bewusst unbekannt (entschieden)', False),
    'DATUM_NAME_ABWEICHEND': ('fehler', 'Datum im Dateinamen weicht vom XMP ab', True),
    'NAME_XMP_ABWEICHEND': ('hinweis', 'Dateiname passt nicht zu den Namensfeldern im XMP', True),
    'NAME_REGELN_ABWEICHEND': ('hinweis', 'Dateiname nach den aktuellen Regeln anders', False),
    'ALTE_VERSION': ('hinweis', 'Mit aelterer Softwareversion verarbeitet', False),
    'OCR_TEXT_FEHLT': ('fehler', 'Keine verwertbare Textebene', False),
    'MANUELL_UNKLAR': ('hinweis', 'Fruehere manuelle Korrektur nicht eindeutig erkennbar', False),
}
# K17: nur ausdruecklich waehlbar (nicht Teil von "alle Befunde"), damit aeltere Dokumente gezielt geprueft werden koennen
PICK_ONLY = ('MANUELL_UNKLAR', 'DATUM_BEWUSST_UNBEKANNT')
UNCERTAIN_DE = {'korrektur_ohne_feldangabe': 'frueher korrigiert, ohne Angabe welcher Felder',
                'ohne_herkunftsangabe': 'aeltere Verarbeitung ohne Herkunft je Feld',
                'aeltere_korrektur_ohne_feldangabe': 'aeltere Korrektur ohne Feldangabe'}


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


# ---------------------------------------------------------------- 1. Archiv indexieren (ohne KI)
def index_archive(root, progress=None, full=False):
    idx = arc.ArchiveIndex(root, with_text=False)
    entries = idx.refresh(progress, full=full)
    return {'dokumente': len(entries), 'fts5': kdb.meta(root).get('fts5') == '1'}


def version_label(x):
    if x.get('programBuild'):
        return x['programBuild']
    v = x.get('programVersion') or ''
    if v == base.VERSION:
        return v + ' (vor K16)'
    return v or 'unbekannt'


def is_old_version(x):
    return (x.get('programVersion') or '') != base.VERSION


# ---------------------------------------------------------------- 2. Konsistenzpruefung (ohne KI)
def _manual(x):
    return protected_fields(x)


def consistency(root, cfg, settings, rels=None):
    """Vergleicht je Dokument Dateiname, Ordner, Kategorie und XMP. Aendert nichts am Archiv; Ergebnis in der
    Datenbank (Tabelle befunde). Rueckgabe: {'dokumente': n, 'befunde': Counter(code), 'zeilen': [...]}."""
    root = Path(root)
    entries = kdb.documents(root, with_text=False)
    if rels is not None:
        entries = {r: e for r, e in entries.items() if r in set(rels)}
    short = naming.load_short_names(root)
    register = actions._supplement(root)
    former = actions.former_names(root)
    rows, ids, by_sender, fits = [], {}, sender_folders.active(root), {}
    for rel, e in entries.items():
        x = e.get('xmp') or {}
        folder = Path(rel).parent.as_posix()
        name = Path(rel).stem

        def add(code, detail=''):
            rows.append((rel, code, CODES[code][0], str(detail)[:200]))
        if e.get('fehler'):
            add('NICHT_LESBAR')
            continue
        if e.get('id'):
            ids.setdefault(e['id'], []).append(rel)
        else:
            add('OHNE_ID')
        if not x.get('provider') or not x.get('documentType'):
            add('NICHT_ZUORDENBAR')
        if not x.get('provider'):
            add('AUSSTELLER_FEHLT')
        if not x.get('documentType'):
            add('DOKUMENTART_FEHLT')
        if not (x.get('subjectFull') or x.get('subject')):
            add('BETREFF_FEHLT')
        xd = arc.full_date(x.get('documentdate'))
        if xd in ('', '0000-00-00') or x.get('documentDateStatus') == 'DATE_PENDING' or name.startswith('0000-00-00'):
            key = os.path.normcase(os.path.abspath(arc.fertig(root) / rel))
            if actions.date_state(x, Path(rel).name, register, former.get(key, [])) == actions.UNKNOWN_DECISION:
                add('DATUM_BEWUSST_UNBEKANNT')
            else:
                add('DATUM_FEHLT')
        if xd and xd != '0000-00-00' and len(name) >= 10 and (naming.name_date(name) or name[:10]) != arc.expected_name_date(x) \
                and not name.startswith('0000'):
            add('DATUM_NAME_ABWEICHEND', f'{naming.name_date(name) or name[:10]} / {arc.expected_name_date(x)}')
        if x.get('archivePath') and x['archivePath'] != folder:
            add('PFAD_ABWEICHEND', x['archivePath'])
        route = x.get('archiveRoute') or ''
        if x.get('categoryStatus') == 'unconfirmed':
            add('KATEGORIE_UNBESTAETIGT', route)
        elif not route or route not in cfg['routes']:
            add('ROUTE_FEHLT', route)
        elif cats.resolve(cfg, route) != route:
            add('ROUTE_INAKTIV', route)
        frid, _ent = cats.route_for_folder(cfg, folder)
        if by_sender:
            who = (x.get('provider', ''), folder)
            if who not in fits:
                fits[who] = sender_folders.fits(root, *who)
            if not fits[who]:
                signed = arc.write_check(arc.fertig(root) / rel) == 'signiert'      # cannot be moved, so it is no error
                add('ORDNER_SIGNIERT' if signed else 'ORDNER_AUSSTELLER_ABWEICHEND')
        elif not frid:
            add('ORDNER_UNBEKANNT')
        elif route in cfg['routes'] and frid not in (route, cats.resolve(cfg, route)):
            add('ORDNER_KATEGORIE_ABWEICHEND', f'{frid} / {route}')
        parts = name.split('_', 2)
        if len(parts) == 3 and x.get('fileNameSubject') and (parts[1] != x.get('fileNameProvider', parts[1])
                                                             or parts[2].split('_0')[0] != x['fileNameSubject']):
            add('NAME_XMP_ABWEICHEND')
        if is_old_version(x):
            add('ALTE_VERSION', version_label(x))
        if arc.manual_uncertainty(x):
            add('MANUELL_UNKLAR', ','.join(arc.manual_uncertainty(x)))
        if (e.get('textzeichen') is not None and e.get('seiten')) and e['textzeichen'] < 25 * e['seiten']:
            add('OCR_TEXT_FEHLT', f"{e['textzeichen']} Zeichen / {e['seiten']} Seiten")
        if x.get('provider') and x.get('documentType') and (x.get('subjectFull') or x.get('subject')):
            try:
                a = {'datum': xd if xd and xd != '0000-00-00' else naming.name_date(name), 'absender': x['provider'],
                     'dokumentart': x['documentType'], 'betreff': x.get('subjectFull') or x['subject'],
                     'name_date': x.get('fileNameDate')}
                a['precision'] = actions.date_precision(a['datum'])
                vehicle = (x['entity'], x['entity']) if x.get('entity') and cfg['routes'].get(route, {}).get('entity') == 'text' else None
                stem, _info = naming.stem_for(a, arc.fertig(root) / folder, settings, root, short_names=short, vehicle=vehicle)
                if stem != name and not name.startswith(stem + '_0'):
                    add('NAME_REGELN_ABWEICHEND', stem)
            except Exception:
                pass
    for i, rs in ids.items():
        if len(rs) > 1:
            for r in rs:
                rows.append((r, 'DOPPELTE_ID', 'fehler', f'{len(rs)}x'))
    kdb.save_befunde(root, rows, rels=list(entries) if rels is not None else None)
    return {'dokumente': len(entries), 'befunde': Counter(r[1] for r in rows), 'zeilen': rows}


def findings(root):
    out = {}
    for b in kdb.befunde(root):
        out.setdefault(b['rel'], []).append(b)
    return out


# ---------------------------------------------------------------- Schutz manueller Werte
def protected_fields(x):
    """Manuell bestaetigte Felder eines Archivdokuments (aus XMP): manualFields (K16), fieldProvenance 'manuell',
    manuelles Datum, manuelle Kategorie."""
    out = {f for f in (x.get('manualFields') or '').split(',') if f in FIELDS}
    try:
        prov = json.loads(x.get('fieldProvenance') or '{}')
    except ValueError:
        prov = {}
    for k in ('absender', 'dokumentart', 'betreff', 'datum'):
        if isinstance(prov.get(k), dict) and prov[k].get('bestaetigt_modell') == 'manuell':
            out.add(k)
    if x.get('documentDateSource') == 'manuell' or x.get('documentDateDecision') == actions.UNKNOWN_DECISION:
        out.add('datum')
    if x.get('categorySource') == 'manuell':
        out.add('kategorie')
    return sorted(out)


# ---------------------------------------------------------------- K23 (F08/F09/F15): Detailansicht eines Dokuments
FIELD_LABELS = {'absender': 'Aussteller', 'dokumentart': 'Dokumentart', 'betreff': 'Betreff', 'datum': 'Datum',
                'kategorie': 'Kategorie'}


def document_details(root, pdf):
    """[(Bezeichnung, Wert)] fuer ein Archiv- oder Pruefdokument - nur lesend. Technische Schreibpruefung (Metadaten im PDF
    lesbar) und fachliche Freigabe stehen getrennt."""
    root, pdf = Path(root), Path(pdf)
    out = [('Pfad', str(pdf))]
    if actions.scan.unsafe_to_open(pdf):
        return out + [('Lesbarkeit', 'PDF laesst sich nicht sicher oeffnen')]
    try:
        with arc.pymupdf.open(pdf) as doc:
            x = arc.xmp_fields(doc.get_xml_metadata())
    except Exception as exc:
        return out + [('Lesbarkeit', f'PDF nicht lesbar ({type(exc).__name__})')]
    value = x.get('documentdate', '')
    exact = {'month': 'nur Monat', 'year': 'nur Jahr'}.get(x.get('documentDatePrecision', ''), 'taggenau')
    state = {'DATE_VALID': exact, 'DATE_PENDING': 'offen/unvollstaendig'}.get(x.get('documentDateStatus', ''), '')
    if x.get('documentDateDecision') == actions.UNKNOWN_DECISION:
        state = 'bewusst unbekannt (bestaetigt)'
    out += [('Datum', f'{value or "-"} {("(" + state + ")") if state else ""}'.strip()),
            ('Aussteller', x.get('provider', '') or '-'), ('Dokumentart', x.get('documentType', '') or '-'),
            ('Betreff', x.get('subjectFull') or x.get('subject', '') or '-'),
            ('Kategorie', x.get('archivePath', '') or '-'),
            ('Technische Schreibpruefung', 'Metadaten im PDF lesbar' if x else 'keine KI-Scan-Metadaten im PDF')]
    protected = protected_fields(x)
    if pdf.parent == root / '02_Pruefen':
        item = next((r for r in actions.review_documents(root) if r['pdf'] == pdf), None)
        freigabe = 'offen: ' + ((item or {}).get('grund') or 'Pruefung erforderlich')
    elif protected:
        freigabe = 'manuell bestaetigt'
    elif x.get('archiveStatus') == 'assigned':
        freigabe = 'automatisch abgelegt (nicht manuell bestaetigt)'
    else:
        freigabe = 'offen: Kategorie nicht zugeordnet'
    out.append(('Fachliche Freigabe', freigabe))
    out.append(('Geschuetzt', (', '.join(FIELD_LABELS.get(f, f) for f in protected) + ' (manuell bestaetigt)') if protected
                else 'kein Feld (noch nichts manuell bestaetigt)'))
    own, effective = x.get('documentId', ''), arc.doc_id(x)
    out.append(('PDF-Dokument-ID', own or 'keine'))
    out.append(('Index-ID (wirksam)', (effective + ('' if own else ' (Ersatz: Teilkennung)')) if effective else 'keine'))
    names = [pdf.name, *actions.former_names(root).get(os.path.normcase(os.path.abspath(pdf)), [])]
    changes = []
    for e in base.CorrectionJournal(root).entries():
        files = {Path(op.get('pfad') or '').name for op in e.get('schritte') or []}
        if files & set(names):
            changes.append(f"{e['zeit'][:16].replace('T', ' ')} {e['beschreibung']} [{e.get('status')}]")
    out.append(('Aenderungen', '\n'.join(changes[-10:]) if changes else 'keine'))
    out.append(('Entscheidungsverlauf', history.describe(history.trace(root, history.document_id(x))) or 'keiner aufgezeichnet'))
    return out


# ---------------------------------------------------------------- Auswahl
SELECTIONS = {'alle': 'Gesamtes Archiv', 'kategorie': 'Haupt- oder Unterkategorie', 'aussteller': 'Alle Dokumente eines Ausstellers',
              'scanzeitraum': 'Scanzeitraum', 'version': 'Aeltere Softwareversionen', 'befund': 'Fehlende oder widerspruechliche Metadaten',
              'manuell': 'Manuell ausgewaehlte Dokumente'}


def checked(root):
    return kdb.kv_all(root, 'geprueft')


def open_requests(root):
    return {r.get('rel') or arc.rel_of(root, Path(r['quelle'])): r
            for r in actions.requests(root, ('angefordert', 'ergebnis_bereit', 'pausiert'))
            if Path(r['quelle']).resolve().is_relative_to(arc.fertig(root).resolve())}


def select(root, cfg, art, wert='', von='', bis='', rels=None, registry=None, include_checked=False):
    """Dokumente fuer die Neuanalyse. art: alle | kategorie (wert: Route-ID oder 'haupt:<Name>') | aussteller |
    scanzeitraum (von/bis, JJJJ-MM-TT, Verarbeitungsdatum) | version (wert: Versionsbezeichnung, leer = alle aelteren) |
    befund (wert: Code, leer = alle fehlenden/widerspruechlichen Metadaten) | manuell (rels).
    Dauerhaft als geprueft markierte und bereits beauftragte Dokumente werden ausgelassen (gezaehlt)."""
    entries = kdb.documents(root, with_text=False)
    if art == 'alle':
        chosen = list(entries)
    elif art == 'kategorie':
        if wert.startswith('haupt:'):
            chosen = [r for r, e in entries.items() if arc.main_category(r, e['xmp']) == wert[6:]]
        else:
            chosen = [r for r, e in entries.items()
                      if cats.resolve(cfg, e['xmp'].get('archiveRoute')) == wert or e['xmp'].get('archiveRoute') == wert
                      or cats.route_for_folder(cfg, Path(r).parent.as_posix())[0] == wert]
    elif art == 'aussteller':
        chosen = [e['rel'] for e in arc.search(entries, cfg, registry, aussteller=wert)]
    elif art == 'scanzeitraum':
        chosen = [r for r, e in entries.items() if e['xmp'].get('processingDate')
                  and (not von or e['xmp']['processingDate'][:10] >= von) and (not bis or e['xmp']['processingDate'][:10] <= bis)]
    elif art == 'version':
        chosen = [r for r, e in entries.items() if (version_label(e['xmp']) == wert if wert else is_old_version(e['xmp']))]
    elif art == 'befund':
        f = findings(root)
        codes = {wert} if wert else {c for c, v in CODES.items() if v[2]}
        chosen = [r for r, bs in f.items() if r in entries and any(b['code'] in codes for b in bs)]
    elif art == 'manuell':
        chosen = [r for r in (rels or []) if r in entries]
    else:
        raise ValueError('Unbekannte Auswahl')
    done = checked(root)
    pending = open_requests(root)
    out, skip_checked, skip_open = [], 0, 0
    for r in sorted(set(chosen)):
        e = entries[r]
        if not include_checked and e.get('id') and e['id'] in done:
            skip_checked += 1
            continue
        if r in pending:
            skip_open += 1
            continue
        out.append(r)
    return {'rels': out, 'ausgelassen_geprueft': skip_checked, 'ausgelassen_beauftragt': skip_open}


def versions(root):
    return Counter(version_label(e['xmp']) for e in kdb.documents(root, with_text=False).values())


def estimate(root, n, felder=None):
    """K22-11 (F21): geschaetzte Laufzeit in Sekunden fuer n Dokumente aus vergleichbaren abgeschlossenen Auftraegen
    (gleicher Umfang: alle Felder bzw. nur Datum). Basis mit Anzahl und Spannweite; bei wenig Daten als grob benannt."""
    done = [r['dauer_s'] for r in actions.requests(root) if r.get('art') == ART and isinstance(r.get('dauer_s'), (int, float))
            and list(r.get('felder') or []) == list(felder or [])]
    if not done:
        return round(DEFAULT_SECONDS * n), 'Erfahrungswert 6 min je Dokument, noch keine Messwerte - grobe Schaetzung', DEFAULT_SECONDS
    done = done[-30:]
    per = sorted(done)[len(done) // 2]
    basis = (f'gemessen: Median aus {len(done)} Messung(en), bisher {fmt_minutes(min(done))} bis {fmt_minutes(max(done))} '
             'je Dokument' + (' - grobe Schaetzung' if len(done) < 5 else ''))
    return round(per * n), basis, round(per)


def fmt_minutes(secs):
    return f'{secs / 60:.1f} min'.replace('.', ',')


# ---------------------------------------------------------------- 3. Fachliche Neuanalyse: Auftraege
DATE_FINDINGS = ('DATUM_FEHLT', 'DATUM_BEWUSST_UNBEKANNT', 'DATUM_NAME_ABWEICHEND')


def request(root, rels, ocr='wiederverwenden', schutz=True, felder=None):
    """Auftraege fuer die ausgewaehlten Archivdokumente (eine Korrektur, ruecknehmbar). Das Archiv bleibt unveraendert."""
    if ocr not in ('wiederverwenden', 'neu'):
        raise ValueError('ocr: wiederverwenden | neu')
    base.assert_writable(root)
    root = Path(root)
    group = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:4]
    folder = root / 'Programm' / actions.REQ_DIR
    folder.mkdir(parents=True, exist_ok=True)
    pending = open_requests(root)
    made = []
    with base.CorrectionJournal(root).transaction('neuanalyse_angefordert', f'{len(rels)} Dokument(e)', gruppe=len(rels)) as tx:
        for rel in rels:
            pdf = arc.fertig(root) / rel
            old = pending.get(rel)
            if old is not None and pdf.is_file() and base.sha256(pdf) != old.get('quelle_sha'):
                # K22-04: veralteter Vorschlag blockiert keine neue Anforderung
                op = folder / f"{old['id']}.json"
                tx.json_file(op, lambda p=op, r=dict(old, status='quelle_geaendert', beendet=now()): base.atomic_json(p, r))
                old = None
            if old is not None or not pdf.is_file():
                continue
            x = arc.xmp_fields(_xml(pdf))
            rid = group + '-' + uuid.uuid4().hex[:6]
            rec = {'id': rid, 'art': ART, 'gruppe': group, 'status': 'angefordert', 'quelle': str(pdf), 'rel': rel,
                   'quelle_sha': base.sha256(pdf), 'bereich': 'archiv', 'alt': actions._current_values(root, pdf), 'ocr': ocr,
                   'geschuetzt': protected_fields(x) if schutz else [], 'doc_id': arc.doc_id(x), 'zeit': now(),
                   'manuell_unklar': arc.manual_uncertainty(x) if schutz else []}
            if felder:
                rec['felder'] = list(felder)          # K22-11: nur diese Felder neu beurteilen
            rec['schaetzung_s'] = estimate(root, 1, felder)[2]     # K22 (F21): spaeter mit der Messung verglichen
            path = folder / f'{rid}.json'
            tx.json_file(path, lambda p=path, r=rec: base.atomic_json(p, r))
            made.append(rid)
    return group, made


def retry(root, rid):
    """K22 (W25): fehlgeschlagenen oder veralteten Auftrag erneut anfordern; der alte Eintrag bleibt als Historie."""
    rec = next((r for r in records(root) if r['id'] == rid), None)
    if not rec or rec.get('status') not in ('fehlgeschlagen', 'quelle_geaendert'):
        raise ValueError('Dieser Auftrag kann nicht erneut angefordert werden')
    group, made = request(root, [rec['rel']], rec.get('ocr', 'wiederverwenden'), bool(rec.get('geschuetzt')) or 'manuell_unklar' in rec,
                          rec.get('felder'))
    if made:
        with base.write_lock(root, base.LOCK_TIMEOUT_UI):
            actions._save_request(root, dict(rec, status='verworfen', ersetzt_durch=group, beendet=now()))
    return group, made


def _xml(pdf):
    import pymupdf
    with pymupdf.open(pdf) as doc:
        return doc.get_xml_metadata()


def records(root, group=None, status=None):
    return [r for r in actions.requests(root, status) if r.get('art') == ART and (group is None or r.get('gruppe') == group)]


def groups(root):
    out = {}
    for r in records(root):
        g = out.setdefault(r['gruppe'], {'gruppe': r['gruppe'], 'zeit': r['zeit'], 'status': Counter()})
        g['status'][r['status']] += 1
    return sorted(out.values(), key=lambda g: g['zeit'], reverse=True)


def set_group_status(root, group, action):
    """pausieren (angefordert -> pausiert), fortsetzen (pausiert -> angefordert), abbrechen (offen -> verworfen)."""
    trans = {'pausieren': ({'angefordert'}, 'pausiert'), 'fortsetzen': ({'pausiert'}, 'angefordert'),
             'abbrechen': ({'angefordert', 'pausiert'}, 'verworfen')}[action]
    n = 0
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):
        for r in records(root, group):
            if r['status'] in trans[0]:
                r['status'] = trans[1]
                r['geaendert'] = now()
                actions._save_request(root, r)
                n += 1
    return n


# ---------------------------------------------------------------- Vergleich vor der Uebernahme
def _new_value(rec, field):
    new = rec.get('neu') or {}
    if field == 'kategorie':
        return (new.get('route') or '', new.get('entity') or '') if new.get('route') else None
    v = (new.get(field) or '').strip()
    if field == 'datum' and (not v or v == '0000-00-00'):
        return None
    return v or None


def _old_value(rec, field):
    old = rec.get('alt') or {}
    if field == 'kategorie':
        return (old.get('route') or '', old.get('entity') or '')
    return (old.get(field) or '').strip()


def _norm_category(cfg, v):
    """Aussteller-Kategorien: der Unterordner ergibt sich aus dem Aussteller -> nur die Route vergleichen."""
    if not v or not v[0]:
        return v
    route = cats.resolve(cfg, v[0]) or v[0]
    if (cfg['routes'].get(route) or {}).get('entity') == 'provider':
        return (route, '')
    return (route, v[1])


def uncertain(rec):
    """K17: Gruende, warum eine fruehere manuelle Korrektur nicht eindeutig erkennbar ist. Auftraege aus K16 haben die
    Angabe nicht - dann aus dem XMP der (unveraenderten) Quelle bestimmt."""
    if 'manuell_unklar' not in rec:
        try:
            rec['manuell_unklar'] = arc.manual_uncertainty(arc.xmp_fields(_xml(rec['quelle'])))
        except Exception:
            rec['manuell_unklar'] = ['ohne_herkunftsangabe']
    return list(rec.get('manuell_unklar') or [])


def result_reason(rec, cfg):
    """K22 (F30): sichtbarer Grund, wenn ein Ergebnis keine oder keine freigabefaehige Uebernahme bietet."""
    new = rec.get('neu') or {}
    status = new.get('status', '')
    code = new.get('grund_code', '')
    if state(rec, cfg) not in ('ergebnis_bereit', 'ohne_vorschlag'):
        return ''
    if status == 'REVIEW_OCR_CONFLICT':
        felder = ', '.join(sorted({f"{h.get('feld', '?')}" + (f" (Seite {h['seite']})" if h.get('seite') else '')
                                   for h in new.get('konflikte') or []}))
        return ('Konflikt zwischen Scannertext und neuer Texterkennung' +
                (f' bei: {felder}' if felder else ': Grund nicht verfuegbar') +
                '. Aktion: PDF oeffnen und Werte pruefen; bei Bedarf nachtraegliche OCR.')
    if status.startswith('REVIEW'):
        return f"Nicht automatisch freigegeben: {new.get('grund') or code or 'Grund nicht verfuegbar'}."
    if code:
        return f"Hinweis: {new.get('grund') or code}."
    return ''


def compare(rec, cfg):
    """Feldweiser Vergleich: [{feld, bezeichnung, bisher, neu, vorschlag (bool), geschuetzt, moeglich_manuell,
    vorausgewaehlt}]. Kategorie wird als Haupt- und Unterkategorie angezeigt und gemeinsam uebernommen.
    K17: Bei aelteren Dokumenten, deren manuelle Korrektur nicht eindeutig erkennbar ist, sind Vorschlaege als
    'moeglich_manuell' gekennzeichnet und nicht vorausgewaehlt (keine ungepruefte Sammelueberschreibung).
    Dasselbe gilt fuer ein Datum, das nicht zum Zeitraum des Dokuments passt, und fuer eine Kategorie, die die KI nur
    vorschlaegt ('unplausibel')."""
    rows = []
    prot = set(rec.get('geschuetzt') or [])
    unsure = bool(uncertain(rec))
    for f in FIELDS:
        old, new = _old_value(rec, f), _new_value(rec, f)
        if f == 'kategorie':
            old, new = _norm_category(cfg, old), (_norm_category(cfg, new) if new is not None else None)
        changed = new is not None and new != old

        def show(v):
            if f != 'kategorie':
                return v or ''
            if not v or not v[0]:
                return ''
            m = (cfg.get('_meta') or {}).get(v[0]) or {}
            return f"{m.get('haupt', v[0])} / {m.get('name', v[0])}" + (f' / {v[1]}' if v[1] else '')
        maybe = changed and unsure and f not in prot
        implausible = changed and (f == 'datum' and rec['neu'].get('grund_code') == 'DATUM_UNPLAUSIBEL' or
                                   f == 'kategorie' and rec['neu'].get('category_status') == 'unconfirmed')
        rows.append({'feld': f, 'bezeichnung': FIELD_LABELS[f], 'bisher': show(old), 'neu': show(new) if new is not None else '',
                     'vorschlag': changed, 'geschuetzt': f in prot, 'moeglich_manuell': maybe,
                     'unplausibel': implausible,
                     'nicht_geprueft': bool(rec.get('felder')) and f not in rec['felder'],
                     'vorausgewaehlt': changed and f not in prot and not maybe and not implausible})
    return rows


# ---------------------------------------------------------------- Uebernahme, Ablehnung, geprueft
class NeuanalyseError(ValueError):
    pass


def _changes(rec, fields, values):
    """Feldauswahl -> Aenderungen fuer arc.plan. values: manuell korrigierte Werte {feld: wert} (Kategorie: (route, entity))."""
    ch = {}
    for f in fields:
        v = values.get(f) if values and f in values else _new_value(rec, f)
        if v is None:
            continue
        if f == 'kategorie':
            route, entity = v if isinstance(v, (tuple, list)) else (v, '')
            ch['route'] = route
            if entity:
                ch['entity'] = entity
        else:
            ch[f] = v
    new = rec['neu']
    if 'name_date' in new and {'dokumentart', 'betreff'} & set(ch) and ch.get('dokumentart', new['dokumentart']) == new['dokumentart']:
        ch['name_date'] = new['name_date']      # the proposed subject leaves out the month that stands in front of the name
    return ch


def _record_path(root, rid):
    return Path(root) / 'Programm' / actions.REQ_DIR / f'{base.kennung_pruefen(rid, "Auftragskennung")}.json'


def mark_blocked(root, reasons):
    """K22-04: Grund eines gescheiterten Uebernahmeversuchs am Auftrag festhalten (Status bleibt 'ergebnis_bereit')."""
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):
        for rid, reason in reasons.items():
            rec = base.read_json(_record_path(root, rid))
            if rec and rec.get('status') == 'ergebnis_bereit' and rec.get('blockiert') != reason:
                if reason:
                    rec['blockiert'] = reason
                else:
                    rec.pop('blockiert', None)
                actions._save_request(root, rec)


# K22-04: Anzeigezustand je Auftrag, abgeleitet aus Status, Dokumentstand und Vorschlag
STATE_DE = {'wartet': 'wartet', 'laeuft': 'laeuft', 'pausiert': 'pausiert', 'ergebnis_bereit': 'Ergebnis bereit',
            'ohne_vorschlag': 'ohne Vorschlag', 'blockiert': 'blockiert', 'uebernommen': 'uebernommen',
            'geprueft': 'geprueft ohne Aenderung', 'verworfen': 'abgelehnt', 'veraltet': 'veraltet (Dokument geaendert)',
            'fehlgeschlagen': 'fehlgeschlagen'}
LAEUFT_MAX_S = 3 * 3600


def state(rec, cfg):
    status = rec.get('status')
    if status == 'quelle_geaendert':
        return 'veraltet'
    if status in ('angefordert', 'pausiert', 'ergebnis_bereit'):
        try:
            if base.sha256(rec['quelle']) != rec['quelle_sha']:
                return 'veraltet'
        except OSError:
            return 'blockiert' if Path(rec['quelle']).exists() else 'veraltet'
    if status == 'angefordert':
        started = rec.get('laeuft_seit')
        if started:
            try:
                if (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(started)).total_seconds() < LAEUFT_MAX_S:
                    return 'laeuft'
            except ValueError:
                pass
        return 'wartet'
    if status == 'ergebnis_bereit':
        if rec.get('blockiert'):
            return 'blockiert'
        return 'ergebnis_bereit' if any(r['vorschlag'] for r in compare(rec, cfg)) else 'ohne_vorschlag'
    return status


DONE = ('uebernommen', 'geprueft', 'verworfen')
ACTIVE = ('wartet', 'laeuft', 'pausiert')


def current_rel(rec, entries_by_id):
    """K22 (F19): aktueller Ort des Dokuments (nach Korrekturen/Verschiebungen), sonst der Ort beim Auftrag."""
    return entries_by_id.get(rec.get('doc_id') or '') or rec.get('rel_neu') or rec.get('rel', '')


def group_summary(recs, cfg):
    """K22 (F27): Zahlen einer Auftragsgruppe. Analyseende und Uebernahme bleiben unterscheidbar."""
    c = Counter(state(r, cfg) for r in recs)
    return {'ausgewaehlt': len(recs), 'offen': sum(c[k] for k in ACTIVE),
            'analysiert': sum(1 for r in recs if r.get('analysiert')), 'mit_vorschlag': c['ergebnis_bereit'] + c['uebernommen'],
            'ohne_vorschlag': c['ohne_vorschlag'], 'blockiert': c['blockiert'], 'fehlgeschlagen': c['fehlgeschlagen'],
            'uebernommen': c['uebernommen']}


def summary_text(s):
    kopf = 'Analyse abgeschlossen' if s['offen'] == 0 else f"Analyse laeuft noch ({s['offen']} offen)"
    text = (f"{kopf}: {s['ausgewaehlt']} ausgewaehlt, {s['analysiert']} analysiert, {s['mit_vorschlag']} mit Vorschlag, "
            f"{s['ohne_vorschlag']} ohne Vorschlag, {s['blockiert']} blockiert, {s['fehlgeschlagen']} fehlgeschlagen, "
            f"{s['uebernommen']} uebernommen.")
    if s['offen'] == 0 and s['mit_vorschlag'] > s['uebernommen']:
        text += ' Naechster Schritt: Vorschlaege pruefen und uebernehmen oder ablehnen.'
    elif s['offen'] == 0 and (s['ohne_vorschlag'] or s['blockiert'] or s['fehlgeschlagen']):
        text += ' Naechster Schritt: offene Faelle im Ergebnis ansehen (Grund steht in der Zeile).'
    return text


def group_counts(recs, cfg):
    """Text je Gruppe: ausgewaehlt n, je Zustand die Anzahl."""
    c = Counter(state(r, cfg) for r in recs)
    order = list(STATE_DE)
    return f'{len(recs)} ausgewaehlt: ' + ', '.join(f'{STATE_DE.get(k, k)} {c[k]}' for k in sorted(c, key=lambda k: order.index(k) if k in order else 99))


def accept(root, cfg, settings, decisions, description='Neuanalyse uebernommen'):
    """decisions: {auftrag_id: {'felder': [...], 'werte': {feld: wert}, 'ueberschreiben_bestaetigt': bool}}.
    'felder' None = alle vorausgewaehlten Felder (Sammeluebernahme): geschuetzte und moeglicherweise manuell
    korrigierte Felder, ein unplausibles Datum und eine unsichere Kategorie werden dabei NIE uebernommen, sondern
    zurueckgehalten und gemeldet. Ausdruecklich genannte geschuetzte bzw. moeglicherweise manuelle Felder nur mit 'ueberschreiben_bestaetigt' (Einzelpruefung in der
    Oberflaeche). Eine Korrektur fuer alle Dokumente (Gruppenruecknahme).
    K22-04: 'uebernommen' wird ein Auftrag nur, wenn sich sein Dokument nachweislich geaendert hat. Leere Auswahl
    ('keine_auswahl') und Werte ohne Unterschied ('ohne_unterschied') aendern nichts; der Vorschlag bleibt offen.
    Rueckgabe: {'korrektur', 'geaendert', 'angewendet', 'ohne_unterschied', 'ausgeschlossen', 'zurueckgehalten'}."""
    base.assert_writable(root)
    root = Path(root)
    recs = {r['id']: r for r in records(root)}
    items, touched, excluded, held, unchanged, claimed = [], [], {}, {}, [], {}
    for rid, d in decisions.items():
        rec = recs.get(rid)
        if not rec or rec['status'] != 'ergebnis_bereit':
            excluded[rid] = 'kein_ergebnis'
            continue
        pdf = Path(rec['quelle'])
        if not base.gehoert_zu(root, pdf) or not pdf.is_file():   # K19: eigener Bestand
            excluded[rid] = 'quelle_geaendert'
            continue
        try:
            if base.sha256(pdf) != rec['quelle_sha']:
                excluded[rid] = 'quelle_geaendert'
                continue
        except OSError:
            excluded[rid] = 'gesperrt'
            continue
        rows = {r['feld']: r for r in compare(rec, cfg)}
        sensitive = {f for f, r in rows.items() if r['geschuetzt'] or r['moeglich_manuell']}
        fields = d.get('felder')
        if fields is None:
            fields = [f for f, r in rows.items() if r['vorausgewaehlt']]
            back = sorted(f for f, r in rows.items() if r['vorschlag'] and (f in sensitive or r['unplausibel']))
        else:
            fields = [f for f in fields if f in FIELDS]
            back = sorted(f for f in fields if f in sensitive and not d.get('ueberschreiben_bestaetigt'))
            fields = [f for f in fields if f not in back]
        if back:
            # Dokument mit zurueckgehaltenen (geschuetzten oder moeglicherweise manuellen) Feldern: nichts uebernehmen,
            # Vorschlag bleibt vollstaendig zur Einzelpruefung offen (eine Teiluebernahme wuerde den Rest unerreichbar machen)
            held[rid] = back
            continue
        ch = _changes(rec, fields, d.get('werte') or {})
        if not ch:
            excluded[rid] = 'keine_auswahl'
            continue
        rel = arc.rel_of(root, pdf)
        plan = arc.plan(root, [rel], ch, cfg, settings)
        it = plan[0]
        if it['ausgeschlossen']:
            excluded[rid] = it['ausgeschlossen']
            continue
        if it['unveraendert']:
            unchanged.append(rid)
            continue
        if sender_folders.active(root) and not sender_folders.claim(root, claimed, it['neu']['absender'], it['ziel_rel']):
            excluded[rid] = 'ziel_ungueltig'
            continue
        it['bestaetigt'] = [f for f in fields if f in FIELDS]
        it['auftrag'] = rid
        items.append(it)
        touched.append((rec, fields, sorted(sensitive & set(fields)), it))
    result = {'korrektur': None, 'geaendert': 0, 'angewendet': [], 'ohne_unterschied': unchanged, 'ausgeschlossen': excluded,
              'zurueckgehalten': held}
    if not touched:
        return result
    learner = learning.correction_learner(root, 'keins')

    def verify(results):
        by_rel = {r['rel_alt']: r for r in results if r.get('pfad')}
        for _rec, _fields, _o, it in touched:
            res = by_rel.get(it['rel'])
            if res is None:
                raise NeuanalyseError('Uebernahme unvollstaendig: ' + it['rel'])
            x = arc.xmp_fields(_xml(res['pfad']))
            wrong = sorted(k for k, v in it['xmp'].items() if v and x.get(k) != str(v))
            if wrong:
                raise NeuanalyseError('Pruefung der geschriebenen Werte fehlgeschlagen: ' + ', '.join(wrong))

    def finish(tx, results):
        learner(tx, results)
        neu_pfad = {r['rel_alt']: arc.rel_of(root, r['pfad']) for r in results if r.get('pfad')}
        for rec, fields, overridden, it in touched:
            new = dict(rec, status='uebernommen', korrektur=tx.id, felder=fields, geschuetzt_ueberschrieben=overridden,
                       beendet=now(), rel_neu=neu_pfad.get(it['rel'], it['rel']))
            new.pop('blockiert', None)
            path = root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json"
            tx.json_file(path, lambda p=path, r=new: base.atomic_json(p, r))
    _res, corr = arc.apply(root, items, 'neuanalyse_uebernommen', f'{description}: {len(items)} Dokument(e)', learn=finish,
                           verify=verify)
    result.update(korrektur=corr, geaendert=len(items), angewendet=[rec['id'] for rec, _f, _o, _i in touched])
    return result


def reject(root, rids):
    base.assert_writable(root)
    root = Path(root)
    recs = {r['id']: r for r in records(root)}
    with base.CorrectionJournal(root).transaction('neuanalyse_abgelehnt', f'{len(rids)} Vorschlag/Vorschlaege') as tx:
        for rid in rids:
            rec = recs.get(rid)
            if rec and rec['status'] in ('ergebnis_bereit', 'angefordert', 'pausiert'):
                path = root / 'Programm' / actions.REQ_DIR / f'{rid}.json'
                tx.json_file(path, lambda p=path, r=dict(rec, status='verworfen', beendet=now()): base.atomic_json(p, r))
        return tx.id


def mark_checked(root, rels, value=True):
    """Dokumente dauerhaft als geprueft markieren (bzw. Markierung aufheben): kuenftige Auswahlen lassen sie aus.
    Offene Vorschlaege dieser Dokumente werden geschlossen. Eine Korrektur, ruecknehmbar."""
    base.assert_writable(root)
    root = Path(root)
    entries = kdb.documents(root, with_text=False)
    recs = {r.get('rel'): r for r in records(root, status=('ergebnis_bereit', 'angefordert', 'pausiert'))}
    with base.CorrectionJournal(root).transaction('neuanalyse_geprueft' if value else 'neuanalyse_geprueft_aufgehoben',
                                                  f'{len(rels)} Dokument(e)') as tx:
        for rel in rels:
            e = entries.get(rel)
            if not e or not e.get('id'):
                continue
            tx.db_set('geprueft', e['id'], {'rel': rel, 'zeit': now(), 'korrektur': tx.id} if value else kdb.MISSING)
            rec = recs.get(rel)
            if value and rec:
                path = root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json"
                tx.json_file(path, lambda p=path, r=dict(rec, status='geprueft', beendet=now()): base.atomic_json(p, r))
        return tx.id


def progress(root):
    """Stand aller Neuanalyse-Auftraege (fuer Status und Diagnose)."""
    recs = records(root)
    c = Counter(r['status'] for r in recs)
    open_ = Counter(tuple(r.get('felder') or ()) for r in recs if r['status'] == 'angefordert')
    left = c.get('angefordert', 0)
    secs, basis, per = estimate(root, 0)
    if open_:
        parts = [estimate(root, n, list(f) or None) for f, n in open_.items()]
        secs, basis, per = sum(p[0] for p in parts), parts[0][1], round(sum(p[0] for p in parts) / left)
    return {'status': dict(c), 'offen': left, 'restzeit_s': secs, 'basis': basis, 'je_dokument_s': per}
