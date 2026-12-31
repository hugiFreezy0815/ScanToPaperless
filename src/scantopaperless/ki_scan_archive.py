"""KI-Scan V4.8.0 K15 - Archiv: gemeinsame Aenderungslogik, Index, Sammelkorrektur, Explorer-Abgleich (A04, A05, A07,
A08, A09; Nachtrag 4).

Ein einziger Aenderungsweg fuer Einzelkorrektur, Sammelkorrektur, Ordnerzusammenfuehrung, Dateinamen und Abgleich:
  plan()   - liest den aktuellen Zustand, berechnet Ziel, Name und NUR die betroffenen XMP-/PDF-Felder, weist
             Konflikte, Duplikate und ausgeschlossene PDFs (signiert, geschuetzt, beschaedigt, nicht zuordenbar) aus;
             unveraenderte Dokumente werden ausgeschlossen (Idempotenz).
  apply()  - eine Korrektur-Transaktion (gemeinsame ID, Gruppenruecknahme): erneute Pruefung von Pfad und Hash,
             Sicherung, temporaere PDF, erneutes Oeffnen und Pruefen (Felder, Seitenzahl, sichtbarer Seiteninhalt),
             Veroeffentlichung ohne Ueberschreiben, Quelle entfernen, Ergaenzungsliste und Lernen im selben Vorgang.
Fremde XMP-Namensraeume, Herkunft, urspruengliche Hashwerte, Dokument-ID und OCR-Angaben bleiben erhalten.
03_Originale wird nie beruehrt."""
import datetime as dt
import hashlib
import json
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pymupdf

import archive_location
import archive_routing as archive
import document_types
import name_template
import pdf_fields
import sender_folders
import ki_scan_base as base
import ki_scan_temp as tempjobs
import ki_scan_categories as cats
import ki_scan_db as kdb
import ki_scan_naming as naming
import pdf_update

INDEX_FILE = 'archivindex_v480.json'
SNAPSHOT_FILE = 'archivbestand_v480.json'
ABGLEICH_FILE = 'abgleich_offen_v480.json'
NS = base.NS
RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
X = 'adobe:ns:meta/'
DATE_RE = re.compile(r'(\d{4})-(\d{2})-(\d{2})\Z')
STEM_RE = naming.STEM_RE
TEXT_LIMIT = 20000
FIELD_LABELS = {'absender': 'Aussteller', 'dokumentart': 'Dokumentart', 'datum': 'Datum', 'betreff': 'Betreff',
                'route': 'Kategorie', 'entity': 'Unterordner', 'dateiname': 'Dateiname', 'tags': 'Schlagwoerter',
                'ordner': 'Ordner'}
FAULT = os.environ.get('KI_SCAN_ARCHIV_FEHLERTEST', '')


class ArchiveOpError(ValueError):
    pass


def _fault(step):
    if FAULT and FAULT.split(':')[0] == step:
        if FAULT.endswith(':exit'):
            os._exit(9)
        raise RuntimeError('Fehlertest nach Schritt ' + step)


class PlanOutdated(ArchiveOpError):
    """K18 (P0-01): Der Bestand entspricht nicht mehr der bestaetigten Vorschau - abbrechen, neue Vorschau noetig."""


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def fertig(root):
    return archive_location.folder(root)


def is_temp(path):
    n = Path(path).name
    return n.startswith(('.', '~$')) or n.endswith(('.tmp', '.part', '.crdownload')) or Path(path).suffix.lower() != '.pdf'


def rel_of(root, pdf):
    return Path(pdf).resolve().relative_to(fertig(root).resolve()).as_posix()


# ---------------------------------------------------------------- XMP (gezielt, Fremdes erhalten)
def _namespaces(xml):
    out = []
    try:
        import io
        for _ev, (prefix, uri) in ET.iterparse(io.StringIO(xml), events=('start-ns',)):
            out.append((prefix, uri))
    except ET.ParseError:
        pass
    return out


def xmp_fields(xml):
    if not xml:
        return {}
    try:
        tree = ET.fromstring(xml)
    except ET.ParseError:
        return {}
    p = f'{{{NS}}}'
    return {el.tag[len(p):]: el.text or '' for el in tree.iter() if el.tag.startswith(p)}


def xmp_with_updates(xml, updates):
    """Nur die angegebenen KI-Scan-Felder setzen (None = entfernen). Alle anderen Elemente und Namensraeume bleiben."""
    for prefix, uri in [('x', X), ('rdf', RDF), ('ks', NS), *_namespaces(xml or '')]:
        if prefix:
            try:
                ET.register_namespace(prefix, uri)
            except ValueError:
                pass
    if xml:
        tree = ET.fromstring(xml)
    else:
        tree = ET.Element(f'{{{X}}}xmpmeta')
        ET.SubElement(ET.SubElement(tree, f'{{{RDF}}}RDF'), f'{{{RDF}}}Description', {f'{{{RDF}}}about': ''})
    descs = list(tree.iter(f'{{{RDF}}}Description'))
    desc = next((d for d in descs if any(c.tag.startswith(f'{{{NS}}}') for c in d)), descs[0] if descs else None)
    if desc is None:
        rdf = next(tree.iter(f'{{{RDF}}}RDF'), None) or ET.SubElement(tree, f'{{{RDF}}}RDF')
        desc = ET.SubElement(rdf, f'{{{RDF}}}Description', {f'{{{RDF}}}about': ''})
    for k, v in updates.items():
        el = desc.find(f'{{{NS}}}{k}')
        if v is None:
            if el is not None:
                desc.remove(el)
            continue
        if el is None:
            el = ET.SubElement(desc, f'{{{NS}}}{k}')
        el.text = str(v)
    return ET.tostring(tree, encoding='unicode')


def fingerprint(doc):
    """Sichtbarer Seiteninhalt: Seitengroesse, Drehung und Inhaltsstroeme je Seite."""
    out = []
    for page in doc:
        h = hashlib.sha256(page.read_contents() or b'').hexdigest()
        out.append((tuple(round(x, 2) for x in page.rect), page.rotation, h))
    return out


def write_check(pdf):
    """Vor einem schreibenden Eingriff: None oder Grund (signiert, geschuetzt, beschaedigt, nicht_zuordenbar, gesperrt)."""
    pdf = Path(pdf)
    try:
        with pdf.open('r+b'):
            pass
    except PermissionError:
        return 'gesperrt'
    except OSError:
        return 'nicht_lesbar'
    try:
        with pymupdf.open(pdf) as doc:
            if pdf_update.is_encrypted(doc):
                return 'geschuetzt'
            if getattr(doc, 'is_repaired', False):
                return 'beschaedigt'
            if pdf_update.is_signed(doc) and not pdf_update.allows_updates(doc):
                return 'signiert'
            if not len(doc):
                return 'beschaedigt'
            x = xmp_fields(doc.get_xml_metadata())
    except Exception:
        return 'beschaedigt'
    if not x.get('provider') or not x.get('documentType'):
        return 'nicht_zuordenbar'
    return None


def doc_id(x, sha=''):
    """Stabile Dokument-ID: documentId (falls vorhanden), sonst sourcePartId. Leer = nicht eindeutig zuordenbar."""
    return x.get('documentId') or x.get('sourcePartId') or ''


def write_pdf(src, dest, xmp_updates, meta_updates, check_content=True):
    """Temporaere PDF mit gezielten Aenderungen schreiben, erneut oeffnen und pruefen."""
    with pdf_update.changed_copy(src, dest) as doc:
        count, fp = len(doc), fingerprint(doc)
        xml = xmp_with_updates(doc.get_xml_metadata(), xmp_updates)
        fields = xmp_fields(xml)
        if fields.get('categoryStatus') and any(k in xmp_updates for k in pdf_fields.SHOWN):
            meta_updates = {**meta_updates, **pdf_fields.standard(fields)}
        if meta_updates:
            meta = {k: v for k, v in (doc.metadata or {}).items() if k in {'title', 'author', 'subject', 'keywords', 'creator',
                                                                         'producer', 'creationDate', 'modDate', 'trapped'} and v is not None}
            meta.update(meta_updates)
            doc.set_metadata(meta)
        doc.set_xml_metadata(xml)
    with pymupdf.open(dest) as doc:
        x = xmp_fields(doc.get_xml_metadata())
        if len(doc) != count:
            raise ArchiveOpError('Seitenzahl nach dem Schreiben abweichend')
        if check_content and fingerprint(doc) != fp:
            raise ArchiveOpError('Seiteninhalt nach dem Schreiben abweichend')
        if any((x.get(k) if v is not None else None) != (str(v) if v is not None else None) for k, v in xmp_updates.items()):
            raise ArchiveOpError('XMP-Pruefung nach dem Schreiben fehlgeschlagen')
        if any((doc.metadata or {}).get(k) != v for k, v in (meta_updates or {}).items()):
            raise ArchiveOpError('PDF-Standardfelder nach dem Schreiben abweichend')


PROTECTED = ('originalSHA256', 'originalHashScope', 'sourcePartSHA256', 'sourcePartId', 'documentId', 'providerAsFound',
             'documentTypeAsFound', 'ocrPerformed', 'ocrSources', 'pdfTextSources', 'processingId')


def preserve_origin(src, tmp):
    """Nach einem vollstaendigen XMP-Neuaufbau (scan.embed) fuer ein bereits archiviertes Dokument: fremde
    Namensraeume und Elemente sowie Herkunft (urspruengliche Hashwerte, Dokument-ID, OCR-Angaben, erkannte Werte)
    aus dem Original uebernehmen; nur die neuen KI-Scan-Felder ersetzen. Vorherige Feldherkunft bleibt erhalten."""
    with pymupdf.open(src) as d:
        old_xml = d.get_xml_metadata()
    old = xmp_fields(old_xml)
    with pymupdf.open(tmp) as d:
        new = xmp_fields(d.get_xml_metadata())
        count = len(d)
    updates = {k: v for k, v in new.items() if not (k in PROTECTED and old.get(k))}
    if old.get('fieldProvenance') and new.get('fieldProvenance') != old.get('fieldProvenance'):
        updates['fieldProvenancePrevious'] = old['fieldProvenance']
    xml = xmp_with_updates(old_xml, updates)
    tmp2 = Path(tmp).with_name('herkunft-' + uuid.uuid4().hex + '.pdf')
    try:
        with pdf_update.changed_copy(tmp, tmp2) as d:
            d.set_xml_metadata(xml)
        with pymupdf.open(tmp2) as d:
            x = xmp_fields(d.get_xml_metadata())
            if len(d) != count or any(x.get(k) != str(v) for k, v in updates.items()) or \
                    any(old.get(k) and x.get(k) != old[k] for k in PROTECTED):
                raise ArchiveOpError('XMP-Pruefung nach Herkunftsschutz fehlgeschlagen')
        os.replace(tmp2, tmp)
    finally:
        Path(tmp2).unlink(missing_ok=True)


# ---------------------------------------------------------------- Index (A04, Nachtrag 4.1)
INDEX_KEYS = ('provider', 'documentType', 'subject', 'subjectFull', 'documentdate', 'documentDatePrecision', 'documentDateStatus',
              'archiveRoute', 'category', 'subcategory', 'entity', 'archivePath', 'tags', 'originalSHA256', 'sourcePartId',
              'documentId', 'fileNameProvider', 'fileNameSubject', 'fileNameDate', 'manualCorrection',
              # K16: Herkunft und Version fuer Konsistenzpruefung, Auswahl und Schutz manueller Werte
              'programVersion', 'programBuild', 'processingDate', 'manualFields', 'fieldProvenance', 'categorySource',
              'documentDateSource', 'documentDateDecision', 'ocrSources', 'pdfTextSources', 'archiveStatus', 'categoryStatus')
OPTIONAL_KEYS = {'fileNameDate', 'categoryStatus'}      # stored only for a document that has them


def read_entry(root, pdf):
    pdf = Path(pdf)
    st = pdf.stat()
    entry = {'rel': rel_of(root, pdf), 'groesse': st.st_size, 'mtime': st.st_mtime_ns, 'sha': base.sha256(pdf)}
    try:
        with pymupdf.open(pdf) as doc:
            x = xmp_fields(doc.get_xml_metadata())
            text, chars = '', 0
            for page in doc:
                t = page.get_text()
                chars += len(t.strip())
                if len(text) < TEXT_LIMIT:
                    text += t + '\n'
            entry['seiten'] = len(doc)
            entry['textzeichen'] = chars
    except Exception:
        x, text = {}, ''
        entry['fehler'] = 'nicht_lesbar'
    entry['xmp'] = {k: x.get(k, '') for k in INDEX_KEYS if k not in OPTIONAL_KEYS or k in x}
    entry['id'] = doc_id(x)
    entry['text'] = text[:TEXT_LIMIT]
    return entry


class ArchiveIndex:
    """K16: Archivindex in der lokalen Datenbank (Tabelle dokumente, Volltext dokumente_fts). Zwischenspeicher:
    jederzeit aus dem Archiv neu aufbaubar, nie fachlich ausgewertet. Keine PDF-Inhalte ausser gekuerztem Suchtext."""

    def __init__(self, root, with_text=True):
        self.root = Path(root)
        self.with_text = with_text
        self._entries = None

    @property
    def entries(self):
        if self._entries is None:
            self._entries = kdb.documents(self.root, self.with_text)
        return self._entries

    def refresh(self, progress=None, full=False, leer_erlaubt=False):
        """Neue und geaenderte Dateien lesen (Groesse/Zeitstempel), entfernte austragen. full: alles neu lesen.
        K22 (W20): ein fehlender, nicht lesbarer oder unerwartet leerer Archivordner aendert den Index nicht."""
        folder = fertig(self.root)
        files = [p for p in base.walk_pdfs(folder) if not is_temp(p)]
        _nicht_leer(self.root, folder, files, leer_erlaubt)
        if full and kdb.path(self.root).is_file() and kdb.document_stamps(self.root):
            kdb.backup(self.root, 'vor-indexaufbau')   # K22 (W20): Vorzustand vor einem Neuaufbau sichern
        stamps = {} if full else kdb.document_stamps(self.root)
        seen, changed = set(), []
        for n, pdf in enumerate(sorted(files), 1):
            rel = rel_of(self.root, pdf)
            seen.add(rel)
            try:
                st = pdf.stat()
            except OSError:
                continue
            if stamps.get(rel) == (st.st_size, st.st_mtime_ns):
                continue
            try:
                changed.append(read_entry(self.root, pdf))
            except OSError:
                continue
            if len(changed) >= 50:
                kdb.put_documents(self.root, changed)
                changed = []
            if progress and n % 25 == 0:
                progress(n, len(files))
        removed = [r for r in kdb.document_stamps(self.root) if r not in seen]
        if removed:
            _vermisst(self.root, removed)
        kdb.put_documents(self.root, changed, removed)
        for r in kdb.kv_all(self.root, 'vermisst'):
            if r in seen:
                kdb.kv_set(self.root, 'vermisst', r, kdb.MISSING)
        if full:
            kdb.set_meta(self.root, 'index_voll', kdb.now())
        kdb.set_meta(self.root, 'index_zeit', kdb.now())
        self._entries = None
        return self.entries

    def save(self):
        pass   # K16: jede Aenderung wird sofort in der Datenbank gespeichert

    def update(self, rels_removed=(), pdfs_added=()):
        added = []
        for p in pdfs_added:
            try:
                added.append(read_entry(self.root, p))
            except OSError:
                pass
        kdb.put_documents(self.root, added, list(rels_removed))
        self._entries = None


def search_db(root, cfg=None, registry=None, text='', **filters):
    """Suche ueber die Datenbank: Volltext (FTS5 bzw. Rueckfall) fuer die Textanfrage, danach dieselben Filter wie
    search()."""
    idx = ArchiveIndex(root, with_text=False)
    entries = idx.entries
    hits = kdb.fulltext(root, text) if text else None
    if hits is not None:
        entries = {r: e for r, e in entries.items() if r in hits}
    return search(entries, cfg, registry, **filters)


def canonical_sender(registry, provider):
    if registry is None or not provider:
        return provider or ''
    try:
        name, how, _ = registry.match_sender(provider)
    except Exception:
        return provider
    return name if name and how != 'zweifel' else provider


def main_category(rel, x):
    """The main category: in the metadata if they carry a status, as in sender folders; otherwise the first folder."""
    return x.get('category', '') if x.get('categoryStatus') else Path(rel).parts[0]


def search(entries, cfg=None, registry=None, text='', aussteller='', haupt='', route='', dokumentart='', von='', bis='', tag=''):
    """Suche in Text und Metadaten; Filter Aussteller (inkl. bestaetigter Aliasse), Haupt-/Unterkategorie, Dokumentart,
    Datum, Schlagwort. Alle Dokumente eines Ausstellers ueber alle Ordner."""
    t = naming.fold(text) if text else ''
    want_sender = naming.fold(canonical_sender(registry, aussteller)) if aussteller else ''
    out = []
    for rel, e in entries.items():
        x = e.get('xmp') or {}
        if want_sender and naming.fold(canonical_sender(registry, x.get('provider', ''))) != want_sender:
            continue
        if haupt and main_category(rel, x) != haupt:
            continue
        if route and x.get('archiveRoute') != route and not (cfg and cats.resolve(cfg, x.get('archiveRoute')) == route):
            continue
        if dokumentart and naming.fold(x.get('documentType', '')) != naming.fold(dokumentart):
            continue
        d = x.get('documentdate') or naming.name_date(Path(rel).name)
        if von and d < von or bis and d > bis:
            continue
        if tag and naming.fold(tag) not in [naming.fold(s) for s in (x.get('tags') or '').split(',')]:
            continue
        if t:
            hay = naming.fold(' '.join([rel, *[str(v) for v in x.values()], e.get('text', '')]))
            if not all(w in hay for w in t.split()):
                continue
        out.append(e)
    return sorted(out, key=lambda e: ((e.get('xmp') or {}).get('documentdate') or e['rel'][:10], e['rel']), reverse=True)


def hit_reason(entry, registry=None, text='', aussteller=''):
    """K22-09: warum ein Dokument gefunden wurde. Ein Treffer ueber den Volltext (z.B. Empfaenger im Adressfeld) bedeutet
    nicht, dass dort der Aussteller gemeint ist."""
    x = entry.get('xmp') or {}
    out = []
    if aussteller:
        provider = x.get('provider', '')
        if naming.fold(provider) == naming.fold(aussteller):
            out.append('Aussteller')
        else:
            out.append(f'Aussteller ueber bestaetigte Schreibweise "{provider}"')
    fields = (('Aussteller', x.get('provider', '')), ('Dokumentart', x.get('documentType', '')),
              ('Betreff', f"{x.get('subjectFull') or ''} {x.get('subject') or ''}"), ('Schlagwort', x.get('tags') or ''),
              ('Ordner/Dateiname', entry.get('rel', '')))
    for word in naming.fold(text or '').split():
        where = next((name for name, value in fields if word in naming.fold(str(value))), 'nur Volltext')
        label = f'{where}: {word}'
        if label not in out:
            out.append(label)
    return ', '.join(out)


# ---------------------------------------------------------------- Plan (A05, A07, Nachtrag 4.2)
def _precision(datum):
    m = DATE_RE.match(datum or '')
    if not m:
        raise ArchiveOpError('Datum im Format JJJJ-MM-TT (unbekannte Teile mit 00)')
    y, mo, d = map(int, m.groups())
    if (y, mo, d) == (0, 0, 0):
        return 'unknown'
    if mo == 0 and d == 0:
        return 'year'
    if d == 0:
        return 'month'
    dt.date(y, mo, d)
    return 'day'


def full_date(value):
    """XMP-Datum ('', JJJJ, JJJJ-MM, JJJJ-MM-TT) -> JJJJ-MM-TT mit 00 fuer unbekannte Teile."""
    v = (value or '').strip()
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', v):
        return v
    if re.fullmatch(r'\d{4}-\d{2}', v):
        return v + '-00'
    if re.fullmatch(r'\d{4}', v):
        return v + '-00-00'
    return '0000-00-00'


def expected_name_date(x):
    """The date a file name must start with: the period if the document was named after it, or the document date."""
    return full_date(x.get('fileNameDate') or x.get('documentdate'))


def name_fields(stem, x, period=None):
    """XMP fields for a new file name. `period` is the one this name was built with, if it is not the recorded one.
    A name that no longer starts with the period follows the document date again."""
    date, provider, subject = stem.split('_', 2)
    recorded = x.get('fileNameDate') or None
    period = recorded if period is None else period
    kept = period if period and full_date(date) == full_date(period) else None
    return {'fileNameProvider': provider, 'fileNameSubject': subject, **({'fileNameDate': kept} if kept != recorded else {})}


def current_values(root, pdf, x):
    rel_folder = Path(rel_of(root, pdf)).parent.as_posix()
    return {'absender': x.get('provider', ''), 'dokumentart': x.get('documentType', ''),
            'datum': full_date(x.get('documentdate')) if 'documentdate' in x else naming.name_date(Path(pdf).name),
            'betreff': x.get('subjectFull') or x.get('subject', ''),
            'route': x.get('archiveRoute', ''), 'entity': x.get('entity', ''), 'dateiname': Path(pdf).stem,
            'tags': x.get('tags', ''), 'ordner': rel_folder, 'manuell_felder': x.get('manualFields', ''),
            'manuell_unklar_basis': manual_uncertain_base(x)}


def _folder_for(root, cfg, route, entity, create=False):
    r = cfg['routes'][route]
    current = fertig(root)
    rel = []
    for seg in r['path']:
        part = archive.segment(entity) if seg == '{entity}' else seg
        existing = [p for p in current.iterdir() if p.is_dir() and p.name.casefold() == part.casefold()] if current.is_dir() else []
        if not existing and seg == '{entity}' and r['entity'] == 'provider' and current.is_dir():
            existing = archive.provider_match(part, [p for p in current.iterdir() if p.is_dir() and archive.SEG.fullmatch(p.name)])
        if len(existing) > 1:
            raise ArchiveOpError('Mehrdeutiger Archivordner')
        child = existing[0] if existing else current / part
        if create and not existing:
            child.mkdir(parents=True, exist_ok=True)
            archive.plain_dir(child)
        if create and not child.resolve().is_relative_to(fertig(root).resolve()):
            raise ArchiveOpError('Archivpfad ausserhalb des Archivs')
        rel.append(child.name)
        current = child
    return '/'.join(rel)


def plan(root, rels, changes, cfg, settings, per_type=None, registry=None, move_to=None, refile=None):
    """Vorschau je PDF: alter/neuer Pfad und Name, geaenderte Felder, XMP-Aenderungen, Konflikte, Ausschluesse.
    changes: Felder fuer alle Dokumente; per_type: {Dokumentart: Felder} (getrennte Zielzuordnung je Art; Arten ohne
    Eintrag bleiben unveraendert, wenn per_type angegeben ist).
    K18 move_to: gewaehlter Zielordner (Zusammenfuehren). Er gilt auch dann, wenn das XMP eines Dokuments das Ziel
    bereits nennt, aber die Datei noch woanders liegt.
    refile (only sender folders): file each document again, into this new folder of its sender or, if '', the present one.
    changes may hold `name_date`: the period that a new name starts with, or '' for the document date."""
    items, path_limit = [], name_template.path_limit(root)
    for rel in rels:
        pdf = fertig(root) / rel
        it = {'rel': rel, 'pdf': str(pdf), 'felder': [], 'konflikte': [], 'ausgeschlossen': '', 'unveraendert': False,
              'xmp': {}, 'meta': {}}
        items.append(it)
        if not pdf.is_file():
            it['ausgeschlossen'] = 'fehlt'
            continue
        reason = write_check(pdf)
        try:
            with pymupdf.open(pdf) as doc:
                x = xmp_fields(doc.get_xml_metadata()) if reason not in ('geschuetzt', 'beschaedigt') else {}
        except Exception:
            x = {}
        try:
            digest = base.sha256(pdf)
        except OSError:
            it['ausgeschlossen'] = 'gesperrt'      # K22-04: auch nicht lesbar gesperrte Dateien sauber ausschliessen
            it['alt'] = {}
            continue
        it.update(sha=digest, id=doc_id(x))
        cur = current_values(root, pdf, x) if x else {}
        it['alt'] = cur
        if reason:
            it['ausgeschlossen'] = reason
            continue
        if per_type is not None:
            ch = per_type.get(cur['dokumentart']) or per_type.get(naming.fold(cur['dokumentart']))
            ch = {**(changes or {}), **ch} if ch else {}
        else:
            ch = dict(changes or {})
        new = dict(cur)
        for k, v in ch.items():
            if k in FIELD_LABELS and v is not None and str(v).strip() != '':
                new[k] = pdf_fields.clean(str(v)) if k != 'tags' else pdf_fields.clean_tags(str(v))
        if 'tags' in ch and ch['tags'] == '':
            new['tags'] = ''
        if new['dokumentart'] != cur['dokumentart'] and (types := document_types.load(root)):
            entry = types.match(new['dokumentart'])      # #6: only a type from the list gets into a file name
            if entry is None:
                it['ausgeschlossen'] = 'dokumentart_unbekannt'
                continue
            new['dokumentart'] = entry['name']
        if cur['betreff'] and not new['betreff']:      # as in a review: the new subject was only a path
            new['betreff'] = new['dokumentart']
        given = [k for k, v in ch.items() if k in FIELD_LABELS and str(v or '').strip()]
        if unusable := next((k for k in given if not new[k]), None):
            it['ausgeschlossen'] = 'angabe_unbrauchbar'
            it['grund'] = f'{FIELD_LABELS[unusable]}: enthaelt keinen verwertbaren Text'
            continue
        try:
            prec = _precision(new['datum'])
        except (ArchiveOpError, ValueError):
            it['ausgeschlossen'] = 'datum_ungueltig'
            continue
        # Ziel: Route und Unterordner
        route = new['route']
        target_rel = cur['ordner']
        by_sender = sender_folders.active(root)
        route_changed = move_to is not None or new['route'] != cur['route'] or new['entity'] != cur['entity'] or \
            (not by_sender and new['absender'] != cur['absender'] and route in cfg['routes'] and cfg['routes'][route]['entity'] == 'provider')
        if route_changed:
            rid = cats.resolve(cfg, route)
            if not rid:
                it['ausgeschlossen'] = 'kategorie_ungueltig'
                continue
            mode = cfg['routes'][rid]['entity']
            if mode == 'provider':
                entity = new['entity'] if ch.get('entity') else canonical_sender(registry, new['absender'])
            elif mode == 'text':
                entity = new['entity'] if (ch.get('entity') or cfg['routes'].get(cur['route'], {}).get('entity') == 'text') else ''
                if not entity:
                    it['ausgeschlossen'] = 'fahrzeug_fehlt'
                    continue
            else:
                entity = ''
            try:
                if by_sender:
                    entity = archive.segment(entity) if mode == 'text' else ''
                else:
                    target_rel = move_to if move_to is not None else _folder_for(root, cfg, rid, entity)
            except (archive.ArchiveError, ArchiveOpError, OSError) as exc:
                it['ausgeschlossen'] = 'ziel_ungueltig'
                it['grund'] = str(exc)
                continue
            route = rid
            new['route'], new['entity'] = rid, entity if by_sender else (Path(target_rel).parts[cfg['routes'][rid]['path'].index('{entity}')]
                                                if mode else '')
        old_date = x.get('fileNameDate') or ''
        name_date = ch['name_date'] if 'name_date' in ch else old_date if new['dokumentart'] == cur['dokumentart'] else ''
        front = name_date or new['datum']
        if by_sender and (refile is not None or new['absender'] != cur['absender'] or front[:4] != (old_date or cur['datum'])[:4]):
            try:
                target_rel = sender_folders.target(root, new['absender'], front, refile or '')
            except sender_folders.SenderFolderError as exc:
                it['ausgeschlossen'], it['grund'] = 'ziel_ungueltig', str(exc)
                continue
        # Name
        name_changed = any(new[k] != cur[k] for k in ('absender', 'dokumentart', 'datum', 'betreff'))
        stem = cur['dateiname']
        if ch.get('dateiname') and new['dateiname'] != cur['dateiname']:
            if not STEM_RE.fullmatch(new['dateiname']):
                it['ausgeschlossen'] = 'dateiname_ungueltig'
                continue
            stem = new['dateiname']
        elif name_changed:
            a = {'datum': new['datum'], 'precision': prec, 'absender': new['absender'], 'dokumentart': new['dokumentart'],
                 'betreff': new['betreff'],
                 'name_date': name_date}
            vehicle = (new['entity'], new['entity']) if cfg['routes'].get(route, {}).get('entity') == 'text' and new['entity'] else None
            try:
                stem, _info = naming.stem_for(a, fertig(root) / target_rel, settings, root, vehicle=vehicle)
            except ValueError:
                it['ausgeschlossen'] = 'pfad_zu_lang'
                continue
        new['dateiname'], new['ordner'] = stem, target_rel
        # XMP und PDF-Standardfelder - nur Betroffenes
        xu, mu = {}, {}
        if by_sender:
            if route != cur['route'] or new['entity'] != cur['entity'] or ch.get('route') and x.get('categoryStatus') != 'confirmed':
                xu.update(sender_folders.metadata(cfg, route, new['entity'], True))
            if target_rel != cur['ordner']:
                xu['archivePath'] = target_rel
        elif target_rel != cur['ordner'] or route != cur['route'] or new['entity'] != cur['entity']:
            parts = Path(target_rel).parts
            template = (cfg['routes'].get(route) or {}).get('path') or ()
            xu.update(category=parts[0], subcategory=base.template_subcategory(template, parts), entity=new['entity'],
                      archivePath=target_rel, archiveRoute=route, archiveStatus='assigned')
        if new['absender'] != cur['absender']:
            xu['provider'] = new['absender']
        if new['dokumentart'] != cur['dokumentart']:
            xu['documentType'] = new['dokumentart']
        if new['datum'] != cur['datum']:
            if x.get('documentDateDecision'):
                xu['documentDateDecision'] = None
            xu.update(documentdate=naming.date_value({'datum': new['datum'], 'precision': prec}), documentDatePrecision=prec,
                      documentDateSource='manuell',
                      documentDateStatus=naming.date_status(prec, root),
                      documentDateRole='issue' if prec != 'unknown' else 'uncertain')
        if new['betreff'] != cur['betreff']:
            xu.update(subject=new['betreff'], subjectFull=new['betreff'])
        if new['tags'] != cur['tags']:
            xu['tags'] = new['tags']
        if stem != cur['dateiname']:
            xu.update(name_fields(stem, x, ch.get('name_date')))
        if any(k in xu for k in ('provider', 'documentType', 'subject', 'documentdate')):
            a = {'datum': new['datum'], 'precision': prec, 'absender': new['absender'], 'dokumentart': new['dokumentart'],
                 'betreff': new['betreff']}
            xu['typeOfDocument'] = naming.title(a)
            mu = {'title': naming.title(a), 'author': new['absender'], 'subject': new['betreff'],
                  'keywords': ', '.join([naming.date_value(dict(a)), new['absender'], new['dokumentart']])}
        it.update(neu=new, xmp=xu, meta=mu, ziel_rel=target_rel, ziel_stem=stem,
                  felder=[k for k in FIELD_LABELS if new.get(k) != cur.get(k)])
        if not xu:
            it['unveraendert'] = True
            continue
        target_dir = fertig(root) / target_rel
        same = target_rel == cur['ordner'] and stem == cur['dateiname']
        if not same and target_dir.is_dir():
            if (target_dir / (stem + '.pdf')).exists():
                it['konflikte'].append('kollision')
                n = 2
                while (target_dir / f'{stem}_{n:03d}.pdf').exists():
                    n += 1
                it['ziel_name_vorschau'] = f'{stem}_{n:03d}.pdf'
            twin = next((p for p in sorted(target_dir.glob('*.pdf'))
                         if p.resolve() != pdf.resolve() and base.sha256(p) == it['sha']), None) if target_rel != cur['ordner'] else None
            if twin is not None:
                it['konflikte'].append('duplikat')
                it['ausgeschlossen'] = 'duplikat_im_ziel'
                # K17 (P0): konkrete Zieldatei festhalten - nur sie berechtigt spaeter zum Entfernen der Quelle
                it['duplikat_ziel'] = rel_of(root, twin)
                it['duplikat_ziel_sha'] = base.sha256(twin)
        it.setdefault('ziel_name_vorschau', stem + '.pdf')
        if not same and not it['ausgeschlossen'] and len(str(target_dir / it['ziel_name_vorschau'])) > path_limit:
            it['ausgeschlossen'], it['grund'] = 'pfad_zu_lang', f'Pfad laenger als {path_limit} Zeichen'
    return items


def summary(items):
    return {'gesamt': len(items), 'aenderungen': sum(1 for i in items if not i['ausgeschlossen'] and not i['unveraendert']),
            'unveraendert': sum(1 for i in items if i['unveraendert']),
            'ausgeschlossen': sum(1 for i in items if i['ausgeschlossen']),
            'konflikte': sum(1 for i in items if i['konflikte'] and not i['ausgeschlossen']),
            'verschoben': sum(1 for i in items if not i['ausgeschlossen'] and not i['unveraendert'] and i['ziel_rel'] != i['alt']['ordner'])}


# ---------------------------------------------------------------- Ausfuehren (A07, A09)
def _supplement_key_for(root, pdf_path):
    data = base.read_json(Path(root) / 'Programm' / base.SUPPLEMENT_FILE, {}) or {}
    for k, v in (data.get('eintraege') or {}).items():
        if isinstance(v, dict) and v.get('pfad') and Path(v['pfad']) == Path(pdf_path):
            return k
    return None


def apply(root, items, kind, description, learn=None, check_content=True, timeout=None, precheck=None, verify=None):
    """Alle geplanten Aenderungen als EINE Transaktion (gemeinsame ID, Gruppenruecknahme). Vorab werden Pfad und Hash
    jedes Dokuments erneut geprueft; bei Abweichung wird nichts geschrieben. learn(tx, results) fuer Regeln/
    Beobachtungen im selben Vorgang. Rueckgabe (Ergebnisliste, Korrektur-ID); ohne Aenderung ([], None).
    K18: precheck() laeuft unter der Schreibsperre vor dem ersten Schreibschritt, verify(results) nach dem letzten und
    vor dem Abschluss - eine Ausnahme dort setzt die ganze Transaktion zurueck."""
    todo = [i for i in items if not i['ausgeschlossen'] and not i['unveraendert']]
    dups = [i for i in items if i.get('ausgeschlossen') == 'duplikat_im_ziel' and i.get('duplikat_entfernen')]
    if not todo and not dups:
        return [], None
    base.assert_writable(root)
    root = Path(root)
    results, tmp_files, twins = [], [], {}
    try:
        with base.CorrectionJournal(root).transaction(kind, description, timeout=timeout, gruppe=len(todo) + len(dups)) as tx:
            for it in todo:   # Zustand erneut pruefen, bevor irgendetwas geschrieben wird
                p = Path(it['pdf'])
                if not p.is_file() or base.sha256(p) != it['sha']:
                    raise PlanOutdated(f"Dokument seit der Vorschau veraendert oder verschoben: {it['rel']}")
                if write_check(p):
                    raise ArchiveOpError(f"Dokument nicht beschreibbar ({write_check(p)}): {it['rel']}")
            for it in dups:   # K17 (P0): Quelle UND konkrete Zieldatei jedes Duplikats vor jedem Schreibschritt pruefen
                check_duplicate(root, it)
            if precheck:
                precheck()
            # K22 (W21): erst alle Quellen (und betroffene Zieldateien) sichern, dann aendern
            tx.absichern([it['pdf'] for it in todo + dups] + [str(fertig(root) / it['duplikat_ziel']) for it in dups
                                                              if it.get('duplikat_xmp')])
            stamp = now()
            for n, it in enumerate(todo, 1):
                src = Path(it['pdf'])
                tx.keep_file(src)
                tmp = root / '05_Temp' / ('archiv-' + uuid.uuid4().hex + '.pdf')
                tmp.parent.mkdir(exist_ok=True)
                tmp_files.append(tmp)
                write_pdf(src, tmp, {**it['xmp'], 'manualCorrection': tx.id, 'correctionDate': stamp,
                                     **manual_fields_update(it)}, it['meta'], check_content)
                if not sender_folders.active(root):
                    folder = _ensure_folder(root, it['ziel_rel'])
                elif it['ziel_rel'] == it['alt']['ordner']:
                    folder = src.parent
                else:
                    folder = sender_folders.prepare(root, it['neu']['absender'], it['ziel_rel'], tx)
                if folder.resolve() == src.parent.resolve() and it['ziel_stem'] == src.stem:
                    tx.replace(tmp, src)
                    dest = src
                else:
                    import ki_scan as scan   # zur Laufzeit (Tests ersetzen scan.publish)
                    dest = tx.publish(lambda f, st, t=tmp: scan.publish(t, f, st), folder, it['ziel_stem'])
                    _fault('veroeffentlicht')
                    tx.remove(src)
                key = _supplement_key_for(root, src)
                if key and dest != src:
                    tx.json_set(root / 'Programm' / base.SUPPLEMENT_FILE, ['eintraege', key, 'pfad'], str(dest))
                results.append({'rel_alt': it['rel'], 'pfad': str(dest), 'rel': rel_of(root, dest), 'id': it.get('id', ''),
                                'alt': it['alt'], 'neu': it['neu']})
                _fault(f'dokument{n}')
            for it in dups:   # Zusammenfuehrung: im Ziel identisch vorhandene Datei nicht doppelt ablegen
                src = Path(it['pdf'])
                tx.keep_file(src)
                entry, rel = dict(it), it['duplikat_ziel']
                if it.get('duplikat_xmp'):   # K18 (P0-02): verbleibende Zieldatei an ihre Ablage anpassen (einmal je Datei)
                    if rel not in twins:
                        twins[rel] = _update_twin(root, tx, it, stamp, tmp_files, check_content)
                    entry['duplikat_ziel_sha_neu'] = twins[rel]
                check_duplicate(root, entry)   # K17 (P0): unmittelbar vor dem Entfernen erneut - sonst Transaktion zurueck
                tx.remove(src)
                key = _supplement_key_for(root, src)
                if key:
                    tx.json_set(root / 'Programm' / base.SUPPLEMENT_FILE, ['eintraege', key, 'pfad'], str(fertig(root) / rel))
                results.append({'rel_alt': it['rel'], 'pfad': '', 'rel': '', 'id': it.get('id', ''), 'alt': it['alt'],
                                'neu': it['alt'], 'duplikat': True, 'duplikat_ziel': rel,
                                'duplikat_ziel_sha': entry.get('duplikat_ziel_sha_neu') or it['duplikat_ziel_sha'],
                                'duplikat_xmp': sorted(it.get('duplikat_xmp') or {})})
            if verify:
                verify(results)
            if kind != 'neuanalyse_uebernommen':
                _jobs_nachfuehren(root, tx, results)
            if learn:
                learn(tx, results)
            corr = tx.id
    finally:
        for t in tmp_files:
            t.unlink(missing_ok=True)
    added = [Path(r['pfad']) for r in results if r['pfad']] + [fertig(root) / rel for rel in twins]
    if not nachfuehren(root, [r['rel_alt'] for r in results], added):
        for r in results:
            r['index_ausstehend'] = True
    return results, corr


def _jobs_nachfuehren(root, tx, results):
    """K22-04: Nach einer direkten Archivkorrektur offene Auftraege desselben Dokuments nicht auf alten Stand anwenden.
    Noch nicht analysierte Auftraege folgen dem Dokument; vorhandene Vorschlaege gelten als veraltet (ruecknehmbar)."""
    folder = root / 'Programm' / 'Wiederholungen'
    if not folder.is_dir():
        return
    neu = {os.path.normcase(str(fertig(root) / r['rel_alt'])): r for r in results}
    for path in sorted(folder.glob('*.json')):
        rec = base.read_json(path)
        if not isinstance(rec, dict) or rec.get('status') not in ('angefordert', 'pausiert', 'ergebnis_bereit'):
            continue
        res = neu.get(os.path.normcase(str(rec.get('quelle', ''))))
        if res is None:
            continue
        if rec['status'] == 'ergebnis_bereit' or not res.get('pfad'):
            entry = dict(rec, status='quelle_geaendert', korrigiert_durch=tx.id, beendet=now())
        else:
            entry = dict(rec, quelle=res['pfad'], quelle_sha=base.sha256(res['pfad']), korrigiert_durch=tx.id)
            if 'rel' in rec:
                entry['rel'] = res['rel']
        tx.json_file(path, lambda p=path, e=entry: base.atomic_json(p, e))


# ---------------------------------------------------------------- Indexabgleich (K22-03, F09)
INDEX_PENDING = 'index_ausstehend.json'


def index_pending(root):
    """Pfade, deren Index-/Volltexteintrag noch nicht nachweislich mit der Datei uebereinstimmt."""
    d = base.read_json(Path(root) / 'Programm' / INDEX_PENDING, {}) or {}
    return dict(d.get('eintraege') or {})


def _save_pending(root, entries):
    p = Path(root) / 'Programm' / INDEX_PENDING
    if entries:
        base.atomic_json(p, {'version': 1, 'eintraege': entries})
    elif p.exists():
        p.unlink()


def _index_abweichung(root, rels):
    """Nach dem Abgleich pruefen: jede vorhandene Datei mit passendem Hash im Index, jede entfernte ohne Eintrag."""
    entries = ArchiveIndex(root, with_text=False).entries
    falsch = []
    for rel in rels:
        p = fertig(root) / rel
        e = entries.get(rel)
        if p.is_file():
            if not e or e.get('sha') != base.sha256(p):
                falsch.append(rel)
        elif e:
            falsch.append(rel)
    return falsch


def _fault_index():
    """Nur fuer Regressionstests (W06): Fehler beim Indexabgleich."""
    if os.environ.get('KI_SCAN_INDEXTEST') == '1':
        raise OSError('Fehlertest Index')


def nachfuehren(root, removed_rels, added_pdfs):
    """Explorer-Bestand und Index nach einer Aenderung nachfuehren und verifizieren. Bei Fehler wird der Pfad dauerhaft als
    'Indexabgleich ausstehend' vermerkt (sichtbar, wird wiederholt). Rueckgabe: True = nachweislich abgeglichen."""
    rels = sorted({r for r in removed_rels if r} | {rel_of(root, p) for p in added_pdfs})
    fehler = ''
    try:
        _fault_index()
        note_own_changes(root, removed_rels, added_pdfs)
        ArchiveIndex(root).update(removed_rels, added_pdfs)
        for r in rels:   # eigene Aenderung: kein 'vermisst'
            kdb.kv_set(root, 'vermisst', r, kdb.MISSING)
        falsch = _index_abweichung(root, rels)
    except Exception as exc:
        fehler, falsch = type(exc).__name__, rels
    pending = index_pending(root)
    for rel in rels:
        if rel in falsch:
            pending[rel] = {'zeit': now(), 'grund': fehler or 'abweichung_nach_abgleich'}
        else:
            pending.pop(rel, None)
    _save_pending(root, pending)
    return not falsch


def index_retry(root):
    """Ausstehende Abgleiche wiederholen. Rueckgabe: weiterhin offene Pfade."""
    pending = index_pending(root)
    if not pending:
        return []
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):
        rels = sorted(index_pending(root))
        nachfuehren(root, [r for r in rels if not (fertig(root) / r).is_file()],
                    [fertig(root) / r for r in rels if (fertig(root) / r).is_file()])
    return sorted(index_pending(root))


MANUAL_MAP = {'absender': 'absender', 'dokumentart': 'dokumentart', 'datum': 'datum', 'betreff': 'betreff',
              'route': 'kategorie', 'entity': 'kategorie'}   # abgeleitete Felder (Dateiname, Ordner) zaehlen nicht


MANUAL_KNOWN = ('absender', 'dokumentart', 'datum', 'betreff', 'kategorie')
MANUAL_MARKS = ('unklar', 'keine')


def manual_uncertain_base(x):
    """K17: Ist bei diesem Dokument eine fruehere manuelle Korrektur nicht eindeutig erkennbar? Ja, wenn es keine
    Feldangabe manualFields traegt und (a) bereits korrigiert wurde (manualCorrection, z.B. K14/K15) oder (b) keine
    Herkunftsangabe je Feld hat (aeltere Versionen)."""
    if x.get('manualFields'):
        return 'unklar' in x['manualFields'].split(',')
    return bool(x.get('manualCorrection')) or not x.get('fieldProvenance')


def manual_uncertainty(x):
    """Gruende, warum manuelle Korrekturen nicht eindeutig erkennbar sind (leer = eindeutig)."""
    mf = [f for f in (x.get('manualFields') or '').split(',') if f]
    if mf:
        return ['aeltere_korrektur_ohne_feldangabe'] if 'unklar' in mf else []
    out = []
    if x.get('manualCorrection'):
        out.append('korrektur_ohne_feldangabe')
    if not x.get('fieldProvenance'):
        out.append('ohne_herkunftsangabe')
    return out


def merge_manual(old_fields, uncertain_base, new_fields):
    """manualFields nach einer Aenderung: bisherige + neu bestaetigte Felder. War die Herkunft bisher unklar, bleibt
    die Marke 'unklar' erhalten (fruehere Korrekturen bleiben als moeglich manuell erkennbar); ohne Felder 'keine'."""
    old = {f for f in (old_fields or '').split(',') if f}
    if not old and uncertain_base:
        old.add('unklar')
    fields = (old | set(new_fields)) - {'keine'}
    return ','.join(sorted(fields)) if fields else 'keine'


def manual_fields_update(it):
    """K16/K17: Felder, die der Benutzer bestaetigt oder geaendert hat, im XMP 'manualFields' vermerken (Schutz bei einer
    spaeteren Neuanalyse). Abgeleitete Felder (Dateiname, Ordner) zaehlen nicht; reine Abgleichs-Nachfuehrung des Ordners
    zaehlt als Kategorie-Entscheidung des Benutzers. K17: wird bei jeder Aenderung geschrieben (auch ohne fachliche
    Felder), damit kuenftig eindeutig erkennbar ist, ob manuell korrigiert wurde."""
    fields = {MANUAL_MAP[f] for f in it.get('felder', []) if f in MANUAL_MAP}
    alt = it.get('alt') or {}
    route, confirmed = (it.get('xmp', {}).get(k) for k in ('archiveRoute', 'categoryStatus'))
    if route and (route != alt.get('route') or confirmed):      # K22-05: nur eine geaenderte oder bestaetigte Kategorie
        fields.add('kategorie')
    fields |= {f for f in it.get('bestaetigt', ()) if f in MANUAL_KNOWN}
    return {'manualFields': merge_manual(alt.get('manuell_felder', ''), alt.get('manuell_unklar_basis', True), fields)}


def check_duplicate(root, it):
    """K17 (P0): Eine als Duplikat eingestufte Quelldatei darf nur entfernt werden, wenn
    - die Quelle unveraendert am geplanten Ort liegt (Pfad, SHA-256),
    - die bei der Planung festgehaltene Zieldatei weiterhin existiert, eine Datei ist, im geplanten Zielordner innerhalb
      von 01_Fertig liegt und denselben SHA-256 hat wie die Quelle.
    K18: nach der XMP-Korrektur der Zieldatei gilt deren neuer SHA-256 ('duplikat_ziel_sha_neu').
    Sonst PlanOutdated: die gesamte Transaktion wird abgebrochen bzw. zurueckgestellt, die Quelle bleibt."""
    src = Path(it['pdf'])
    if not src.is_file() or base.sha256(src) != it.get('sha'):
        raise PlanOutdated(f"Duplikat-Quelle seit der Vorschau veraendert oder verschoben: {it['rel']}")
    rel = it.get('duplikat_ziel')
    if not rel or not it.get('duplikat_ziel_sha'):
        raise PlanOutdated(f"Duplikat ohne festgehaltene Zieldatei - Quelle wird nicht entfernt: {it['rel']}")
    anchor = fertig(root).resolve()
    target = fertig(root) / rel
    if not target.is_file() or target.is_symlink():
        raise PlanOutdated(f"Zieldatei des Duplikats fehlt oder wurde verschoben: {rel}")
    resolved = target.resolve()
    if not resolved.is_relative_to(anchor) or resolved == src.resolve():
        raise PlanOutdated(f"Zieldatei des Duplikats ausserhalb des Archivs oder identisch mit der Quelle: {rel}")
    if it.get('ziel_rel') and Path(rel).parent.as_posix() != it['ziel_rel']:
        raise PlanOutdated(f"Zieldatei des Duplikats liegt nicht im geplanten Zielordner: {rel}")
    expected = it.get('duplikat_ziel_sha_neu')
    digest = base.sha256(target)
    if it['duplikat_ziel_sha'] != it['sha'] or digest != (expected or it['sha']):
        raise PlanOutdated(f"Zieldatei des Duplikats inhaltlich veraendert: {rel}")


def _update_twin(root, tx, it, stamp, tmp_files, check_content):
    """K18 (P0-02): Kategorie, Unterkategorie, Entity, Archivpfad und Route der verbleibenden Zieldatei an die
    tatsaechliche Ablage anpassen. Vorher-Sicherung ueber das Journal (Ruecknahme stellt sie bytegleich her);
    Seiteninhalt, Dateiname und alle uebrigen Angaben bleiben. Rueckgabe: neuer SHA-256."""
    path = fertig(root) / it['duplikat_ziel']
    if not path.is_file() or base.sha256(path) != it['duplikat_ziel_sha']:
        raise PlanOutdated(f"Zieldatei des Duplikats seit der Vorschau veraendert oder verschoben: {it['duplikat_ziel']}")
    tx.keep_file(path)
    tmp = root / '05_Temp' / ('archiv-' + uuid.uuid4().hex + '.pdf')
    tmp.parent.mkdir(exist_ok=True)
    tmp_files.append(tmp)
    old = it['duplikat_alt']
    write_pdf(path, tmp, {**it['duplikat_xmp'], 'manualCorrection': tx.id, 'correctionDate': stamp,
                          'manualFields': merge_manual(old['manuell_felder'], old['manuell_unklar_basis'], ('kategorie',))},
              {}, check_content)
    digest = base.sha256(tmp)
    tx.replace(tmp, path)
    _fault('zwilling')
    return digest


def _ensure_folder(root, rel):
    """Zielordner aus dem geprueften Plan anlegen (jede Stufe gueltig, innerhalb von 01_Fertig)."""
    current = fertig(root)
    anchor = current.resolve()
    for part in Path(rel).parts:
        if not archive.SEG.fullmatch(part) or part.upper() in archive.RESERVED:
            raise ArchiveOpError('Ungueltiger Ordnername im Ziel')
        current = current / part
        if not current.exists():
            current.mkdir()
        archive.plain_dir(current)
        if not current.resolve().is_relative_to(anchor):
            raise ArchiveOpError('Archivpfad ausserhalb des Archivs')
    return current


# ---------------------------------------------------------------- Ordner zusammenfuehren (gemeinsamer Weg)
IGNORED_FILES = ('thumbs.db', 'desktop.ini')   # vom Betriebssystem gepflegt, kein Bestand
LOCATION_KEYS = ('category', 'subcategory', 'entity', 'archivePath', 'archiveRoute')   # muessen zur Ablage passen


def folder_state(root, rel):
    """K18 (P0-01): Bestand eines Archivordners {Name: SHA-256 bzw. 'ordner'} - Grundlage der verbindlichen Vorschau."""
    folder = fertig(root) / rel
    if not folder.is_dir():
        return None
    state = {}
    for p in folder.iterdir():
        name = p.name
        if p.suffix.lower() != '.pdf' and (name.startswith(('.', '~$')) or name.casefold() in IGNORED_FILES):
            continue
        state[name] = base.sha256(p) if p.is_file() else 'ordner'
    return state


class MergePlan(list):
    """Die Vorschau eines Zusammenfuehrens: die geplanten Elemente und der dabei festgestellte Stand (Quelle, Ziel,
    Kategorie). Ausgefuehrt wird genau dieses Objekt; es wird nie neu geplant."""

    def __init__(self, items, source_rel, target_rel, route, rule, stand):
        super().__init__(items)
        self.source_rel, self.target_rel, self.route, self.rule, self.stand = source_rel, target_rel, route, rule, stand


def location_fields(cfg, folder, route):
    """XMP-Kategorieangaben, die zur tatsaechlichen Ablage in diesem Ordner gehoeren."""
    path = cfg['routes'][route]['path']
    entity = Path(folder).parts[path.index('{entity}')] if '{entity}' in path else ''
    return category_fields(folder, route, entity, path)


def _category_rule(cfg, route):
    """Stand der Zielkategorie: Pfadregel und ob sie aktiv ist."""
    return json.dumps([cfg['routes'].get(route), route in cats.active_routes(cfg)], sort_keys=True)


def _reserve_names(root, target_rel, items):
    """Exakte Zielnamen in der Reihenfolge der Ausfuehrung bestimmen (Nummer bei belegtem Namen, auch untereinander)."""
    taken = {p.name.casefold() for p in (fertig(root) / target_rel).iterdir()}
    for it in items:
        if it['ausgeschlossen'] or it['unveraendert']:
            continue
        name, n = it['ziel_stem'] + '.pdf', 1
        while name.casefold() in taken:
            n += 1
            name = f"{it['ziel_stem']}_{n:03d}.pdf"
        taken.add(name.casefold())
        it['ziel_name_vorschau'] = name
        if n > 1 and 'kollision' not in it['konflikte']:
            it['konflikte'].append('kollision')


def merge_plan(root, source_rel, target_rel, cfg, settings, registry=None, allow_other_sender=False):
    """Alle PDFs eines Ordners in einen anderen Ordner - ueber plan(): XMP (Kategorie, Unterordner, Pfad) wird
    nachgefuehrt. Zielordner muss eindeutig einer Route entsprechen; verschiedene Aussteller werden ausgewiesen."""
    if sender_folders.active(root):
        raise ArchiveOpError('Bei Ordnern je Aussteller nicht moeglich: die Dokumente markieren und den Aussteller korrigieren')
    route, entity = cats.route_for_folder(cfg, target_rel)
    if not route:
        raise ArchiveOpError('Zielordner entspricht keiner eindeutigen Kategorie (' + entity + '); zur Pruefung')
    src = fertig(root) / source_rel
    if not src.is_dir() or src.resolve() == (fertig(root) / target_rel).resolve():
        raise ArchiveOpError('Ungueltiger Quellordner')
    # Stand VOR der Planung festhalten: jede spaetere Abweichung faellt beim Ausfuehren auf
    stand = {'quelle': folder_state(root, source_rel), 'ziel': folder_state(root, target_rel)}
    if [p for p in src.iterdir() if p.suffix.lower() != '.pdf' and not p.name.startswith('.')]:
        raise ArchiveOpError('Quellordner enthaelt weitere Dateien oder Unterordner; bitte zuerst pruefen')
    rels = [rel_of(root, p) for p in sorted(src.iterdir()) if p.suffix.lower() == '.pdf' and p.is_file()]
    items = plan(root, rels, {'route': route, 'entity': entity}, cfg, settings, registry=registry, move_to=target_rel)
    if cfg['routes'][route]['entity'] == 'provider':
        target_sender = naming.fold(entity)
        for it in items:
            if it['ausgeschlossen']:
                continue
            sender = naming.fold(archive.segment(canonical_sender(registry, it['alt'].get('absender', '')) or 'x'))
            if sender != target_sender and not archive.provider_match(it['alt'].get('absender', ''), [fertig(root) / target_rel]):
                it['konflikte'].append('anderer_aussteller')
                if not allow_other_sender:
                    it['ausgeschlossen'] = 'anderer_aussteller'
    _reserve_names(root, target_rel, items)
    want = location_fields(cfg, target_rel, route)
    for it in items:
        if it.get('ausgeschlossen') != 'duplikat_im_ziel':
            continue
        it['duplikat_entfernen'] = True
        twin = fertig(root) / it['duplikat_ziel']
        with pymupdf.open(twin) as doc:
            x = xmp_fields(doc.get_xml_metadata())
        if all(x.get(k, '') == want[k] for k in LOCATION_KEYS):
            continue   # Zieldatei passt bereits zur Ablage: bytegleich lassen
        diff = {k: v for k, v in want.items() if x.get(k, '') != v}
        reason = write_check(twin)
        if reason:   # Zieldatei nicht korrigierbar: Quelle bleibt, der Vorgang ist gesperrt
            it['ausgeschlossen'], it['grund'] = 'duplikat_ziel_nicht_beschreibbar', reason
            del it['duplikat_entfernen']
            continue
        it['duplikat_xmp'] = diff
        it['duplikat_alt'] = {'manuell_felder': x.get('manualFields', ''), 'manuell_unklar_basis': manual_uncertain_base(x)}
    return MergePlan(items, source_rel, target_rel, route, _category_rule(cfg, route), stand)


def _state_changes(before, now_):
    if before is None or now_ is None:
        return ['Ordner fehlt']
    return ([f'neu: {n}' for n in sorted(set(now_) - set(before))]
            + [f'fehlt: {n}' for n in sorted(set(before) - set(now_))]
            + [f'geaendert: {n}' for n in sorted(set(before) & set(now_)) if before[n] != now_[n]])


def _check_unchanged(root, source_rel, target_rel, items):
    """K18 (P0-01): Quell- und Zielbestand sowie Zielkategorie muessen der bestaetigten Vorschau entsprechen."""
    if not isinstance(items, MergePlan) or (items.source_rel, items.target_rel) != (source_rel, target_rel):
        raise PlanOutdated('Keine zu diesen Ordnern gehoerende Vorschau (Bestand nicht festgehalten)')
    diffs = []
    for key, rel, label in (('quelle', source_rel, 'Quelle'), ('ziel', target_rel, 'Ziel')):
        diffs += [f'{label} {d}' for d in _state_changes(items.stand[key], folder_state(root, rel))]
    cfg = cats.load_config(root, base.load_settings(root))
    if cats.route_for_folder(cfg, target_rel)[0] != items.route or _category_rule(cfg, items.route) != items.rule:
        diffs.append('Zielkategorie geaendert')
    if diffs:
        raise PlanOutdated('Bestand seit der Vorschau geaendert: ' + '; '.join(diffs[:8])
                           + (f' (und {len(diffs) - 8} weitere)' if len(diffs) > 8 else ''))


def _verify_merge(root, items, results):
    """K18: Abschliessende Konsistenzpruefung VOR dem Abschluss der Transaktion (Abweichung -> alles zurueck):
    Ordnerbestand genau wie bestaetigt, XMP jeder betroffenen Datei passend zur Ablage, Datenbankindex synchron."""
    cfg = cats.load_config(root, base.load_settings(root))
    moved = [r for r in results if not r.get('duplikat')]
    planned = {it['rel']: it for it in items}
    source, target = dict(items.stand['quelle']), dict(items.stand['ziel'])
    for r in results:
        source.pop(Path(r['rel_alt']).name, None)
    affected = {}
    for r in moved:
        if Path(r['rel']).name != planned[r['rel_alt']]['ziel_name_vorschau']:
            raise PlanOutdated('Zielname weicht von der Vorschau ab: ' + r['rel'])
        affected[r['rel']] = target[Path(r['rel']).name] = base.sha256(fertig(root) / r['rel'])
    for r in results:
        if r.get('duplikat'):
            affected[r['duplikat_ziel']] = target[Path(r['duplikat_ziel']).name] = r['duplikat_ziel_sha']
    diffs = ([f'Quelle {d}' for d in _state_changes(source, folder_state(root, items.source_rel))]
             + [f'Ziel {d}' for d in _state_changes(target, folder_state(root, items.target_rel))])
    if diffs:
        raise PlanOutdated('Bestand waehrend des Vorgangs geaendert: ' + '; '.join(diffs[:8]))
    want = location_fields(cfg, items.target_rel, items.route)
    for rel in affected:
        with pymupdf.open(fertig(root) / rel) as doc:
            x = xmp_fields(doc.get_xml_metadata())
        wrong = sorted(k for k in LOCATION_KEYS if x.get(k, '') != want[k])
        if wrong:
            raise ArchiveOpError(f"Konsistenzpruefung: XMP passt nicht zur Ablage ({rel}: {', '.join(wrong)})")
    removed = [r['rel_alt'] for r in results]
    ArchiveIndex(root).update(removed, [fertig(root) / rel for rel in affected])
    index = kdb.documents(root, with_text=False)
    for rel, sha in affected.items():
        e = index.get(rel)
        if not e or e['sha'] != sha or any(e['xmp'].get(k, '') != want[k] for k in ('archivePath', 'archiveRoute')):
            raise ArchiveOpError('Konsistenzpruefung: Datenbankindex nicht synchron (' + rel + ')')
    if any(rel in index for rel in removed):
        raise ArchiveOpError('Konsistenzpruefung: entfernte Quelldatei noch im Datenbankindex')


def merge_apply(root, source_rel, target_rel, items):
    """Genau die bestaetigte Vorschau (MergePlan aus merge_plan) ausfuehren - ohne neu zu planen."""
    def precheck():
        _check_unchanged(root, source_rel, target_rel, items)

    results, corr = apply(root, items, 'ordner_zusammenfuehren', f'{source_rel} -> {target_rel}', precheck=precheck,
                          verify=lambda res: _verify_merge(root, items, res))
    src = fertig(root) / source_rel
    if corr is None:   # nichts zu tun: auch dann nur, wenn der Bestand noch der Vorschau entspricht
        precheck()
    try:
        if src.is_dir() and not any(src.iterdir()):
            src.rmdir()
    except OSError:
        pass
    return results, corr


def sync_index(root, paths):
    """K18: Nach einer Ruecknahme/Rueckstellung Datenbankindex und Bestandsabbild an die Dateien anpassen."""
    root = Path(root)
    if not kdb.path(root).exists():
        return True
    folder = fertig(root)
    rels = sorted({rel_of(root, p) for p in map(Path, paths) if p.suffix.lower() == '.pdf' and p.is_relative_to(folder)})
    if not rels:
        return True
    return nachfuehren(root, [r for r in rels if not (folder / r).is_file()], [folder / r for r in rels if (folder / r).is_file()])


# ---------------------------------------------------------------- Explorer-Abgleich (A08, Nachtrag 4.4)
def _snapshot_path(root):
    return Path(root) / 'Programm' / SNAPSHOT_FILE


def _queue_path(root):
    return Path(root) / 'Programm' / ABGLEICH_FILE


def load_snapshot(root):
    files = kdb.load_bestand(root)
    return {'dateien': files} if files is not None else None


def save_snapshot(root, files):
    kdb.save_bestand(root, files)


def _nicht_leer(root, folder, files, leer_erlaubt=False):
    if files or leer_erlaubt or not kdb.path(root).is_file():
        return
    if kdb.document_stamps(root) or kdb.load_bestand(root):
        raise base.StorageUnavailable('Archivordner 01_Fertig ' + ('ist leer' if folder.is_dir() else 'ist nicht erreichbar')
                                      + '; der bekannte Bestand bleibt unveraendert.')


def _vermisst(root, rels, stand=None):
    """K22 (W22): extern entfernte Dateien mit ihrem letzten Inhaltshash vermerken (fuer Start- und Wiederherstellung)."""
    if stand is None:
        with kdb.connect(root) as con:
            stand = {r['rel']: {'sha': r['sha'], 'groesse': r['groesse']} for r in
                     con.execute('SELECT rel, sha, groesse FROM dokumente')}
    for r in rels:
        v = stand.get(r) or {}
        if v.get('sha'):
            kdb.kv_set(root, 'vermisst', r, {'sha': v['sha'], 'groesse': v.get('groesse'), 'zeit': now()})


def _scan_files(root, old=None):
    """Aktueller Bestand {rel: {groesse, mtime, sha, id, ordner_xmp, route}}; unveraenderte Dateien aus dem Vorzustand."""
    old = old or {}
    out = {}
    folder = fertig(root)
    files = base.walk_pdfs(folder)
    if old:
        _nicht_leer(root, folder, files)
    for p in files:
        if is_temp(p) or any(part.startswith('.') for part in p.relative_to(folder).parts):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        rel = rel_of(root, p)
        o = old.get(rel)
        if o and o.get('groesse') == st.st_size and o.get('mtime') == st.st_mtime_ns:
            out[rel] = o
            continue
        try:
            with pymupdf.open(p) as doc:
                x = xmp_fields(doc.get_xml_metadata())
        except Exception:
            x = {}
        out[rel] = {'groesse': st.st_size, 'mtime': st.st_mtime_ns, 'sha': base.sha256(p), 'id': doc_id(x),
                    'ordner_xmp': x.get('archivePath', ''), 'route': x.get('archiveRoute', ''), 'name_xmp': x.get('fileNameSubject', '')}
    return out


def note_own_changes(root, removed_rels, added_pdfs):
    """Eigene Schreibvorgaenge in den Bestand uebernehmen, damit der Abgleich sie nicht als externe Aenderung meldet."""
    snap = load_snapshot(root)
    if snap is None:
        return
    files = snap['dateien']
    for r in removed_rels:
        files.pop(r, None)
    for p in added_pdfs:
        p = Path(p)
        if p.is_file():
            files.update(_scan_files_single(root, p))
    try:
        save_snapshot(root, files)
    except OSError:
        pass


def _scan_files_single(root, p):
    st = p.stat()
    with pymupdf.open(p) as doc:
        x = xmp_fields(doc.get_xml_metadata())
    return {rel_of(root, p): {'groesse': st.st_size, 'mtime': st.st_mtime_ns, 'sha': base.sha256(p), 'id': doc_id(x),
                              'ordner_xmp': x.get('archivePath', ''), 'route': x.get('archiveRoute', ''),
                              'name_xmp': x.get('fileNameSubject', '')}}


def integrity(root, cfg, files=None):
    """Integritaetspruefung (nur berichten): doppelte IDs, fehlende IDs, abweichende Pfade, fehlende Routen, unpassende
    XMP-Werte. Gibt eine Liste von Befunden zurueck (Art, Pfad)."""
    files = files if files is not None else _scan_files(root)
    out, ids = [], {}
    for rel, f in files.items():
        if f.get('id'):
            ids.setdefault(f['id'], []).append(rel)
        else:
            out.append({'art': 'ohne_id', 'pfad': rel})
        folder = Path(rel).parent.as_posix()
        if f.get('ordner_xmp') and f['ordner_xmp'] != folder:
            out.append({'art': 'pfad_abweichend', 'pfad': rel, 'xmp': f['ordner_xmp']})
        if f.get('route') and f['route'] not in cfg['routes']:
            out.append({'art': 'route_fehlt', 'pfad': rel})
    for i, rels in ids.items():
        if len(rels) > 1:
            out.append({'art': 'doppelte_id', 'pfad': rels[0], 'weitere': rels[1:]})
    return out


def refresh_findings(root, cfg, queue=None, files=None):
    """K23 (F08): Befunde am aktuellen Bestand pruefen. Behobene Meldungen werden Historie (Status 'behoben'), neue
    Bestandsbefunde ergaenzt; ignorierte bleiben ignoriert. Wiederholung ohne Aenderung aendert nichts."""
    own = queue is None
    queue = load_queue(root) if own else queue
    files = files if files is not None else _scan_files(root, (load_snapshot(root) or {}).get('dateien'))
    found = {('bericht_' + b['art'], b['pfad']) for b in integrity(root, cfg, files)}
    for e in queue.values():
        if e.get('status') != 'offen':
            continue
        art, rel = e.get('art', ''), e.get('pfad', '')
        f = files.get(rel)
        solved = (art.startswith('bericht_') and (art, rel) not in found) or (
            art == 'unbekannte_datei' and f is not None and f.get('id') and f.get('ordner_xmp') == Path(rel).parent.as_posix())
        if solved:
            e.update(status='behoben', erledigt=now())
    for art, rel in sorted(found):
        key = hashlib.sha256((art + ':' + rel).encode()).hexdigest()[:16]
        if key not in queue or queue[key].get('status') == 'behoben':
            _queue_add(queue, art, rel)
    if own:
        save_queue(root, queue)
    return queue


def _queue_add(queue, art, rel, **info):
    key = hashlib.sha256((art + ':' + rel).encode()).hexdigest()[:16]
    if key not in queue or queue[key].get('status') != 'offen':
        queue[key] = {'art': art, 'pfad': rel, 'zeit': now(), 'status': 'offen', **info}
    return key


def load_queue(root):
    return kdb.load_abgleich(root)


def save_queue(root, queue):
    kdb.save_abgleich(root, queue)


def reconcile(root, cfg, settings, registry=None, stable_seconds=5, apply_changes=True):
    """Abgleich mit dem gespeicherten Bestand (Programmstart und periodisch bei offener Oberflaeche).
    Erstlauf: Bestand aufnehmen, nur Abweichungen melden. Danach: eindeutige externe Verschiebungen (gleiche
    Dokument-ID, ein alter und ein neuer Pfad, gueltige Zielroute, Kopiervorgang abgeschlossen) -> XMP nachfuehren
    (Transaktion 'explorer_abgleich'). Kopien, Loeschungen, unbekannte Ordner/Dateien, anderer Aussteller,
    widerspruechliche Umbenennungen -> Pruefliste. Nie automatisch loeschen oder verschieben."""
    old = load_snapshot(root)
    if old is None and not fertig(root).is_dir():
        raise base.StorageUnavailable('Archivordner 01_Fertig ist nicht erreichbar')
    queue = load_queue(root)
    report = {'erstlauf': old is None, 'nachgefuehrt': [], 'zur_pruefung': [], 'wartend': [], 'befunde': []}
    current = _scan_files(root, (old or {}).get('dateien'))
    if old is None:
        report['befunde'] = integrity(root, cfg, current)
        for b in report['befunde']:
            _queue_add(queue, 'bericht_' + b['art'], b['pfad'])
        save_snapshot(root, current)
        save_queue(root, queue)
        return report
    before = old['dateien']
    removed = {r: f for r, f in before.items() if r not in current}
    added = {r: f for r, f in current.items() if r not in before}
    for r, f in current.items():
        if r in before and f['sha'] != before[r]['sha']:
            _queue_add(queue, 'extern_geaendert', r)
            report['zur_pruefung'].append(('extern_geaendert', r))
    keep_pending = {}
    now_ns = dt.datetime.now().timestamp() * 1e9
    by_id_removed, by_id_current = {}, {}
    for r, f in removed.items():
        if f.get('id'):
            by_id_removed.setdefault(f['id'], []).append(r)
    for r, f in current.items():
        if f.get('id'):
            by_id_current.setdefault(f['id'], []).append(r)
    handled_removed = set()
    for r, f in added.items():
        if now_ns - f['mtime'] < stable_seconds * 1e9:   # Kopiervorgang evtl. nicht abgeschlossen
            keep_pending[r] = f
            report['wartend'].append(r)
            continue
        fid = f.get('id')
        olds = by_id_removed.get(fid, []) if fid else []
        if not fid:
            _queue_add(queue, 'unbekannte_datei', r)
            report['zur_pruefung'].append(('unbekannte_datei', r))
            continue
        if len(by_id_current.get(fid, [])) > 1:
            _queue_add(queue, 'kopie', r, weitere=[x for x in by_id_current[fid] if x != r])
            report['zur_pruefung'].append(('kopie', r))
            continue
        if not olds and f.get('ordner_xmp') == Path(r).parent.as_posix():
            report.setdefault('neu_abgelegt', []).append(r)   # regulaere KI-Scan-Ablage (XMP passt zum Ort)
            continue
        if len(olds) != 1:
            _queue_add(queue, 'unbekannte_datei' if not olds else 'mehrdeutig', r)
            report['zur_pruefung'].append(('unbekannte_datei' if not olds else 'mehrdeutig', r))
            continue
        old_rel = olds[0]
        handled_removed.add(old_rel)
        folder = Path(r).parent.as_posix()
        if folder == Path(old_rel).parent.as_posix():
            # Umbenennung im selben Ordner: nur Dateinamenfelder (keine fachlichen Felder aus dem Namen ableiten)
            stem = Path(r).stem
            if STEM_RE.fullmatch(stem) and apply_changes:
                items = [inplace_item(root, r, name_fields(stem, xmp_fields(_doc_xml(fertig(root) / r))))]
                _apply_reconcile(root, items, f'Umbenennung im Explorer: {Path(old_rel).name} -> {Path(r).name}', report, queue, r)
            else:
                _queue_add(queue, 'umbenennung_unklar', r, alt=old_rel)
                report['zur_pruefung'].append(('umbenennung_unklar', r))
            continue
        if sender_folders.active(root):
            if not sender_folders.fits(root, xmp_fields(_doc_xml(fertig(root) / r)).get('provider', ''), folder):
                _queue_add(queue, 'anderer_aussteller', r, alt=old_rel)
                report['zur_pruefung'].append(('anderer_aussteller', r))
            elif apply_changes:
                _apply_reconcile(root, [inplace_item(root, r, {'archivePath': folder})],
                                 f'Verschiebung im Explorer: {old_rel} -> {r}', report, queue, r)
            continue
        route, entity = cats.route_for_folder(cfg, folder)
        if not route:
            _queue_add(queue, 'unbekannter_ordner', r, alt=old_rel)
            report['zur_pruefung'].append(('unbekannter_ordner', r))
            continue
        if cfg['routes'][route]['entity'] == 'provider':
            prov = ''
            try:
                with pymupdf.open(fertig(root) / r) as doc:
                    prov = xmp_fields(doc.get_xml_metadata()).get('provider', '')
            except Exception:
                pass
            if naming.fold(archive.segment(canonical_sender(registry, prov) or 'x')) != naming.fold(entity) and \
                    not archive.provider_match(prov, [fertig(root) / folder]):
                _queue_add(queue, 'anderer_aussteller', r, alt=old_rel)
                report['zur_pruefung'].append(('anderer_aussteller', r))
                continue
        if apply_changes:
            items = [inplace_item(root, r, category_fields(folder, route, entity, cfg['routes'][route]['path']))]
            _apply_reconcile(root, items, f'Verschiebung im Explorer: {old_rel} -> {r}', report, queue, r)
    pending_ids = {f['id'] for f in keep_pending.values() if f.get('id')}
    for r, f in removed.items():
        if r not in handled_removed and f.get('id') not in pending_ids and not (f.get('id') and by_id_current.get(f['id'])):
            _queue_add(queue, 'geloescht', r)
            report['zur_pruefung'].append(('geloescht', r))
    # Bestand speichern: wartende (noch kopierte) Dateien noch nicht uebernehmen, ihren alten Eintrag behalten
    stored = {r: f for r, f in _scan_files(root, current).items() if r not in keep_pending}
    stored.update({r: f for r, f in removed.items() if f.get('id') in pending_ids})
    _vermisst(root, [r for r in removed if r not in stored], before)
    save_snapshot(root, stored)
    refresh_findings(root, cfg, queue, stored)
    save_queue(root, queue)
    return report


def inplace_item(root, rel, xmp_updates):
    """Nur XMP am tatsaechlichen Ort nachfuehren (keine Verschiebung, kein neuer Name)."""
    pdf = fertig(root) / rel
    it = {'rel': rel, 'pdf': str(pdf), 'felder': [], 'konflikte': [], 'ausgeschlossen': write_check(pdf) or '',
          'unveraendert': False, 'meta': {}, 'sha': base.sha256(pdf) if pdf.is_file() else ''}
    with pymupdf.open(pdf) as doc:
        x = xmp_fields(doc.get_xml_metadata())
    cur = current_values(root, pdf, x)
    upd = {k: v for k, v in xmp_updates.items() if x.get(k, '') != str(v)}
    it.update(id=doc_id(x), alt=cur, neu=dict(cur), xmp=upd, ziel_rel=cur['ordner'], ziel_stem=pdf.stem,
              ziel_name_vorschau=pdf.name, felder=sorted(upd), unveraendert=not upd)
    return it


def category_fields(folder, route, entity, template):
    parts = Path(folder).parts
    return {'category': parts[0], 'subcategory': base.template_subcategory(template, parts), 'entity': entity or '',
            'archivePath': folder, 'archiveRoute': route, 'archiveStatus': 'assigned'}


def _apply_reconcile(root, items, description, report, queue, rel):
    try:
        res, corr = apply(root, items, 'explorer_abgleich', description + ' (externe Aenderung; Rueckgabe nur des XMP)',
                          timeout=5)
        report['nachgefuehrt'].append((rel, corr))
    except (ArchiveOpError, base.Locked, TimeoutError, OSError, RuntimeError) as exc:
        _queue_add(queue, 'nachfuehren_fehlgeschlagen', rel, fehler=type(exc).__name__)
        report['zur_pruefung'].append(('nachfuehren_fehlgeschlagen', rel))


# ---------------------------------------------------------------- Ablage an den Ordner anpassen (K22-05)
ALIGN_GRUND = {'fehlt': 'Datei nicht vorhanden', 'ordner_unbekannt': 'Ordner entspricht keiner Kategorie',
               'ordner_mehrdeutig': 'Ordner passt zu mehreren Kategorien', 'route_inaktiv': 'Kategorie ist deaktiviert oder ersetzt',
               'anderer_aussteller': 'Ordner eines anderen Ausstellers: Aussteller im Archiv korrigieren oder Datei verschieben',
               'route_widerspricht': 'Gewaehlte Kategorie passt nicht zum Ordner', 'gesperrt': 'Datei gesperrt',
               'signiert': 'signiert', 'geschuetzt': 'kennwortgeschuetzt', 'beschaedigt': 'beschaedigt',
               'nicht_zuordenbar': 'XMP ohne Aussteller oder Dokumentart', 'nicht_lesbar': 'nicht lesbar'}


def align_plan(root, rels, cfg, registry=None, route=None):
    """Vorschau: XMP-Ablageangaben aus dem tatsaechlichen Ordner (Route und Unterordner gemeinsam, gegen die aktive
    Routenvorlage geprueft). Die Datei bleibt, wo sie ist, und behaelt ihren Namen; der Aussteller bleibt erhalten."""
    items = []
    for rel in rels:
        pdf = fertig(root) / rel
        it = {'rel': rel, 'pdf': str(pdf), 'felder': [], 'konflikte': [], 'ausgeschlossen': '', 'unveraendert': False,
              'xmp': {}, 'meta': {}, 'sha': '', 'alt': {}}
        items.append(it)
        if not pdf.is_file():
            it['ausgeschlossen'] = 'fehlt'
            continue
        folder = Path(rel).parent.as_posix()
        if sender_folders.active(root):
            if reason := write_check(pdf):
                it['ausgeschlossen'] = reason
                continue
            items[-1] = item = inplace_item(root, rel, {'archivePath': folder})
            if not sender_folders.fits(root, item['alt']['absender'], folder):
                item['ausgeschlossen'] = 'anderer_aussteller'
            continue
        rid, entity = cats.route_for_folder(cfg, folder)
        if not rid:
            it['ausgeschlossen'] = 'ordner_mehrdeutig' if entity == 'mehrdeutig' else 'ordner_unbekannt'
            continue
        if route and route != rid:
            it['ausgeschlossen'] = 'route_widerspricht'
            continue
        if cats.resolve(cfg, rid) != rid or rid not in cats.active_routes(cfg):
            it['ausgeschlossen'] = 'route_inaktiv'
            continue
        reason = write_check(pdf)
        if reason:
            it['ausgeschlossen'] = reason
            continue
        item = inplace_item(root, rel, location_fields(cfg, folder, rid))
        if cfg['routes'][rid]['entity'] == 'provider' and not _issuer_fits(registry, root, item['alt'].get('absender', ''), folder, entity):
            item['ausgeschlossen'] = 'anderer_aussteller'
        items[-1] = item
    return items


def _issuer_fits(registry, root, provider, folder, entity):
    try:
        if naming.fold(archive.segment(canonical_sender(registry, provider) or 'x')) == naming.fold(entity):
            return True
        name = registry.entry_of(canonical_sender(registry, provider)) if registry is not None else None
        if name:   # K23 (F04): vom Benutzer bestaetigte Kurzform desselben Ausstellers
            variants = [v for v, st in registry.senders[name]['varianten'].items() if st == 'bestaetigt']
            if any(naming.fold(archive.segment(v)) == naming.fold(entity) for v in variants):
                return True
        return archive.provider_match(provider, [fertig(root) / folder])
    except archive.ArchiveError:
        return False


def align_apply(root, items, cfg, description='Ablageangaben an den Ordner angepasst'):
    """Alle zulaessigen Eintraege in EINER Transaktion (Gruppenruecknahme), danach je Datei geprueft."""
    def verify(results):
        for r in results:
            folder = Path(r['rel']).parent.as_posix()
            want = {'archivePath': folder} if sender_folders.active(root) else \
                location_fields(cfg, folder, cats.route_for_folder(cfg, folder)[0])
            x = xmp_fields(_doc_xml(r['pfad']))
            wrong = sorted(k for k in LOCATION_KEYS if k in want and x.get(k, '') != want[k])
            if wrong:
                raise ArchiveOpError('Konsistenzpruefung fehlgeschlagen: ' + ', '.join(wrong))

    return apply(root, items, 'explorer_abgleich', description, verify=verify)


def _doc_xml(pdf):
    with pymupdf.open(pdf) as doc:
        return doc.get_xml_metadata()


def resolve_many(root, keys, action, cfg=None, settings=None, registry=None, route=None, items=None):
    """Pruefliste, auch mehrere Eintraege: 'ignorieren' oder 'nachfuehren'. Nur nachweislich angepasste (oder bereits
    passende) Eintraege werden erledigt; blockierte bleiben offen. Rueckgabe (items, Korrektur-ID)."""
    queue = load_queue(root)
    missing = [k for k in keys if k not in queue]
    if missing:
        raise ArchiveOpError('Eintrag nicht gefunden')
    corr = None
    if action != 'nachfuehren':
        for k in keys:
            queue[k].update(status='ignoriert', erledigt=now())
        save_queue(root, queue)
        return [], None
    rels = list(dict.fromkeys(queue[k]['pfad'] for k in keys))
    items = items if items is not None else align_plan(root, rels, cfg, registry, route)
    results, corr = align_apply(root, items, cfg, f'Abgleich bestaetigt: {len(rels)} Datei(en)')
    done = {r['rel_alt'] for r in results} | {i['rel'] for i in items if i['unveraendert'] and not i['ausgeschlossen']}
    for k in keys:
        if queue[k]['pfad'] in done:
            queue[k].update(status='erledigt', erledigt=now())
    save_queue(root, queue)
    return items, corr


def resolve_queue(root, key, action, cfg=None, settings=None, route=None, entity=None):
    """Einzelner Pruefeintrag. entity wird aus dem Ordner abgeleitet (ein uebergebener Wert wird nicht verwendet)."""
    items, corr = resolve_many(root, [key], action, cfg, settings, route=route)
    if action == 'nachfuehren' and items and items[0]['ausgeschlossen']:
        raise ArchiveOpError('Nicht moeglich: ' + ALIGN_GRUND.get(items[0]['ausgeschlossen'], items[0]['ausgeschlossen']))
    return corr


# ---------------------------------------------------------------- Nachtraegliche OCR (B03, K22-01/02)
# Quelle, Vorschau und Status sind getrennt. Die Oberflaeche kennt nur die Vorschau-ID. Eine loeschbare Vorschaudatei gibt
# es nur nach erfolgreich geprueften Seiten, in einem eigenen Auftragsverzeichnis (ki_scan_temp).
_VORSCHAUEN = {}
VORSCHAU_FRIST_S = 3600

GRUND_TEXT = {
    'zeichen': 'Erkannter Text enthaelt Zeichen, die nicht in die Textebene geschrieben werden koennen',
    'seitenzahl': 'Ausgabe haette eine andere Seitenzahl', 'seitenbild': 'Sichtbares Seitenbild haette sich veraendert',
    'andere_seite_veraendert': 'Eine andere Seite haette sich veraendert', 'doppelte_textebene': 'Textebene waere doppelt',
    'kein_ocr_text': 'Kein verwertbarer OCR-Text', 'abweichung': 'Gespeicherter Text weicht von der Erkennung ab (Zeichen oder Wortreihenfolge)',
    'fehlende_angaben': 'Zahlen, Namen oder Sonderzeichen fehlten im gespeicherten Text',
    'nicht_durchsuchbar': 'Suchprobe im neu geschriebenen Text fehlgeschlagen', 'gedreht': 'Gedrehte Seite: Textposition nicht sicher',
    'zweiter_durchgang': 'Zweiter Schreibdurchgang fehlgeschlagen', 'schreibfehler': 'Schreiben der Textebene fehlgeschlagen',
}


def _grund_key(why):
    return why.split('_')[0] if why.startswith('abweichung') else ('fehlende_angaben' if why.startswith('fehlende_angaben') else why)


def _grund_text(why):
    return GRUND_TEXT.get(_grund_key(why), 'Ursache unbekannt')


# K23 (F03): in welcher Stufe die Seite gescheitert ist (Erkennung - Einbetten - Ruecklesen - Suchprobe)
STUFE = {'zeichen': 'Einbetten', 'schreibfehler': 'Einbetten', 'seitenzahl': 'Einbetten', 'seitenbild': 'Einbetten',
         'andere_seite_veraendert': 'Einbetten', 'zweiter_durchgang': 'Einbetten', 'kein_ocr_text': 'Ruecklesen',
         'doppelte_textebene': 'Ruecklesen', 'abweichung': 'Ruecklesen', 'fehlende_angaben': 'Ruecklesen',
         'nicht_durchsuchbar': 'Suchprobe'}


def _seiten_diagnose(vorher_texte, res, changed, notes, nachher_texte, probleme):
    """Je Seite: bisheriger PDF-Text, erkannte und aus der Vorschau wieder ausgelesene Woerter, Quelle, Status, Grund."""
    gruende, ausgelassen = {}, {}
    for n in notes:
        if n.get('hinweis') == 'textebene_ausgelassen':
            ausgelassen[n['seite']] = n.get('anzahl', 0)
        elif n.get('seite'):
            gruende[n['seite']] = n.get('grund', '')
    ungueltig = set(res.invalid_pages())
    out = []
    for i, p in enumerate(res.pages, 1):
        erkannt = sum(1 for w in p.words if w.text.strip() and w.conf >= 0)
        seite = {'seite': i, 'vorher': len(vorher_texte[i - 1].split()), 'erkannt': erkannt,
                 'nachher': len(nachher_texte[i - 1].split()) if nachher_texte else len(vorher_texte[i - 1].split()),
                 'quelle': p.source, 'status': 'unveraendert', 'code': '', 'grund': '', 'stufe': ''}
        if i in changed:
            seite.update(status='uebernehmbar', grund='Neue Textebene geprueft')
            if ausgelassen.get(i):
                seite['grund'] += f'; {ausgelassen[i]} unsicher erkannte(s) Fragment(e) ohne Textebene'
        elif i in gruende:
            seite.update(status='abgelehnt', code=ocr_reason_code(gruende[i]), grund=_grund_text(gruende[i]),
                         stufe=STUFE.get(_grund_key(gruende[i]), ''))
        elif p.error:
            seite.update(status='fehler', code='OCR_FEHLER', grund='Technischer Fehler: OCR ist auf dieser Seite gescheitert',
                         stufe='Erkennung')
        elif i in ungueltig and probleme:
            seite.update(status='fehler', code='OCR_UNGUELTIG', stufe='Erkennung',
                         grund='Ungueltige OCR-Ausgabe: ' + ', '.join(probleme) + ' fehlt')
        elif i in ungueltig:                       # K23 (F03): kein technischer Fehler, aber auch keine Leerseite
            seite.update(code='OCR_UNGUELTIG', stufe='Erkennung',
                         grund='Keine Schrift erkannt (OCR ohne technischen Fehler; Seite nicht eindeutig leer - bitte ansehen)')
        elif p.kind == 'digital':
            seite.update(code='DIGITAL', grund='Digitaler Text vorhanden; bleibt erhalten')
        elif p.kind == 'leer':
            seite.update(code='LEER', grund='Als leere Seite erkannt')
        elif p.source == 'tesseract' and p.words and not p.image_px[0]:
            seite.update(status='abgelehnt', code='KEINE_POSITIONEN', grund='Positionsdaten fehlen; Textebene nicht setzbar')
        elif p.source == 'tesseract' and not erkannt:
            seite.update(code='KEINE_WOERTER', grund='Keine Woerter erkannt (kein Beleg fuer eine Leerseite)')
        elif p.source == 'scanner':
            seite.update(code='VORHANDEN', grund='Vorhandener Text bleibt (nicht schlechter als die neue Erkennung)')
        else:
            seite.update(code='UNBEKANNT', grund='Ursache unbekannt')
        out.append(seite)
    return out


def ocr_reason_code(why):
    import ki_scan_ocr as ocr
    return ocr.reason_code(why)


def _page_texts(pdf):
    with pymupdf.open(pdf) as d:
        return [p.get_text() for p in d], [p.rect for p in d]


def _archive_pdf(root, rel):
    pdf = fertig(root) / rel
    if not pdf.resolve().is_relative_to(fertig(root).resolve()) or not pdf.is_file():
        raise ArchiveOpError('Dokument nicht im Archiv gefunden')
    return pdf


def reocr_preview(root, rel, settings):
    """OCR fuer ein Archivdokument erneut ausfuehren, ohne KI-Analyse. Veraendert die Quelle nie. Rueckgabe: Vorschau mit
    'id', 'uebernehmbar', 'geaendert' und Seitendiagnose. Dateipfade werden nicht herausgegeben."""
    import ki_scan_ocr as ocr
    pdf = _archive_pdf(root, rel)
    reason = write_check(pdf)
    if reason:
        raise ArchiveOpError('Dokument nicht beschreibbar: ' + reason)
    reocr_discard_expired()
    sha = base.sha256(pdf)                                  # vor der OCR: eine Aenderung waehrenddessen faellt auf
    engine = ocr.OcrEngine(settings, root, strict=False)
    probleme = list(getattr(engine, 'problem', []) or [])
    res = engine.run([pdf])[0]
    vorher, rects = _page_texts(pdf)
    job = tempjobs.Job(root, 'nachocr')
    changed, notes, nachher, vorschau_sha = [], [], None, None
    try:
        out = job.path('vorschau.pdf')
        try:
            best, changed, notes = ocr.embed_text_layer(pdf, out, res)
        except Exception:
            best, changed, notes = pdf, [], [{'seite': p.page, 'grund': 'schreibfehler'} for p in res.pages if p.source == 'tesseract']
        if out.is_file():
            job.claim('vorschau.pdf')
        if changed and Path(best) == out and out.is_file():
            nachher, rects2 = _page_texts(out)
            unberuehrt = all(nachher[i] == vorher[i] for i in range(len(vorher)) if i + 1 not in changed) if len(nachher) == len(vorher) else False
            if rects2 != rects or not unberuehrt:
                changed, nachher = [], None
                notes = [{'seite': p.page, 'grund': 'andere_seite_veraendert'} for p in res.pages if p.source == 'tesseract']
            else:
                vorschau_sha = base.sha256(out)
        else:
            changed = []
        if not changed:
            job.cleanup(geschuetzt=[pdf])
    except BaseException:
        job.cleanup(geschuetzt=[pdf])
        raise
    vid = uuid.uuid4().hex
    seiten = _seiten_diagnose(vorher, res, changed, notes, nachher, probleme)
    preview = {'id': vid, 'rel': rel, 'uebernehmbar': bool(changed), 'geaendert': list(changed), 'seiten': seiten,
               'fehler': res.stats().get('fehler', 0), 'modelle_fehlen': probleme}
    if changed:
        _VORSCHAUEN[vid] = {'root': os.path.realpath(root), 'rel': rel, 'sha': sha, 'job': job, 'vorschau_sha': vorschau_sha,
                            'zeit': time.monotonic(), 'seiten': list(changed), 'quellen': [p.source for p in res.pages],
                            'pdf_text': ['tesseract' if p.page in changed else ('scanner' if p.scanner_text.strip() else 'keiner')
                                         for p in res.pages]}
    return preview


def reocr_discard(root, preview_id):
    """Vorschau verwerfen; entfernt nur die eigene temporaere Datei."""
    rec = _VORSCHAUEN.pop(preview_id, None)
    if rec:
        rec['job'].cleanup(geschuetzt=[fertig(root) / rec['rel']])


def reocr_discard_expired():
    for vid, rec in list(_VORSCHAUEN.items()):
        if time.monotonic() - rec['zeit'] > VORSCHAU_FRIST_S:
            reocr_discard(rec['root'], vid)


def reocr_apply(root, preview_id):
    """Genau diese Vorschau einmal uebernehmen. None, wenn nichts Uebernehmbares vorliegt."""
    if not isinstance(preview_id, str):
        raise ArchiveOpError('Vorschau-ID erwartet')
    reocr_discard_expired()
    rec = _VORSCHAUEN.get(preview_id)
    if rec is None:
        return None
    if rec['root'] != os.path.realpath(root):
        raise ArchiveOpError('Vorschau gehoert zu einer anderen Installation')
    base.assert_writable(root)
    pdf = _archive_pdf(root, rec['rel'])
    job = rec['job']
    try:
        with base.CorrectionJournal(root).transaction('nachtraegliche_ocr', rec['rel']) as tx:
            if base.sha256(pdf) != rec['sha']:
                raise PlanOutdated('Dokument seit der Vorschau veraendert; bitte Vorschau neu erzeugen')
            grund = write_check(pdf)
            if grund:
                raise ArchiveOpError('Dokument nicht beschreibbar: ' + grund)
            vorschau = job.path('vorschau.pdf')
            if job.check('vorschau.pdf', geschuetzt=[pdf]) or base.sha256(vorschau) != rec['vorschau_sha']:
                raise ArchiveOpError('Vorschaudatei veraendert oder nicht mehr vorhanden; bitte Vorschau neu erzeugen')
            tx.keep_file(pdf)
            with pymupdf.open(pdf) as d0:
                x0 = xmp_fields(d0.get_xml_metadata())
            neu = job.path('ergebnis.pdf')
            write_pdf(vorschau, neu, {'ocrPerformed': 'true', 'manualCorrection': tx.id, 'correctionDate': now(),
                                      'manualFields': merge_manual(x0.get('manualFields', ''), manual_uncertain_base(x0), ()),
                                      'ocrSources': ','.join(f'{i}:{s}' for i, s in enumerate(rec['quellen'], 1)),
                                      'pdfTextSources': ','.join(f'{i}:{s}' for i, s in enumerate(rec['pdf_text'], 1)),
                                      'ocrRepeated': now()}, {}, check_content=False)
            job.claim('ergebnis.pdf')
            a_text, a_rect = _page_texts(pdf)
            b_text, b_rect = _page_texts(neu)
            if a_rect != b_rect or any(a_text[i] != b_text[i] for i in range(len(a_text)) if i + 1 not in rec['seiten']) \
                    or any(not b_text[n - 1].split() for n in rec['seiten']):
                raise ArchiveOpError('Pruefung der neuen PDF fehlgeschlagen; nichts veraendert')
            tx.replace(neu, pdf)
            corr = tx.id
    finally:
        _VORSCHAUEN.pop(preview_id, None)
        job.cleanup(geschuetzt=[pdf])
    nachfuehren(root, [rec['rel']], [pdf])
    return corr
