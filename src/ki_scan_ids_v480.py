"""K22-06: fehlende Dokument-IDs kontrolliert ergaenzen. Erst Inventar, dann Vorschau, dann ausdrueckliche Bestaetigung.

Keine KI, keine Verschiebung, keine Umbenennung. Vorhandene IDs (documentId, ersatzweise sourcePartId) bleiben; nur
Dokumente ohne nutzbare ID erhalten einmalig eine UUIDv4. Jedes Archivdokument erscheint im Inventar genau einmal."""
import hashlib
import uuid
from pathlib import Path

import pymupdf

import ki_scan_actions_v480 as actions
import ki_scan_archive_v480 as arc
import ki_scan_base_v480 as base
import ki_scan_categories_v480 as cats

GRUPPEN = {'eindeutig': 'eigene Dokument-ID vorhanden', 'ersatz': 'nutzbare Ersatz-ID (Teilkennung) vorhanden',
           'fehlt': 'keine ID - kann ergaenzt werden', 'doppelt': 'ID mehrfach vorhanden - zuerst klaeren',
           'ausgenommen': 'ausgenommen (mit Grund)'}
GRUND = {'signiert': 'signiert', 'geschuetzt': 'kennwortgeschuetzt', 'beschaedigt': 'beschaedigt', 'gesperrt': 'Datei gesperrt',
         'nicht_lesbar': 'nicht lesbar', 'gleicher_inhalt': 'gleicher Seiteninhalt wie ein anderes Dokument (Kopie klaeren)',
         'offener_auftrag': 'offener Auftrag (zuerst uebernehmen oder ablehnen)'}


def _lesen(pdf):
    with pymupdf.open(pdf) as doc:
        x = arc.xmp_fields(doc.get_xml_metadata())
        # Vergleich der sichtbaren Seiten inkl. Bildinhalt (Scans haben oft gleiche Inhaltsstroeme)
        inhalt = tuple((tuple(round(v, 1) for v in p.rect), p.get_text(),
                        tuple(sorted(hashlib.sha256(doc.extract_image(i[0])['image']).hexdigest() for i in p.get_images(full=False))),
                        p.read_contents()) for p in doc)
    return x, inhalt


def inventory(root):
    """{'dokumente': [{rel, gruppe, id, grund, weitere}], 'anzahl': {gruppe: n}, 'gesamt': n}. Liest nur."""
    root = Path(root)
    folder = arc.fertig(root)
    rows, ids, inhalte = [], {}, {}
    offen = set()
    for rec in actions.requests(root, ('angefordert', 'ergebnis_bereit', 'pausiert')):
        offen.add(str(Path(rec['quelle']).resolve()))
    for pdf in sorted(p for p in folder.rglob('*.pdf') if not arc.is_temp(p)) if folder.is_dir() else []:
        rel = arc.rel_of(root, pdf)
        row = {'rel': rel, 'gruppe': '', 'id': '', 'grund': '', 'weitere': []}
        rows.append(row)
        reason = arc.write_check(pdf)
        try:
            x, inhalt = _lesen(pdf)
        except Exception:
            row.update(gruppe='ausgenommen', grund=reason or 'nicht_lesbar')
            continue
        inhalte.setdefault(inhalt, []).append(rel)
        row['_inhalt'] = inhalt
        row['id'] = arc.doc_id(x)
        if row['id']:
            ids.setdefault(row['id'], []).append(rel)
            row['gruppe'] = 'eindeutig' if x.get('documentId') else 'ersatz'
        elif reason and reason != 'nicht_zuordenbar':
            row.update(gruppe='ausgenommen', grund=reason)
        elif str(pdf.resolve()) in offen:
            row.update(gruppe='ausgenommen', grund='offener_auftrag')
        else:
            row['gruppe'] = 'fehlt'
    for row in rows:
        same_id = ids.get(row['id'], []) if row['id'] else []
        if len(same_id) > 1:
            row.update(gruppe='doppelt', weitere=[r for r in same_id if r != row['rel']])
        inhalt = row.pop('_inhalt', None)
        if row['gruppe'] == 'fehlt' and len(inhalte.get(inhalt, [])) > 1:
            row.update(gruppe='ausgenommen', grund='gleicher_inhalt', weitere=[r for r in inhalte[inhalt] if r != row['rel']])
    anzahl = {g: sum(r['gruppe'] == g for r in rows) for g in GRUPPEN}
    return {'dokumente': rows, 'anzahl': anzahl, 'gesamt': len(rows)}


def plan(root, inv=None):
    """Vorschau: je Dokument der Gruppe 'fehlt' eine neue, noch nicht verwendete UUIDv4 samt Stand (SHA-256)."""
    inv = inv or inventory(root)
    used = {r['id'] for r in inv['dokumente'] if r['id']}
    items = []
    for row in inv['dokumente']:
        if row['gruppe'] != 'fehlt':
            continue
        new = str(uuid.uuid4())
        while new in used:
            new = str(uuid.uuid4())
        used.add(new)
        items.append({'rel': row['rel'], 'sha': base.sha256(arc.fertig(root) / row['rel']), 'neu_id': new})
    return items


def apply(root, items):
    """Genau den bestaetigten Plan in EINER Transaktion ausfuehren. Rueckgabe (Anzahl, Korrektur-ID)."""
    if not items:
        return 0, None
    base.assert_writable(root)
    root = Path(root)
    tmp = []
    try:
        with base.CorrectionJournal(root).transaction('dokument_ids', f'{len(items)} Dokument-ID(s) ergaenzt',
                                                      gruppe=len(items)) as tx:
            inv = {r['rel']: r for r in inventory(root)['dokumente']}
            vorhanden = {r['id'] for r in inv.values() if r['id']}
            for it in items:                         # alles pruefen, bevor geschrieben wird
                pdf = arc.fertig(root) / it['rel']
                row = inv.get(it['rel'])
                if row is None or row['gruppe'] != 'fehlt' or base.sha256(pdf) != it['sha'] or it['neu_id'] in vorhanden:
                    raise arc.PlanOutdated('Bestand seit der Vorschau geaendert: ' + it['rel'])
            tx.absichern([arc.fertig(root) / it['rel'] for it in items])
            for it in items:
                pdf = arc.fertig(root) / it['rel']
                tx.keep_file(pdf)
                out = root / '05_Temp' / ('id-' + uuid.uuid4().hex + '.pdf')
                out.parent.mkdir(exist_ok=True)
                tmp.append(out)
                arc.write_pdf(pdf, out, {'documentId': it['neu_id'], 'documentIdAssigned': arc.now()}, {})
                tx.replace(out, pdf)
                actions._fault('id_dokument')
            ids = [r['id'] for r in inventory(root)['dokumente'] if r['id']]
            if any(ids.count(it['neu_id']) != 1 for it in items):
                raise arc.ArchiveOpError('Pruefung nach dem Schreiben: ID nicht eindeutig')
            corr = tx.id
    finally:
        for t in tmp:
            t.unlink(missing_ok=True)
    try:   # K23 (F08): Meldungen 'ohne Dokument-ID' sofort als behoben fuehren
        arc.refresh_findings(root, cats.load_config(root, base.load_settings(root)))
    except (OSError, ValueError, arc.ArchiveOpError, base.StorageUnavailable):
        pass    # naechster Abgleich holt es nach
    return len(items), corr
