"""KI-Scan V4.7.2 Verarbeitung. Dateinamenmuster unveraendert:
    JJJJ-MM-TT_Absender_Dokumentart-Betreff.pdf

- Zwei Phasen pro Stapel (9b fuer alle, danach 27b fuer offene Punkte) oder nur 27b.
- Trennung ausschliesslich ueber den exakten QR-Inhalt (200 und 300 dpi). Keine
  textbasierte Erkennung (F05). Leerseiten bleiben standardmaessig erhalten (F04).
- Namensregister: Analyse arbeitet mit einer Arbeitskopie. Gelernt wird im
  gespeicherten Register erst NACH erfolgreicher, verifizierter Ablage in 01_Fertig (F02).
- Bewertung bildet den Produktivablauf nach (Stapel, Dateiname, Archivpfad),
  ohne Dateiaenderungen und ohne Lernen (F09).
V4.7.2:
- F16: Alle Dokumente eines Stapels werden gegen einen festen Registerstand (Momentaufnahme
  zu Stapelbeginn) analysiert. Lernvorschlaege werden nur gesammelt und erst nach der
  erfolgreichen Ablage des jeweiligen Dokuments uebernommen. Reihenfolge-unabhaengig.
- F19: Leerseitenentfernung nur mit ausdruecklicher Freigabe in den Einstellungen.
- F21: Versioniertes Pruefdatei-Schema mit Status je Feld; Fehler verwerfen keine
  bereits geprueften Angaben.
Windows erforderlich fuer die echte Veroeffentlichung (wie V4.6).
"""
import copy
import csv
import datetime as dt
import json
import os
import re
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
import pymupdf
import zxingcpp
from PIL import Image
import archive_v4 as archive
import ki_scan_v45 as legacy
import ki_scan_v46 as v46
import ki_scan_core_v472 as core
import ki_scan_names_v472 as names
from ki_scan_ocr_repair_v46 import recover_pages
from ki_scan_ocr_v46 import inspect_page
from ki_scan_quality_v46_r24 import LocalModel, SMALL, LARGE

VERSION = 'KI-Scan V4.7.2'
ROOT = legacy.ROOT
LOG = legacy.LOG
event = legacy.event
error_reason = legacy.error_reason
digest = legacy.digest
publish = legacy.publish
MARK = legacy.MARK
SETTINGS_FILE = 'ki_scan_v472_einstellungen.json'
NAMES_FILE = 'namen_v472.json'
REVIEW_SCHEMA = 'ki-scan-pruefung-v472-1'
BLANK_CONSENT = 'ja, Seitenverlust ist akzeptiert'
DEFAULTS = {'modell_strategie': '9b_dann_27b', 'leere_seiten_entfernen': False, 'kategorie_unsicher': 'pruefen'}
CHOICES = {'modell_strategie': ('9b_dann_27b', 'nur_27b'), 'leere_seiten_entfernen': (True, False),
           'kategorie_unsicher': ('pruefen', 'absender_ordner')}


def load_settings(root):
    path = root / 'Programm' / SETTINGS_FILE
    data = dict(DEFAULTS)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding='utf-8-sig'))
        except ValueError as exc:
            raise ValueError('Einstellungsdatei unlesbar') from exc
        for k, v in loaded.items():
            if k.startswith('_'):
                continue
            if k not in CHOICES or v not in CHOICES[k]:
                raise ValueError('Ungueltige Einstellung: ' + k)
            data[k] = v
        # F19: Leerseitenentfernung nur mit ausdruecklicher, dokumentierter Freigabe.
        if data['leere_seiten_entfernen'] and loaded.get('_leere_seiten_freigabe') != BLANK_CONSENT:
            LOG.warning('leere_seiten_entfernen ohne Freigabe ignoriert; alle Seiten bleiben erhalten')
            data['leere_seiten_entfernen'] = False
    return data


def required_models(settings):
    return {LARGE} if settings['modell_strategie'] == 'nur_27b' else {SMALL, LARGE}


class SharedModel(LocalModel):
    """Bleibt fuer den ganzen Stapel geladen; entlaedt erst bei finish()."""
    def close(self):
        pass

    def finish(self):
        LocalModel.close(self)


# ---------------------------------------------------------------- Trennung
def is_marker(page):
    def found(pix):
        im = Image.frombytes('L' if pix.n == 1 else 'RGB', (pix.width, pix.height), pix.samples)
        return any(x.text == MARK for x in zxingcpp.read_barcodes(im, formats=zxingcpp.BarcodeFormat.QRCode))
    # Ausschliesslich der exakte QR-Inhalt zaehlt (F05). Andere QR-Codes oder
    # Text wie "Trennblatt" loesen nie eine Trennung aus.
    if found(page.get_pixmap(dpi=200, colorspace=pymupdf.csRGB, alpha=False)):
        return True
    # Zweiter Leseversuch nur fuer textarme Seiten (Trennblaetter haben kaum Text).
    if sum(c.isalnum() for c in page.get_text()) < 60:
        return found(page.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY, alpha=False))
    return False


def split(src, work, token, drop_blank=False):
    parts, current, markers, blanks = [], [], [], []
    with pymupdf.open(src) as doc:
        if not len(doc):
            raise ValueError('Empty PDF')

        def emit():
            if not current:
                return
            dest = work / f'part-{len(parts) + 1}.pdf'
            with pymupdf.open() as out:
                for n in current:
                    out.insert_pdf(doc, from_page=n, to_page=n)
                out.save(dest)
            parts.append(dest)
            current.clear()
        for n, page in enumerate(doc):
            if is_marker(page):
                markers.append(n + 1)
                emit()
            elif drop_blank and inspect_page(page).status == 'NEAR_BLANK':
                blanks.append(n + 1)
            else:
                current.append(n)
        emit()
        event(token, 'Split', pages=len(doc), separator_pages=markers, blank_pages_removed=blanks, parts=len(parts))
    return parts


# ---------------------------------------------------------------- Metadaten
def embed(src, dest, a, fields, token, original_hash, part_hash, row, ocr):
    value = v46.date_value(a)
    record = {'documentdate': value, 'documentDatePrecision': a['precision'],
              'documentDateRole': a.get('date_role', 'uncertain'), 'documentDateStatus': a.get('date_status', 'DATE_PENDING'),
              'documentDateSource': a.get('date_source', ''), 'documentDatePage': str(a.get('date_page', '')),
              'documentDateOriginal': a.get('date_quote', ''), 'provider': a['absender'],
              'providerAsFound': a.get('absender_original', a['absender']),
              'typeOfDocument': v46.title(a), 'documentType': a['dokumentart'],
              'documentTypeAsFound': a.get('dokumentart_original', a['dokumentart']),
              'documentTypeMatch': a.get('dokumentart_abgleich', ''), 'subject': a['betreff'],
              'processingDate': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
              'aiModel': row.get('model', ''), 'categoryModel': row.get('category_model', ''),
              'analysisStrategy': 'identity-first-v472', 'ocrPerformed': str(bool(ocr)).lower(),
              'analysisOcrSelected': str(row.get('ocr', {}).get('OCR_TEXT_SELECTED', 0)),
              'originalSHA256': original_hash, 'originalHashScope': 'batch', 'sourcePartSHA256': part_hash,
              'reviewSourceSHA256': '', 'processingId': token, **fields}
    x = 'adobe:ns:meta/'
    rdf = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
    for p, u in [('x', x), ('rdf', rdf), ('ks', legacy.NS)]:
        ET.register_namespace(p, u)
    tree = ET.Element(f'{{{x}}}xmpmeta')
    desc = ET.SubElement(ET.SubElement(tree, f'{{{rdf}}}RDF'), f'{{{rdf}}}Description', {f'{{{rdf}}}about': ''})
    for k, v in record.items():
        ET.SubElement(desc, f'{{{legacy.NS}}}{k}').text = str(v)
    with pymupdf.open(src) as doc:
        count = len(doc)
        meta = {k: v for k, v in (doc.metadata or {}).items() if k in {'title', 'author', 'subject', 'keywords', 'creator', 'producer', 'creationDate', 'modDate', 'trapped'} and v is not None}
        meta.update(title=v46.title(a), author=a['absender'], subject=a['betreff'],
                    keywords=', '.join([value, a['absender'], a['dokumentart']]), creator=VERSION)
        doc.set_metadata(meta)
        doc.set_xml_metadata(ET.tostring(tree, encoding='unicode'))
        doc.save(dest, garbage=3, deflate=True)
    with pymupdf.open(dest) as doc:
        xml = ET.fromstring(doc.get_xml_metadata())
        if len(doc) != count or any(xml.findtext(f'.//{{{legacy.NS}}}{k}') != str(v) for k, v in record.items()) or \
                any(doc.metadata[k] != meta[k] for k in ('title', 'author', 'subject', 'keywords', 'creator')):
            raise ValueError('Metadata or page count readback mismatch')


def destination(root, row, config, settings):
    folder, stem, fields = v46.destination(root, row, config)
    if fields['archiveStatus'] == 'pending' and settings['kategorie_unsicher'] == 'absender_ordner':
        try:
            base = root / '01_Fertig'
            sender = archive.segment(row['index']['absender'])
            target = base / 'Unsortiert' / sender
            for p in (base / 'Unsortiert', target):
                p.mkdir(exist_ok=True)
                archive.plain_dir(p)
            if not target.resolve(strict=True).is_relative_to(base.resolve(strict=True)):
                raise archive.ArchiveError('Archive path outside root')
            fields = {**v46.pending_fields(), 'category': 'Unsortiert', 'entity': sender,
                      'archivePath': 'Unsortiert/' + sender, 'archiveStatus': 'sender_fallback'}
            return target, v46.stem_for(row['index'], target), fields
        except (ValueError, OSError):
            pass
    return folder, stem, fields


REASON_CODES = {'REVIEW': 'IDENTITAET_UNGEKLAERT', 'REVIEW_SENDER': 'ABSENDER_BESTAETIGEN', 'REVIEW_OCR': 'OCR_FEHLGESCHLAGEN',
                'REVIEW_VISUAL_OCR': 'OCR_ALTERNATIVE_SICHTPRUEFUNG', 'REVIEW_TECHNICAL': 'TECHNISCHER_FEHLER'}


def review_record(dest, row, token, batch_hash, part_hash):
    """F21: versioniertes Pruefdatei-Schema mit Pruefstatus je Feld (geprueft | vorschlag | konflikt | offen)."""
    a = row.get('index') or {}
    verified = bool(row.get('identity_verified'))
    ident = 'geprueft' if verified else ('vorschlag' if a.get('absender') else 'offen')
    status = row.get('status', 'REVIEW')
    if status in core.VALID:
        code = 'KATEGORIE_OFFEN' if row.get('category_status') == 'PENDING' else 'TECHNISCHER_FEHLER'
    else:
        code = REASON_CODES.get(status, 'UNBEKANNT')
    classified = row.get('classified') or {}
    conflict = {'absender': a.get('absender', ''), 'aehnlich_wie': list(row['sender_question'])} if row.get('sender_question') else None

    def field(value, st, **extra):
        return {'wert': value or '', 'status': st if value else 'offen', **extra}
    return {
        'schema': REVIEW_SCHEMA, 'version': VERSION, 'file': dest.name, 'sha256': digest(dest), 'processingId': token,
        'batch_sha256': batch_hash, 'part_sha256': part_hash, 'status': status, 'grund_code': code,
        'grund': row.get('reason', ''), 'fehler': row.get('error', ''), 'model': row.get('model', ''),
        'category_model': row.get('category_model', ''),
        'felder': {
            'absender': field(a.get('absender'), 'konflikt' if conflict else ident, original=a.get('absender_original', a.get('absender', ''))),
            'dokumentart': field(a.get('dokumentart'), ident, original=a.get('dokumentart_original', a.get('dokumentart', '')),
                                 abgleich=a.get('dokumentart_abgleich', '')),
            'betreff': field(a.get('betreff'), ident),
            'datum': {'wert': a.get('datum', '0000-00-00'), 'status': 'geprueft' if a.get('date_status') == 'DATE_VALID' else 'offen',
                      'genauigkeit': a.get('precision', 'unknown'), 'rolle': a.get('date_role', ''), 'quelle': a.get('date_source', ''),
                      'original': a.get('date_quote', '')},
            'kategorie': {'route': classified.get('route') or '', 'entity': classified.get('entity') or '',
                          'pfad': row.get('proposed_path', ''), 'status': 'geprueft' if classified else 'offen'},
        },
        'absender_konflikt': conflict,
    }


def persist_review(dest, row, token, batch_hash='', part_hash=''):
    v46.atomic_json(dest.with_suffix('.v472.json'), review_record(dest, row, token, batch_hash, part_hash))


# ---------------------------------------------------------------- Analyse
def prepare(part, work, n):
    """OCR fuer Seiten ohne Text (dauerhaft) und gezielte OCR fuer die Analyse (nur Text)."""
    item = dict(n=n, part=part, part_hash=digest(part), best=part, ocr=False, todo=set())
    try:
        best, _, persistent = legacy.ocr_if_needed(part, work)
        with pymupdf.open(part) as a, pymupdf.open(best) as b:
            if len(a) != len(b):
                raise ValueError('OCR page count changed')
        item.update(best=best, ocr=persistent)
    except Exception:
        item['ocr_failed'] = True
    item['pages'], item['report'] = recover_pages(item['best'])
    item['sha256'] = digest(item['best'])
    return item


def analyse_items(items, config, call, registry, settings, progress_for):
    """Phase A (klein) fuer alle, danach Phase B (gross) fuer offene Punkte."""
    def safe(fn, item, *args):
        try:
            fn(item, *args)
        except Exception as exc:
            # F21: bereits gepruefte Angaben bleiben erhalten.
            row = item.get('row')
            if row and row.get('index'):
                row.update(status='REVIEW_TECHNICAL', reason='Unerwarteter Fehler nach gepruefter Identitaet', error=error_reason(exc))
            else:
                item['row'] = dict(status='REVIEW', reason='Unerwarteter Fehler', error=error_reason(exc), index={},
                                   sha256=item.get('sha256', ''))
            item['todo'] = set()
            item['learn'] = []

    def learn(item):
        # F16: nur sammeln; die Momentaufnahme `registry` wird waehrend des Stapels nie veraendert.
        row = item.get('row') or {}
        if row.get('status') in core.VALID and item.get('learn'):
            item['ops'] = item.get('ops', []) + item['learn']
        item['learn'] = []
    if settings['modell_strategie'] == '9b_dann_27b':
        for item in items:
            safe(core.stage_small, item, config, call, registry, progress_for(item))
            learn(item)
        for item in items:
            if item.get('todo') and not (item.get('row') or {}).get('status', '').startswith('REVIEW'):
                safe(core.stage_large, item, item['best'], config, call, registry, progress_for(item))
                learn(item)
    else:
        for item in items:
            safe(core.stage_large, item, item['best'], config, call, registry, progress_for(item))
            learn(item)
    for item in items:
        row = item['row']
        if item.get('ocr_failed') and row.get('status') in core.VALID:
            row.update(status='REVIEW_OCR', reason='Persistent OCR failed; source retained')


def process(src, root, call=None):
    settings = load_settings(root)
    v46.ensure_dirs(root)
    config = archive.load(root / 'Programm' / 'kategorien.json')
    persistent = names.Registry.load(root / 'Programm' / NAMES_FILE)
    registry = persistent.copy()  # F16: feste Momentaufnahme fuer den ganzen Stapel
    saved_once = False
    token = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:10]
    started = time.monotonic()
    before = digest(src)
    original = publish(src, root / '03_Originale', token + '_Original')
    if digest(original) != before or digest(src) != before:
        raise RuntimeError('Original verification failed; input retained')
    event(token, 'Original secured', path=original, sha256=before, version=VERSION, strategy=settings['modell_strategie'])
    own_model = call is None
    call = call or SharedModel()
    try:
        with tempfile.TemporaryDirectory(prefix=token + '-', dir=root / '05_Temp') as tmp:
            work = Path(tmp)
            try:
                parts = split(original, work, token, settings['leere_seiten_entfernen'])
            except Exception as exc:
                event(token, 'Split failed', reason=error_reason(exc))
                return False
            if not parts:
                return False
            items = [prepare(p, work, n) for n, p in enumerate(parts, 1)]

            def progress_for(item):
                def progress(**kw):
                    event(token, 'Analysis', part=item['n'], **{k: v for k, v in kw.items() if k in ('phase', 'model', 'window', 'total', 'pages', 'route', 'pages_checked', 'candidates', 'field', 'focused', 'page')})
                return progress
            analyse_items(items, config, call, registry, settings, progress_for)
            questions = [item['row'] for item in items if item['row'].get('status') == 'REVIEW_SENDER']
            if questions:
                for row in questions:
                    persistent.add_question(row['index']['absender'], row['sender_question'])
                persistent.save(backup=True)
                saved_once = True
            for item in items:
                n, row, best = item['n'], item['row'], item['best']
                try:
                    if row['status'] not in core.VALID:
                        raise core.Review('Identity or OCR requires review')
                    folder, stem, fields = destination(root, row, config, settings)
                    output = work / f'indexed-{n}.pdf'
                    embed(best, output, row['index'], fields, token, before, item['part_hash'], row, item['ocr'])
                except Exception as exc:
                    dest = publish(best, root / '02_Pruefen', f'{token}_Dokument-{n:03d}')
                    if row.get('status') in core.VALID:
                        row['status'] = 'REVIEW_TECHNICAL'
                        row['error'] = error_reason(exc)
                    row.setdefault('status', 'REVIEW')
                    row.setdefault('reason', error_reason(exc))
                    persist_review(dest, row, token, before, item['part_hash'])
                    event(token, 'Part review', part=n, path=dest, status=row['status'])
                    continue
                dest = publish(output, folder, stem)
                if fields['archiveStatus'] == 'pending':
                    persist_review(dest, row, token, before, item['part_hash'])
                elif item.get('ops'):
                    # Lernen erst nach erfolgreicher, verifizierter Ablage in 01_Fertig (F02).
                    try:
                        persistent.apply(item['ops'])
                        persistent.save(backup=not saved_once)
                        saved_once = True
                    except (names.NamesError, OSError) as exc:
                        event(token, 'Names learning skipped', part=n, reason=error_reason(exc))
                event(token, 'Part finished' if fields['archiveStatus'] != 'pending' else 'Part indexed review', part=n, path=dest,
                      metadata_verified=True, date_status=row['index']['date_status'], date_source=row['index'].get('date_source', ''),
                      model=row.get('model', ''))
    finally:
        if own_model:
            call.finish()
    if digest(src) != before or digest(original) != before:
        raise RuntimeError('Input or original changed; retained')
    src.unlink()
    event(token, 'Complete', seconds=round(time.monotonic() - started, 2))
    return True


# ---------------------------------------------------------------- Bewertung (F09)
FIELDS = ('datum', 'absender', 'dokumentart', 'betreff')


def precision_of(datum):
    if datum == '0000-00-00':
        return 'unknown'
    if datum.endswith('-00-00'):
        return 'year'
    if datum.endswith('-00'):
        return 'month'
    return 'day'


def proposed(root, row, config, settings):
    """Read-only: gleiche Archivpfad- und Dateinamenlogik wie im Produktivbetrieb, ohne Ordner anzulegen.
    -> (automatisch abgelegt?, Archivpfad relativ zu 01_Fertig oder '', Dateiname ohne .pdf)"""
    base = root / '01_Fertig'
    if row.get('status') not in core.VALID:
        return False, '', ''
    try:
        folder = v46.proposed_destination(root, row, config)
        return True, folder.relative_to(base).as_posix(), v46.stem_for(row['index'], folder)
    except (ValueError, OSError, KeyError):
        pass
    try:
        if settings['kategorie_unsicher'] == 'absender_ordner':
            rel = 'Unsortiert/' + archive.segment(row['index']['absender'])
            return True, rel, v46.stem_for(row['index'], base / rel)
        return False, '', v46.stem_for(row['index'], root / '02_Pruefen')
    except (ValueError, KeyError):
        return False, '', ''


def evaluate(root, folder, call, stop=None, out=print, strategy=None):
    """Bewertet Einzel-PDFs aus `folder` gegen erwartet.csv. Gleicher Stapelablauf wie produktiv.
    Keine PDF-/Archivaenderung, Register nur als Arbeitskopie (kein Lernen)."""
    settings = load_settings(root)
    if strategy:
        if strategy not in CHOICES['modell_strategie']:
            raise ValueError('Unbekannte Strategie')
        settings['modell_strategie'] = strategy
    config = archive.load(root / 'Programm' / 'kategorien.json')
    registry = names.Registry.load(root / 'Programm' / NAMES_FILE).copy()
    paths = sorted(p for p in folder.glob('*.pdf') if p.is_file())
    expected = {}
    exp_path = folder / 'erwartet.csv'
    if exp_path.exists():
        with exp_path.open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter=';'):
                expected[r['datei'].strip()] = {k: (r.get(k) or '').strip() for k in (*FIELDS, 'archivpfad')}
    results = []
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='v472-bewertung-', dir=root / '05_Temp') as tmp:
        items = []
        for i, path in enumerate(paths, 1):
            if stop is not None and stop.exists():
                break
            work = Path(tmp) / str(i)
            work.mkdir()
            item = prepare(path, work, i)
            item.update(path=path, before=digest(path))
            items.append(item)
        analyse_items(items, config, call, registry, settings, lambda it: core.quiet)
        for item in items:
            path = item['path']
            if digest(path) != item['before']:
                raise RuntimeError('Evaluation source changed')
            row = item['row']
            a = row.get('index') or {}
            auto, rel, stem = proposed(root, row, config, settings)
            res = dict(datei=path.name, status=row.get('status', ''), modell=row.get('model', ''),
                       automatisch=int(auto), archivpfad=rel, dateiname=stem,
                       **{k: a.get(k, '') for k in FIELDS}, datumsquelle=a.get('date_source', ''),
                       dokumentart_abgleich=a.get('dokumentart_abgleich', ''), grund=row.get('reason', ''))
            e = expected.get(path.name)
            if e:
                for k in FIELDS:
                    res['ok_' + k] = int(names.fold(res[k]) == names.fold(e[k]))
                if e['archivpfad']:
                    res['erwartet_archivpfad'] = e['archivpfad']
                    res['ok_archivpfad'] = int(names.fold(rel) == names.fold(e['archivpfad'].replace('\\', '/').strip('/')))
                exp_folder = root / '01_Fertig' / e['archivpfad'] if e['archivpfad'] else root / '01_Fertig'
                try:
                    res['erwartet_dateiname'] = v46.stem_for(dict(e, precision=precision_of(e['datum'])), exp_folder)
                except (ValueError, KeyError):
                    res['erwartet_dateiname'] = ''
                res['ok_dateiname'] = int(bool(stem) and stem == res['erwartet_dateiname'])
            results.append(res)
            out(f"{res['datei']}: {res['status']} {'AUTO' if auto else 'PRUEFEN'} {stem}")
    seconds = round(time.monotonic() - started, 1)
    tag = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + settings['modell_strategie']
    report = root / '04_Protokolle' / f'V472-Bewertung-{tag}.csv'
    columns = ['datei', 'status', 'automatisch', 'modell', 'dateiname', 'erwartet_dateiname', 'ok_dateiname',
               'archivpfad', 'erwartet_archivpfad', 'ok_archivpfad', *FIELDS, *('ok_' + k for k in FIELDS),
               'datumsquelle', 'dokumentart_abgleich', 'grund']
    with report.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, columns, delimiter=';', extrasaction='ignore')
        w.writeheader()
        w.writerows(results)
    if not expected and results:
        template = folder / 'erwartet_vorlage.csv'
        if not template.exists():
            with template.open('x', encoding='utf-8-sig', newline='') as f:
                w = csv.DictWriter(f, ['datei', *FIELDS, 'archivpfad'], delimiter=';', extrasaction='ignore')
                w.writeheader()
                w.writerows(results)
            out(f'Vorlage geschrieben: {template}. Werte korrigieren und als erwartet.csv speichern.')
    summary = summarize(results, seconds, settings['modell_strategie'])
    text = '\n'.join(f'{k}: {v}' for k, v in summary.items())
    with report.with_name(report.stem + '-Zusammenfassung.txt').open('x', encoding='utf-8') as f:
        f.write(text + '\n')
    out(text)
    out(f'Bericht: {report}')
    return report, summary


def summarize(results, seconds, strategy):
    def pct(a, b):
        return f'{a}/{b} ({100 * a / b:.0f} %)' if b else '-'
    n = len(results)
    scored = [r for r in results if 'ok_absender' in r]
    auto = [r for r in scored if r['automatisch']]
    s = {'strategie': strategy, 'dokumente': n, 'sekunden_gesamt': seconds,
         'sekunden_pro_dokument': round(seconds / n, 1) if n else 0,
         'automatisch_abgelegt': pct(sum(r['automatisch'] for r in results), n),
         'manuell_zu_pruefen': pct(sum(1 - r['automatisch'] for r in results), n)}
    if scored:
        m = len(scored)
        s['KERNKENNZAHL_auto_und_aussteller_und_dokumentart_korrekt'] = pct(
            sum(r['automatisch'] and r['ok_absender'] and r['ok_dokumentart'] for r in scored), m)
        s['FALSCH_automatisch_freigegeben_(aussteller_oder_dokumentart)'] = pct(
            sum(not (r['ok_absender'] and r['ok_dokumentart']) for r in auto), len(auto))
        s['automatisch_aber_dateiname_falsch'] = pct(sum(not r['ok_dateiname'] for r in auto), len(auto))
        for k in ('absender', 'dokumentart', 'betreff', 'datum', 'dateiname'):
            s['treffer_' + k] = pct(sum(r['ok_' + k] for r in scored), m)
        with_path = [r for r in scored if 'ok_archivpfad' in r]
        s['treffer_archivpfad'] = pct(sum(r['ok_archivpfad'] for r in with_path), len(with_path))
    return s
