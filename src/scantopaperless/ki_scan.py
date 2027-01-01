"""KI-Scan V4.8.0 Verarbeitung. Dateinamenmuster unveraendert: JJJJ-MM-TT_Aussteller_Dokumentart-Betreff.pdf

Ablauf je Stapel (AP2.01):
  Original sichern -> Split (exakter QR-Inhalt) -> OCR-Stufe fuer alle Dokumentseiten des ganzen Stapels
  -> regelbasierte Voranalyse -> Phase A (9b) -> Phase B (27b, nur offene Felder) -> OCR-Widerspruchspruefung
  -> Dateiname, XMP, sichere Ablage oder Pruefung.
Uebernommen aus V4.7.3: Gegenpruefung, Registermomentaufnahme je Stapel (F16), Lernen erst nach verifizierter
Ablage (F02), Teilergebnisse (F21), Freigabehindernisse (F28), Pruefprotokoll (F29).
Neu: Stapeljournal fuer die Wiederaufnahme (F36), Schrittzeiten (AP8.03), Eskalationsgruende (F58),
Feldherkunft (F60), OCR-Widersprueche sperren die automatische Ablage (R02), Kategorie-Gedaechtnis (R01),
Dateinamen nach AP5, Duplikaterkennung (AP5.10), Ergaenzungsliste fuer offene Daten (F56).
"""
import csv
from collections import Counter
import datetime as dt
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
import jsonschema
import pymupdf
import zxingcpp
from PIL import Image
import archive_location
import archive_routing as archive
import filing_decision
import hidden_text
import sender_folders
import stored_file
import ki_scan_base as base
import ki_scan_core as core
import ki_scan_model as model
import ki_scan_categories as cats
import ki_scan_learning as learning
import ki_scan_naming as naming
import ki_scan_ocr as ocr
import ki_scan_progress as prog
import ki_scan_rules as rules
import ki_scan_scoring as scoring
import ki_scan_names as names
import pdf_check
import pdf_fields
import pdf_update
import possible_duplicates
import document_types
import history
from analysis_basics import SMALL, LARGE

VERSION = base.VERSION
ROOT = base.ROOT
LOG = logging.getLogger('ki_scan')
digest = base.sha256
MARK = 'KI-SCAN:TRENNBLATT:V1:9B7E4C21'  # QR text on the printed separator sheets; never change it
NAMES_FILE = base.NAMES_FILE
REVIEW_SCHEMA = base.REVIEW_SCHEMA
REVIEW_SUFFIX = base.REVIEW_SUFFIX
STATUS_FILE = base.STATUS_FILE
load_settings = base.load_settings
CHOICES = base.CHOICES
REASON_CODES = {'REVIEW': 'IDENTITAET_UNGEKLAERT', 'REVIEW_SENDER': 'ABSENDER_BESTAETIGEN', 'REVIEW_OCR': 'OCR_FEHLGESCHLAGEN',
                'REVIEW_VISUAL_OCR': 'OCR_ALTERNATIVE_SICHTPRUEFUNG', 'REVIEW_TECHNICAL': 'TECHNISCHER_FEHLER',
                'REVIEW_OCR_CONFLICT': 'OCR_WIDERSPRUCH', 'REVIEW_ROLLE': 'ABSENDER_BESTAETIGEN',
                'REVIEW_ENCRYPTED': 'PDF_VERSCHLUESSELT', 'REVIEW_NOT_A_PDF': 'KEIN_PDF', 'REVIEW_DAMAGED': 'PDF_BESCHAEDIGT',
                'REVIEW_NO_PAGES': 'PDF_OHNE_SEITEN', 'REVIEW_SIGNATURE': 'PDF_SIGNATUR_SPERRT',
                'REVIEW_FILE_LIMIT': 'PDF_DATEI_ZU_GROSS', 'REVIEW_PAGE_LIMIT': 'PDF_ZU_VIELE_SEITEN',
                'REVIEW_IMAGE_LIMIT': 'PDF_BILD_ZU_GROSS', 'REVIEW_PDF_TIME': 'PDF_ZEITLIMIT', 'REVIEW_PDF_CRASH': 'PDF_ABSTURZ',
                'REVIEW_TIME_LIMIT': 'ANALYSE_ZEITLIMIT', 'REVIEW_DUPLICATE': 'MOEGLICHES_DUPLIKAT',
                'REVIEW_DOCUMENT_TYPE': 'DOKUMENTART_UNBEKANNT', 'REVIEW_DATE': 'DATUM_OFFEN',
                'REVIEW_DATE_IMPLAUSIBLE': 'DATUM_UNPLAUSIBEL'}
UNSAFE = ('REVIEW_PDF_TIME', 'REVIEW_PDF_CRASH')     # never open these files again, only move them
TOO_LARGE = ('REVIEW_FILE_LIMIT', 'REVIEW_PAGE_LIMIT', 'REVIEW_IMAGE_LIMIT')     # can be filed by hand, but not analysed
# Why a file was not split into documents; shown as the reason in the review tab.
UNREADABLE = {
    'REVIEW_ENCRYPTED': 'PDF ist verschluesselt oder mit einem Passwort geschuetzt - ohne Schutz speichern und neu in den Eingang legen',
    'REVIEW_NOT_A_PDF': 'Datei ist kein PDF',
    'REVIEW_DAMAGED': 'PDF ist beschaedigt oder unvollstaendig - neu herunterladen oder neu scannen',
    'REVIEW_NO_PAGES': 'PDF enthaelt nur Trennblaetter oder leere Seiten',
    'REVIEW_FILE_LIMIT': f'Datei ist groesser als {pdf_check.MAX_FILE_BYTES >> 20} MB - in kleineren Teilen einlegen oder von Hand ablegen',
    'REVIEW_PAGE_LIMIT': f'PDF hat mehr als {pdf_check.MAX_PAGES} Seiten - in kleineren Teilen einlegen oder von Hand ablegen',
    'REVIEW_IMAGE_LIMIT': f'Ein Bild oder eine Seite ist groesser als {pdf_check.MAX_PIXELS // 1_000_000} Megapixel - mit geringerer '
                          'Aufloesung scannen oder von Hand ablegen',
    'REVIEW_PDF_TIME': 'PDF laesst sich nicht in vertretbarer Zeit lesen - neu herunterladen oder neu scannen',
    'REVIEW_PDF_CRASH': 'PDF bringt das Lesen zum Absturz - neu herunterladen oder neu scannen'}


class PdfLimitError(Exception):
    """The check of the PDF does not allow an analysis; the review status is the argument."""


class DailyLog(logging.Handler):
    """One log file per day."""

    def __init__(self, folder):
        super().__init__()
        self.folder = folder

    def emit(self, record):
        day = dt.datetime.fromtimestamp(record.created).strftime('%Y-%m-%d')
        with (self.folder / (day + '.log')).open('a', encoding='utf-8') as f:
            f.write(self.format(record) + '\n')


def setup_logging(root):
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[DailyLog(root / '04_Protokolle'), logging.StreamHandler(sys.stdout)], force=True)


def event(token, action, **fields):
    LOG.info('%s %s %s', token, action, json.dumps(fields, ensure_ascii=False, default=str))


def error_reason(exc):
    """Short reason for logs and review files. Never contains raw model output, OCR messages or document text."""
    if isinstance(exc, archive.ArchiveError):
        return str(exc)
    if isinstance(exc, jsonschema.ValidationError):
        return 'JSON schema validation failed'
    if isinstance(exc, json.JSONDecodeError):
        return 'Invalid JSON response'
    if isinstance(exc, urllib.error.URLError):
        detail = ': ' + str(exc.reason) if isinstance(exc.reason, OSError) else ''
        return 'Local Ollama connection failed' + detail
    if isinstance(exc, subprocess.CalledProcessError):
        return f'OCR exit code {exc.returncode}'
    if isinstance(exc, subprocess.TimeoutExpired):
        return 'OCR timeout'
    if isinstance(exc, ValueError) and str(exc) in {'Empty filename field', 'Empty PDF', 'Generic subject'}:
        return str(exc)
    if isinstance(exc, OSError):
        return f'{type(exc).__name__} errno={exc.errno} winerror={getattr(exc, "winerror", None)}'
    return type(exc).__name__


def publish(src, folder, stem):
    """Copy a PDF into a folder under a free name; an existing file is never overwritten.

    Relies on os.rename failing when the target exists, which only Windows does.
    """
    if os.name != 'nt':
        raise RuntimeError('Windows required for safe rename')
    temp = folder / ('.ki-scan-' + uuid.uuid4().hex + '.tmp')
    expected = digest(src)
    try:
        with temp.open('xb') as out, src.open('rb') as inp:
            shutil.copyfileobj(inp, out)
            out.flush()
            os.fsync(out.fileno())
        if digest(temp) != expected or digest(src) != expected:
            raise RuntimeError('Copy integrity verification failed')
        for i in range(1, 10000):
            dest = folder / (stem + ('' if i == 1 else f'_{i:03d}') + '.pdf')
            try:
                base.when_unlocked(lambda target=dest: os.rename(temp, target))
            except FileExistsError:
                continue
            return dest
        raise RuntimeError('No free filename')
    finally:
        temp.unlink(missing_ok=True)


def create_json(path, value):
    """Write a new JSON file completely or not at all. Unlike base.atomic_json it never replaces an existing file."""
    temp = path.with_name('.ki-scan-' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as f:
            json.dump(value, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        if os.name != 'nt':
            raise RuntimeError('Windows required for publication')
        base.when_unlocked(lambda: os.rename(temp, path))
    finally:
        temp.unlink(missing_ok=True)


def required_models(settings):
    return {LARGE} if settings['modell_strategie'] == 'nur_27b' else {SMALL, LARGE}


def shared_model(settings, abbruch=None):
    return model.Model(prog.auto_threads(settings['cpu_threads']), settings.get('prompt_aufbau', 'cache'),
                       frist=settings.get('ki_frist_s', 1800), wiederholungen=settings.get('ki_wiederholungen', 1), abbruch=abbruch)


def runtime_config(root, settings):
    # K15 (A01): kategorien.json + Benutzer-Unterkategorien (stabile IDs, aktiv/inaktiv, Zusammenfuehrungen)
    config = cats.load_config(root, settings)
    config['_root'] = Path(root)
    config['_document_types'] = document_types.load(root)
    config['_fahrzeugvarianten'] = settings.get('fahrzeugvarianten', 'pruefen')
    return config


# ---------------------------------------------------------------- Trennung
def is_marker(page):
    def found(pix):
        im = Image.frombytes('L' if pix.n == 1 else 'RGB', (pix.width, pix.height), pix.samples)
        return any(x.text == MARK for x in zxingcpp.read_barcodes(im, formats=zxingcpp.BarcodeFormat.QRCode))
    # Ausschliesslich der exakte QR-Inhalt zaehlt (F05). Andere QR-Codes oder
    # Text wie "Trennblatt" loesen nie eine Trennung aus.
    if found(page.get_pixmap(dpi=pdf_check.MARKER_DPI, colorspace=pymupdf.csRGB, alpha=False)):
        return True
    # Zweiter Leseversuch nur fuer textarme Seiten (Trennblaetter haben kaum Text).
    if sum(c.isalnum() for c in page.get_text()) < 60:
        return found(page.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY, alpha=False))
    return False


def part_id_of(original_hash, first, last, count):
    return digest_text(f'{original_hash}:{first}-{last}:{count}')


def split(src, work, token, original_hash, drop_blank=False):
    """Wie V4.7.3 (exakter QR-Inhalt, Leerseiten bleiben), zusaetzlich mit stabiler Teil-Kennung
    (Pruefsumme des Originals + Seitenbereich) fuer Wiederaufnahme und Duplikaterkennung (F36, AP5.10)."""
    parts, current, markers, blanks = [], [], [], []
    with pymupdf.open(src) as doc:
        if pdf_update.is_encrypted(doc):
            raise pdf_update.EncryptedError
        if not len(doc):
            raise ValueError('Empty PDF')

        def emit():
            if not current:
                return
            dest = work / f'part-{len(parts) + 1}.pdf'
            with pymupdf.open() as out:
                for n in current:
                    out.insert_pdf(doc, from_page=n, to_page=n)     # also raises if content of a page is missing
                # Nothing to split: keep the bytes and with them a signature. A signed file that had to be repaired stays
                # as it is, too; nothing can be appended to it, so it goes to review.
                if len(current) == len(doc) and (signed or pdf_update.can_append(doc)):
                    shutil.copyfile(src, dest)
                else:
                    out.save(dest, garbage=3, deflate=True)
            pid = part_id_of(original_hash, current[0] + 1, current[-1] + 1, len(current))
            parts.append((dest, pid, (current[0] + 1, current[-1] + 1)))
            current.clear()
        signed = pdf_update.is_signed(doc)
        drop_blank = drop_blank and not signed
        for n, page in enumerate(doc):
            if is_marker(page):
                markers.append(n + 1)
                emit()
            elif drop_blank and ocr.near_blank(page):
                blanks.append(n + 1)
            else:
                current.append(n)
        emit()
        event(token, 'Split', pages=len(doc), separator_pages=markers, blank_pages_removed=blanks, parts=len(parts))
    return parts


def auto_categories(root, items, settings, token, reporter):
    """K15 (A02): optionale automatische Anlage einer Unterkategorie - nur wenn eingeschaltet, der Vorschlag eindeutig
    und konfliktfrei ist und die Hauptkategorie freigegeben wurde. Schreibt nur die Benutzerkategorien (Korrektur,
    ruecknehmbar); das Dokument bleibt zur Pruefung, die neue Kategorie ist dort vorausgewaehlt."""
    if not settings.get('unterkategorien_automatisch'):
        return
    for item in items:
        p = (item.get('row') or {}).get('kategorie_vorschlag') or {}
        if not cats.auto_create_allowed(settings, p):
            continue
        cfg = cats.load_config(root, settings)
        again = cats.propose(cfg, item['row']['index'], True)
        if again.get('art') == 'bestehende':          # inzwischen (im selben Stapel) angelegt
            item['row']['kategorie_vorschlag'] = again
            continue
        try:
            with base.write_lock(root, PIPE_LOCK_S):
                rid, corr = cats.create(root, p['haupt'], p['name'], p['ordner'], quelle='automatisch')
        except (cats.CategoryError, base.Locked) as exc:
            event(token, 'Kategorie nicht automatisch angelegt', part=item['n'], grund=type(exc).__name__)
            continue
        item['kategorie_neu'] = rid
        item['row']['kategorie_vorschlag'] = {'art': 'bestehende', 'route': rid, 'name': p['name'],
                                              'begruendung': ['automatisch_angelegt'], 'zielpfad': p.get('zielpfad', '')}
        event(token, 'Kategorie automatisch angelegt', part=item['n'], korrektur=corr)
        reporter.line(f"Teil {item['n']}: neue Unterkategorie automatisch angelegt (Korrektur {corr}, ruecknehmbar)")


def digest_text(text):
    import hashlib
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


# ---------------------------------------------------------------- OCR-Stufe und Vorbereitung
class Reporter(prog.Reporter):
    """K5-05: Statusanzeige mit korrekter Zeitbasis - Laufzeit des Stapels und Zeit seit Beginn des aktuellen
    Dokuments getrennt (bisher nur seit Stapelbeginn)."""

    def __init__(self, *a, **k):
        self.doc_t0 = None
        self.zaehler = {'analysiert': 0, 'abgelegt': 0, 'pruefung': 0, 'fehler': 0}   # K15 (B06)
        self.dauer = []
        self.gruppe = None
        self.anfrage_seit = self.letzte_antwort = None   # K23 (F06): laufende KI-Anfrage und letzte Antwort
        super().__init__(*a, **k)

    def start_doc(self, pos, name):
        self.doc_t0 = time.monotonic()
        self.model = ''                       # K22 (F23): kein Modellname des vorherigen Dokuments stehen lassen
        super().start_doc(pos, name)

    def finish_doc(self, *a, **k):
        if self.doc_t0:
            self.dauer.append(time.monotonic() - self.doc_t0)
        self.zaehler['analysiert'] += 1
        return super().finish_doc(*a, **k)

    def count(self, key):
        self.zaehler[key] = self.zaehler.get(key, 0) + 1
        self.write_status()

    def phase_wartet(self):
        """K23 (F12): diese Datei wartet auf das grosse Modell, bis alle Dateien durch Phase A sind."""
        self.doc_t0, self.model, self.step, self.stage = None, '', '', 'wartet auf Phase B (27b)'
        self.write_status()

    def estimate(self):
        """B06: Restzeit der laufenden Phase aus den bisherigen Dokumentzeiten, mit Unsicherheit (Streuung)."""
        rest = max(0, (self.total or 0) - (self.pos or 0) + (1 if self.doc_t0 else 0))
        if not self.dauer or not rest:
            return None, None
        mean = sum(self.dauer) / len(self.dauer)
        spread = (max(self.dauer) - min(self.dauer)) / 2 if len(self.dauer) > 1 else mean / 2
        return round(mean * rest), round(spread * rest ** 0.5 + (mean / 2 if len(self.dauer) < 3 else 0))

    def write_status(self):
        if self.status_file is None:
            return
        now = time.monotonic()
        rest, unsicher = self.estimate() if hasattr(self, 'dauer') else (None, None)
        data = {'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'laufzeit_s': round(now - self.t0),
                'dokument_s': round(now - self.doc_t0) if self.doc_t0 else None,
                'phase': self.stage, 'dokument': self.pos, 'gesamt': self.total, 'fertig': self.done, 'modell': self.model,
                'schritt': self.step, 'datei': self.doc, 'zaehler': dict(getattr(self, 'zaehler', {})),
                'rest_s': rest, 'rest_unsicherheit_s': unsicher}
        if getattr(self, 'gruppe', None) is not None:
            data['gruppe'] = self.gruppe.stand()
        for feld in ('anfrage_seit', 'letzte_antwort'):
            if getattr(self, feld, None):
                data[feld] = getattr(self, feld)
        try:
            base.atomic_json(self.status_file, data, wait_s=0)     # the next update follows soon
        except OSError:
            pass  # Statusanzeige ist nie Grund fuer einen Verarbeitungsfehler


def prepare_batch(parts, work, settings, root, token, reporter, timer, registry=None, config=None, part_ids=None):
    """OCR fuer den ganzen Stapel, Textebene, Voranalyse. Gibt items zurueck (noch ohne KI)."""
    engine = ocr.OcrEngine(settings, root)
    if engine.problem:  # R17: best-Modelle unvollstaendig -> Standardmodelle, deutlich melden
        reporter.line('WARNUNG: Software\\tessdata_best unvollstaendig (' + ', '.join(engine.problem) + '); OCR mit Standardmodellen.')
        event(token, 'OCR-Modelle unvollstaendig', fehlend=len(engine.problem))
    reporter.start_stage('Texterkennung', len(parts))

    def progress(**kw):
        if kw.get('phase') == 'ocr':
            reporter.step = f"OCR Seite {kw['done']}/{kw['total']}"
            if kw['done'] == kw['total'] or kw['done'] % 5 == 0:
                reporter.line(f"Texterkennung: {kw['done']}/{kw['total']} Seiten")
    with timer.step('ocr'):
        results = engine.run(parts, progress)
    vehicles = list(rules.known_vehicles(config or {}, root)) if config else []
    items = []
    for n, (part, res) in enumerate(zip(parts, results), 1):
        item = dict(n=n, part=part, part_hash=digest(part), part_id=(part_ids[n - 1] if part_ids else digest(part)), ocr=False,
                    todo=set(), ocr_result=res)
        with timer.step('textebene'):
            try:
                best, changed, notes = ocr.embed_text_layer(part, work / f'text-{n}.pdf', res)
            except Exception as exc:  # Textebene ist nie Grund fuer Datenverlust (AP2.11)
                best, changed, notes = part, [], [{'seite': 0, 'hinweis': 'textebene_rueckfall', 'grund': 'schreibfehler',
                                                   'code': 'TEXTEBENE_SCHREIBFEHLER', 'fehler': type(exc).__name__}]
        # K5-04: Herkunft je Seite getrennt - Analysetext (ocr_sources) und gespeicherter PDF-Text (pdf_text)
        pdf_text = ['tesseract' if p.page in changed else ('scanner' if p.scanner_text.strip() else 'keiner') for p in res.pages]
        item.update(best=best, ocr=bool(changed), textebene_seiten=changed, textebene_hinweise=notes, pdf_text=pdf_text,
                    pages=res.texts, alt_pages=res.alt_texts, report=res.report(),
                    ocr_sources=[p.source for p in res.pages], ocr_conflicts=res.all_conflicts())
        item['sha256'] = digest(item['best'])
        with timer.step('voranalyse'):
            item['hints'] = rules.preanalysis(item['pages'], registry, vehicles)
        st = res.stats()
        if st.get('ungueltig'):   # K15 (B03): ungueltige OCR-Ausgabe ausdruecklich melden, nie still als 0 weiterfuehren
            reporter.line(f"WARNUNG: Teil {n}: OCR ohne verwertbares Ergebnis auf {st['ungueltig']} Seite(n) "
                          f"({', '.join(str(x) for x in res.invalid_pages())}).")
        event(token, 'OCR-Dokument', part=n, engine='tesseract', modell=engine.model_note, **st,
              seiten_sekunden=[round(p.seconds, 2) for p in res.pages], quellen=item['ocr_sources'],
              textebene_seiten=changed, textebene_rueckfall=sum(1 for x in notes if x.get('hinweis') == 'textebene_rueckfall'),
              textebene_gruende=[x.get('code', 'TEXTEBENE_ANDERER') for x in notes if x.get('hinweis') == 'textebene_rueckfall'],
              pdf_text=pdf_text)
        rueckfaelle = [x for x in notes if x.get('hinweis') == 'textebene_rueckfall']
        if rueckfaelle:
            reporter.line(f'Teil {n}: Textebene nicht uebernommen fuer Seite(n) '
                          + ', '.join(f"{x['seite']} ({x.get('code', '')})" for x in rueckfaelle if x.get('seite'))
                          + '; das PDF behaelt dort die Scanner-Textebene. Analyse nutzt trotzdem den gewaehlten Text.')
        item['document_types'] = config['_document_types']
        items.append(item)
    total = {k: sum(r.stats()[k] for r in results) for k in ('seiten', 'leer', 'digital', 'neu_erkannt', 'verbessert',
                                                               'unveraendert', 'abweichungen', 'fehler')}
    event(token, 'OCR-Stufe', dokumente=len(parts), sekunden=timer.seconds.get('ocr', 0), **total)
    return items


# ---------------------------------------------------------------- Metadaten
def embed(src, dest, a, fields, token, original_hash, part_hash, row, item_ocr, extra=None):
    value = naming.date_value(a)
    herkunft = row.get('herkunft') or {}
    record = {'documentdate': value, 'documentDatePrecision': a['precision'],
              'documentDateRole': a.get('date_role', 'uncertain'), 'documentDateStatus': a.get('date_status', 'DATE_PENDING'),
              'documentDateSource': a.get('date_source', ''), 'documentDatePage': str(a.get('date_page', '')),
              'documentDateOriginal': a.get('date_quote', ''), 'provider': a['absender'],
              'providerAsFound': a.get('absender_original', a['absender']),
              'typeOfDocument': naming.title(a), 'documentType': a['dokumentart'],
              'documentTypeAsFound': a.get('dokumentart_original', a['dokumentart']),
              'documentTypeMatch': a.get('dokumentart_abgleich', ''), 'subject': a['betreff'], 'subjectFull': a['betreff'],
              'processingDate': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
              'aiModel': row.get('model', ''), 'categoryModel': row.get('category_model', ''),
              'categorySource': row.get('category_source', ''), 'analysisStrategy': 'identity-first-v480',
              'programVersion': VERSION, 'programBuild': base.BUILD, 'ocrPerformed': str(bool(item_ocr)).lower(),
              'ocrSources': ','.join(f'{i}:{s}' for i, s in enumerate(row.get('ocr_sources', []), 1)),
              'pdfTextSources': ','.join(f'{i}:{s}' for i, s in enumerate(row.get('pdf_text', []), 1)),
              'fieldProvenance': json.dumps(herkunft, ensure_ascii=False, sort_keys=True),
              'escalation': ','.join(row.get('eskalation', [])),
              'originalSHA256': original_hash, 'originalHashScope': 'batch', 'sourcePartSHA256': part_hash,
              'reviewSourceSHA256': '', 'processingId': token, **(extra or {}), **fields}
    record = {k: pdf_fields.printable(str(v)) for k, v in record.items()}
    if signature := pdf_update.signature_status(src):
        record['signatureStatus'] = signature
    x = 'adobe:ns:meta/'
    rdf = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
    for p, u in [('x', x), ('rdf', rdf), ('ks', base.NS)]:
        ET.register_namespace(p, u)
    tree = ET.Element(f'{{{x}}}xmpmeta')
    desc = ET.SubElement(ET.SubElement(tree, f'{{{rdf}}}RDF'), f'{{{rdf}}}Description', {f'{{{rdf}}}about': ''})
    for k, v in record.items():
        ET.SubElement(desc, f'{{{base.NS}}}{k}').text = str(v)
    with pdf_update.changed_copy(src, dest) as doc:
        count = len(doc)
        meta = {k: v for k, v in (doc.metadata or {}).items() if k in {'title', 'author', 'subject', 'keywords', 'creator', 'producer',
                                                                     'creationDate', 'modDate', 'trapped'} and v is not None}
        meta.update(title=naming.title(a), author=a['absender'], subject=a['betreff'],
                    keywords=', '.join([value, a['absender'], a['dokumentart']]), creator=VERSION)
        if record.get('categoryStatus'):      # filed in a separate archive
            meta.update(pdf_fields.standard(record))
        doc.set_metadata(meta)
        doc.set_xml_metadata(ET.tostring(tree, encoding='unicode'))
    with pymupdf.open(dest) as doc:
        xml = ET.fromstring(doc.get_xml_metadata())
        if len(doc) != count or any(xml.findtext(f'.//{{{base.NS}}}{k}') != str(v) for k, v in record.items()) or \
                any(doc.metadata[k] != meta[k] for k in ('title', 'author', 'subject', 'keywords', 'creator')):
            raise ValueError('Metadata or page count readback mismatch')
    return record


def read_xmp(path):
    with pymupdf.open(path) as doc:
        xml = doc.get_xml_metadata()
    if not xml:
        return {}
    root = ET.fromstring(xml)
    prefix = f'{{{base.NS}}}'
    return {el.tag[len(prefix):]: el.text or '' for el in root.iter() if el.tag.startswith(prefix)}


# ---------------------------------------------------------------- Ziel und Dateiname
def name_vehicle(row, config):
    """K12: (volle Fahrzeugbezeichnung, Basisbezeichnung) fuer den Dateinamen, ohne neue Erkennung: Basis = bestaetigter
    Fahrzeugalias (Ordner, z.B. Korvi-4KT), sonst belegte Feldteile Marke + Modell. Keine Fahrzeugroute -> None."""
    c = row.get('classified') or {}
    p = row.get('category_proposal') or {}
    full = c.get('entity') if c.get('route') else p.get('fahrzeug_dokument')
    route = c.get('route') or p.get('route')
    if not isinstance(full, str) or not full or (config.get('routes', {}).get(route) or {}).get('entity') != 'text':
        return None
    aliases = {**config.get('shared_auto_aliases', {}), **(c.get('_alias') or {})}
    base = {archive.normalize(k): v for k, v in aliases.items()}.get(archive.normalize(full)) or (p.get('entity') if not c else '')
    if not base:
        t = c.get('fahrzeug_teile') or {}
        base = ' '.join(t[r]['text'] for r in ('marke', 'modell') if isinstance(t.get(r), dict) and t[r].get('text'))
    return full, base or full


ARCHIVE_REASONS = [('Ambiguous existing archive folder', 'MEHRDEUTIGER_ARCHIVORDNER', 'mehrdeutiger bestehender Archivordner'),
                   ('Similar archive entity', 'NAMENSKONFLIKT_ORDNER', 'aehnlicher bestehender Archivordner (Alias klaeren)'),
                   ('provider legal form', 'NAMENSKONFLIKT_ORDNER', 'Archivordner mit abweichender Rechtsform'),
                   ('Archive entity not verified in text', 'FAHRZEUG_NICHT_ZUGEORDNET', 'Fahrzeug nicht wortgetreu im Dokument'),
                   ('Path budget exceeded', 'PFAD_ZU_LANG', 'Archivpfad zu lang'),
                   ('Archive path too long', 'PFAD_ZU_LANG', 'Archivpfad zu lang')]


def pending_fields():
    return {**dict.fromkeys(('category', 'subcategory', 'entity', 'archivePath', 'archiveRoute'), ''), 'archiveStatus': 'pending'}


def planned_folder(root, row, config):
    """Archive folder of a confirmed category without creating it. Raises when the folder is not unambiguous."""
    if row.get('status') not in core.VALID or 'classified' not in row or '_source' not in row:
        raise ValueError('Identity or category not approved')
    route, entity = archive.selection(row['classified'], row['_source'], config)
    current = archive_location.folder(root)
    archive.plain_dir(current)
    anchor = current.resolve(strict=True)
    exists = True
    for segment in route['path']:
        part = entity if segment == '{entity}' else segment
        if not exists:
            current = current / part
            continue
        matches = [p for p in current.iterdir() if p.name.casefold() == part.casefold()]
        if len(matches) > 1:
            raise archive.ArchiveError('Ambiguous existing archive folder')
        if not matches and segment == '{entity}':
            candidates = [p for p in current.iterdir() if archive.SEG.fullmatch(p.name)]
            if route['entity'] == 'provider':
                matches = archive.provider_match(part, candidates)
            if not matches and any(archive.similar_entity(part, p.name) for p in candidates):
                raise archive.ArchiveError('Similar archive entity; verify and configure alias')
        child = matches[0] if matches else current / part
        if matches:
            archive.plain_dir(child)
            if not child.resolve(strict=True).is_relative_to(anchor):
                raise archive.ArchiveError('Archive path outside root')
        else:
            exists = False
        current = child
    naming.check_name(row['index'], current, root)
    return current


def archive_or_review_folder(root, row, config):
    """Create and return the archive folder with its XMP fields, or the review folder if there is no safe one."""
    if row.get('status') not in core.VALID:
        raise ValueError('Identity not approved')
    if 'classified' in row and '_source' in row:
        try:
            expected = planned_folder(root, row, config)
            folder, fields = archive.destination(archive_location.folder(root), row['classified'], row['_source'], config)
            if folder != expected:
                raise archive.ArchiveError('Archive changed since plan')
            naming.check_name(row['index'], folder, root)
            return folder, {**fields, 'archiveStatus': 'assigned'}
        except (ValueError, OSError):
            pass   # the document goes to review; folder_reason names the cause
    folder = root / '02_Pruefen'
    archive.plain_dir(folder)
    naming.check_name(row['index'], folder, root)
    return folder, pending_fields()


def folder_reason(root, row, config):
    """F28: Grund, warum eine bestaetigte Kategorie nicht zu einem Archivordner fuehrt (read-only)."""
    if 'classified' not in row or '_source' not in row:
        return None
    try:
        planned_folder(root, row, config)
        return None
    except (ValueError, OSError) as exc:
        msg = str(exc)
        for needle, code, text in ARCHIVE_REASONS:
            if needle in msg:
                return {'code': code, 'text': text, 'fehler': msg}
        return {'code': 'TECHNISCHER_FEHLER', 'text': 'Archivordner nicht bestimmbar', 'fehler': msg}


def note_folder_problem(row, reason):
    row['freigabe'] = reason
    c = row.get('classified') or {}
    row['category_proposal'] = {'route': c.get('route') or '', 'entity': c.get('entity') or '', 'pfad': row.get('proposed_path', ''),
                                'status': 'Kategorie bestaetigt, Archivordner ungeklaert'}


FOLDER_PROBLEMS = ('NAMENSKONFLIKT_ORDNER', 'PFAD_ZU_LANG', 'DATEINAME_FEHLER')


def decide_filing(row, config):
    """The decision about a document for a separate archive, also stored in `row` for the review file and the history."""
    index, obstacle = row.get('index') or {}, (row.get('freigabe') or {}).get('code', '')
    status = row.get('status', '')
    decision = filing_decision.decide(filing_decision.Facts(
        problem='' if status in core.VALID else REASON_CODES.get(status, 'UNBEKANNT'),
        text_visible=row.get('text_visible'),
        sender_confirmed=bool(row.get('sender_confirmed')),
        type_in_doubt=bool(row.get('dokumentart_konflikt')),
        name_has_date=index.get('date_status') == 'DATE_VALID' or bool(index.get('name_date')),
        folder_problem=obstacle if obstacle in FOLDER_PROBLEMS else '',
        category_confirmed=sender_category(row, core.config_for(row.get('classified'), config))['categoryStatus'] == 'confirmed'))
    row['decision'] = decision.record()
    return decision


def note_filing_facts(item, registry):
    """Add to a finished analysis what the decision for a separate archive needs to know."""
    row = item['row']
    index = row.get('index') or {}
    used = [str(index.get(k) or '') for k in ('absender_original', 'absender', 'dokumentart', 'betreff', 'date_quote')]
    try:
        row['text_visible'] = not hidden_text.misleads(item['best'], item['ocr_result'].pages, used)
    except Exception as exc:    # only this document goes to review, not the whole file
        row.update(status='REVIEW_TECHNICAL', reason='Suche nach verborgenem Text fehlgeschlagen', error=error_reason(exc))
    known = registry.senders.get(registry.entry_of(index.get('absender', '')) or '') or {}
    row['sender_confirmed'] = known.get('status') == names.CONFIRMED
    proof = row.get('dokumentart_beleg') or {}
    if proof.get('urteil') == 'register_bestaetigt' and proof.get('gegenbeleg') and row.get('status') in core.VALID:
        # The type is a confirmed one of this sender, but the heading of this document names another type (#3 R3).
        row['dokumentart_konflikt'] = dict(proof, urteil='abweichend', erkannt=index['dokumentart'])


def sender_destination(root, row, config, settings):
    """Folder, name and metadata of a document in a separate archive, or the review folder. The folder is not created."""
    folder, fields = root / '02_Pruefen', pending_fields()
    decision = decide_filing(row, config)
    if decision.file:
        index = row['index']
        try:
            path = sender_folders.target(root, index['absender'], index.get('name_date') or index['datum'])
            folder = archive_location.folder(root) / path
            fields = {**sender_category(row, config), 'archivePath': path, 'archiveStatus': 'assigned'}
        except ValueError as exc:
            row['freigabe'] = {'code': 'NAMENSKONFLIKT_ORDNER', 'text': str(exc)}
            decide_filing(row, config)
    elif (row.get('freigabe') or {}).get('code') != decision.reasons[0]:
        row['freigabe'] = {'code': decision.reasons[0], 'text': '; '.join(filing_decision.TEXTS.get(c, c) for c in decision.reasons)}
    stem, info = naming.stem_for(row['index'], folder, settings, root, vehicle=name_vehicle(row, config))
    row['dateiname_info'] = info
    return folder, stem, fields


def sender_category(row, config):
    """Metadata of the category: confirmed if the analysis settled it, otherwise the proposal, if there is one."""
    try:
        _route, vehicle = archive.selection(row['classified'], row['_source'], config)
        return sender_folders.metadata(config, row['classified']['route'], vehicle, True)
    except (KeyError, ValueError):
        proposal = row.get('category_proposal') or {}
        return sender_folders.metadata(config, proposal.get('route'), proposal.get('entity') or '', False)


def needs_review(row, root, config):
    """Whether something is left for the user to decide. In a separate archive that is never the category."""
    if sender_folders.active(root):
        return not decide_filing(row, config).file
    if row.get('status') not in core.VALID:
        return True
    return row.get('category_status') == 'PENDING' or bool(row.get('freigabe'))


def destination(root, row, config, settings):
    pdf_fields.clean_identity(row['index'])
    cfg = core.config_for(row.get('classified'), config)
    if sender_folders.active(root):
        return sender_destination(root, row, cfg, settings)
    reason = folder_reason(root, row, cfg)
    folder, fields = archive_or_review_folder(root, row, cfg)
    route = cfg.get('routes', {}).get(fields.get('archiveRoute') or '')
    if route and fields.get('archivePath'):   # K22-05: Unterkategorie aus der Vorlage, nie der Ausstellerordner
        fields = dict(fields, subcategory=base.template_subcategory(route['path'], fields['archivePath'].split('/')))
    if fields['archiveStatus'] == 'pending':
        if reason:
            note_folder_problem(row, reason)
        row.setdefault('freigabe', {'code': 'KATEGORIE_OFFEN', 'text': 'Kategorie offen'})
        if settings['kategorie_unsicher'] == 'absender_ordner':
            try:
                b = archive_location.folder(root)
                sender = archive.segment(row['index']['absender'])
                target = b / 'Unsortiert' / sender
                for p in (b / 'Unsortiert', target):
                    p.mkdir(exist_ok=True)
                    archive.plain_dir(p)
                if not target.resolve(strict=True).is_relative_to(b.resolve(strict=True)):
                    raise archive.ArchiveError('Archive path outside root')
                folder = target
                fields = {**pending_fields(), 'category': 'Unsortiert', 'entity': sender,
                          'archivePath': 'Unsortiert/' + sender, 'archiveStatus': 'sender_fallback'}
            except (ValueError, OSError):
                pass
    stem, info = naming.stem_for(row['index'], folder, settings, root, vehicle=name_vehicle(row, cfg))
    row['dateiname_info'] = info
    return folder, stem, fields


def apply_payroll_profile(item, types=None):
    """K23 (F18/F20): einheitlicher Betreff 'Lohnabrechnung <Monat> <Jahr>' ohne Empfaengernamen. Der Monat stammt nur
    aus ausdruecklichen Angaben im Dokument (nie aus dem Ausstellungsdatum). Fehlt er, bleibt der Betreff wie erkannt;
    nennt das Dokument zwei verschiedene Abrechnungsmonate, geht es zur Pruefung. Mit `types` gilt die Liste der
    Dokumentarten (#6) fuer alle wiederkehrenden Dokumente."""
    row = item['row']
    kind, subject = row['index']['dokumentart'], row['index']['betreff']
    result = types.period_profile(kind, subject, item['pages']) if types else naming.payroll_profile(kind, item['pages'])
    if not result:
        return
    row['namensprofil'] = result
    if result['status'] == 'angewendet':
        row['index']['betreff'] = result['betreff']
        row['index']['abrechnungsperiode'] = result['periode']
        if result.get('in_front'):
            row['index']['name_date'] = result['periode']
    elif result['status'] == 'widerspruch':
        row['status'] = 'REVIEW'
        row['reason'] = ('Das Dokument nennt verschiedene Abrechnungsmonate (' + ', '.join(result['perioden'])
                         + ') - bitte Betreff bestaetigen')


def check_document_type(item, types, payroll=False):
    """Apply what the list of document types says to a document that could be filed: an unknown type goes to review, and
    a recurring document gets its period."""
    row = item['row']
    if row['status'] not in core.VALID:
        return
    if types and row.get('document_type_unknown'):
        row.update(status='REVIEW_DOCUMENT_TYPE', reason=f"Dokumentart '{row['document_type_unknown']}' steht nicht in der Liste - "
                   "bitte eine Dokumentart waehlen oder im Tab Dokumentarten als Synonym ergaenzen")
    elif types or payroll:
        apply_payroll_profile(item, types)
        if types and row['status'] in core.VALID:
            check_date(row)


def check_date(row):
    """Send a document to review if it has no usable date, or one that does not fit its period (#6). A month or a year is enough,
    and a name that starts with the period needs no date."""
    index, period = row['index'], row['index'].get('abrechnungsperiode', '')
    if index.get('date_status') != 'DATE_VALID':
        if index.get('name_date'):
            return
        row.update(status='REVIEW_DATE', reason='Kein sicheres Dokumentdatum ('
                   + core.DATE_CODES.get(index.get('date_grund'), 'Grund nicht verfuegbar')
                   + ') - bitte Datum, Monat oder Jahr eintragen')
    elif period and _months(period, naming.date_value(index)) > 1:      # an invoice for the coming month is normal
        row.update(status='REVIEW_DATE_IMPLAUSIBLE', reason=f'Dokumentdatum {naming.date_value(index)} liegt lange vor '
                   f'dem Zeitraum {period} - bitte pruefen')


def _months(period, date):
    """Months from a date (YYYY, YYYY-MM or YYYY-MM-DD) to a period (YYYY-MM); a year counts up to its last month."""
    return (int(period[:4]) - int(date[:4])) * 12 + int(period[5:7]) - int(date[5:7] or 12)


# ---------------------------------------------------------------- Pruefdatei
def review_record(dest, row, token, batch_hash, part_hash):
    """F21: versioniertes Pruefdatei-Schema mit Pruefstatus je Feld (geprueft | vorschlag | konflikt | offen)."""
    a = row.get('index') or {}
    verified = bool(row.get('identity_verified'))
    ident = 'geprueft' if verified else ('vorschlag' if a.get('absender') else 'offen')
    status = row.get('status', 'REVIEW')
    hindernis = row.get('freigabe')
    if status in core.VALID:
        code = (hindernis or {}).get('code') or ('KATEGORIE_OFFEN' if row.get('category_status') == 'PENDING' else 'TECHNISCHER_FEHLER')
    else:
        code = REASON_CODES.get(status, 'UNBEKANNT')
    classified = row.get('classified') or {}
    proposal = row.get('category_proposal') or {}
    if not classified and proposal:
        kategorie = {'route': proposal.get('route', ''), 'entity': proposal.get('entity', ''), 'pfad': proposal.get('pfad', ''),
                     'status': 'vorschlag', 'hinweis': proposal.get('status', '')}
    else:
        kategorie = {'route': classified.get('route') or '', 'entity': classified.get('entity') or '',
                     'pfad': row.get('proposed_path', ''), 'status': 'geprueft' if classified else 'offen'}
        if proposal.get('status'):
            kategorie['hinweis'] = proposal['status']
    conflict = {'absender': a.get('absender', ''), 'aehnlich_wie': list(row['sender_question'])} if row.get('sender_question') else None

    def field(value, st, **extra):
        return {'wert': value or '', 'status': st if value else 'offen', **extra}
    return {
        'schema': REVIEW_SCHEMA, 'version': VERSION, 'file': dest.name, 'sha256': digest(dest), 'processingId': token,
        'batch_sha256': batch_hash, 'part_sha256': part_hash, 'status': status, 'grund_code': code,
        'decision': row.get('decision') or {}, 'grund': row.get('reason', ''), 'fehler': row.get('error', ''), 'model': row.get('model', ''),
        'category_model': row.get('category_model', ''),
        'felder': {
            'absender': field(a.get('absender'), 'konflikt' if conflict else ident, original=a.get('absender_original', a.get('absender', ''))),
            'dokumentart': field(a.get('dokumentart'), ident, original=a.get('dokumentart_original', a.get('dokumentart', '')),
                                 abgleich=a.get('dokumentart_abgleich', '')),
            'betreff': field(a.get('betreff'), ident),
            'datum': {'wert': a.get('datum', '0000-00-00'), 'status': 'offen' if a.get('date_status') != 'DATE_VALID' else
                      'konflikt' if row.get('status') == 'REVIEW_DATE_IMPLAUSIBLE' else 'geprueft',
                      'genauigkeit': a.get('precision', 'unknown'), 'rolle': a.get('date_role', ''), 'quelle': a.get('date_source', ''),
                      'original': a.get('date_quote', '')},
            'kategorie': kategorie,
        },
        'absender_konflikt': conflict,
        'freigabe_hindernis': hindernis,
        'identitaet': row.get('identitaet'),
        'teilergebnisse': row.get('teilergebnisse'),
        'ocr_hinweis': row.get('ocr_hinweis', ''),
        'pruefprotokoll': row.get('pruefprotokoll', []),
        'part_id': row.get('part_id', ''),
        'duplicate_of': row.get('duplicate_of', ''),
        'signatur': pdf_update.signature_status(dest),
        'herkunft': row.get('herkunft') or {},
        'eskalation': row.get('eskalation', []),
        'eskalation_art': row.get('eskalation_art', ''),
        'kategorie_quelle': row.get('category_source', ''),
        'ocr': {'quellen': row.get('ocr_sources', []), 'abweichungen': row.get('ocr_conflicts', [])[:50],
                'freigabe_widersprueche': row.get('ocr_field_conflicts', [])},
        'index_voll': {k: v for k, v in (row.get('index') or {}).items() if isinstance(v, (str, int, float)) and not k.startswith('_')},
        'klassifiziert': {k: v for k, v in (row.get('classified') or {}).items() if k in ('route', 'entity', '_alias')},
        'datum_vorschlag': (row.get('index') or {}).get('datum_vorschlag') or {},
        'kategorie_vorschlag': row.get('kategorie_vorschlag') or {},
        'kategorie_entscheidungen': row.get('kategorie_entscheidungen') or [],
        'rollen_konflikt': row.get('rollen_konflikt') or {},
    }


def persist_review(dest, row, token, batch_hash='', part_hash=''):
    create_json(dest.with_suffix(REVIEW_SUFFIX), review_record(dest, row, token, batch_hash, part_hash))


# ---------------------------------------------------------------- Analyse
def analyse_date_only(items, rec, config, call, settings, reporter):
    """K22-11: Datumsfrage - ausschliesslich das Datum neu beurteilen. Aussteller, Dokumentart, Betreff und Kategorie
    bleiben unveraendert (keine Identitaets- oder Kategorieaufrufe). 27b nur, wenn das Datum offen bleibt und ein
    groesseres Modell etwas beitragen kann."""
    item = items[0]
    alt = rec.get('alt') or {}
    index = {k: str(alt.get(k) or '') for k in ('absender', 'dokumentart', 'betreff')}
    index.update(datum='0000-00-00', date_status='DATE_PENDING')
    item['row'] = {'index': index, 'status': '', 'sha256': item.get('sha256', ''), 'pages': len(item['pages']),
                   'text_visible': True, 'sender_confirmed': True}      # only the date of a filed document is open
    item['todo'] = set()
    started = time.monotonic()
    strategy = settings.get('modell_strategie', '9b_dann_27b')
    limited = settings.get('datum_27b_versuche', 'unbegrenzt') != 'unbegrenzt'
    stages = ['27b'] if strategy == 'nur_27b' else ['9b']
    reporter.start_stage('Datum (' + stages[0] + ')', 1)
    reporter.start_doc(1, item.get('name', 'Teil 1'))
    model_id = core.LARGE if strategy == 'nur_27b' else core.SMALL
    if isinstance(call, model.Model):
        call.begin_document(teil=item['n'], phase='A', grund='NUR_DATUM')
    core.run_date(item, model_id, call, reporter.event, True, limited=limited)
    if strategy == '9b_dann_27b' and index.get('date_status') != 'DATE_VALID' \
            and index.get('date_grund') not in core.NO_DATE_ESCALATION:
        stages.append('27b')
        if isinstance(call, model.Model):
            call.begin_document(teil=item['n'], phase='B', grund='DATUM_OFFEN')
        core.run_date(item, core.LARGE, call, reporter.event, True, limited=limited)
    reporter.finish_doc()
    valid = index.get('date_status') == 'DATE_VALID'
    item['row'].update(status='IDENTITY_VALID' if valid else 'IDENTITY_VALID_DATE_PENDING',
                       reason='' if valid else f"Datum offen: {index.get('date_grund') or 'Grund nicht verfuegbar'}",
                       ocr_sources=item.get('ocr_sources', []), ocr_conflicts=item.get('ocr_conflicts', []),
                       ablauf='_'.join(stages) + '_nur_datum')
    if valid:
        ocr_gate(item, ('datum',))
    item['analyse_s'] = round(time.monotonic() - started, 2)


def analyse_items(items, config, call, registry, settings, progress_for, reporter=None, memory=None, token='bewertung'):
    for _ in analyse_steps(items, config, call, registry, settings, progress_for, reporter, memory, token):
        pass


def analyse_steps(items, config, call, registry, settings, progress_for, reporter=None, memory=None, token='bewertung'):
    """Wie analyse_items, haelt aber einmal zwischen Phase A (9b) und Phase B (27b) an (K23 F12: eine Gruppe von Dateien
    laeuft zuerst vollstaendig durch das 9b, dann durch das 27b)."""
    def safe(fn, item, *args, **kw):
        t = time.monotonic()
        try:
            fn(item, *args, **kw)
        except Exception as exc:
            row = item.get('row')
            if row and row.get('index'):
                row.update(status='REVIEW_TECHNICAL', reason='Unerwarteter Fehler nach gepruefter Identitaet', error=error_reason(exc))
            else:
                item['row'] = dict(status='REVIEW', reason='Unerwarteter Fehler', error=error_reason(exc), index={},
                                   sha256=item.get('sha256', ''))
            item['todo'] = set()
            item['learn'] = []
            item.setdefault('eskalation', []).append('TECHNISCH')
            if reporter is not None and hasattr(reporter, 'count'):
                reporter.count('fehler')
        finally:
            item['analyse_s'] = round(item.get('analyse_s', 0.0) + time.monotonic() - t, 2)
        # The analysis turns some errors into an open field, so a document over the time limit could still be filed.
        if getattr(call, 'time_is_up', False):
            item['row'].update(status='REVIEW_TIME_LIMIT', reason=model.TIME_LIMIT_REASON)
            item.update(todo=set(), learn=[])

    def learn(item):
        row = item.get('row') or {}
        if row.get('status') in core.VALID and item.get('learn'):
            item['ops'] = item.get('ops', []) + item['learn']
        item['learn'] = []
    rep = reporter

    def begin(pos, item, phase):
        if isinstance(call, model.Model):
            call.begin_document(item.get('analyse_s', 0.0), teil=item['n'], phase=phase, grund=','.join(item.get('eskalation', [])) if phase == 'B' else '')
        if rep:
            rep.start_doc(pos, item.get('name', f"Teil {item['n']}"))

    def done(item):
        if rep and not item.get('todo'):
            rep.finish_doc()
    if settings['modell_strategie'] == '9b_dann_27b':
        if rep:
            rep.start_stage('Phase A (9b)', len(items))
        for pos, item in enumerate(items, 1):
            begin(pos, item, 'A')
            safe(core.stage_small, item, config, call, registry, progress_for(item), settings, memory)
            learn(item)
            item['eskalation_art'] = core.escalation_kind(item)
            if item.get('todo'):
                event(token, 'Eskalation', part=item['n'], codes=item.get('eskalation', []), art=item['eskalation_art'],
                      uebernommen=sorted(item.get('known') or {}))
            done(item)
        open_items = [it for it in items if it.get('todo') and not (it.get('row') or {}).get('status', '').startswith('REVIEW')]
        if open_items:
            yield len(open_items)
        if rep and open_items:
            rep.start_stage('Phase B (27b)', len(open_items), '(nur offene Felder)')
        for pos, item in enumerate(open_items, 1):
            begin(pos, item, 'B')
            item['stufen'] = ['9b', '27b']
            safe(core.stage_large, item, item['best'], config, call, registry, progress_for(item), settings, memory)
            learn(item)
            done(item)
    else:
        if rep:
            rep.start_stage('Nur 27b', len(items))
        for pos, item in enumerate(items, 1):
            item['eskalation'], item['eskalation_art'] = ['STRATEGIE_NUR_27B'], 'strategie'
            item['stufen'] = ['27b']
            begin(pos, item, 'B')
            safe(core.stage_large, item, item['best'], config, call, registry, progress_for(item), settings, memory)
            learn(item)
            done(item)
    for item in items:
        row = item['row']
        row.update(ocr_sources=item.get('ocr_sources', []), ocr_conflicts=item.get('ocr_conflicts', []), pdf_text=item.get('pdf_text', []),
                   eskalation=item.get('eskalation', []), eskalation_art=item.get('eskalation_art', ''))
        ocr_gate(item)
        if sender_folders.active(config['_root']):
            note_filing_facts(item, registry)
        if row.get('status') not in core.VALID or row.get('category_status') == 'PENDING':
            row.setdefault('pruefprotokoll', item.get('trace', []))
        # K5-05: Zustandsfolge je Dokument (Erkennung 9b -> Belegpruefung -> ggf. 27b -> Freigabe oder Pruefung)
        row['ablauf'] = '_'.join(item.get('stufen') or (['9b'] if settings['modell_strategie'] == '9b_dann_27b' else ['27b'])) + \
            ('_pruefung' if needs_review(row, config['_root'], config) else '_frei')


def trace_codes(row):
    """K7 (K6-R06): Nachvollziehbarkeit im Ereignisprotokoll nur als Codes, Wahrheitswerte und Zahlen. Werte und
    Textbelege bleiben in der lokalen Pruefakte (Pruefprotokoll, XMP fieldProvenance), nie im Diagnoseexport."""
    idx = row.get('index') or {}
    beleg = row.get('dokumentart_beleg') or {}
    konflikt = row.get('dokumentart_konflikt') or {}
    rej = idx.get('datum_abgelehnt') or idx.get('datum_regel_abgelehnt') or {}
    fz = row.get('fahrzeug_pruefung') or {}
    return {'dokumentart_urteil': beleg.get('urteil', ''), 'dokumentart_gegenbeleg': konflikt.get('gegenbeleg', ''),
            'feld_geaendert': {k: bool(v.get('geaendert')) for k, v in (row.get('herkunft') or {}).items()},
            'datum_kandidaten': len(idx.get('datum_kandidaten') or []), 'datum_abgelehnt': rej.get('grund', ''),
            'fahrzeug_code': fz.get('code', ''), 'fahrzeug_beleg_art': fz.get('art', '')}


def ocr_gate(item, only=None):
    """R02: Ein freizugebendes Feld, dessen Lesart zwischen Scannertext und neuer OCR abweicht und nicht in beiden
    Lesarten belegt ist, verhindert die automatische Ablage."""
    row = item['row']
    if row.get('status') not in core.VALID or not item.get('ocr_conflicts'):
        return
    a = row.get('index') or {}
    fields = {'absender': a.get('absender', ''), 'betreff': a.get('betreff', ''), 'datum': a.get('date_quote', ''),
              'fahrzeug': (row.get('classified') or {}).get('entity') or ''}
    if only:
        fields = {k: v for k, v in fields.items() if k in only}
    res = item['ocr_result']
    scanner = '\n'.join(p.scanner_text for p in res.pages)
    tess = '\n'.join(p.ocr_text for p in res.pages)
    hits = ocr.field_conflicts(item['ocr_conflicts'], fields, scanner, tess)
    if hits:
        row['ocr_field_conflicts'] = hits
        row['status'] = 'REVIEW_OCR_CONFLICT'
        row['reason'] = 'Abweichende OCR-Lesarten in freigaberelevanten Feldern: ' + ', '.join(sorted({h['feld'] for h in hits}))


# ---------------------------------------------------------------- Stapel
def tag_part(src, dest, token, part_id):
    """R09: Auch Pruefdokumente ohne Index tragen Verarbeitungs- und Teilkennung im XMP (Wiederaufnahme)."""
    x = 'adobe:ns:meta/'
    rdf = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
    for p_, u in [('x', x), ('rdf', rdf), ('ks', base.NS)]:
        ET.register_namespace(p_, u)
    tree = ET.Element(f'{{{x}}}xmpmeta')
    desc = ET.SubElement(ET.SubElement(tree, f'{{{rdf}}}RDF'), f'{{{rdf}}}Description', {f'{{{rdf}}}about': ''})
    for k, v in (('processingId', token), ('sourcePartId', part_id), ('archiveStatus', 'review'), ('programVersion', VERSION)):
        ET.SubElement(desc, f'{{{base.NS}}}{k}').text = v
    with pdf_update.changed_copy(src, dest) as doc:
        count = len(doc)
        doc.set_xml_metadata(ET.tostring(tree, encoding='unicode'))
    if read_xmp(dest).get('sourcePartId') != part_id or pymupdf.open(dest).page_count != count:
        raise ValueError('Teilkennung nicht lesbar')
    return dest


def review_status(pdf):
    """Status in the review file of a PDF, '' if there is none."""
    record = base.read_json(Path(pdf).with_suffix(REVIEW_SUFFIX), {})
    return record.get('status', '') if isinstance(record, dict) else ''


def unsafe_to_open(pdf):
    """True for a file in review that made the check of the PDF hang or crash."""
    return review_status(pdf) in UNSAFE


def whole_file_id(pdf):
    """Part ID of a file that is in review unchanged because its signature allows no metadata."""
    with pymupdf.open(pdf) as doc:
        return part_id_of(digest(pdf), 1, len(doc), len(doc))


def published_index(root):
    """R09: Teilkennung -> Datei fuer alle Dokumente in 01_Fertig und 02_Pruefen (auch umbenannt/verschoben/korrigiert)."""
    out = {}
    review = Path(root) / '02_Pruefen'
    for folder in (archive_location.folder(root), review):
        for pdf in folder.rglob('*.pdf') if folder.is_dir() else []:
            if folder == review and unsafe_to_open(pdf):
                continue
            try:
                pid = read_xmp(pdf).get('sourcePartId') or (whole_file_id(pdf) if folder == review else None)
            except Exception:
                continue
            if pid:
                out.setdefault(pid, pdf)
    return out


def complete_part(root, journal, token, part_id, path):
    """R09: Bereits veroeffentlichten Teil nachtragen und fehlende Pruefdatei/Ergaenzungseintraege vervollstaendigen."""
    entry = journal.data['teile'].get(part_id) or {}
    journal.published(part_id, path, entry.get('art', 'nachgetragen'))
    notes = []
    if entry.get('status') == 'wird_veroeffentlicht':       # the run ended before it could check the stored file
        try:
            stored_file.check(path, entry['ordner'], entry['stem'])
        except stored_file.MismatchError:
            notes.append('abweichende_ablage')      # it stays: the user may have moved it since; the consistency check lists it
    if Path(path).parent.resolve().is_relative_to((Path(root) / '02_Pruefen').resolve()) or entry.get('art') == 'pruefung':
        side = Path(path).with_suffix(REVIEW_SUFFIX)
        if not side.exists():
            rec = entry.get('pruefdatei') or {'schema': REVIEW_SCHEMA, 'version': VERSION, 'status': 'REVIEW',
                                              'grund_code': 'WIEDERAUFNAHME_ERGAENZT', 'grund': 'Pruefdatei nach Unterbrechung ergaenzt',
                                              'felder': {}, 'processingId': token, 'part_id': part_id}
            rec = dict(rec, file=Path(path).name, sha256=digest(path))
            create_json(side, rec)
            notes.append('pruefdatei')
    else:
        x = read_xmp(path)
        if x.get('documentDateStatus') and x.get('documentDateStatus') != 'DATE_VALID':
            supplement_add(root, path, token, part_id)
            notes.append('ergaenzung')
    return notes


def supplement_add(root, dest, token, part_hash, reason='DATUM_OFFEN', hints=None):
    """Eintrag anlegen; ein bestehender Eintrag (z.B. 'bewusst unbekannt') wird nie ueberschrieben.
    K5-01: Grund ist der strukturierte Datumscode; hints = Kandidaten (Seite, Wert, Rollenhinweis) als Beleg fuer die
    gezielte Nachfrage. Lokal, nie im Diagnoseexport."""
    path = Path(root) / 'Programm' / base.SUPPLEMENT_FILE
    data = base.read_json(path, {}) or {}
    key = f'{token}:{part_hash[:16]}'
    if key in data.setdefault('eintraege', {}):
        return
    data['eintraege'][key] = {
        'pfad': str(dest), 'grund': reason, 'status': 'offen', 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
        **({'kandidaten': hints} if hints else {})}
    base.atomic_json(path, data)


def date_hints(item):
    """Kandidaten fuer die gezielte Datumsnachfrage: vollstaendige Daten mit Seite und Rollenhinweis."""
    idx = item['row']['index']
    if idx.get('datum_hinweise'):
        return [dict(h, lesart='andere_lesart') for h in idx['datum_hinweise']]
    try:
        opts = core.date_candidates(item['pages'], item.get('alt_pages'))
    except Exception:
        opts = []
    out = [{'seite': o['page'], 'wert': o['value'], 'hinweis': o.get('hinweis', '')} for o in opts if o['precision'] == 'day']
    v = idx.get('datum_vorschlag')
    if isinstance(v, dict) and v.get('wert'):   # K13-01: erkannter Kandidat zuerst, zur Bestaetigung
        out = [{'seite': v.get('seite'), 'wert': v['wert'], 'hinweis': 'vorgeschlagen'}] + [o for o in out if o['wert'] != v['wert']]
    return out[:8]


def part_complete(root, token, part_id, path):
    """R09: veroeffentlichter Teil vollstaendig? (Pruefdatei bei Pruefdokumenten, Ergaenzungseintrag bei offenem Datum)"""
    path = Path(path)
    if path.parent.resolve().is_relative_to((Path(root) / '02_Pruefen').resolve()):
        return path.with_suffix(REVIEW_SUFFIX).exists()
    try:
        status = read_xmp(path).get('documentDateStatus')
    except Exception:
        return True
    if status and status != 'DATE_VALID':
        data = base.read_json(Path(root) / 'Programm' / base.SUPPLEMENT_FILE, {}) or {}
        return f'{token}:{part_id[:16]}' in (data.get('eintraege') or {})
    return True


FAULT = os.environ.get('KI_SCAN_FEHLERTEST', '')


def _fault(step):
    """Nur fuer Regressionstests (R09): harter Abbruch zwischen Ablage, Journal und Pruefdatei."""
    if FAULT and FAULT.split(':')[0] == step:
        if FAULT.endswith(':exit'):
            os._exit(9)
        raise RuntimeError('Fehlertest nach Schritt ' + step)


def publish_part(journal, item, kind, src, folder, stem, record=None, decisions=None):
    """R09: Absicht (inkl. Pruefdatei) speichern -> veroeffentlichen -> Journal -> Pruefdatei. Bei Abbruch dazwischen
    erkennt die Wiederaufnahme die Datei ueber die Teilkennung und vervollstaendigt sie aus dem Journal."""
    journal.intent(item['part_id'], kind, folder, stem, record, decisions)
    dest = publish(src, folder, stem)
    try:
        stored_file.check(dest, folder, stem)
    except stored_file.MismatchError as exc:
        if dest.is_file():
            if digest(dest) == digest(src):      # only the copy just written
                base.when_unlocked(dest.unlink)
        elif renamed := next((p.name for p in folder.glob('*.pdf') if digest(p) == digest(src)), ''):
            # Another program renamed it. It is not removed, because that program or the user may still need it.
            raise stored_file.MismatchError(f'{exc}; eine Kopie liegt dort als {renamed}') from exc
        raise
    _fault('nach_ablage')
    journal.published(item['part_id'], dest, kind)
    if record is not None:
        _fault('vor_pruefdatei')
        create_json(dest.with_suffix(REVIEW_SUFFIX), dict(record, file=dest.name, sha256=digest(dest)))
    return dest


def unreadable_status(path):
    """Review status of a file that could not be split into documents."""
    with Path(path).open('rb') as f:
        if b'%PDF-' not in f.read(1024):   # a PDF may start with a few other bytes
            return 'REVIEW_NOT_A_PDF'
    try:
        with pymupdf.open(path) as doc:
            return 'REVIEW_ENCRYPTED' if pdf_update.is_encrypted(doc) else 'REVIEW_DAMAGED'
    except Exception:
        return 'REVIEW_DAMAGED'


def review_unreadable(root, journal, original, token, sha256, status, error=''):
    """Send a file that cannot or must not be split to review as an unchanged copy, so that it never blocks the other scans.

    The file cannot carry a part ID in its metadata. An existing copy (the same file scanned again, or a run that was
    interrupted after publishing) is therefore recognised by its content. Returns False if there was one already, or if
    the user has set it aside since the interruption.
    """
    folder = root / '02_Pruefen'
    part_id = digest_text(f'{sha256}:unreadable')
    size = original.stat().st_size
    if part_id in base.CorrectionJournal(root).set_aside_parts(token):
        return False
    known = next((p for p in folder.glob('*.pdf') if p.stat().st_size == size and digest(p) == sha256), None)
    if known:
        event(token, 'Part completed', part=1, ergaenzt=complete_part(root, journal, token, part_id, known))
        return False
    row = {'status': status, 'reason': UNREADABLE[status], 'error': error, 'part_id': part_id}
    publish_part(journal, {'part_id': part_id}, 'pruefung', original, folder, f'{token}_Dokument-001',
                 review_record(original, row, token, sha256, sha256),
                 history.analysis(f'{token}:{part_id[:16]}', part_id, row, source_sha256=sha256, action='intake',
                                  reason=REASON_CODES[status]))
    event(token, 'Part review', part=1, status=status, grund=REASON_CODES[status], fehler=error)
    return True


PIPE_LOCK_S = 3600  # Verarbeitung wartet hoechstens so lange auf eine laufende Korrektur (R13.1)


def process(src, root, call=None, resume_journal=None):
    """Verarbeitet einen Stapel. resume_journal: Pfad eines unterbrochenen Stapeljournals (F36) - bereits
    veroeffentlichte Teile werden erkannt und nicht doppelt abgelegt."""
    anspruch = []
    try:
        return _bis_ende(_process(src, root, call, resume_journal, anspruch))
    finally:
        _freigeben(anspruch)


def _bis_ende(lauf):
    while True:
        try:
            next(lauf)
        except StopIteration as ende:
            return ende.value


def _freigeben(anspruch):
    for journal in anspruch:          # K23 (F11): Sperre auch bei Fehlern freigeben
        journal.release()


GRUPPE_MAX = 20          # K23 (F12): hoechstens so viele wartende Dateien gemeinsam


class Gruppe:
    """K23 (F12/F14): gemeinsamer Stand mehrerer Dateien - Fortschritt und im Lauf gelernte Schreibweisen."""

    def __init__(self, gesamt):
        self.gesamt, self.datei, self.fertig, self.registry = gesamt, 0, 0, None
        self.aktiv, self.wartet_27b = 0, 0

    def stand(self):
        """K23 (F06): jede Datei zaehlt genau einmal - fertig, in Arbeit, wartet auf 27b oder wartet noch."""
        return {'gesamt': self.gesamt, 'datei': self.datei, 'fertig': self.fertig, 'aktiv': self.aktiv,
                'wartet_27b': self.wartet_27b,
                'wartet': max(0, self.gesamt - self.fertig - self.aktiv - self.wartet_27b)}

    def lernen(self, items):
        for item in items:
            if item.get('ops') and not item.get('todo') and not item.get('gruppe_gelernt'):
                item['gruppe_gelernt'] = True
                try:
                    self.registry.apply(item['ops'])       # nur im Arbeitsspeicher; gespeichert wird je Ablage
                except (names.NamesError, KeyError, ValueError):
                    pass


def process_group(quellen, root, call=None, stop=None):
    """K23 (F12/F14): mehrere wartende Dateien, jede weiterhin mit eigenem Stapeljournal, eigenen Dokumentgrenzen und
    eigenem Status. Erst alle Dateien mit dem 9b (ein Ladevorgang), dann die offenen Punkte mit dem 27b. Dateien ohne
    offenen Punkt werden sofort abgelegt. Bei einem Fehler bleiben die uebrigen Journale offen und fortsetzbar.
    stop(): vor jeder weiteren Datei geprueft; noch nicht abgelegte Dateien bleiben im Eingang.
    Rueckgabe: True, wenn keine Datei unvollstaendig blieb."""
    root = Path(root)
    eigen = call is None
    call = call or shared_model(load_settings(root))
    gruppe = Gruppe(len(quellen))
    wartend, ok, angehalten = [], True, False
    try:
        for nr, src in enumerate(quellen, 1):
            if stop and stop():
                angehalten = True
                break
            gruppe.datei, gruppe.aktiv = nr, 1
            anspruch = []
            lauf = _process(Path(src), root, call, None, anspruch, gruppe)
            try:
                next(lauf)
            except StopIteration as ende:
                _freigeben(anspruch)
                ok = bool(ende.value) and ok
                gruppe.fertig, gruppe.aktiv = gruppe.fertig + 1, 0
            except BaseException:
                _freigeben(anspruch)
                raise
            else:
                wartend.append((nr, lauf, anspruch))
                gruppe.wartet_27b, gruppe.aktiv = len(wartend), 0
        while wartend:
            if stop and stop():
                angehalten = True
                break
            nr, lauf, anspruch = wartend[0]
            gruppe.datei, gruppe.aktiv, gruppe.wartet_27b = nr, 1, len(wartend) - 1
            ok = bool(_bis_ende(lauf)) and ok
            gruppe.fertig, gruppe.aktiv = gruppe.fertig + 1, 0
            _freigeben(anspruch)
            wartend.pop(0)
    finally:
        for _nr, lauf, anspruch in wartend:
            lauf.close()
            if angehalten:     # bewusst beendet: nichts abgelegt, Eingang bleibt; beim naechsten Start neu
                for journal in anspruch:
                    journal.finish('zurueckgestellt')
            _freigeben(anspruch)
        if eigen:
            call.finish()
    return ok


def _process(src, root, call, resume_journal, anspruch, gruppe=None):
    root = Path(root)
    base.assert_writable(root)
    settings = load_settings(root)
    config = runtime_config(root, settings)
    base.ensure_dirs(root, config)
    persistent = names.Registry.load(root / 'Programm' / NAMES_FILE)
    registry = persistent.copy()
    if gruppe is not None:
        gruppe.registry = gruppe.registry or registry
        registry = gruppe.registry
    # K15 (A06/Nachtrag 1-2): Lernzustand - Regeln, Beobachtungen je Dokument-ID, Schattenbetrieb
    memory = learning.Context(root, settings, config) if settings.get('kategorie_wiederverwenden') else None
    saved_once = False
    timer = base.StepTimer()
    started = time.monotonic()
    if resume_journal:
        journal = base.BatchJournal.load(resume_journal)
        journal.claim()                                   # K23 (F11): nie einen Stapel, an dem gerade gearbeitet wird
        anspruch.append(journal)
        besitzer = journal.data['besitzer']
        journal = base.BatchJournal.load(resume_journal)  # nach dem Sperren erneut lesen: Stand kann sich geaendert haben
        journal.data['besitzer'] = besitzer
        anspruch[-1] = journal
        if journal.data.get('status') != 'laufend':
            raise base.Locked('Dieser Stapel ist bereits abgeschlossen oder als geklaert markiert.')
        journal.save()
        token = journal.data['token']
        original = Path(journal.data['original'])
        if not base.gehoert_zu(root, original):
            raise base.FremderPfad('Offener Stapel gehoert zu einer anderen Installation; wird hier nicht fortgesetzt.')
        before = digest(original)
        skip = journal.done_hashes()
        inbox = Path(journal.data.get('eingang') or '')
        if any(x and not base.gehoert_zu(root, x) for x in (journal.data.get('original'), journal.data.get('eingang'), src)):
            raise base.FremderPfad('Offener Stapel gehoert zu einer anderen Installation; wird hier nicht fortgesetzt.')
        # Eingangsdatei wird nach Abschluss nur entfernt, wenn sie bitgleich zum gesicherten Original ist
        src = inbox if journal.data.get('eingang') and inbox.is_file() and digest(inbox) == before else None
        event(token, 'Wiederaufnahme', bereits_veroeffentlicht=len(skip))
    else:
        with base.write_lock(root, PIPE_LOCK_S):  # R13.1
            token = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:10]
            before = digest(src)
            with timer.step('originalsicherung'):
                original = publish(src, root / '03_Originale', token + '_Original')
            if digest(original) != before or digest(src) != before:
                raise RuntimeError('Original verification failed; input retained')
            journal = base.BatchJournal(root, token, original)
            journal.claim()                               # K23 (F11): Sperre vor dem ersten Speichern
            anspruch.append(journal)
            journal.data['eingang'] = str(src)
            journal.save()
            skip = set()
    event(token, 'Original secured', path=original, sha256=before, version=VERSION, strategy=settings['modell_strategie'],
          schalter={k: settings[k] for k in ('ocr_strategie', 'ocr_sprachen', 'ocr_modelle', 'prompt_aufbau', 'feld_eskalation',
                                             'erste_seite_zuerst', 'kategorie_wiederverwenden', 'datum_27b_versuche')})
    own_model = call is None
    call = call or shared_model(settings)
    reporter = Reporter(LOG, root / 'Programm' / STATUS_FILE)
    reporter.gruppe = gruppe

    def messen():
        if isinstance(call, prog.MeteredModel):
            call.reporter = reporter
            call.on_call = lambda rec: event(token, 'KI-Aufruf', **rec)
            call.take_stats()
    messen()
    messwerte = []
    archived = reviewed = duplicates = 0
    try:
        with tempfile.TemporaryDirectory(prefix=token + '-', dir=root / '05_Temp') as tmp:
            work = Path(tmp)
            try:
                unreadable, fehler, split_parts = pdf_check.CHECKER.check(original), '', []
                if not unreadable:
                    with timer.step('split'):
                        split_parts = split(original, work, token, before, settings['leere_seiten_entfernen'])
                    unreadable = '' if split_parts else 'REVIEW_NO_PAGES'
            except (OSError, MemoryError, pymupdf.mupdf.FzErrorSystem) as exc:   # the computer, not the file: stop
                event(token, 'Split failed', reason=error_reason(exc))
                journal.finish('abgebrochen')
                return False
            except Exception as exc:
                split_parts, unreadable, fehler = [], unreadable_status(original), error_reason(exc)
            if unreadable:
                with base.write_lock(root, PIPE_LOCK_S):
                    if review_unreadable(root, journal, original, token, before, unreadable, fehler):
                        reviewed += 1
                        reporter.count('pruefung')
                    else:
                        duplicates += 1
            with base.write_lock(root, PIPE_LOCK_S):  # R13.1: Vervollstaendigung unter der Schreibsperre
                with timer.step('duplikatpruefung'):
                    index = published_index(root)
                if resume_journal:      # the user is done with these, although they are in no folder any more
                    skip |= base.CorrectionJournal(root).set_aside_parts(token)
                for x in split_parts:
                    if x[1] in index and (x[1] not in skip or not part_complete(root, token, x[1], index[x[1]])):
                        notes = complete_part(root, journal, token, x[1], index[x[1]])
                        duplicates += x[1] not in skip
                        skip.add(x[1])
                        event(token, 'Part completed', part=split_parts.index(x) + 1, ergaenzt=notes)
            todo_parts = [x for x in split_parts if x[1] not in skip]
            items = prepare_batch([x[0] for x in todo_parts], work, settings, root, token, reporter, timer, registry, config,
                                  [x[1] for x in todo_parts]) if todo_parts else []
            for item, x in zip(items, todo_parts):
                item['n'] = split_parts.index(x) + 1
                item['seiten_bereich'] = x[2]

            def progress_for(item):
                def progress(**kw):
                    event(token, 'Analysis', part=item['n'], **{k: v for k, v in kw.items() if k in (
                        'phase', 'model', 'window', 'total', 'pages', 'route', 'pages_checked', 'candidates', 'field', 'focused', 'page',
                        # K15 (B05): Entscheidungsweg der Kategorie, nur Codes und Zahlen
                        'weg', 'prioritaet', 'regel_id', 'gegenbeleg', 'sperre', 'kandidaten', 'kandidaten_art', 'ki_aufrufe',
                        'sekunden', 'quelle', 'ergebnis', 'schatten')})
                    reporter.event(**kw)
                return progress
            def to_review(n, item, best):
                row = item['row']
                try:
                    tagged = tag_part(best, work / f'review-{n}.pdf', token, item['part_id'])
                except Exception:
                    tagged = best  # Kennzeichnung ist nie Grund fuer Datenverlust
                row['part_id'] = item['part_id']
                if sender_folders.active(root):
                    decide_filing(row, config)
                review = review_record(tagged, row, token, before, item['part_hash'])
                with timer.step('archivierung'):
                    dest = publish_part(journal, item, 'pruefung', tagged, root / '02_Pruefen', f'{token}_Dokument-{n:03d}', review,
                                        history.analysis(f"{token}:{item['part_id'][:16]}", item['part_id'], row, action='intake',
                                                         source_sha256=before, reason=review['grund_code']))
                if hasattr(reporter, 'count'):
                    reporter.count('pruefung')
                event(token, 'Part review', part=n, status=row['status'], ablauf=row.get('ablauf', ''), grund=REASON_CODES.get(row['status'], ''),
                      analyse_s=item.get('analyse_s', 0), eskalation=row.get('eskalation', []))

            gewartet = False
            for offen in analyse_steps(items, config, call, registry, settings, progress_for, reporter, memory, token):
                if gruppe is not None:          # K23 (F12): erst die uebrigen Dateien der Gruppe durch das 9b
                    gruppe.lernen(items)
                    if isinstance(call, prog.MeteredModel):
                        messwerte.extend(call.take_stats())
                    reporter.phase_wartet()
                    yield offen
                    messen()
                    gewartet = True
            if gruppe is not None:
                gruppe.lernen(items)
            if gewartet:                        # inzwischen abgelegte Dateien der Gruppe als Duplikate erkennen
                with base.write_lock(root, PIPE_LOCK_S):
                    index = published_index(root)
            auto_categories(root, items, settings, token, reporter)
            config = runtime_config(root, settings) if any(it.get('kategorie_neu') for it in items) else config
            questions = [item['row'] for item in items if item['row'].get('status') == 'REVIEW_SENDER']
            with base.write_lock(root, PIPE_LOCK_S):  # R13.1
                if questions:
                    persistent = names.Registry.load(root / 'Programm' / NAMES_FILE)
                    for row in questions:
                        persistent.add_question(row['index']['absender'], row['sender_question'])
                    persistent.save(backup=True)
                    saved_once = True
            profiles = naming.load_profiles(root)
            for item in items:
                with base.write_lock(root, PIPE_LOCK_S):  # R13.1: Ablage, Journal, Register je Teil unter der Schreibsperre
                    n, row, best = item['n'], item['row'], item['best']
                    try:
                        check_document_type(item, config['_document_types'], profiles['lohnabrechnung'])
                        if row['status'] not in core.VALID:
                            raise core.Review('Identity or OCR requires review')
                        with timer.step('dateiname'):
                            folder, stem, fields = destination(root, row, config, settings)
                        dup = index.get(item['part_id'])
                        if dup:
                            duplicates += 1
                            journal.published(item['part_id'], dup, 'duplikat')
                            event(token, 'Part duplicate', part=n)
                            continue
                        twin = None if fields['archiveStatus'] == 'pending' else possible_duplicates.find(
                            best, stem, index.values(), naming.date_value(row['index']),
                            lambda other: read_xmp(other).get('documentdate', ''))
                        if twin:
                            row.update(status='REVIEW_DUPLICATE', duplicate_of=str(twin), reason='Moeglicherweise schon abgelegt: '
                                       + archive_location.short_path(root, twin))
                            raise core.Review('Possible duplicate')
                        output = work / f'indexed-{n}.pdf'
                        info = row.get('dateiname_info') or {}
                        with timer.step('metadaten'):
                            embed(best, output, row['index'], fields, token, before, item['part_hash'], row, item['ocr'],
                                  {'fileNameSubject': stem.split('_', 2)[2], 'fileNameShortened': str(bool(info.get('gekuerzt'))).lower(),
                                   'fileNameProvider': stem.split('_', 2)[1], 'fileNameProviderForm': info.get('absender_art', ''),
                                   'sourcePartId': item['part_id'],
                                   **({'fileNameDate': row['index']['name_date']} if row['index'].get('name_date') else {})})
                    except Exception as exc:
                        if row.get('status') in core.VALID and 'Path budget' in str(exc):
                            # R12: kein verlustbehaftetes Kuerzen - Pruefung mit Grund PFAD_ZU_LANG
                            row['freigabe'] = {'code': 'PFAD_ZU_LANG', 'text': 'Dateiname ohne Informationsverlust zu lang fuer den Pfad'}
                        elif row.get('status') in core.VALID and isinstance(exc, pdf_update.SignatureLockedError):
                            row.update(status='REVIEW_SIGNATURE', reason=str(exc))
                        elif row.get('status') in core.VALID:
                            row['status'] = 'REVIEW_TECHNICAL'
                            row['error'] = error_reason(exc)
                        row.setdefault('status', 'REVIEW')
                        row.setdefault('reason', error_reason(exc))
                        to_review(n, item, best)
                        reviewed += 1
                        continue
                    pending = fields['archiveStatus'] == 'pending'
                    if not pending and sender_folders.active(root):
                        folder = sender_folders.prepare(root, row['index']['absender'], fields['archivePath'])
                    row['part_id'] = item['part_id']
                    review = review_record(output, row, token, before, item['part_hash']) if pending else None
                    try:
                        with timer.step('archivierung'):
                            dest = publish_part(journal, item, 'pruefung' if pending else 'abgelegt', output, folder, stem, review,
                                                history.analysis(f"{token}:{item['part_id'][:16]}", item['part_id'], row, stem.split('_', 2)[1],
                                                                 source_sha256=before, reason=review['grund_code'] if review else '',
                                                                 action='intake'))
                    except stored_file.MismatchError as exc:
                        row.update(status='REVIEW_TECHNICAL', error=error_reason(exc), reason=str(exc))
                        to_review(n, item, best)
                        reviewed += 1
                        continue
                    item['abgelegt'] = not pending
                    if pending:
                        reviewed += 1
                    else:
                        archived += 1
                        index[item['part_id']] = dest
                        if row['index'].get('date_status') != 'DATE_VALID':
                            supplement_add(root, dest, token, item['part_id'], row['index'].get('date_grund') or 'DATUM_OFFEN',
                                           date_hints(item))
                        if item.get('ops'):
                            try:
                                persistent = names.Registry.load(root / 'Programm' / NAMES_FILE)  # aktueller Stand (R08)
                                persistent.apply(item['ops'])
                                persistent.save(backup=not saved_once)
                                saved_once = True
                            except (names.NamesError, OSError) as exc:
                                event(token, 'Names learning skipped', part=n, reason=type(exc).__name__)
                        if memory is not None and row.get('classified'):
                            # Zustand 1: automatische Beobachtung je Dokument-ID - nie Grundlage einer Regel (Nachtrag 1)
                            c = row['classified']
                            try:
                                learning.observe(root, item.get('part_id', ''), row['index']['absender'], row['index']['dokumentart'],
                                                 c['route'], c.get('entity') if config['routes'][c['route']]['entity'] == 'text' else None,
                                                 'automatisch')
                            except (OSError, ValueError) as exc:
                                event(token, 'Beobachtung nicht gespeichert', part=n, reason=type(exc).__name__)
                    info = row.get('dateiname_info') or {}
                    if hasattr(reporter, 'count'):
                        reporter.count('pruefung' if pending else 'abgelegt')
                    # K23 (F15): metadata_verified = Metadaten im PDF zurueckgelesen (technische Schreibpruefung);
                    # fachlich_freigegeben = ohne Rueckfrage abgelegt. Beides ist unabhaengig.
                    event(token, 'Part finished' if not pending else 'Part indexed review', part=n, metadata_verified=True,
                          fachlich_freigegeben=not pending,
                          datum_grund=row['index'].get('date_grund', ''), ablauf=row.get('ablauf', ''),
                          **trace_codes(row),
                          date_status=row['index']['date_status'], date_source=row['index'].get('date_source', ''),
                          model=row.get('model', ''), hindernis=(row.get('freigabe') or {}).get('code', '') if pending else '',
                          analyse_s=item.get('analyse_s', 0), eskalation=row.get('eskalation', []), eskalation_art=row.get('eskalation_art', ''),
                          kategorie_quelle=row.get('category_source', ''), herkunft={k: {'vorschlag': v['vorschlag_modell'],
                                                                                        'bestaetigt': v['bestaetigt_modell']}
                                                                                    for k, v in (row.get('herkunft') or {}).items()},
                          betreff_laenge=info.get('betreff_laenge', 0), betreff_voll=info.get('laenge_voll', 0),
                          gekuerzt=bool(info.get('gekuerzt')), pfadbedingt=bool(info.get('pfadbedingt')),
                          dateiname_laenge=len(dest.name), woerter_entfernt=info.get('woerter_entfernt', 0),
                          ueber_obergrenze=bool(info.get('ueber_obergrenze')), absender_art=info.get('absender_art', ''))
            if isinstance(call, model.Model):
                for m, values in model.summary(messwerte + call.take_stats()).items():
                    event(token, 'KI-Messung', modell=m, **values)
                    reporter.summary(f"KI {m}: {values['aufrufe']} Aufrufe ({values['wiederverwendet']} wiederverwendet), "
                                     f"{values['prompt_token_neu']} Prompt-Token neu in {prog.fmt(values['prompt_s'])}, "
                                     f"Antworten {prog.fmt(values['antwort_s'])}")
            event(token, 'Schrittzeiten', **timer.seconds)
            reporter.summary(f'Stapel fertig: {max(len(items), archived + reviewed)} Dokument(e), {archived} abgelegt, {reviewed} zur Pruefung'
                             + (f', {duplicates} Duplikat(e)' if duplicates else ''))
    finally:
        if own_model:
            call.finish()
    if digest(original) != before or (src is not None and Path(src).exists() and digest(src) != before):
        raise RuntimeError('Input or original changed; retained')
    _fault('vor_abschluss')                           # K23 (F11): alles abgelegt, Journal und Eingang noch offen
    with base.write_lock(root, PIPE_LOCK_S):
        history.record(root, history.of_batch(root, journal.data))
        if src is not None and Path(src).exists():
            base.when_unlocked(Path(src).unlink, src)
        journal.finish()
        _index_nachfuehren(root, journal)
    event(token, 'Complete', seconds=round(time.monotonic() - started, 2))
    return True


def _index_nachfuehren(root, journal):
    """K22 (W22/W24): neu abgelegte Archivdateien sofort in Index und Abgleichbestand (damit ein spaeteres externes
    Fehlen erkannt wird). Ein Fehler hier macht die Ablage nicht ungueltig; er bleibt als 'Indexabgleich ausstehend'."""
    try:
        import ki_scan_archive as arc
        import ki_scan_db as kdb
        neu = [v['ziel'] for v in journal.data['teile'].values()
               if Path(v['ziel']).is_file() and Path(v['ziel']).resolve().is_relative_to(arc.fertig(root).resolve())]
        if neu and kdb.path(root).is_file():
            arc.nachfuehren(root, [], neu)
    except Exception as exc:
        event('steuerung', 'Indexabgleich ausstehend', fehler=type(exc).__name__)


# ---------------------------------------------------------------- Erneute Analyse (AP6.09, R11)
def reanalyse_pending(root, call, out=None, limit=None, stop=None):
    """Bearbeitet Auftraege 'angefordert': gleiche Analyse wie produktiv, aber OHNE Ablage, OHNE Lernen und ohne das
    Dokument zu veraendern. Ergebnis wird im Auftrag gespeichert und erst nach Bestaetigung uebernommen.
    K16 (Neuanalyse): Einzelauftraege vor Neuanalyse-Gruppen; je Aufruf hoechstens `limit` Dokumente, vor jedem
    Dokument `stop()` pruefen (neue Scans haben Vorrang, Beenden). Ein abgebrochenes Dokument bleibt 'angefordert'
    und wird beim naechsten Durchgang neu begonnen (fortsetzbar). Kein Trennen (Einzeldokument), keine automatische
    Kategorie-Anlage. OCR: vorhandenen Text wiederverwenden, sofern ausreichend (Standard) oder neu erkennen."""
    import ki_scan_actions as actions
    root = Path(root)
    pending = sorted(actions.requests(root, ('angefordert',)), key=lambda r: (r.get('art') == 'neuanalyse', r.get('zeit', '')))
    if not pending:
        return 0
    settings0 = load_settings(root)
    config = runtime_config(root, settings0)
    done = 0
    for rec in pending:
        if (limit is not None and done >= limit) or (stop is not None and stop()):
            break
        done += 1
        started = time.monotonic()
        settings = dict(settings0)
        if rec.get('ocr') == 'wiederverwenden':
            settings['ocr_strategie'] = 'nur_bei_schlechter_qualitaet'
        elif rec.get('ocr') == 'neu':
            settings['ocr_strategie'] = 'immer_neu'
        pdf = Path(rec['quelle'])
        token = 'wiederholung-' + rec['id']
        if not base.gehoert_zu(root, pdf) or not pdf.exists() or digest(pdf) != rec['quelle_sha']:
            with base.write_lock(root, PIPE_LOCK_S):
                rec.update(status='quelle_geaendert')
                actions._save_request(root, rec)
            continue
        with base.write_lock(root, PIPE_LOCK_S):
            rec['laeuft_seit'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
            current = base.read_json(root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json", {}) or {}
            if current.get('status') != 'angefordert':
                continue
            actions._save_request(root, rec)
        try:
            registry = names.Registry.load(root / 'Programm' / NAMES_FILE).copy()
            reporter = Reporter(LOG, root / 'Programm' / STATUS_FILE)
            timer = base.StepTimer()
            if isinstance(call, prog.MeteredModel):
                call.reporter = reporter
                call.on_call = lambda r, t=token: event(t, 'KI-Aufruf', **r)
            with tempfile.TemporaryDirectory(prefix='wiederholung-', dir=root / '05_Temp') as tmp:
                copy = Path(tmp) / 'dokument.pdf'
                copy.write_bytes(pdf.read_bytes())
                if status := pdf_check.CHECKER.check(copy):
                    raise PdfLimitError(status)
                items = prepare_batch([copy], Path(tmp), settings, root, token, reporter, timer, registry, config, [rec['id']])
                if rec.get('felder') == ['datum']:
                    analyse_date_only(items, rec, config, call, settings, reporter)
                else:
                    analyse_items(items, config, call, registry, settings, lambda it: reporter.event, reporter, None, token)
                    check_document_type(items[0], config['_document_types'])
            row = items[0]['row']
            a = row.get('index') or {}
            filed_under = (rec.get('alt') or {}).get('absender', '') if rec.get('bereich') == 'archiv' else ''
            if filed_under and names.fold(a.get('absender', '')) == names.fold(filed_under):
                row['sender_confirmed'] = True      # the document is filed under this sender already, so it is not a new one
            auto, rel, stem = proposed(root, row, config, settings)
            c = row.get('classified') or {}
            prop = row.get('category_proposal') or {}
            literal = c.get('entity') or prop.get('fahrzeug_dokument') or ''
            canonical = (c.get('_alias') or {}).get(literal) or (archive.segment(literal) if literal else '') or prop.get('entity', '')
            rec.pop('laeuft_seit', None)
            rec.update(status='ergebnis_bereit', analysiert=dt.datetime.now().astimezone().isoformat(timespec='seconds'),
                       neu={'absender': '' if rec.get('felder') == ['datum'] else a.get('absender', ''),
                            'dokumentart': '' if rec.get('felder') == ['datum'] else a.get('dokumentart', ''),
                            'betreff': '' if rec.get('felder') == ['datum'] else a.get('betreff', ''),
                            'datum': a.get('datum', '0000-00-00'), 'route': c.get('route') or prop.get('route', ''), 'entity': canonical,
                            'fahrzeug_dokument': literal, 'archivpfad': rel, 'dateiname': stem, 'status': row.get('status', ''),
                            'name_date': row['index'].get('name_date', ''),
                            'category_status': sender_category(row, core.config_for(c or None, config))['categoryStatus']
                            if sender_folders.active(root) else '',
                            'automatisch_moeglich': bool(auto),
                            'grund_code': REASON_CODES.get(row.get('status'), '') or (row.get('freigabe') or {}).get('code', ''),
                            'grund': str(row.get('reason') or (row.get('freigabe') or {}).get('text', ''))[:400],
                            'konflikte': [{'feld': h.get('feld', ''), 'seite': h.get('seite') or h.get('page')}
                                          for h in row.get('ocr_field_conflicts') or []][:10]},
                       herkunft=row.get('herkunft') or {}, dauer_s=round(time.monotonic() - started, 1),
                       ocr_quellen=items[0].get('ocr_sources') or [], kategorie_vorschlag=row.get('kategorie_vorschlag') or {})
            with base.write_lock(root, PIPE_LOCK_S):  # R13.1: nur speichern, wenn der Auftrag inzwischen nicht verworfen wurde
                current = base.read_json(root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json", {}) or {}
                if current.get('status') != 'angefordert':
                    continue
                document = history.document_id(read_xmp(pdf))
                if document:
                    rec['history'] = [history.analysis(token, document, row, source_sha256=rec['quelle_sha'], action='reanalysis',
                                                       reason=rec['neu']['grund_code'], path=archive_location.short_path(root, pdf))]
                actions._save_request(root, rec)
                history.store(root, rec.get('history', []))
        except Exception as exc:
            # K22-04: ein gescheitertes Dokument haelt die uebrigen nicht auf; Zustand 'fehlgeschlagen' ohne Inhalte
            with base.write_lock(root, PIPE_LOCK_S):
                current = base.read_json(root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json", {}) or {}
                if current.get('status') == 'angefordert':
                    current.pop('laeuft_seit', None)
                    current.update(status='fehlgeschlagen', fehler=type(exc).__name__)
                    actions._save_request(root, current)
            event(token, 'Erneute Analyse fehlgeschlagen', fehler=type(exc).__name__)
            continue
        finally:
            _laeuft_ende(root, rec)
        event(token, 'Erneute Analyse', status=row.get('status', ''), automatisch_moeglich=bool(auto),
              art=rec.get('art', 'einzeln'), sekunden=rec['dauer_s'], ocr=rec.get('ocr', ''),
              schaetzung_s=rec.get('schaetzung_s'),
              abweichung_s=round(rec['dauer_s'] - rec['schaetzung_s'], 1) if rec.get('schaetzung_s') is not None else None)
        if out:
            out(f"Erneute Analyse {rec['id']}: Ergebnis bereit ({row.get('status', '')})")
    return done


def _laeuft_ende(root, rec):
    """Laeuft-Vermerk entfernen, wenn der Auftrag (z.B. nach Abbruch) noch angefordert ist."""
    import ki_scan_actions as actions
    try:
        with base.write_lock(root, PIPE_LOCK_S):
            current = base.read_json(root / 'Programm' / actions.REQ_DIR / f"{rec['id']}.json", {}) or {}
            if current.get('status') == 'angefordert' and current.pop('laeuft_seit', None):
                actions._save_request(root, current)
    except Exception:
        pass   # der Vermerk verfaellt nach drei Stunden von selbst


# ---------------------------------------------------------------- Bewertung / Vergleichstest (AP8.10, R06)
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
    b = archive_location.folder(root)
    if row.get('status') not in core.VALID:
        return False, '', ''
    cfg = core.config_for(row.get('classified'), config)
    if sender_folders.active(root):
        try:
            _folder, stem, fields = sender_destination(root, row, cfg, settings)
        except (ValueError, KeyError) as exc:
            if not row.get('freigabe'):         # another reason for a review, such as hidden text, stays visible
                note_name_problem(row, exc)
            return False, '', ''
        return fields['archiveStatus'] == 'assigned', fields['archivePath'], stem
    try:
        folder = planned_folder(root, row, cfg)
    except (ValueError, OSError, KeyError):
        reason = folder_reason(root, row, cfg)
        if reason:
            note_folder_problem(row, reason)
        row.setdefault('freigabe', {'code': 'KATEGORIE_OFFEN', 'text': 'Kategorie offen'})
        # K5-02/K5-03: vorgeschlagener, aber noch zu bestaetigender Archivpfad bleibt in der Auswertung sichtbar
        rel = (row.get('category_proposal') or {}).get('pfad', '') if not row.get('classified') else ''
        try:
            return False, rel, naming.stem_for(row['index'], root / '02_Pruefen', settings, root, vehicle=name_vehicle(row, cfg))[0]
        except (ValueError, KeyError):
            return False, '', ''
    rel = folder.relative_to(b).as_posix()
    try:
        return True, rel, naming.stem_for(row['index'], folder, settings, root, vehicle=name_vehicle(row, cfg))[0]
    except (ValueError, KeyError) as exc:
        # R16: Kategorie und Archivordner sind bestimmt; nur der Dateiname passt nicht (R12: kein verlustbehaftetes
        # Kuerzen). Als eigener Grund melden, nicht als offene Kategorie; der bestimmte Archivpfad bleibt sichtbar.
        note_name_problem(row, exc)
        return False, rel, ''


def note_name_problem(row, exc):
    code = 'PFAD_ZU_LANG' if 'Path budget' in str(exc) else 'DATEINAME_FEHLER'
    row['freigabe'] = {'code': code, 'text': 'Dateiname ohne Informationsverlust zu lang fuer den Pfad'
                       if code == 'PFAD_ZU_LANG' else 'Dateiname nicht bildbar'}


def evaluate(root, folder, call, stop=None, out=print, strategy=None, label='bewertung'):
    """Bewertet Einzel-PDFs aus `folder` (Testkopien). Keine PDF-/Archivaenderung, kein Lernen.
    Referenz (R06): erwartet.csv mit vom Auftraggeber am Dokument bestaetigten Werten; optional
    v473_ergebnis.csv als zweite Vergleichsspalte. Archivierungsquote und Erkennungsqualitaet getrennt."""
    root, folder = Path(root), Path(folder)
    settings = load_settings(root)
    if strategy:
        if strategy not in CHOICES['modell_strategie']:
            raise ValueError('Unbekannte Strategie')
        settings['modell_strategie'] = strategy
    config = runtime_config(root, settings)
    registry = names.Registry.load(root / 'Programm' / NAMES_FILE).copy()
    paths = sorted(p for p in folder.glob('*.pdf') if p.is_file())
    befores = {p: digest(p) for p in paths}
    started = time.monotonic()
    timer = base.StepTimer()
    reporter = Reporter(LOG, root / 'Programm' / STATUS_FILE)
    reporter.line(f"{label}: {len(paths)} Dokument(e), Strategie {settings['modell_strategie']}")
    if isinstance(call, prog.MeteredModel):
        call.reporter = reporter
        call.on_call = lambda rec: event(label, 'KI-Aufruf', **rec)
        call.take_stats()
    results, details = [], []
    with tempfile.TemporaryDirectory(prefix='v480-' + label + '-', dir=root / '05_Temp') as tmp:
        items = prepare_batch(paths, Path(tmp), settings, root, label, reporter, timer, registry, config)
        for item, path in zip(items, paths):
            item.update(path=path, name=path.name)
        analyse_items(items, config, call, registry, settings, lambda it: reporter.event, reporter, None, label)
        for item in items:
            path = item['path']
            if digest(path) != befores[path]:
                raise RuntimeError('Evaluation source changed')
            row = item['row']
            a = row.get('index') or {}
            auto, rel, stem = proposed(root, row, config, settings)
            hindernis = row.get('freigabe') or {}
            ident = row.get('identitaet') or {}
            res = dict(datei=path.name, status=row.get('status', ''), modell=row.get('model', ''), automatisch=int(auto),
                       archivpfad=rel, dateiname=stem, **{k: a.get(k, '') for k in FIELDS},
                       datumsquelle=a.get('date_source', ''), grund_code='' if auto else (
                           REASON_CODES.get(row.get('status'), '') if row.get('status') not in core.VALID else '') or hindernis.get('code') or ident.get('code', ''),
                       eskalation=','.join(row.get('eskalation', [])), eskalation_art=row.get('eskalation_art', ''),
                       analyse_s=item.get('analyse_s', 0), ocr_verbessert=sum(s == 'tesseract' for s in item.get('ocr_sources', [])),
                       ocr_abweichungen=len(item.get('ocr_conflicts', [])), ablauf=row.get('ablauf', ''),
                       datum_grund=a.get('date_grund', ''), textebene_rueckfall=len([x for x in item.get('textebene_hinweise', [])
                                                                                    if x.get('hinweis') == 'textebene_rueckfall']))
            details.append({'datei': path.name, 'status': res['status'], 'automatisch': bool(auto), 'herkunft': row.get('herkunft'),
                            'freigabe_hindernis': hindernis or None, 'identitaet': ident or None, 'index': a,
                            'pruefprotokoll': row.get('pruefprotokoll', []), 'ocr_feldkonflikte': row.get('ocr_field_conflicts', [])})
            results.append(res)
            out(f"{res['datei']}: {res['status']} {'AUTO' if auto else 'PRUEFEN ' + res['grund_code']} {stem}")
    seconds = round(time.monotonic() - started, 1)
    stats = model.summary(call.take_stats()) if isinstance(call, model.Model) else {}
    tag = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + settings['modell_strategie']
    report = root / '04_Protokolle' / f'V480-{label}-{tag}.csv'
    columns = ['datei', 'status', 'automatisch', 'grund_code', 'modell', 'dateiname', 'archivpfad', *FIELDS, 'datumsquelle',
               'eskalation', 'eskalation_art', 'analyse_s', 'ocr_verbessert', 'ocr_abweichungen', 'ablauf', 'datum_grund', 'textebene_rueckfall']
    with report.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, columns, delimiter=';', extrasaction='ignore')
        w.writeheader()
        w.writerows(results)
    with report.with_name(report.stem + '-Details.json').open('x', encoding='utf-8') as f:
        json.dump(details, f, ensure_ascii=False, indent=2)
    summary = {'build': base.BUILD, 'strategie': settings['modell_strategie'], 'dokumente': len(results), 'sekunden_gesamt': seconds,
               'einstellungen': {k: settings.get(k) for k in ('prompt_aufbau', 'feld_eskalation', 'erste_seite_zuerst', 'datum_27b_versuche',
                                                             'kategorie_wiederverwenden', 'ocr_strategie', 'ocr_sprachen', 'ocr_modelle')},
               'sekunden_pro_dokument': round(seconds / len(results), 1) if results else 0,
               'automatisch_abgelegt': sum(r['automatisch'] for r in results), 'schrittzeiten': timer.seconds,
               **{'KI_' + m: v for m, v in stats.items()}}
    # K5-05: Anteile je Modell an der KI-Zeit, Zustandsfolgen und verbleibende Pruefgruende (fuer K3/K4/K5-Vergleich)
    ki_total = sum(v.get('gesamt_s', 0) for v in stats.values())
    summary['ki_anteile'] = {m: {'sekunden': v.get('gesamt_s', 0), 'anteil': round(v.get('gesamt_s', 0) / ki_total, 3) if ki_total else None,
                                 'aufrufe': v.get('aufrufe', 0), 'ladezeit_s': v.get('laden_s', 0)} for m, v in stats.items()}
    summary['ablauf'] = dict(Counter(r.get('ablauf', '') for r in results if r.get('ablauf')))
    summary['verbleibende_gruende'] = dict(Counter(r.get('grund_code', '') for r in results if r.get('grund_code')))
    exp = folder / 'erwartet.csv'
    if exp.exists():
        summary['fachlich'] = scoring.compare(report, exp, folder / 'v473_ergebnis.csv', root, out=out)
    elif results:
        template = folder / 'erwartet_vorlage.csv'
        if not template.exists():
            with template.open('x', encoding='utf-8-sig', newline='') as f:
                w = csv.DictWriter(f, ['datei', *FIELDS, 'archivpfad', 'visuell_bestaetigt'], delimiter=';', extrasaction='ignore')
                w.writeheader()
                w.writerows([{**r, 'visuell_bestaetigt': ''} for r in results])
            out(f'Vorlage geschrieben: {template}. Werte am Dokument pruefen, korrigieren, "visuell_bestaetigt" = ja, als erwartet.csv speichern.')
    with report.with_name(report.stem + '-Zusammenfassung.json').open('x', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    out(json.dumps({k: v for k, v in summary.items() if not k.startswith('KI_')}, ensure_ascii=False))
    out(f'Bericht: {report}')
    return report, summary
