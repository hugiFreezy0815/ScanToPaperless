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
import archive_v4 as archive
import ki_scan_base_v480 as base
import ki_scan_naming_v480 as naming
import ki_scan_names_v472 as names
import ki_scan_rules_v480 as rules
import ki_scan_v45 as legacy
import ki_scan_v46 as v46
import ki_scan_v480 as scan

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
    'DOKUMENTART_NICHT_BELEGT': 'Dokumentart widerspricht der Ueberschrift - bitte bestaetigen', 'MEHRDEUTIGER_ARCHIVORDNER': 'Mehrdeutiger Archivordner',
    'NAMENSKONFLIKT_ORDNER': 'Aehnlicher Archivordner vorhanden - Alias klaeren', 'PFAD_ZU_LANG': 'Archivpfad zu lang', 'DATEINAME_FEHLER': 'Dateiname nicht bildbar'}
DATE_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})$')


class ActionError(ValueError):
    pass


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
                    'grund': REASON_TEXT.get(code, data.get('grund') or code),
                    'werte': {k: (felder.get(k) or {}).get('wert', '') for k in ('absender', 'dokumentart', 'betreff', 'datum')},
                    'kategorie': felder.get('kategorie') or {}, 'hindernis': proposal,
                    'datum_vorschlag': data.get('datum_vorschlag') if isinstance(data.get('datum_vorschlag'), dict) else {}})
    return out


def route_choices(config):
    out = []
    for key, r in config['routes'].items():
        out.append({'route': key, 'pfad': '/'.join(r['path']), 'haupt': r['path'][0], 'unter': '/'.join(r['path'][1:]),
                    'entity': r.get('entity'), 'beschreibung': r.get('description', '')})
    return out


def target_folder(root, route, entity, config, create=False):
    """Zielordner nach Route; {entity} = Fahrzeug (bestaetigter Ordnername) oder Aussteller."""
    r = config['routes'].get(route)
    if not r:
        raise ActionError('Unbekannte Kategorie')
    base_dir = Path(root) / '01_Fertig'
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
    return current, {'category': rel[0], 'subcategory': rel[1] if len(rel) > 1 else '', 'entity': entity or '',
                     'archivePath': '/'.join(rel), 'archiveRoute': route, 'archiveStatus': 'manual'}


def preview_review(root, item, values, config, settings):
    """Vorschau: Zielordner und Dateiname aus den Eingaben, ohne Schreiben."""
    precision = date_precision(values['datum'])
    a = {'datum': values['datum'], 'precision': precision, 'absender': values['absender'].strip(),
         'dokumentart': values['dokumentart'].strip(), 'betreff': values['betreff'].strip()}
    if not all(a[k] for k in ('absender', 'dokumentart', 'betreff')):
        raise ActionError('Aussteller, Dokumentart und Betreff sind Pflicht')
    entity = values.get('entity') or (a['absender'] if config['routes'].get(values.get('route'), {}).get('entity') == 'provider' else '')
    folder, fields = target_folder(root, values.get('route'), entity, config)
    # K11/K12: Fahrzeug im Namen - volle Bezeichnung (aus dem Dokument) und Basis (Fahrzeugordner)
    vehicle = ((values.get('fahrzeug_dokument') or values.get('entity'), values.get('entity') or '')
               if config['routes'].get(values.get('route'), {}).get('entity') == 'text' and
               (values.get('fahrzeug_dokument') or values.get('entity')) else None)
    stem = values.get('dateiname') or naming.stem_for(a, folder, settings, root, vehicle=vehicle)[0]
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[A-Za-z0-9\-]+_[A-Za-z0-9\-]+', stem):
        raise ActionError('Dateiname: nur Buchstaben, Ziffern und Bindestriche, Teile durch _ getrennt')
    if len(str(folder)) + len(stem) + 5 > naming.WINDOWS_MAX:
        raise ActionError('Pfad zu lang')
    collision = (folder / (stem + '.pdf')).exists()
    return {'index': a, 'ordner': folder, 'felder': fields, 'stem': stem, 'kollision': collision, 'entity': entity}


# ---------------------------------------------------------------- Fehlerinjektion fuer Tests (R07)
FAULT = os.environ.get('KI_SCAN_FEHLERTEST', '')


def _fault(step):
    """Nur fuer Regressionstests: bricht nach einem Schritt ab (Ausnahme) oder beendet den Prozess hart (':exit')."""
    if FAULT and FAULT.split(':')[0] == step:
        if FAULT.endswith(':exit'):
            os._exit(9)
        raise RuntimeError('Fehlertest nach Schritt ' + step)


def _memory_patch(tx, root, sender, doc_type, route, entity, source):
    mem = rules.CategoryMemory(root)
    key = mem.key(sender, doc_type)
    mem.record(sender, doc_type, route, entity, source)
    tx.json_set(mem.path, ['eintraege', key], mem.data['eintraege'][key])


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
    return {'pdf': Path(pdf), 'sidecar': None, 'grund_code': '', 'grund': '',
            'daten': {'processingId': x.get('processingId', ''), 'batch_sha256': x.get('originalSHA256', ''),
                      'part_sha256': x.get('sourcePartSHA256', ''), 'part_id': x.get('sourcePartId', ''),
                      'model': x.get('aiModel', ''), 'herkunft': herkunft},
            'werte': {'absender': x.get('provider', ''), 'dokumentart': x.get('documentType', ''),
                      'betreff': x.get('subjectFull') or x.get('subject', ''), 'datum': Path(pdf).name[:10]},
            'kategorie': {'route': x.get('archiveRoute', ''), 'entity': x.get('entity', '')}, 'hindernis': {}}


def finalize_review(root, item, values, config, settings, kind='pruefung_abgeschlossen'):
    """AP6.06 als Transaktion (R07): Zielpfad pruefen, Name bilden, Kollision pruefen, XMP schreiben und pruefen,
    ablegen, Quelle entfernen, Pruefstatus schliessen, Lernen. Jeder Schritt ist im Journal, bevor er ausgefuehrt wird;
    bei Fehler oder Abbruch wird der Ausgangszustand wiederhergestellt. Keine KI-Analyse."""
    _check(root)
    root = Path(root)
    pv = preview_review(root, item, values, config, settings)
    data = item['daten']
    journal = base.CorrectionJournal(root)
    route_entity = config['routes'][values['route']].get('entity')
    learn_alias = bool(values.get('fahrzeug_dokument') and values.get('entity') and route_entity == 'text' and
                       rules.tokens(values['fahrzeug_dokument']) != rules.tokens(values['entity']))
    cfg_path = root / 'Programm' / 'kategorien.json'
    tmp = root / '05_Temp' / ('manuell-' + uuid.uuid4().hex + '.pdf')
    try:
        with journal.transaction(kind, f"{item['pdf'].name} -> {pv['felder']['archivePath']}", quelle=str(item['pdf'])) as tx:
            tx.keep_file(item['pdf'])
            _fault('sicherung')
            folder, fields = target_folder(root, values['route'], pv['entity'], config, create=True)
            a = dict(pv['index'], date_status='DATE_VALID' if pv['index']['precision'] == 'day' else 'DATE_PENDING',
                     date_source='manuell', date_role='issue' if pv['index']['precision'] != 'unknown' else 'uncertain')
            row = {'model': data.get('model', ''), 'category_model': 'manuell', 'category_source': 'manuell',
                   'herkunft': {k: {'vorschlag_modell': (data.get('herkunft') or {}).get(k, {}).get('vorschlag_modell', ''),
                                    'bestaetigt_modell': 'manuell'} for k in ('absender', 'dokumentart', 'betreff', 'datum')},
                   'ocr_sources': (data.get('ocr') or {}).get('quellen', []), 'eskalation': data.get('eskalation', [])}
            scan.embed(item['pdf'], tmp, a, fields, data.get('processingId') or 'manuell', data.get('batch_sha256', ''),
                       data.get('part_sha256', ''), row, False,
                       {'reviewSourceSHA256': base.sha256(item['pdf']), 'fileNameSubject': pv['stem'].split('_', 2)[2],
                        'fileNameProvider': pv['stem'].split('_', 2)[1],
                        'manualCorrection': tx.id, 'sourcePartId': data.get('part_id', '')})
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
            _memory_patch(tx, root, a['absender'], a['dokumentart'], values['route'],
                          pv['entity'] if route_entity == 'text' else None, 'manuell')
            _fault('lernregister')
            if learn_alias:
                tx.json_set(cfg_path, ['shared_auto_aliases', values['fahrzeug_dokument']], archive.segment(values['entity']))
                archive.load(cfg_path)  # Gueltigkeit pruefen; Fehler -> Rueckstellung
                _fault('fahrzeugalias')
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


def supplement_list(root):
    """Archivierte Dokumente mit offenem/unvollstaendigem Datum oder Abweichung Dateiname <-> XMP-Datum."""
    data = _supplement(root)
    out = []
    for pdf in sorted((Path(root) / '01_Fertig').rglob('*.pdf')):
        try:
            x = scan.read_xmp(pdf)
        except Exception:
            continue
        if not x:
            continue
        name_date = pdf.name[:10]
        xmp_date = x.get('documentdate', '')
        precision = x.get('documentDatePrecision', '')
        expected_prefix = {'day': xmp_date, 'month': xmp_date + '-00', 'year': xmp_date + '-00-00', 'unknown': '0000-00-00'}.get(precision, '')
        mismatch = bool(expected_prefix) and name_date != expected_prefix[:10]
        open_date = x.get('documentDateStatus') != 'DATE_VALID'
        if (doc_key(x) or pdf.name) in data['bewusst_unbekannt'] and not mismatch:
            continue
        if open_date or mismatch:
            entry = data['eintraege'].get(doc_key(x), {})  # K5-01: Grundcode und Kandidaten als Beleg
            out.append({'pdf': pdf, 'datum_dateiname': name_date, 'datum_xmp': xmp_date, 'genauigkeit': precision,
                        'grund': 'ABWEICHUNG_DATEINAME_XMP' if mismatch else (entry.get('grund') or 'DATUM_OFFEN'),
                        'kandidaten': entry.get('kandidaten') or []})
    return out


def set_date(root, pdf, datum, settings, unknown_confirmed=False):
    """Datum ergaenzen (Dateiname und XMP konsistent) oder bewusst unbekannt lassen - als Transaktion."""
    _check(root)
    pdf = Path(pdf)
    journal = base.CorrectionJournal(root)
    if unknown_confirmed:
        with journal.transaction('datum_bewusst_unbekannt', pdf.name, quelle=str(pdf)) as tx:
            key = doc_key(scan.read_xmp(pdf)) or pdf.name
            _supplement_patch(tx, root, 'bewusst_unbekannt', key, dt.datetime.now().astimezone().isoformat(timespec='seconds'))
            return pdf, tx.id
    precision = date_precision(datum)
    value = v46.date_value({'datum': datum, 'precision': precision})
    new_stem = datum + pdf.stem[10:] if re.match(r'^\d{4}-\d{2}-\d{2}_', pdf.name) else pdf.stem
    tmp = pdf.with_name('.datum-' + uuid.uuid4().hex + '.pdf')
    try:
        with journal.transaction('datum', f'{pdf.name}: {datum}', quelle=str(pdf)) as tx:
            tx.keep_file(pdf)
            write_xmp_fields(pdf, tmp, {'documentdate': value, 'documentDatePrecision': precision,
                                        'documentDateStatus': 'DATE_VALID' if precision == 'day' else 'DATE_PENDING',
                                        'documentDateSource': 'manuell', 'documentDateRole': 'issue', 'manualCorrection': tx.id})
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
    ns = legacy.NS
    with pymupdf.open(src) as doc:
        count = len(doc)
        tree = ET.fromstring(doc.get_xml_metadata())
        desc = next(tree.iter('{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description'))
        for k, v in updates.items():
            el = desc.find(f'{{{ns}}}{k}')
            if el is None:
                el = ET.SubElement(desc, f'{{{ns}}}{k}')
            el.text = str(v)
        doc.set_xml_metadata(ET.tostring(tree, encoding='unicode'))
        doc.save(dest, garbage=3, deflate=True)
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
            a = {'datum': pdf.name[:10] if re.match(r'^\d{4}-\d{2}-\d{2}_', pdf.name) else '0000-00-00',
                 'absender': x['provider'], 'dokumentart': x['documentType'], 'betreff': x.get('subjectFull') or x['subject']}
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
            out.append({'pdf': pdf, 'alt': pdf.name, 'neu': stem + '.pdf', 'aenderung': stem != pdf.stem,
                        'kollision': stem != pdf.stem and (pdf.parent / (stem + '.pdf')).exists()})
        except (KeyError, ValueError, RuntimeError) as exc:
            out.append({'pdf': pdf, 'alt': pdf.name, 'neu': '', 'aenderung': False, 'kollision': False, 'fehler': type(exc).__name__})
    return out


def apply_rename(root, pdf, new_stem):
    _check(root)
    pdf = Path(pdf)
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[A-Za-z0-9\-]+_[A-Za-z0-9\-]+', new_stem):
        raise ActionError('Ungueltiger Dateiname')
    if (pdf.parent / (new_stem + '.pdf')).exists():
        raise ActionError('Dateiname bereits vorhanden')
    tmp = pdf.with_name('.name-' + uuid.uuid4().hex + '.pdf')
    try:
        with base.CorrectionJournal(root).transaction('dateiname', f'{pdf.name} -> {new_stem}.pdf', quelle=str(pdf)) as tx:
            tx.keep_file(pdf)
            write_xmp_fields(pdf, tmp, {'fileNameSubject': new_stem.split('_', 2)[2], 'manualCorrection': tx.id})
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
    return f'2026-01-31_{part}_{legacy.clean(subject, 10_000)}.pdf', how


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


def merge_folders(root, source, target, apply=False):
    """Vorschau oder Ausfuehrung (Transaktion): alle PDFs aus `source` nach `target`. Kollisionen erhalten eine Nummer;
    identische Dateien werden nicht doppelt abgelegt. Leerer Quellordner wird entfernt."""
    source, target = Path(source), Path(target)
    base_dir = Path(root) / '01_Fertig'
    for p in (source, target):
        if not p.resolve().is_relative_to(base_dir.resolve()) or not p.is_dir():
            raise ActionError('Ordner muessen im Archiv liegen')
    if source.resolve() == target.resolve():
        raise ActionError('Quelle und Ziel sind gleich')
    if [p for p in source.iterdir() if p.suffix.lower() != '.pdf']:
        raise ActionError('Quellordner enthaelt weitere Dateien oder Unterordner; bitte zuerst pruefen')
    existing = {base.sha256(p): p for p in target.glob('*.pdf')}
    plan = [{'datei': pdf, 'identisch_vorhanden': base.sha256(pdf) in existing,
             'kollision': (target / pdf.name).exists() and base.sha256(pdf) not in existing} for pdf in sorted(source.glob('*.pdf'))]
    if not apply:
        return plan
    _check(root)
    with base.CorrectionJournal(root).transaction('ordner_zusammenfuehren', f'{source.name} -> {target.name}') as tx:
        for step in plan:
            tx.keep_file(step['datei'])
            if not step['identisch_vorhanden']:
                tx.publish(lambda f, st, s=step['datei']: publish(s, f, st), target, step['datei'].stem)
            _fault('ablage')
            tx.remove(step['datei'])
        source.rmdir()
    return plan


# ---------------------------------------------------------------- Split (AP6.10)
def manual_split(root, pdf, starts):
    """Teilt ein Pruefdokument an den Startseiten (1-basiert). Teile gehen als neue Pruefdokumente nach 02_Pruefen;
    das Original in 03_Originale bleibt unveraendert. Transaktion mit Seitenpruefung."""
    _check(root)
    pdf = Path(pdf)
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


def _current_values(pdf):
    pdf = Path(pdf)
    if pdf.parent.name == '02_Pruefen':
        item = next((r for r in review_documents(Path(pdf).parents[1]) if r['pdf'] == pdf), None)
        if item:
            return dict(item['werte'], route=(item['kategorie'] or {}).get('route', ''), entity=(item['kategorie'] or {}).get('entity', ''),
                        status=item['daten'].get('status', ''), grund_code=item['grund_code'])
    item = xmp_item(pdf)
    root = next((p for p in pdf.parents if p.name == '01_Fertig'), pdf.parent).parent
    rel = pdf.parent.relative_to(root / '01_Fertig').as_posix() if pdf.parent.is_relative_to(root / '01_Fertig') else ''
    return dict(item['werte'], route=item['kategorie']['route'], entity=item['kategorie']['entity'], status='abgelegt', grund_code='',
                archivpfad=rel, dateiname=pdf.stem)


def request_reanalysis(root, pdf):
    """AP6.09/R11: Auftrag mit Bezug zum bisherigen Dokument. Das Dokument bleibt unveraendert an seinem Ort, bis ein
    neues Ergebnis ausdruecklich uebernommen wird. Pruef- und Archivdokumente sind moeglich."""
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        root, pdf = Path(root), Path(pdf)
        inside = pdf.resolve()
        if not (inside.is_relative_to((root / '02_Pruefen').resolve()) or inside.is_relative_to((root / '01_Fertig').resolve())):
            raise ActionError('Erneute Analyse nur fuer Dokumente in 02_Pruefen oder 01_Fertig')
        if any(r['quelle'] == str(pdf) for r in requests(root, ('angefordert', 'ergebnis_bereit'))):
            raise ActionError('Fuer dieses Dokument laeuft bereits eine erneute Analyse')
        rid = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
        path = root / 'Programm' / REQ_DIR / f'{rid}.json'
        path.parent.mkdir(exist_ok=True)
        record = {'id': rid, 'status': 'angefordert', 'quelle': str(pdf), 'quelle_sha': base.sha256(pdf),
                  'bereich': 'pruefung' if pdf.parent.name == '02_Pruefen' else 'archiv', 'alt': _current_values(pdf),
                  'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds')}
        with base.CorrectionJournal(root).transaction('erneute_analyse_angefordert', pdf.name, quelle=str(pdf)) as tx:
            tx.json_file(path, lambda: base.atomic_json(path, record))
        return rid


def _save_request(root, record):
    base.atomic_json(Path(root) / 'Programm' / REQ_DIR / f"{record['id']}.json", record)


def reject_reanalysis(root, rid):
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        rec = base.read_json(Path(root) / 'Programm' / REQ_DIR / f'{rid}.json')
        if not rec or rec.get('status') not in ('angefordert', 'ergebnis_bereit'):
            raise ActionError('Auftrag ist bereits abgeschlossen')
        rec.update(status='verworfen', beendet=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
        _save_request(root, rec)


def apply_reanalysis(root, rid, config, settings, values=None):
    """Neues Ergebnis erst nach ausdruecklicher Bestaetigung uebernehmen (Transaktion, Lernen erst jetzt)."""
    _check(root)
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):  # R13.1: Auftragsstatus nur unter der Schreibsperre aendern
        rec = base.read_json(Path(root) / 'Programm' / REQ_DIR / f'{rid}.json')
        if not rec or rec.get('status') != 'ergebnis_bereit':
            raise ActionError('Kein uebernehmbares Ergebnis')
        pdf = Path(rec['quelle'])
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
        dest, corr = finalize_review(root, item, values, config, settings, kind='erneute_analyse_uebernommen')
        rec.update(status='uebernommen', ziel=str(dest), korrektur=corr, beendet=dt.datetime.now().astimezone().isoformat(timespec='seconds'))
        _save_request(root, rec)
        return dest, corr
