"""KI-Scan V4.8.0 Korrekturfunktionen fuer die Oberflaeche (AP6, AP7). Keine KI-Aufrufe.

Jede Aenderung ist eine Transaktion (R07): Installationssperre pruefen, jeden Schritt vor der Ausfuehrung im
Korrekturjournal speichern, ausfuehren, als erledigt markieren. Fehler -> Rueckstellung; Abbruch -> Rueckstellung beim
naechsten Start (CorrectionJournal.recover). Rueckgaengig mit Konflikterkennung (R08).
- Pflichtpruefung (02_Pruefen) und optionale Ergaenzung (offene Daten im Archiv) sind getrennt (AP6.03).
- Archivierung nach manueller Korrektur ohne neue KI-Analyse (AP6.06), inkl. Lernen bestaetigter Angaben (AP7.06).
- Dateinamen-Optimierung des Altbestands nur mit Vorschau und Bestaetigung (AP5.09).
- Ordnerkonsolidierung bestaetigt identischer Aussteller (AP7.08), manueller Split (AP6.10), erneute Analyse (AP6.09).
"""
import datetime as dt
import json
import os
import re
import uuid
from pathlib import Path
import pymupdf
import archive_routing as archive
import document_types
import filing_decision
import name_template
import pdf_fields
import sender_folders
import ki_scan_base as base
import ki_scan_archive as arc
import ki_scan_categories as cats
import ki_scan_learning as learning
import ki_scan_naming as naming
import ki_scan_names as names
import ki_scan_rules as rules
import ki_scan as scan
import pdf_update

REASON_TEXT = {
    'IDENTITAET_UNGEKLAERT': 'Aussteller oder Dokumentart nicht sicher erkannt',
    'ABSENDER_BESTAETIGEN': 'Aussteller aehnlich wie ein bekannter Aussteller - gleich oder getrennt?',
    'OCR_FEHLGESCHLAGEN': 'Texterkennung fehlgeschlagen', 'OCR_ALTERNATIVE_SICHTPRUEFUNG': 'Nur in der zweiten OCR-Lesart erkannt - bitte am Dokument pruefen',
    'OCR_WIDERSPRUCH': 'OCR-Lesarten widersprechen sich in einem Feld', 'TECHNISCHER_FEHLER': 'Technischer Fehler',
    'KEINE_PASSENDE_KATEGORIE': 'Keine passende Kategorie', 'UNSICHERE_KATEGORIE': 'Kategorie unsicher oder widerspruechlich',
    'KATEGORIE_GEGENPRUEFUNG_ABGELEHNT': 'Kategorie in der Gegenpruefung abgelehnt', 'KATEGORIE_NICHT_BESTAETIGT': 'Kategorie nicht bestaetigt',
    'KATEGORIE_OFFEN': 'Kategorie offen', 'FAHRZEUG_NICHT_ZUGEORDNET': 'Fahrzeug nicht zugeordnet',
    'FAHRZEUG_NICHT_ERKANNT': 'Kein Fahrzeug erkannt', 'FAHRZEUG_NICHT_IM_TEXT': 'Vorgeschlagenes Fahrzeug steht nicht im Dokument',
    'FAHRZEUG_UNBEKANNT': 'Neue Variante eines bekannten Fahrzeugs - einmal bestaetigen',
    'FAHRZEUG_OCR_WIDERSPRUCH': 'Fahrzeug nur in einer OCR-Lesart belegt - bitte am Bild pruefen',
    'FAHRZEUG_MEHRDEUTIG': 'Mehrere Fahrzeuge bzw. Modelle im Dokument - bitte Fahrzeug bestaetigen',
    'DOKUMENTART_NICHT_BELEGT': filing_decision.TEXTS['DOKUMENTART_NICHT_BELEGT'], 'MEHRDEUTIGER_ARCHIVORDNER': 'Mehrdeutiger Archivordner',
    'NAMENSKONFLIKT_ORDNER': 'Aehnlicher Archivordner vorhanden - Alias klaeren', 'PFAD_ZU_LANG': 'Archivpfad zu lang', 'DATEINAME_FEHLER': 'Dateiname nicht bildbar',
    'ANALYSE_ZEITLIMIT': scan.model.TIME_LIMIT_REASON,
    'PDF_SIGNATUR_SPERRT': 'Signatur erlaubt keine Aenderung - Dokument bleibt unveraendert',
    **{scan.REASON_CODES[status]: text for status, text in scan.UNREADABLE.items()}}
DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')


class ActionError(ValueError):
    pass


def _check_safe(pdf):
    if scan.unsafe_to_open(pdf):
        raise ActionError('Dieses PDF laesst sich nicht sicher oeffnen: ' + scan.UNREADABLE['REVIEW_PDF_CRASH'])


def _check(root):
    base.assert_writable(root)


def date_precision(datum):
    m = DATE_RE.match(datum or '')
    if not m:
        raise ActionError('Datum im Format JJJJ-MM-TT (unbekannte Teile mit 00)')
    y, mo, d = map(int, m.groups())
    if y == 0 and mo == 0 and d == 0:
        return 'unknown'
    if not 1900 <= y <= dt.date.today().year + 1:
        raise ActionError('Jahr unplausibel')
    if mo == 0:
        if d:
            raise ActionError('Tag ohne Monat ist nicht zulaessig')
        return 'year'
    if not 1 <= mo <= 12:
        raise ActionError('Monat unplausibel')
    if d == 0:
        return 'month'
    dt.date(y, mo, d)
    return 'day'


def publish(src, folder, stem):
    return scan.publish(src, folder, stem)


# ---------------------------------------------------------------- Pflichtpruefung (AP6.04, AP6.05)
def reason_text(data, code):
    """Everything that keeps the document in review, most important first."""
    others = [c for c in (data.get('decision') or {}).get('reasons', ()) if c != code]
    first = REASON_TEXT.get(code) or data.get('grund') or filing_decision.TEXTS.get(code, code)
    if code == 'TECHNISCHER_FEHLER' and data.get('grund'):
        first += f": {data['grund']}"
    return '; '.join([first, *(REASON_TEXT.get(c) or filing_decision.TEXTS.get(c, c) for c in others)])


def review_documents(root):
    out = []
    folder = Path(root) / '02_Pruefen'
    for pdf in sorted(folder.glob('*.pdf')) if folder.is_dir() else []:
        side = next((pdf.with_suffix(s) for s in (base.REVIEW_SUFFIX, '.v473.json', '.v472.json', '.v471.json', '.v47.json', '.v46.json')
                     if pdf.with_suffix(s).exists()), None)
        data = base.read_json(side, {}) if side else {}
        data = data if isinstance(data, dict) else {}
        code = data.get('grund_code') or 'UNBEKANNT'
        felder = data.get('felder') or {}
        proposal = (data.get('freigabe_hindernis') or {})
        pending = next((r['status'] for r in requests(root, ('angefordert', 'ergebnis_bereit')) if r['quelle'] == str(pdf)), '')
        out.append({'pdf': pdf, 'sidecar': side, 'daten': data, 'grund_code': code, 'erneute_analyse': pending,
                    'grund': reason_text(data, code),
                    'werte': {k: (felder.get(k) or {}).get('wert', '') for k in ('absender', 'dokumentart', 'betreff', 'datum')},
                    'kategorie': felder.get('kategorie') or {}, 'hindernis': proposal,
                    'datum_vorschlag': data.get('datum_vorschlag') if isinstance(data.get('datum_vorschlag'), dict) else {},
                    'kategorie_vorschlag': data.get('kategorie_vorschlag') if isinstance(data.get('kategorie_vorschlag'), dict) else {}})
    return out


def route_choices(config, include_inactive=False):
    """Auswahlliste der Kategorien (K15: nur aktive; Anzeigename aus den Benutzerkategorien)."""
    out = []
    inactive = set(config.get('_inaktiv', ()))
    for key, r in config['routes'].items():
        if key in inactive and not include_inactive:
            continue
        name = (config.get('_meta', {}).get(key) or {}).get('name', '')
        out.append({'route': key, 'pfad': '/'.join(r['path']), 'haupt': r['path'][0], 'unter': '/'.join(r['path'][1:]),
                    'entity': r.get('entity'), 'beschreibung': r.get('description', ''), 'name': name,
                    'aktiv': key not in inactive})
    return out


def sender_folder(root, route, vehicle, config, index, tx=None):
    """Folder and metadata in a separate archive. The category is optional there; `tx` creates the folder."""
    if route and route not in config['routes']:
        raise ActionError('Unbekannte Kategorie')
    try:
        path = sender_folders.target(root, index['absender'], index.get('name_date') or index['datum'])
        folder = sender_folders.prepare(root, index['absender'], path, tx) if tx else arc.fertig(root) / path
    except sender_folders.SenderFolderError as exc:
        raise ActionError(str(exc)) from exc
    return folder, {**sender_folders.metadata(config, route, archive.segment(vehicle) if vehicle else '', True),
                    'archivePath': path, 'archiveStatus': 'manual'}


def target_folder(root, route, entity, config, create=False):
    """Zielordner nach Route; {entity} = Fahrzeug (bestaetigter Ordnername) oder Aussteller."""
    r = config['routes'].get(route)
    if not r:
        raise ActionError('Unbekannte Kategorie')
    base_dir = arc.fertig(root)
    current = base_dir
    for seg in r['path']:
        part = entity if seg == '{entity}' else seg
        if not part:
            raise ActionError('Fahrzeug bzw. Aussteller fuer diese Kategorie angeben')
        part = archive.segment(part) if seg == '{entity}' else part
        existing = [p for p in current.iterdir() if p.is_dir() and p.name.casefold() == part.casefold()] if current.is_dir() else []
        if len(existing) > 1:
            raise ActionError('Mehrdeutiger Archivordner')
        current = existing[0] if existing else current / part
        if create:
            current.mkdir(exist_ok=True)
            archive.plain_dir(current)
    if create and not current.resolve(strict=True).is_relative_to(base_dir.resolve(strict=True)):
        raise ActionError('Zielordner ausserhalb des Archivs')
    rel = current.relative_to(base_dir).parts
    return current, {'category': rel[0], 'subcategory': base.template_subcategory(config['routes'][route]['path'], rel),
                     'entity': entity or '',
                     'archivePath': '/'.join(rel), 'archiveRoute': route, 'archiveStatus': 'manual'}


def preview_review(root, item, values, config, settings):
    """Vorschau: Zielordner und Dateiname aus den Eingaben, ohne Schreiben."""
    precision = date_precision(values['datum'])
    a = {'datum': values['datum'], 'precision': precision, 'absender': values['absender'].strip(),
         'dokumentart': values['dokumentart'].strip(), 'betreff': values['betreff'].strip()}
    if not all(a[k] for k in ('absender', 'dokumentart', 'betreff')):
        raise ActionError('Aussteller, Dokumentart und Betreff sind Pflicht')
    pdf_fields.clean_identity(a)
    types = document_types.load(root)
    if types:
        entry = types.match(a['dokumentart'])
        if entry is None:
            raise ActionError(f"Dokumentart \"{a['dokumentart']}\" steht nicht in der Liste (Tab Dokumentarten)")
        a['dokumentart'] = entry['name']
        if entry.get('period_in_front'):
            with pymupdf.open(item['pdf']) as doc:
                a['name_date'] = types.date_in_front(entry['name'], [page.get_text() for page in doc.pages(0, min(2, len(doc)))])
    subject = a['betreff']
    if a.get('name_date'):
        a['betreff'] = document_types.without_month(subject, a['name_date']) or a['dokumentart']
    entity = values.get('entity') or (a['absender'] if config['routes'].get(values.get('route'), {}).get('entity') == 'provider' else '')
    if sender_folders.active(root):
        folder, fields = sender_folder(root, values.get('route'), values.get('entity'), config, a)
    else:
        folder, fields = target_folder(root, values.get('route'), entity, config)
    # K11/K12: Fahrzeug im Namen - volle Bezeichnung (aus dem Dokument) und Basis (Fahrzeugordner)
    vehicle = ((values.get('fahrzeug_dokument') or values.get('entity'), values.get('entity') or '')
               if config['routes'].get(values.get('route'), {}).get('entity') == 'text' and
               (values.get('fahrzeug_dokument') or values.get('entity')) else None)
    info = {}
    if values.get('dateiname'):
        stem = values['dateiname']
    else:
        stem, info = naming.stem_for(a, folder, settings, root, vehicle=vehicle)
    if not naming.STEM_RE.fullmatch(stem):
        raise ActionError('Dateiname: nur Buchstaben, Ziffern und Bindestriche, Teile durch _ getrennt')
    if naming.name_date(stem) != arc.full_date(a.get('name_date')):     # the user chose another date for the name
        a.update(name_date='', betreff=subject)
    if len(str(folder)) + len(stem) + 5 > name_template.path_limit(root):
        raise ActionError('Pfad zu lang')
    collision = (folder / (stem + '.pdf')).exists()
    # K15 (B02): tatsaechlicher Ablagename (Kollisionsnummer) und Ausnahmen der Namensbildung
    return {'index': a, 'ordner': folder, 'felder': fields, 'stem': stem, 'kollision': collision, 'entity': entity,
            'ablage_name': naming.free_name(folder, stem), 'ausnahmen': naming.exceptions(info)}


# ---------------------------------------------------------------- Fehlerinjektion fuer Tests (R07)
FAULT = os.environ.get('KI_SCAN_FEHLERTEST', '')


def _fault(step):
    """Nur fuer Regressionstests: bricht nach einem Schritt ab (Ausnahme) oder beendet den Prozess hart (':exit')."""
    if FAULT and FAULT.split(':')[0] == step:
        if FAULT.endswith(':exit'):
            os._exit(9)
        raise RuntimeError('Fehlertest nach Schritt ' + step)


def _supplement_patch(tx, root, section, key, value):
    path = Path(root) / 'Programm' / base.SUPPLEMENT_FILE
    if not path.exists():
        base.atomic_json(path, {'eintraege': {}, 'bewusst_unbekannt': {}})
    tx.json_set(path, [section, key], value)


def xmp_item(pdf):
    """Archivdokument als Bearbeitungsobjekt (fuer erneute Analyse und Korrektur archivierter Dokumente)."""
    x = scan.read_xmp(pdf)
    try:
        herkunft = json.loads(x.get('fieldProvenance') or '{}')
    except ValueError:
        herkunft = {}
    return {'pdf': Path(pdf), 'sidecar': None, 'grund_code': '', 'grund': '', 'name_date': x.get('fileNameDate', ''),
            'daten': {'processingId': x.get('processingId', ''), 'batch_sha256': x.get('originalSHA256', ''),
                      'part_sha256': x.get('sourcePartSHA256', ''), 'part_id': x.get('sourcePartId', ''),
                      'model': x.get('aiModel', ''), 'herkunft': herkunft},
            'werte': {'absender': x.get('provider', ''), 'dokumentart': x.get('documentType', ''),
                      'betreff': x.get('subjectFull') or x.get('subject', ''), 'datum': arc.full_date(x.get('documentdate')) if x.get('fileNameDate')
                      else naming.name_date(Path(pdf).name)},
            'kategorie': {'route': x.get('archiveRoute', ''), 'entity': x.get('entity', '')}, 'hindernis': {}}


def finalize_review(root, item, values, config, settings, kind='pruefung_abgeschlossen', learn=True, regel=None):
    """AP6.06 als Transaktion (R07): Zielpfad pruefen, Name bilden, Kollision pruefen, XMP schreiben und pruefen,
    ablegen, Quelle entfernen, Pruefstatus schliessen, Lernen. Jeder Schritt ist im Journal, bevor er ausgefuehrt wird;
    bei Fehler oder Abbruch wird der Ausgangszustand wiederhergestellt. Keine KI-Analyse."""
    _check(root)
    _check_safe(item['pdf'])
    root = Path(root)
    pv = preview_review(root, item, values, config, settings)
    data = item['daten']
    journal = base.CorrectionJournal(root)
    route_entity = config['routes'].get(values.get('route'), {}).get('entity')
    learn_alias = bool(values.get('fahrzeug_dokument') and values.get('entity') and route_entity == 'text' and
                       rules.tokens(values['fahrzeug_dokument']) != rules.tokens(values['entity']))
    cfg_path = root / 'Programm' / 'kategorien.json'
    tmp = root / '05_Temp' / ('manuell-' + uuid.uuid4().hex + '.pdf')
    try:
        with journal.transaction(kind, f"{item['pdf'].name} -> {pv['felder']['archivePath']}", quelle=str(item['pdf'])) as tx:
            tx.keep_file(item['pdf'])
            _fault('sicherung')
            if sender_folders.active(root):
                folder, fields = sender_folder(root, values.get('route'), values.get('entity'), config, pv['index'], tx)
            else:
                folder, fields = target_folder(root, values['route'], pv['entity'], config, create=True)
            a = dict(pv['index'], date_status=naming.date_status(pv['index']['precision'], root),
                     date_source='manuell', date_role='issue' if pv['index']['precision'] != 'unknown' else 'uncertain')
            row = {'model': data.get('model', ''), 'category_model': 'manuell', 'category_source': 'manuell',
                   'herkunft': {k: {'vorschlag_modell': (data.get('herkunft') or {}).get(k, {}).get('vorschlag_modell', ''),
                                    'bestaetigt_modell': 'manuell'} for k in ('absender', 'dokumentart', 'betreff', 'datum')},
                   'ocr_sources': (data.get('ocr') or {}).get('quellen', []), 'eskalation': data.get('eskalation', [])}
            scan.embed(item['pdf'], tmp, a, fields, data.get('processingId') or 'manuell', data.get('batch_sha256', ''),
                       data.get('part_sha256', ''), row, False,
                       {'reviewSourceSHA256': base.sha256(item['pdf']), 'fileNameSubject': pv['stem'].split('_', 2)[2],
                        'fileNameProvider': pv['stem'].split('_', 2)[1],
                        **({'fileNameDate': a.get('name_date', '')} if a.get('name_date') or item.get('name_date') else {}),
                        'manualCorrection': tx.id, 'sourcePartId': data.get('part_id', ''),
                        # K23 (F02): Entscheidung 'bewusst unbekannt' auch im Dokument festhalten
                        **({'documentDateDecision': UNKNOWN_DECISION}
                           if values.get('datum_bewusst_unbekannt') and pv['index']['precision'] != 'day' else {}),
                        # K17: in der Pruefung wurden alle fachlichen Felder bestaetigt
                        'manualFields': 'absender,betreff,datum,dokumentart' + (',kategorie' if values.get('route') else '')})
            if item.get('sidecar') is None and Path(item['pdf']).resolve().is_relative_to(arc.fertig(root).resolve()):
                arc.preserve_origin(item['pdf'], tmp)   # K15 (A07): Fremdes und Herkunft des Archivdokuments erhalten
            same = Path(item['pdf']).parent.resolve() == Path(folder).resolve() and Path(item['pdf']).stem == pv['stem']
            if same:
                # Archivdokument behaelt Ort und Namen (z.B. erneute Analyse ohne Namensaenderung): ersetzen statt _002
                tx.replace(tmp, item['pdf'])
                dest = Path(item['pdf'])
                _fault('ablage')
            else:
                dest = tx.publish(lambda f, st: publish(tmp, f, st), folder, pv['stem'])
                _fault('ablage')
                tx.remove(item['pdf'])
            _fault('quelle_entfernt')
            if item.get('sidecar'):
                closed_dir = root / 'Programm' / 'Pruefabschluss'
                closed_dir.mkdir(exist_ok=True)
                closed = dict(data, pruefstatus='abgeschlossen', ziel=str(dest), korrektur=tx.id,
                              abgeschlossen=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
                target = closed_dir / Path(item['sidecar']).name
                tx.json_file(target, lambda: base.atomic_json(target, closed))
                tx.json_remove_file(item['sidecar'])
                _fault('pruefdatei')
                if kind == 'pruefung_abgeschlossen':    # otherwise the request itself is being accepted
                    drop_requests(root, item['pdf'], tx)
            if learn and values.get('route'):
                # K15 (Nachtrag 1): Zustand 2 - manuell bestaetigtes Einzeldokument je Dokument-ID; die fruehere
                # Beobachtung desselben Dokuments wird ersetzt bzw. unter altem Aussteller/alter Art zurueckgenommen
                doc = data.get('part_id') or ''
                old = item.get('werte') or {}
                if doc and (learning.key(old.get('absender', ''), old.get('dokumentart', '')) != learning.key(a['absender'], a['dokumentart'])):
                    learning.withdraw(root, doc, old.get('absender', ''), old.get('dokumentart', ''), tx)
                learning.observe(root, doc, a['absender'], a['dokumentart'], values['route'],
                                 pv['entity'] if route_entity == 'text' else None, 'manuell', tx=tx, correction=tx.id)
            if regel and values.get('route'):   # Zustand 3: nur ausdruecklich freigegeben
                learning.create_rule(tx, root, regel, a['absender'], a['dokumentart'], values['route'], None, tx.id)
            _fault('lernregister')
            if learn_alias and learn:
                tx.json_set(cfg_path, ['shared_auto_aliases', values['fahrzeug_dokument']], archive.segment(values['entity']))
                archive.load(cfg_path)  # Gueltigkeit pruefen; Fehler -> Rueckstellung
                _fault('fahrzeugalias')
            if learn and sender_folders.active(root):
                confirm_sender(root, a, tx)
            key = scan_doc_key(data, dest)
            if pv['index']['precision'] != 'day':
                if values.get('datum_bewusst_unbekannt'):
                    _supplement_patch(tx, root, 'bewusst_unbekannt', key, dt.datetime.now().astimezone().isoformat(timespec='seconds'))
                else:
                    _supplement_patch(tx, root, 'eintraege', key, {'pfad': str(dest), 'grund': 'DATUM_OFFEN', 'status': 'offen'})
                _fault('ergaenzungsliste')
            return dest, tx.id
    finally:
        tmp.unlink(missing_ok=True)


def confirm_sender(root, index, tx):
    """Remember the sender of a finished review as confirmed, so that its next documents can be filed automatically (#13).
    Undoing the review takes back only the confirmation, unless another finished review confirmed the sender, too. The
    entry itself is what every filed document leaves behind."""
    path = root / 'Programm' / base.NAMES_FILE
    registry = names.Registry.load(path)
    sender, how, _similar = registry.match_sender(index['absender'])
    if how == 'zweifel':
        return      # similar to a known sender: the user decides on the tab for senders whether it is the same
    if how == 'neu':
        registry.apply([('sender_new', index['absender']), ('type_new', index['absender'], index['dokumentart'])])
        registry.save(backup=True)
        sender = index['absender']
    tx.json_confirm(path, ['absender', sender, 'status'], names.CONFIRMED)


def scan_doc_key(data, dest):
    part = data.get('part_id') or data.get('part_sha256') or ''
    return (data.get('processingId', '') + ':' + part[:16]) if part else Path(dest).name


# ---------------------------------------------------------------- Optionale Ergaenzung (AP4.04, AP6.07, F56, F57)
def _supplement(root):
    data = base.read_json(Path(root) / 'Programm' / base.SUPPLEMENT_FILE, {}) or {}
    data.setdefault('eintraege', {})
    data.setdefault('bewusst_unbekannt', {})
    return data


def doc_key(xmp):
    part = xmp.get('sourcePartId') or xmp.get('sourcePartSHA256', '')
    return (xmp.get('processingId', '') + ':' + part[:16]) if part else ''


# ---------------------------------------------------------------- Datumsstand (K22-08, F15): eine Logik fuer alle Stellen
UNKNOWN_DECISION = 'bewusst_unbekannt'


def former_names(root):
    """{heutiger Pfad: fruehere Dateinamen} aus dem Korrekturjournal (Umbenennungen und Verschiebungen)."""
    out = {}
    for e in base.CorrectionJournal(root).entries():
        if e.get('status') != 'abgeschlossen':
            continue
        ops = e.get('schritte') or []
        removed = [o['pfad'] for o in ops if o['art'] == 'entfernen' and o.get('erledigt')]
        placed = [o['pfad'] for o in ops if o['art'] == 'ablage' and o.get('erledigt') and o.get('pfad')]
        for old, new in zip(removed, placed):   # je Dokument erst ablegen, dann entfernen
            key = os.path.normcase(os.path.abspath(new))
            out[key] = [Path(old).name, *out.get(os.path.normcase(os.path.abspath(old)), [])]
    return out


def date_state(x, name, data, former=()):
    """'bestaetigt' | 'bewusst_unbekannt' | 'offen'. Die Entscheidung steht im XMP (ueberlebt Umbenennen, ID-Ergaenzung,
    Neuaufbau des Index); aeltere Entscheidungen nur im Register werden auch unter frueheren Schluesseln gefunden."""
    value = x.get('documentdate', '')
    if x.get('documentDateStatus') == 'DATE_VALID' and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value) and not value.startswith('0000'):
        return 'bestaetigt'
    if x.get('documentDateDecision') == UNKNOWN_DECISION:
        return UNKNOWN_DECISION
    known = data.get('bewusst_unbekannt') or {}
    if any(k and k in known for k in (doc_key(x), name, *former)):
        return UNKNOWN_DECISION
    return 'offen'


CONFIRMED_MARK = 'bestaetigt:'     # Registerwert, wenn das Dokument selbst nicht beschrieben werden kann


def decision_confirmed(x, name, data, former=()):
    known = data.get('bewusst_unbekannt') or {}
    return x.get('documentDateDecision') == UNKNOWN_DECISION or any(
        str(known.get(k, '')).startswith(CONFIRMED_MARK) for k in (doc_key(x), name, *former) if k)


def supplement_unknown_count(root):
    """K23 (F02): Anzahl Dokumente mit bestaetigt unbekanntem Datum - bleibt als Hinweis sichtbar."""
    return sum(1 for s in supplement_list(root, include_unknown=True) if s['grund'] == 'BEWUSST_UNBEKANNT')


def revoke_unknown(root, pdf):
    """Entscheidung 'bewusst unbekannt' widerrufen (XMP und Register, ruecknehmbar)."""
    _check(root)
    root, pdf = Path(root), Path(pdf)
    x = scan.read_xmp(pdf)
    keys = [k for k in (doc_key(x), pdf.name, *former_names(root).get(os.path.normcase(os.path.abspath(pdf)), [])) if k]
    tmp = root / '05_Temp' / ('datum-' + uuid.uuid4().hex + '.pdf')
    try:
        with base.CorrectionJournal(root).transaction('datum_entscheidung_widerrufen', pdf.name, quelle=str(pdf)) as tx:
            data = _supplement(root)
            for k in keys:
                if k in data['bewusst_unbekannt']:
                    _supplement_patch(tx, root, 'bewusst_unbekannt', k, base.MISSING)
            if x.get('documentDateDecision'):
                tx.keep_file(pdf)
                tmp.parent.mkdir(exist_ok=True)
                write_xmp_fields(pdf, tmp, {'documentDateDecision': '', 'manualCorrection': tx.id})
                tx.replace(tmp, pdf)
            return tx.id
    finally:
        tmp.unlink(missing_ok=True)


def supplement_list(root, include_unknown=False):
    """Archivierte Dokumente mit offenem/unvollstaendigem Datum oder Abweichung Dateiname <-> XMP-Datum."""
    data = _supplement(root)
    former = former_names(root)
    out = []
    for pdf in sorted(arc.fertig(root).rglob('*.pdf')):
        try:
            x = scan.read_xmp(pdf)
        except Exception:
            continue
        if not x:
            continue
        name_date = naming.name_date(pdf.name)
        xmp_date = x.get('documentdate', '')
        precision = x.get('documentDatePrecision', '')
        mismatch = bool(xmp_date or precision == 'unknown') and name_date != arc.expected_name_date(x)
        open_date = x.get('documentDateStatus') != 'DATE_VALID'
        frueher = former.get(os.path.normcase(os.path.abspath(pdf)), [])
        state = date_state(x, pdf.name, data, frueher)
        # K23 (F02): Nur eine im Dokument (oder ausdruecklich im Register) bestaetigte Entscheidung wird ausgeblendet.
        # Eine alte, nie im Dokument festgehaltene Entscheidung erscheint in der Standardliste zur Bestaetigung.
        unknown = state == UNKNOWN_DECISION and decision_confirmed(x, pdf.name, data, frueher)
        legacy = state == UNKNOWN_DECISION and not unknown
        if unknown and not mismatch and not include_unknown:
            continue
        if open_date or mismatch:
            entry = data['eintraege'].get(doc_key(x), {})  # K5-01: Grundcode und Kandidaten als Beleg
            out.append({'pdf': pdf, 'datum_dateiname': name_date, 'datum_xmp': xmp_date, 'genauigkeit': precision,
                        'grund': 'ABWEICHUNG_DATEINAME_XMP' if mismatch else 'BEWUSST_UNBEKANNT' if unknown else
                        'ALTE_ENTSCHEIDUNG_BESTAETIGEN' if legacy else (entry.get('grund') or 'DATUM_OFFEN'),
                        'kandidaten': entry.get('kandidaten') or []})
    return out


def set_date(root, pdf, datum, settings, unknown_confirmed=False):
    """Datum ergaenzen (Dateiname und XMP konsistent) oder bewusst unbekannt lassen - als Transaktion."""
    _check(root)
    pdf = Path(pdf)
    journal = base.CorrectionJournal(root)
    if unknown_confirmed:
        tmp = Path(root) / '05_Temp' / ('datum-' + uuid.uuid4().hex + '.pdf')
        try:
            with journal.transaction('datum_bewusst_unbekannt', pdf.name, quelle=str(pdf)) as tx:
                x0 = scan.read_xmp(pdf)
                key = doc_key(x0) or pdf.name
                stamp = dt.datetime.now().astimezone().isoformat(timespec='seconds')
                writable = bool(x0) and not arc.write_check(pdf)
                _supplement_patch(tx, root, 'bewusst_unbekannt', key, stamp if writable else CONFIRMED_MARK + stamp)
                # K22-08: Entscheidung zusaetzlich im Dokument; nicht beschreibbare (z.B. signierte) PDFs bleiben unveraendert
                if writable:
                    tx.keep_file(pdf)
                    tmp.parent.mkdir(exist_ok=True)
                    write_xmp_fields(pdf, tmp, {'documentDateDecision': UNKNOWN_DECISION, 'manualCorrection': tx.id,
                                                'manualFields': arc.merge_manual(x0.get('manualFields', ''),
                                                                                 arc.manual_uncertain_base(x0), ('datum',))})
                    tx.replace(tmp, pdf)
                return pdf, tx.id
        finally:
            tmp.unlink(missing_ok=True)
    precision = date_precision(datum)
    value = naming.date_value({'datum': datum, 'precision': precision})
    new_stem = pdf.stem
    if naming.name_date(pdf.name) and not scan.read_xmp(pdf).get('fileNameDate'):
        new_stem = naming.date_prefix({'datum': datum, 'precision': precision}, root) + '_' + pdf.stem.split('_', 1)[1]
    tmp = pdf.with_name('.datum-' + uuid.uuid4().hex + '.pdf')
    try:
        with journal.transaction('datum', f'{pdf.name}: {datum}', quelle=str(pdf)) as tx:
            tx.keep_file(pdf)
            x0 = scan.read_xmp(pdf)
            data = _supplement(root)
            for k in (doc_key(x0), pdf.name, *former_names(root).get(os.path.normcase(os.path.abspath(pdf)), [])):
                if k and k in data['bewusst_unbekannt']:
                    _supplement_patch(tx, root, 'bewusst_unbekannt', k, base.MISSING)
            write_xmp_fields(pdf, tmp, {'documentdate': value, 'documentDatePrecision': precision,
                                        **({'documentDateDecision': ''} if x0.get('documentDateDecision') else {}),
                                        'documentDateStatus': naming.date_status(precision, root),
                                        'documentDateSource': 'manuell', 'documentDateRole': 'issue', 'manualCorrection': tx.id,
                                        # K17: manuell bestaetigte Felder eindeutig vermerken
                                        'manualFields': arc.merge_manual(x0.get('manualFields', ''), arc.manual_uncertain_base(x0),
                                                                         ('datum',))})
            if new_stem != pdf.stem:
                dest = tx.publish(lambda f, st: publish(tmp, f, st), pdf.parent, new_stem)
                _fault('ablage')
                tx.remove(pdf)
            else:
                tx.replace(tmp, pdf)
                dest = pdf
            return dest, tx.id
    finally:
        tmp.unlink(missing_ok=True)


def write_xmp_fields(src, dest, updates):
    """Aendert einzelne KI-Scan-XMP-Felder, prueft das Ergebnis (Seitenzahl, Felder) und speichert nach dest."""
    import xml.etree.ElementTree as ET
    ns = base.NS
    with pdf_update.changed_copy(src, dest) as doc:
        count = len(doc)
        tree = ET.fromstring(doc.get_xml_metadata())
        desc = next(tree.iter('{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description'))
        for k, v in updates.items():
            el = desc.find(f'{{{ns}}}{k}')
            if el is None:
                el = ET.SubElement(desc, f'{{{ns}}}{k}')
            el.text = str(v)
        doc.set_xml_metadata(ET.tostring(tree, encoding='unicode'))
    with pymupdf.open(dest) as doc:
        x = ET.fromstring(doc.get_xml_metadata())
        if len(doc) != count or any(x.findtext(f'.//{{{ns}}}{k}') != str(v) for k, v in updates.items()):
            raise RuntimeError('XMP-Pruefung fehlgeschlagen')


# ---------------------------------------------------------------- Dateinamen optimieren (AP5.09)
def rename_proposals(root, pdfs, settings):
    out = []
    try:
        cfg = archive.load(Path(root) / 'Programm' / 'kategorien.json')
    except Exception:
        cfg = {}
    cfg_routes, aliases = cfg.get('routes', {}), cfg.get('shared_auto_aliases', {})
    for pdf in pdfs:
        pdf = Path(pdf)
        try:
            x = scan.read_xmp(pdf)
            a = {'datum': arc.full_date(x.get('documentdate')) if x.get('fileNameDate') else naming.name_date(pdf.name) or '0000-00-00',
                 'name_date': x.get('fileNameDate'), 'absender': x['provider'], 'dokumentart': x['documentType'], 'betreff': x.get('subjectFull') or x['subject']}
            a['precision'] = date_precision(a['datum'])
            # K11: Vorschlag nach den aktuellen Regeln (Kurzname/Rechtsform, Gesamtlaenge 60/80). Nur Vorschau;
            # umbenannt wird ausschliesslich, was der Benutzer auswaehlt und bestaetigt. Fahrzeugordner schuetzen die
            # Fahrzeugbezeichnung (XMP entity).
            # K12: Fahrzeugdokument (Route mit Fahrzeug): volle Bezeichnung = bestaetigter Alias dieses Ordners, der im
            # vollstaendigen Betreff steht; Basis = Ordnername. Sonst nur Schutz des Ordnernamens.
            vehicle = None
            if x.get('entity') and cfg_routes.get(x.get('archiveRoute'), {}).get('entity') == 'text':
                subj = naming.fold(' '.join(naming.words(a['betreff'])))
                fulls = [k for k, v in aliases.items() if v == x['entity'] and naming.fold(' '.join(naming.words(k))) in subj]
                vehicle = (max(fulls, key=len) if fulls else x['entity'], x['entity'])
            stem, info = naming.stem_for(a, pdf.parent, settings, root, vehicle=vehicle)
            coll = stem != pdf.stem and (pdf.parent / (stem + '.pdf')).exists()
            out.append({'pdf': pdf, 'alt': pdf.name, 'neu': stem + '.pdf', 'aenderung': stem != pdf.stem, 'kollision': coll,
                        'kollision_name': naming.free_name(pdf.parent, stem, own=pdf) if coll else '',
                        'ausnahmen': naming.exceptions(info), 'laenge': info.get('dateiname_laenge', len(stem) + 4)})
        except (KeyError, ValueError, RuntimeError) as exc:
            out.append({'pdf': pdf, 'alt': pdf.name, 'neu': '', 'aenderung': False, 'kollision': False, 'fehler': type(exc).__name__})
    return out


def apply_renames(root, choices):
    """K22 (W21): mehrere Umbenennungen als EINE Gruppe (vorab gesichert, gemeinsam ruecknehmbar). choices: (pdf, neuer
    Stamm). Archivdateien ueber die gemeinsame Aenderungslogik; Pruefdateien einzeln wie bisher.
    Rueckgabe (Anzahl, Korrektur-IDs)."""
    _check(root)
    root = Path(root)
    fertig = arc.fertig(root).resolve()
    archive_items, singles, ziele = [], [], set()
    settings = base.load_settings(root)
    config = cats.load_config(root, settings)
    for pdf, stem in choices:
        pdf = Path(pdf)
        if not naming.STEM_RE.fullmatch(stem):
            raise ActionError('Ungueltiger Dateiname')
        ziel = os.path.normcase(str(pdf.parent / (stem + '.pdf')))
        if ziel in ziele or (pdf.parent / (stem + '.pdf')).exists():
            raise ActionError('Dateiname bereits vorhanden')
        ziele.add(ziel)
        if not pdf.resolve().is_relative_to(fertig):
            singles.append((pdf, stem))
            continue
        items = arc.plan(root, [arc.rel_of(root, pdf)], {'dateiname': stem}, config, settings)
        if items[0]['ausgeschlossen']:
            raise ActionError('Umbenennen nicht moeglich: ' + items[0]['ausgeschlossen'])
        archive_items += items
    done, ids = 0, []
    if archive_items:
        res, corr = arc.apply(root, archive_items, 'dateiname', f'{len(archive_items)} Datei(en) umbenannt')
        done, ids = len(res), [corr]
    for pdf, stem in singles:
        _dest, corr = apply_rename(root, pdf, stem)
        done, ids = done + 1, ids + [corr]
    return done, ids


def apply_rename(root, pdf, new_stem):
    """K15 (A07): Umbenennen ueber die gemeinsame Aenderungslogik - fileNameProvider, fileNameSubject und Korrektur-ID
    werden nachgefuehrt. Pruefdokumente (ausserhalb 01_Fertig) wie bisher."""
    _check(root)
    pdf = Path(pdf)
    if not naming.STEM_RE.fullmatch(new_stem):
        raise ActionError('Ungueltiger Dateiname')
    if (pdf.parent / (new_stem + '.pdf')).exists():
        raise ActionError('Dateiname bereits vorhanden')
    if pdf.resolve().is_relative_to(arc.fertig(root).resolve()):
        settings = base.load_settings(root)
        items = arc.plan(root, [arc.rel_of(root, pdf)], {'dateiname': new_stem}, cats.load_config(root, settings), settings)
        if items[0]['ausgeschlossen']:
            raise ActionError('Umbenennen nicht moeglich: ' + items[0]['ausgeschlossen'])
        res, corr = arc.apply(root, items, 'dateiname', f'{pdf.name} -> {new_stem}.pdf')
        return Path(res[0]['pfad']), corr
    tmp = pdf.with_name('.name-' + uuid.uuid4().hex + '.pdf')
    try:
        with base.CorrectionJournal(root).transaction('dateiname', f'{pdf.name} -> {new_stem}.pdf', quelle=str(pdf)) as tx:
            tx.keep_file(pdf)
            parts = new_stem.split('_', 2)
            x0 = scan.read_xmp(pdf)
            write_xmp_fields(pdf, tmp, {'fileNameSubject': parts[2], 'fileNameProvider': parts[1], 'manualCorrection': tx.id,
                                        'manualFields': arc.merge_manual(x0.get('manualFields', ''), arc.manual_uncertain_base(x0), ())})
            dest = tx.publish(lambda f, st: publish(tmp, f, st), pdf.parent, new_stem)
            _fault('ablage')
            tx.remove(pdf)
            return dest, tx.id
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- Register und Ordner (AP7.04, AP7.05, AP7.08)
# ---------------------------------------------------------------- K11: Kurznamensregister (nur Dateiname)
def short_names(root):
    """Eintraege {voller Absender: Kurzname} wie gespeichert."""
    data = base.read_json(Path(root) / 'Programm' / naming.SHORT_FILE, {}) or {}
    e = data.get('eintraege') if isinstance(data, dict) else None
    return dict(e) if isinstance(e, dict) else {}


def short_name_preview(root, sender, short, settings, kind='Rechnung', subject='Rechnung'):
    """Beispiel-Dateiname mit dem (noch nicht gespeicherten) Kurznamen; ohne Schreiben."""
    table = naming.load_short_names(root)
    key = naming.fold(' '.join(naming.words(sender)))
    if short.strip():
        table[key] = short.strip()
    else:
        table.pop(key, None)
    part, how = naming.sender_for_name(sender, settings, root, short_names=table)
    return f'2026-01-31_{part}_{naming.clean(subject, 10_000)}.pdf', how


def set_short_name(root, sender, short):
    """Kurzname setzen (short leer = entfernen). Transaktion im Korrekturjournal, rueckgaengig moeglich.
    Wirkt nur fuer kuenftige Dateinamen; bestehende Dateien werden nicht umbenannt."""
    _check(root)
    sender, short = (sender or '').strip(), (short or '').strip()
    if not sender:
        raise ActionError('Absender fehlt')
    path = Path(root) / 'Programm' / naming.SHORT_FILE
    data = base.read_json(path, {}) or {}
    if not isinstance(data, dict):
        data = {}
    entries = dict(data.get('eintraege') or {})
    # gleicher Absender in anderer Schreibweise: vorhandenen Schluessel ersetzen
    key = naming.fold(' '.join(naming.words(sender)))
    for k in [k for k in entries if naming.fold(' '.join(naming.words(k))) == key]:
        entries.pop(k)
    if short:
        entries[sender] = short
    errors = naming.validate_short_names(entries)
    if errors:
        raise ActionError('; '.join(errors))
    new = {'version': 1, 'hinweis': 'Kurznamen gelten nur fuer kuenftige Dateinamen. Absenderordner, Namensregister und '
                                    'XMP behalten den vollen Namen. Bestehende Dateien werden nicht umbenannt.',
           'eintraege': dict(sorted(entries.items(), key=lambda kv: naming.fold(kv[0])))}
    with base.CorrectionJournal(root).transaction('kurzname', ('Kurzname ' + sender + ' -> ' + short) if short
                                                   else ('Kurzname entfernt: ' + sender)) as tx:
        tx.json_file(path, lambda: base.atomic_json(path, new))
        return tx.id


def register_action(root, action, *args, override=False):
    """Registeraenderung als Transaktion. Rueckgaengig nur, wenn das Register seither unveraendert ist (R08)."""
    _check(root)
    path = Path(root) / 'Programm' / base.NAMES_FILE
    with base.CorrectionJournal(root).transaction('register', action + ': ' + ' | '.join(args)) as tx:
        def write():
            reg = names.Registry.load(path)
            fn = {'gleich': reg.confirm_same, 'getrennt': reg.confirm_separate, 'umbenennen': reg.rename_sender,
                  'dokumentart_umbenennen': reg.rename_type, 'dokumentart_zusammenfuehren': reg.merge_type}[action]
            fn(*args, **({'override': True} if override and action == 'gleich' else {}))
            reg.save(backup=True)
        tx.json_file(path, write)
        return tx.id


def folder_alias_check(registry, folder, provider):
    """K23 (F04): Darf der Ordnername als bestaetigte Kurzform des Ausstellers gelten? (True, '') oder (False, Grund).
    Blockiert wird, wenn der Name zu einem anderen Aussteller gehoert oder nicht aus dem Ausstellernamen stammt."""
    if registry is None or not provider or not folder:
        return False, 'Aussteller oder Register nicht lesbar'
    own = registry.entry_of(provider)
    want = naming.fold(folder)
    for name, e in registry.senders.items():
        if name != own and any(naming.fold(_segment(v)) == want for v in (name, *e['varianten'])):
            return False, f'Der Ordnername gehoert bereits zum Aussteller "{name}"'
    parts = [p for p in want.split('-') if p]
    words = [p for p in naming.fold(_segment(provider)).split('-') if p]
    acronym = ''.join(w[0] for w in words)
    if not parts or not (all(p in words for p in parts) or (len(parts) == 1 and len(parts[0]) >= 2 and parts[0] == acronym)):
        return False, 'Der Ordnername ist keine erkennbare Kurzform des Ausstellers'
    return True, ''


def _segment(text):
    try:
        return archive.segment(text)
    except archive.ArchiveError:
        return ''


def confirm_folder_alias(root, folder, provider):
    """Kurzform nach Rueckfrage im Register bestaetigen (ruecknehmbar). Keine Datei wird verschoben oder geaendert."""
    _check(root)
    path = Path(root) / 'Programm' / base.NAMES_FILE
    ok, reason = folder_alias_check(names.Registry.load(path), folder, provider)
    if not ok:
        raise ActionError(reason)
    alias = folder.replace('-', ' ')
    with base.CorrectionJournal(root).transaction('register', f'Ordner-Kurzform: {alias} | {provider}') as tx:
        def write():
            reg = names.Registry.load(path)
            if reg.entry_of(provider) is None:
                reg.apply([('sender_new', provider)])
            reg.confirm_same(alias, reg.entry_of(provider) or provider)
            reg.save(backup=True)
        tx.json_file(path, write)
        return tx.id


class VorschauVeraltet(ActionError):
    """K18 (P0-01): Der Bestand entspricht nicht mehr der bestaetigten Vorschau; nichts wurde geaendert."""


class MergeVorschau(list):
    """Anzeigezeilen der Vorschau; .auftrag (arc.MergePlan) ist genau das, was nach der Bestaetigung ausgefuehrt wird."""


def merge_preview(root, source, target, verschiedene_aussteller=False):
    """K15 (A07) / K18: Vorschau ueber die gemeinsame Aenderungslogik. Jede PDF erhaelt die XMP-Werte des Zielordners
    (Kategorie, Unterkategorie, Unterordner, Pfad, Route). Im Ziel identische Dateien werden nicht doppelt abgelegt.
    Verschiedene Aussteller werden ausgewiesen und nur mit ausdruecklicher Bestaetigung zusammengefuehrt. Der Zielordner
    muss eindeutig einer Kategorie entsprechen."""
    source, target = Path(source), Path(target)
    base_dir = arc.fertig(root).resolve()
    for p in (source, target):
        if not p.resolve().is_relative_to(base_dir) or not p.is_dir():
            raise ActionError('Ordner muessen im Archiv liegen')
    if source.resolve() == target.resolve():
        raise ActionError('Quelle und Ziel sind gleich')
    settings = base.load_settings(root)
    cfg = cats.load_config(root, settings)
    src_rel, dst_rel = source.resolve().relative_to(base_dir).as_posix(), target.resolve().relative_to(base_dir).as_posix()
    try:
        items = arc.merge_plan(root, src_rel, dst_rel, cfg, settings, _registry(root), allow_other_sender=verschiedene_aussteller)
    except arc.ArchiveOpError as exc:
        raise ActionError(str(exc)) from exc
    view = MergeVorschau({'datei': Path(it['pdf']), 'identisch_vorhanden': it.get('ausgeschlossen') == 'duplikat_im_ziel',
                          'kollision': 'kollision' in it['konflikte'], 'aussteller_abweichend': 'anderer_aussteller' in it['konflikte'],
                          'ausgeschlossen': it['ausgeschlossen'], 'ziel': it.get('ziel_name_vorschau', ''),
                          'xmp_ziel': sorted(it.get('duplikat_xmp') or {}), 'element': it} for it in items)
    view.auftrag, view.verschiedene_aussteller = items, verschiedene_aussteller
    return view


def merge_blocked(vorschau):
    return [p for p in vorschau if p['ausgeschlossen'] and p['ausgeschlossen'] != 'duplikat_im_ziel']


def merge_execute(root, vorschau):
    """K18 (P0-01): Genau die bestaetigte Vorschau ausfuehren. Es wird nicht neu geplant; bei jeder Abweichung des
    Quell- oder Zielbestands Abbruch (VorschauVeraltet) ohne Aenderung. Rueckgabe: Bericht."""
    _check(root)
    blocked = merge_blocked(vorschau)
    if blocked:
        raise ActionError('Nicht zusammenfuehrbar: ' + ', '.join(f"{p['datei'].name} ({p['ausgeschlossen']})" for p in blocked[:5]))
    items = vorschau.auftrag
    try:
        results, corr = arc.merge_apply(root, items.source_rel, items.target_rel, items)
    except arc.PlanOutdated as exc:
        raise VorschauVeraltet(str(exc)) from exc
    except arc.ArchiveOpError as exc:
        raise ActionError(str(exc)) from exc
    # Hinweis (nicht Teil des Vorgangs): weitere Dateien im Zielordner, deren XMP einen anderen Pfad nennt
    other = 0
    touched = {Path(r['rel']).name for r in results if r['rel']} | {Path(r['duplikat_ziel']).name for r in results if r.get('duplikat')}
    for p in (arc.fertig(root) / items.target_rel).glob('*.pdf'):
        if p.name not in touched:
            try:
                other += scan.read_xmp(p).get('archivePath', items.target_rel) not in ('', items.target_rel)
            except Exception:
                pass
    return {'korrektur': corr, 'verschoben': sum(1 for r in results if not r.get('duplikat')),
            'duplikate': sum(1 for r in results if r.get('duplikat')),
            'xmp_korrigiert': len({r['duplikat_ziel'] for r in results if r.get('duplikat') and r['duplikat_xmp']}),
            'weitere_abweichend': other}


def merge_folders(root, source, target, apply=False, verschiedene_aussteller=False, vorschau=None):
    """Vorschau (apply=False) oder Ausfuehrung. Mit vorschau wird genau diese ausgefuehrt; ohne vorschau (Aufruf aus
    einem Skript, ohne Rueckfrage) wird sie im selben Aufruf erstellt. Die Oberflaeche uebergibt immer die bestaetigte."""
    if vorschau is None:
        vorschau = merge_preview(root, source, target, verschiedene_aussteller)
    if apply:
        merge_execute(root, vorschau)
    return vorschau


def _registry(root):
    try:
        return names.Registry.load(Path(root) / 'Programm' / base.NAMES_FILE)
    except Exception:
        return None


# ---------------------------------------------------------------- Split (AP6.10)
def manual_split(root, pdf, starts):
    """Teilt ein Pruefdokument an den Startseiten (1-basiert). Teile gehen als neue Pruefdokumente nach 02_Pruefen;
    das Original in 03_Originale bleibt unveraendert. Transaktion mit Seitenpruefung."""
    _check(root)
    pdf = Path(pdf)
    _check_safe(pdf)
    with pymupdf.open(pdf) as doc:
        n = len(doc)
    starts = sorted(set(int(s) for s in starts))
    if not starts or starts[0] != 1 or starts[-1] > n:
        raise ActionError('Startseiten: 1 und weitere Seiten innerhalb des Dokuments')
    ranges = [(a, (starts[i + 1] - 1) if i + 1 < len(starts) else n) for i, a in enumerate(starts)]
    side = pdf.with_suffix(base.REVIEW_SUFFIX)
    outs = []
    with base.CorrectionJournal(root).transaction('manueller_split', f'{pdf.name}: {len(ranges)} Teile', quelle=str(pdf)) as tx:
        tx.keep_file(pdf)
        for i, (a, b) in enumerate(ranges, 1):
            tmp = pdf.with_name(f'.split-{uuid.uuid4().hex}.pdf')
            try:
                with pymupdf.open(pdf) as doc, pymupdf.open() as part:
                    part.insert_pdf(doc, from_page=a - 1, to_page=b - 1)
                    part.save(tmp)
                dest = tx.publish(lambda f, st: publish(tmp, f, st), pdf.parent, f'{pdf.stem}_Teil-{i}')
            finally:
                tmp.unlink(missing_ok=True)
            sc = dest.with_suffix(base.REVIEW_SUFFIX)
            record = {'schema': base.REVIEW_SCHEMA, 'status': 'REVIEW', 'grund_code': 'MANUELL_GETEILT',
                      'grund': f'Seiten {a}-{b} aus {pdf.name}', 'felder': {}, 'quelle': pdf.name}
            tx.json_file(sc, lambda sc=sc, record=record: base.atomic_json(sc, record))
            outs.append(dest)
        if sum(pymupdf.open(o).page_count for o in outs) != n:
            raise RuntimeError('Seitenzahl nach dem Split stimmt nicht')
        _fault('teile')
        tx.remove(pdf)
        if side.exists():
            tx.json_remove_file(side)
    return outs


# ---------------------------------------------------------------- Erneute Analyse (AP6.09, R11)
REQ_DIR = 'Wiederholungen'


def requests(root, status=None):
    folder = Path(root) / 'Programm' / REQ_DIR
    out = []
    for p in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        d = base.read_json(p)
        if isinstance(d, dict) and (status is None or d.get('status') in status):
            out.append(d)
    return out


def _current_values(root, pdf):
    pdf = Path(pdf)
    if pdf.parent.name == '02_Pruefen':
        item = next((r for r in review_documents(Path(pdf).parents[1]) if r['pdf'] == pdf), None)
        if item:
            return dict(item['werte'], route=(item['kategorie'] or {}).get('route', ''), entity=(item['kategorie'] or {}).get('entity', ''),
                        status=item['daten'].get('status', ''), grund_code=item['grund_code'])
    item = xmp_item(pdf)
    rel = pdf.parent.relative_to(arc.fertig(root)).as_posix() if pdf.parent.is_relative_to(arc.fertig(root)) else ''
    return dict(item['werte'], route=item['kategorie']['route'], entity=item['kategorie']['entity'], status='abgelegt', grund_code='',
                archivpfad=rel, dateiname=pdf.stem)


def request_reanalysis(root, pdf):
    """AP6.09/R11: Auftrag mit Bezug zum bisherigen Dokument. Das Dokument bleibt unveraendert an seinem Ort, bis ein
    neues Ergebnis ausdruecklich uebernommen wird. Pruef- und Archivdokumente sind moeglich."""
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        root, pdf = Path(root), Path(pdf)
        _check_safe(pdf)
        if (status := scan.review_status(pdf)) in scan.TOO_LARGE:
            raise ActionError(scan.UNREADABLE[status])
        inside = pdf.resolve()
        if not (inside.is_relative_to((root / '02_Pruefen').resolve()) or inside.is_relative_to(arc.fertig(root).resolve())):
            raise ActionError('Erneute Analyse nur fuer Dokumente in 02_Pruefen oder 01_Fertig')
        if any(r['quelle'] == str(pdf) for r in requests(root, ('angefordert', 'ergebnis_bereit'))):
            raise ActionError('Fuer dieses Dokument laeuft bereits eine erneute Analyse')
        rid = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
        path = root / 'Programm' / REQ_DIR / f'{rid}.json'
        path.parent.mkdir(exist_ok=True)
        record = {'id': rid, 'status': 'angefordert', 'quelle': str(pdf), 'quelle_sha': base.sha256(pdf),
                  'bereich': 'pruefung' if pdf.parent.name == '02_Pruefen' else 'archiv', 'alt': _current_values(root, pdf),
                  'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds')}
        with base.CorrectionJournal(root).transaction('erneute_analyse_angefordert', pdf.name, quelle=str(pdf)) as tx:
            tx.json_file(path, lambda: base.atomic_json(path, record))
        return rid


def _request_path(root, rid):
    return Path(root) / 'Programm' / REQ_DIR / f"{base.kennung_pruefen(rid, 'Auftragskennung')}.json"   # K21


def _save_request(root, record):
    base.atomic_json(_request_path(root, record['id']), record)


def drop_requests(root, pdf, tx):
    """Reject the open requests for a document that leaves the review, as part of its correction."""
    for rec in requests(root, ('angefordert', 'ergebnis_bereit')):
        if rec['quelle'] == str(pdf):
            closed = dict(rec, status='verworfen', beendet=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
            tx.json_file(_request_path(root, rec['id']), lambda closed=closed: _save_request(root, closed))


def reject_reanalysis(root, rid):
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        rec = base.read_json(_request_path(root, rid))
        if not rec or rec.get('status') not in ('angefordert', 'ergebnis_bereit'):
            raise ActionError('Auftrag ist bereits abgeschlossen')
        rec.update(status='verworfen', beendet=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
        _save_request(root, rec)


def apply_reanalysis(root, rid, config, settings, values=None, learn=None, regel=None):
    """Neues Ergebnis erst nach ausdruecklicher Bestaetigung uebernehmen (Transaktion). K15 (A06): Lernen fuer
    Bestandsdokumente optional, Standard 'Nur Auswahl aendern'; Pruefdokumente lernen wie bisher."""
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        rec = base.read_json(_request_path(root, rid))
        if not rec or rec.get('status') != 'ergebnis_bereit':
            raise ActionError('Kein uebernehmbares Ergebnis')
        pdf = Path(rec['quelle'])
        if not base.gehoert_zu(root, pdf):   # K19: Auftrag aus einem kopierten Bestand - dort liegende Dateien nie anfassen
            raise ActionError('Der Auftrag stammt aus einer anderen Installation; in diesem Bestand neu anfordern')
        if not pdf.exists() or base.sha256(pdf) != rec['quelle_sha']:
            raise ActionError('Das Dokument wurde seit dem Auftrag veraendert oder verschoben; neu anfordern')
        new = rec['neu']
        values = values or {k: new.get(k, '') for k in ('absender', 'dokumentart', 'betreff', 'datum', 'route', 'entity')}
        values.setdefault('fahrzeug_dokument', new.get('fahrzeug_dokument', ''))
        if rec['bereich'] == 'pruefung':
            item = next((r for r in review_documents(root) if r['pdf'] == pdf), None)
            if item is None:
                raise ActionError('Pruefdokument nicht gefunden')
        else:
            item = xmp_item(pdf)
        if learn is None:
            learn = rec['bereich'] == 'pruefung'
        dest, corr = finalize_review(root, item, values, config, settings, kind='erneute_analyse_uebernommen', learn=learn, regel=regel)
        rec.update(status='uebernommen', ziel=str(dest), korrektur=corr, beendet=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
        _save_request(root, rec)
        return dest, corr
