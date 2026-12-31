"""K22 W26/W28: Dauerlauf mit synthetischen, eindeutig markierten Dokumenten in mehreren Stapeln.

Arbeitet ausschliesslich in einem eigenen, neuen Ordner (nie in einer vorhandenen Installation). Die KI ist SIMULIERT
(deterministischer Modellersatz); Texterkennung (Tesseract), Trennung, Ablage, Datenbank und Index sind echt.
Vorab entsteht ein Sollmanifest (Dokument-, Seiten- und Stapelkennungen). Die Schlussbilanz vergleicht jede Seite
ueber den Bildinhalt (unsichtbare OCR-Textebene aendert ihn nicht) und jedes Original ueber SHA-256.

Aufruf:  python Dauerlauf.py [--dokumente 110] [--ordner NEUER_ORDNER] [--bericht DATEI]
Rueckgabe 0 = Bilanz ausgeglichen.
"""
import argparse
import datetime as dt
import hashlib
import io
import json
import logging
import os
import platform
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

HIER = Path(__file__).resolve().parent

ARTEN = [('Rechnung', 'Rechnung', 'einkauf', 'de'), ('Police', 'Police', 'vers_hausrat', 'de'),
         ('Lohnabrechnung', 'Lohnabrechnung', 'arbeit_lohn', 'de'), ('Arztbericht', 'Arztbericht', 'gesund_bericht', 'de'),
         ('Kontoauszug', 'Kontoauszug', 'bank', 'de'), ('Facture', 'Facture', 'einkauf', 'fr'),
         ('Fattura', 'Fattura', 'einkauf', 'it'), ('Invoice', 'Invoice', 'einkauf', 'en')]
ABSENDER = ['Muster AG', 'Muster Treuhand AG', 'Musterhaus GmbH', 'Mustermann Versicherung AG', 'Beispiel Werke AG',
            'Beispiel Werkstatt GmbH']
TEXT = {'de': 'Wir danken Ihnen fuer den Auftrag und senden die Unterlagen.',
        'fr': 'Nous vous remercions de votre commande et envoyons les documents.',
        'it': 'La ringraziamo per il suo ordine e inviamo i documenti.',
        'en': 'Thank you for your order, please find the documents enclosed.'}


def manifest(anzahl, je_stapel=11):
    docs = []
    for i in range(1, anzahl + 1):
        art, betreff_art, route, sprache = ARTEN[i % len(ARTEN)]
        docs.append({'id': f'{7000 + i}', 'stapel': (i - 1) // je_stapel + 1, 'seiten': 1 + (i % 3 == 0) + (i % 7 == 0),
                     'art': art, 'route': route, 'sprache': sprache, 'absender': ABSENDER[i % len(ABSENDER)],
                     'datum': (dt.date(2025, 1, 1) + dt.timedelta(days=i * 3 % 600)).isoformat(),
                     'ohne_absender': i % 17 == 0,          # muss in die Pflichtpruefung
                     'raster': i % 4 == 0,                  # Scan: Seitenbild mit unsichtbarer Textebene
                     'duplex_leer': i % 5 == 0, 'kopie': i % 29 == 0})
    return docs


def zeilen(d, seite):
    kopf = [] if d['ohne_absender'] else [d['absender'], 'Musterstrasse 1, 8000 Zuerich', '']
    tag = dt.date.fromisoformat(d['datum'])
    return kopf + [f"{d['art']} {d['id']}", f"Zuerich, {tag.strftime('%d.%m.%Y')}", '', f"Betreff: {d['art']} {d['id']}",
                   '', TEXT[d['sprache']], f"Kennung {d['id']} Blatt {seite} von {d['seiten']}"]


def schreibe_seite(doc, d, seite):
    import pymupdf
    if d['raster']:
        with pymupdf.open() as tmp:
            p = tmp.new_page()
            for i, z in enumerate(zeilen(d, seite)):
                p.insert_text((60, 80 + 24 * i), z, fontsize=13)
            png = p.get_pixmap(dpi=200).tobytes('png')
        page = doc.new_page()
        page.insert_image(page.rect, stream=png)
        for i, z in enumerate(zeilen(d, seite)):
            page.insert_text((60, 80 + 24 * i), z, fontsize=13, render_mode=3)
    else:
        page = doc.new_page()
        for i, z in enumerate(zeilen(d, seite)):
            page.insert_text((60, 80 + 24 * i), z, fontsize=13)


def bild(page):
    return hashlib.sha256(page.get_pixmap(dpi=50, alpha=False).samples).hexdigest()


def baue_stapel(pfad, docs, marke):
    import pymupdf
    import qrcode
    buf = io.BytesIO()
    qrcode.make(marke).save(buf, format='PNG')
    qr = buf.getvalue()
    seiten = {}
    with pymupdf.open() as doc:
        for n, d in enumerate(docs):
            if n:
                for _ in range(2):
                    doc.new_page().insert_image(pymupdf.Rect(150, 200, 450, 500), stream=qr)
            erste = len(doc)
            for s in range(1, d['seiten'] + 1):
                schreibe_seite(doc, d, s)
                if d['duplex_leer']:
                    doc.new_page()
            seiten[d['id']] = [i for i in range(erste, len(doc)) if not (d['duplex_leer'] and (i - erste) % 2)]
        doc.save(pfad)
    with pymupdf.open(pfad) as doc:
        return {k: [bild(doc[i]) for i in v] for k, v in seiten.items()}


class Modell:
    """Simulierte KI: antwortet nur anhand der im Text stehenden Kennung mit den Werten des Sollmanifests."""

    def __init__(self, docs):
        self.docs, self.aufrufe, self.aktuell = {d['id']: d for d in docs}, 0, None

    def __call__(self, model, system, payload, schema):
        self.aufrufe += 1
        data = json.loads(payload)
        text = json.dumps(data, ensure_ascii=False)
        hit = re.search(r'\b7\d{3}\b', text)
        if hit:
            self.aktuell = self.docs.get(hit.group(0), self.aktuell)
        d, props = self.aktuell, schema['properties']
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        if 'sender_ref' in props:
            if d['ohne_absender']:
                return {'absender': '', 'sender_ref': '', 'dokumentart': '', 'betreff': '', 'subject_ref': ''}
            return {'absender': d['absender'], 'sender_ref': key, 'dokumentart': d['art'],
                    'betreff': f"{d['art']} {d['id']}", 'subject_ref': key}
        if 'issuer' in props:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'verdict' in props:
            return {'verdict': 'confirmed'}
        if 'selection' in props:
            o = next((x for x in data.get('options') or [] if x.get('value') == d['datum'] or x.get('precision') == 'day'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'route' in props:
            return {'route': d['route'], 'entity': None}
        return {k: '' for k in props}


def speicher_und_handles():
    """(belegter Speicher in MB, offene Handles/Dateien) - soweit die Plattform das hergibt."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ('PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                                               'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                                               'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        k32, psapi = ctypes.WinDLL('kernel32'), ctypes.WinDLL('psapi')
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        h = k32.GetCurrentProcess()
        c = PMC()
        c.cb = ctypes.sizeof(c)
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo(h, ctypes.byref(c), c.cb)
        n = wintypes.DWORD()
        k32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        k32.GetProcessHandleCount(h, ctypes.byref(n))
        return round(c.WorkingSetSize / 1e6, 1), n.value
    try:
        rss = int(Path('/proc/self/statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
        return round(rss / 1e6, 1), len(os.listdir('/proc/self/fd'))
    except OSError:
        return None, None


def lauf(wurzel, anzahl):
    import archive_location
    import pymupdf
    import ki_scan_base as base
    import ki_scan as scan
    import ki_scan_archive as arc
    import ki_scan_betrieb as betrieb
    import ki_scan_db as kdb
    import Selbsttest_KI_Scan as fx

    root = Path(wurzel)
    for folder in ('Programm', '00_Eingang', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp'):
        (root / folder).mkdir(parents=True, exist_ok=True)
    shutil.copy(HIER / 'Selbsttest_Kategorien.json', root / 'Programm' / 'kategorien.json')
    docs = manifest(anzahl)
    archiv = fx.eigener_archivordner(root, *sorted({d['absender'] for d in docs}))
    ergebnisse = lambda: sorted(p.name for o in (archiv, root / '02_Pruefen') for p in o.rglob('*.pdf'))
    einstellungen = base.load_settings(root)
    einstellungen.update(leere_seiten_entfernen=True, _leere_seiten_freigabe=base.BLANK_CONSENT)
    base.atomic_json(root / 'Programm' / base.SETTINGS_FILE, einstellungen)
    assert base.load_settings(root)['leere_seiten_entfernen'] is True
    kdb.startup(root)

    modell = Modell(docs)
    stapel = sorted({d['stapel'] for d in docs})
    soll_seiten, originale, messung = {}, {}, []
    start = time.monotonic()
    import contextlib
    ohne_windows = [] if os.name == 'nt' else [patch.object(scan, 'publish', fx.portable_publish),
                                              patch.object(scan, 'create_json', fx.portable_json)]
    with contextlib.ExitStack() as stapelweise:
        for p in ohne_windows:
            stapelweise.enter_context(p)
        def verarbeite(pfad, name):
            t = time.monotonic()
            ok = scan.process(pfad, root, modell)
            mb, handles = speicher_und_handles()
            messung.append({'stapel': name, 'ok': bool(ok), 's': round(time.monotonic() - t, 1), 'speicher_mb': mb,
                            'handles': handles, 'eingang_wartend': len(list((root / '00_Eingang').glob('*.pdf')))})
            return ok

        sicher = None                         # nur Stapel 1 wird fuer das Wiedereinlegen gebraucht
        for s in stapel:
            teil = [d for d in docs if d['stapel'] == s]
            pfad = root / '00_Eingang' / f'Scan_Stapel_{s:02d}_mit_einem_laengeren_Namen_zur_Pfadpruefung.pdf'
            soll_seiten.update(baue_stapel(pfad, teil, scan.MARK))
            if s == 1:
                sicher = pfad.read_bytes()
            originale[base.sha256(pfad)] = s
            assert verarbeite(pfad, str(s)), f'Stapel {s} nicht verarbeitet'
        # absichtliche Kopien: dasselbe Dokument als eigener Stapel (anderer Dateiinhalt) -> zweites Exemplar in der Pruefung erwartet
        for d in [d for d in docs if d['kopie']]:
            pfad = root / '00_Eingang' / f"Kopie_{d['id']}.pdf"
            baue_stapel(pfad, [d], scan.MARK)
            originale[base.sha256(pfad)] = 'kopie'
            assert verarbeite(pfad, 'Kopie ' + d['id'])
        # Wiedereinlegen eines bereits verarbeiteten Stapels (identische Bytes): keine neuen Dokumente
        vorher = ergebnisse()
        pfad = root / '00_Eingang' / 'Scan_Stapel_01_erneut.pdf'
        pfad.write_bytes(sicher)
        verarbeite(pfad, '1 erneut')
        doppelt = ergebnisse()
        # beschaedigte Eingangsdatei: kontrolliert zurueckgestellt
        kaputt = root / '00_Eingang' / 'defekt.pdf'
        kaputt.write_bytes(b'%PDF-1.7 abgebrochen')
        kaputt_sha = base.sha256(kaputt)
        assert verarbeite(kaputt, 'defekt'), 'beschaedigte Datei haelt die Verarbeitung an'

    dauer = round(time.monotonic() - start, 1)
    # ---------------- Schlussbilanz (W28)
    arc.ArchiveIndex(root).refresh()
    wo, gruppen = {}, {}
    for ordner, zustand in ((archiv, 'abgelegt'), (root / '02_Pruefen', 'pruefung')):
        for p in ordner.rglob('*.pdf'):
            if zustand == 'pruefung' and base.sha256(p) == kaputt_sha:
                continue                      # nicht lesbar; ihr Verbleib wird unten geprueft
            with pymupdf.open(p) as doc:
                for i, page in enumerate(doc):
                    wo.setdefault(bild(page), []).append((zustand, p, i))
    fehler, endzustand = [], Counter()
    for d in docs:
        hashes = soll_seiten[d['id']]
        erwartet = 2 if d['kopie'] else 1
        orte = [wo.get(h, []) for h in hashes]
        if any(len(o) != erwartet for o in orte):
            fehler.append(f"{d['id']}: Seiten {[len(o) for o in orte]} mal gefunden, erwartet {erwartet}")
            continue
        dateien = {o[0][1] for o in orte} if erwartet == 1 else {x[1] for o in orte for x in o}
        if len(dateien) != erwartet or any([x[2] for o in orte for x in o if x[1] == p] != list(range(len(hashes)))
                                          for p in dateien):
            fehler.append(f"{d['id']}: Seitenfolge oder Trennung falsch")
        zustaende = {x[0] for o in orte for x in o}
        soll = 'pruefung' if d['ohne_absender'] else 'abgelegt'
        erlaubt = {soll, 'pruefung'} if d['kopie'] else {soll}      # a copy of a filed document goes to review (#4)
        if zustaende != erlaubt:
            fehler.append(f"{d['id']}: Endzustand {sorted(zustaende)} statt {sorted(erlaubt)}")
        endzustand[soll] += 1
        gruppen[d['id']] = sorted(archive_location.short_path(root, p) for p in dateien)
    fremd = len(wo) - len({h for v in soll_seiten.values() for h in v})
    if fremd:
        fehler.append(f'{fremd} unerwartete Seiteninhalte in der Ablage')
    orig = Counter(base.sha256(p) for p in (root / '03_Originale').rglob('*.pdf'))
    fehlt = [s for h, s in originale.items() if not orig[h]]
    if fehlt:
        fehler.append(f'Originale fehlen: {fehlt}')
    if vorher != doppelt:
        fehler.append('Wiedereinlegen erzeugte neue Dokumente')
    zurueck = Counter(p.relative_to(root).parts[0] for p in root.rglob('*.pdf') if base.sha256(p) == kaputt_sha)
    if zurueck != {'02_Pruefen': 1, '03_Originale': 1}:
        fehler.append(f'beschaedigte Eingangsdatei: erwartet je einmal in Pruefung und Originalen, gefunden {dict(zurueck)}')
    endzustand['zurueckgestellt'] = zurueck['02_Pruefen']
    offen = base.open_batches(root)
    journale = base.CorrectionJournal(root).incomplete()
    if offen or journale:
        fehler.append(f'offene Stapel {len(offen)}, unaufgeloeste Vorgaenge {len(journale)}')
    pr = betrieb.startpruefung(root)
    if pr['blockiert']:
        fehler.append('Startpruefung blockiert: ' + ', '.join(b['code'] for b in pr['befunde']))
    index = kdb.documents(root, with_text=False)
    fertig = sum(1 for _ in archiv.rglob('*.pdf'))
    if len(index) != fertig:
        fehler.append(f'Index {len(index)} Eintraege, Archiv {fertig} Dateien')
    ids = [e.get('id') for e in index.values() if e.get('id')]
    if len(ids) != len(set(ids)):
        fehler.append('doppelte Dokument-IDs im Index')
    ohne_treffer = [d['id'] for d in docs if not d['ohne_absender']
                    and not any(d['id'] in rel or d['id'] in json.dumps(e.get('xmp') or {}) for rel, e in index.items())]
    if ohne_treffer:
        fehler.append(f'nicht auffindbar: {ohne_treffer[:5]}')
    speicher = [m['speicher_mb'] for m in messung if m['speicher_mb']]
    handles = [m['handles'] for m in messung if m['handles']]
    return {'build': base.BUILD, 'plattform': platform.platform(), 'python': platform.python_version(),
            'ki': 'SIMULIERT', 'dokumente_soll': len(docs), 'seiten_soll': sum(d['seiten'] for d in docs),
            'kopien_soll': sum(d['kopie'] for d in docs), 'stapel': len(messung), 'dauer_s': dauer,
            'modellaufrufe': modell.aufrufe, 'endzustaende': dict(endzustand),
            'speicher_mb_erste_letzte_max': [speicher[0], speicher[-1], max(speicher)] if speicher else None,
            'handles_erste_letzte_max': [handles[0], handles[-1], max(handles)] if handles else None,
            'warteschlange_max': max(m['eingang_wartend'] for m in messung), 'fehler': fehler, 'messung': messung,
            'manifest': docs, 'ablage': gruppen}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--dokumente', type=int, default=110)
    ap.add_argument('--ordner', type=Path)
    ap.add_argument('--bericht', type=Path)
    a = ap.parse_args()
    tmp = None
    if a.ordner:
        if a.ordner.exists() and any(a.ordner.iterdir()):
            print('Der Ordner muss neu oder leer sein:', a.ordner)
            return 2
        wurzel = a.ordner / 'KI-Scan-Dauerlauf'
    else:
        tmp = tempfile.mkdtemp(prefix='KI-Scan-W26-')
        wurzel = Path(tmp) / 'KI-Scan-Dauerlauf'
    os.environ['KI_SCAN_ROOT'] = str(wurzel)
    sys.path.insert(0, str(HIER))
    logging.disable(logging.INFO)
    r = lauf(wurzel, a.dokumente)
    if a.bericht:
        a.bericht.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in r.items() if k not in ('messung', 'manifest', 'ablage')}, ensure_ascii=False, indent=1))
    print('Bilanz ausgeglichen.' if not r['fehler'] else 'Bilanz NICHT ausgeglichen.')
    if tmp and not r['fehler']:
        shutil.rmtree(tmp, ignore_errors=True)
    elif tmp:
        print('Daten zur Analyse belassen:', wurzel)
    return 0 if not r['fehler'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
