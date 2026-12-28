"""KI-Scan V4.8.0 OCR-Benchmark und Vorbereitung des Vergleichstests (Abschnitt 15.2, F53, F94, R06). Ohne KI.

  --ocr ORDNER          OCR-Einstellungen vergleichen (Laufzeit, Kennzahlen, Treffer gegen Referenzwerte).
                        Gleiche Seiten aus Brother und NAPS2: Dateinamen mit _brother bzw. _naps2 enden lassen (F53).
                        Optional referenz.csv (datei;feld;wert) mit am Dokument bestaetigten Werten.
  --vorbereiten ORDNER  Testkopien aus dem Archiv: v473_ergebnis.csv aus Dateiname/XMP schreiben und
                        erwartet_vorlage.csv zum visuellen Bestaetigen (R06). Danach: Werte pruefen, korrigieren,
                        Spalte visuell_bestaetigt = ja, als erwartet.csv speichern; dann KI-Scan-V480-Vergleichstest.cmd.
Schreibt nur neue Berichtsdateien in den angegebenen Ordner; die PDFs bleiben unveraendert.
"""
import argparse
import csv
import datetime as dt
import re
import sys
import time
from pathlib import Path
import ki_scan_base_v480 as base
import ki_scan_ocr_v480 as ocr

CONFIGS = [('deu_fast', {'ocr_sprachen': 'deu_gezielt', 'ocr_modelle': 'fast'}),
           ('alle_fast', {'ocr_sprachen': 'alle', 'ocr_modelle': 'fast'}),
           ('deu_best', {'ocr_sprachen': 'deu_gezielt', 'ocr_modelle': 'best'})]
FIELDS = ('datum', 'absender', 'dokumentart', 'betreff', 'archivpfad')


def norm(s):
    return ' '.join(re.sub(r'[^0-9a-zäöüéèàß]+', ' ', (s or '').casefold()).split())


def read_reference(folder):
    path = folder / 'referenz.csv'
    ref = {}
    if path.exists():
        with path.open(encoding='utf-8-sig', newline='') as f:
            for r in csv.DictReader(f, delimiter=';'):
                ref.setdefault(r['datei'].strip(), []).append((r['feld'].strip(), r['wert'].strip()))
    return ref


def ocr_benchmark(folder, root=base.ROOT, out=print, configs=CONFIGS):
    folder = Path(folder)
    pdfs = sorted(folder.glob('*.pdf'))
    if not pdfs:
        raise ValueError('Keine PDFs im Ordner')
    before = {p: base.sha256(p) for p in pdfs}
    ref = read_reference(folder)
    rows, failures = [], []
    for label, cfg in configs:
        if cfg['ocr_modelle'] == 'best' and not (Path(root) / 'Software' / 'tessdata_best').is_dir():
            out(f'{label}: uebersprungen (Software\\tessdata_best nicht vorhanden)')
            continue
        settings = dict(base.DEFAULTS, **cfg, ocr_strategie='immer_neu')
        t = time.monotonic()
        try:
            engine = ocr.OcrEngine(settings, root, strict=True)
        except ocr.OcrConfigError as exc:  # R17: nicht stillschweigend mit Kennzahl 0 weiterlaufen
            out(f'{label}: FEHLER {exc}. Ordner configs und tessconfigs aus dem Tesseract-Ordner tessdata kopieren.')
            failures.append(label)
            continue
        results = engine.run(pdfs)
        seconds = time.monotonic() - t
        for pdf, res in zip(pdfs, results):
            text = '\n'.join(p.ocr_text or p.scanner_text for p in res.pages)
            scanner = '\n'.join(p.scanner_text for p in res.pages)
            chosen = '\n'.join(p.text for p in res.pages)
            hits = [(f, v, norm(v) in norm(text), norm(v) in norm(scanner), norm(v) in norm(chosen)) for f, v in ref.get(pdf.name, [])]
            errors = sum(bool(p.error) for p in res.pages)
            invalid = res.invalid_pages()
            if errors or invalid:   # K15 (B03): ungueltige OCR-Ausgabe nie als Messwert 0 werten
                failures.append(f'{label}:{pdf.name}' + (':ungueltige_ocr' if invalid else ''))
            recognized = sum(bool(p.ocr_q) for p in res.pages)
            q = [p.ocr_q for p in res.pages if p.ocr_q]
            sq = [p.scanner_q for p in res.pages if p.scanner_q and p.scanner_q['zeichen'] >= 25]
            src = 'brother' if pdf.stem.lower().endswith('_brother') else 'naps2' if pdf.stem.lower().endswith('_naps2') else ''
            rows.append({'einstellung': label, 'datei': pdf.name, 'scansoftware': src, 'seiten': len(res.pages),
                         'ocr_sekunden': round(sum(p.seconds for p in res.pages), 2) if recognized else '',
                         'scan_seiten': sum(p.kind == 'scan' for p in res.pages), 'ocr_seiten_erkannt': recognized,
                         'ocr_ungueltig': len(invalid),
                         'ocr_score_mittel': round(sum(x['score'] for x in q) / len(q), 1) if q else '',
                         'scanner_score_mittel': round(sum(x['score'] for x in sq) / len(sq), 1) if sq else '',
                         'konfidenz_mittel': round(sum(x.get('konfidenz_mittel') or 0 for x in q) / len(q), 1) if q else '',
                         'gewaehlt_tesseract': sum(p.source == 'tesseract' for p in res.pages), 'abweichungen': len(res.all_conflicts()),
                         'referenz_felder': len(hits), 'treffer_ocr': sum(h[2] for h in hits), 'treffer_scanner': sum(h[3] for h in hits),
                         'treffer_auswahl': sum(h[4] for h in hits), 'ocr_fehler': errors,
                         'auswahl_gruende': ','.join(sorted({p.reason for p in res.pages if p.reason})),
                         'gesamt_sekunden_einstellung': round(seconds, 1)})
        mine = [r for r in rows if r['einstellung'] == label]
        if any(r['scan_seiten'] for r in mine) and not any(r['ocr_seiten_erkannt'] for r in mine):
            out(f'{label}: KEINE Seite neu erkannt - keine Messwerte (nicht als 0 werten).')
            failures.append(f'{label}:keine_ocr')
        out(f'{label}: {len(pdfs)} Datei(en) in {seconds:.1f} s')
    if any(base.sha256(p) != h for p, h in before.items()):
        raise RuntimeError('Testdatei veraendert')
    target = folder / f"OCR-Benchmark-{dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.csv"
    with target.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, list(rows[0]) if rows else ['einstellung'], delimiter=';')
        w.writeheader()
        w.writerows(rows)
    out(f'Bericht: {target}')
    pairs = {}
    for r in rows:
        if r['scansoftware']:
            key = (r['einstellung'], re.sub(r'_(brother|naps2)$', '', Path(r['datei']).stem, flags=re.I))
            pairs.setdefault(key, {})[r['scansoftware']] = r
    for (label, stem), p in sorted(pairs.items()):
        if len(p) == 2:
            out(f"F53 {label} {stem}: Scannertext-Score Brother {p['brother']['scanner_score_mittel']} / NAPS2 {p['naps2']['scanner_score_mittel']}; "
                f"Referenztreffer Scannertext Brother {p['brother']['treffer_scanner']} / NAPS2 {p['naps2']['treffer_scanner']}")
    if failures:
        out('FEHLER: OCR-Benchmark unvollstaendig: ' + ', '.join(failures))
    return target, rows, failures


def textlayer_probe(folder, root=base.ROOT, out=print, settings=None):
    """K5-04 (Auftrag Abschnitt 9): lokale Ursachenpruefung der Textebene an vorhandenen PDFs. Fuer jede Seite mit
    neuer OCR wird die Uebernahme in einer temporaeren Kopie versucht (Originale bleiben unveraendert). Ausgabe je Seite:
    Seitenart, Analysequelle, Drehung, vorhandene Scanner-Ebene, Ergebnis und Grundcode - ohne Dokumenttext."""
    import tempfile
    import pymupdf
    folder = Path(folder)
    if settings is None:
        try:
            settings = base.load_settings(root)  # wie die Installation (z.B. ocr_modelle = best)
        except Exception:
            settings = {}
    settings = dict(base.DEFAULTS, **settings, ocr_strategie='immer_neu')
    engine = ocr.OcrEngine(settings, root)
    pdfs = sorted(p for p in folder.glob('*.pdf'))
    before = {p: base.sha256(p) for p in pdfs}
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for pdf, res in zip(pdfs, engine.run(pdfs)):
            with pymupdf.open(pdf) as doc:
                meta = [(pg.rotation, bool(pg.get_text().strip())) for pg in doc]
            for pg in res.pages:  # Probe: jede Seite mit neuer OCR, unabhaengig von der Auswahl
                pg.source = 'tesseract' if pg.words and pg.kind == 'scan' else pg.source
            _, changed, notes = ocr.embed_text_layer(pdf, Path(tmp) / (pdf.stem + '-probe.pdf'), res)
            why = {n['seite']: n for n in notes}
            for pg in res.pages:
                rot, had = meta[pg.page - 1]
                n = why.get(pg.page, {})
                rows.append({'datei': pdf.name, 'seite': pg.page, 'art': pg.kind, 'drehung': rot, 'scanner_ebene': 'ja' if had else 'nein',
                             'ocr_woerter': len(pg.words), 'nicht_latin1': len(ocr.layer_text(' '.join(w.text for w in pg.words))[1]),
                             'ergebnis': 'uebernommen' if pg.page in changed else ('rueckfall' if n else 'nicht_versucht'),
                             'grundcode': n.get('code', ''), 'grund': n.get('grund', '')})
    assert all(base.sha256(p) == h for p, h in before.items()), 'Original veraendert'
    target = folder / f"Textebene-Probe-{dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.csv"
    with target.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, list(rows[0]) if rows else ['datei'], delimiter=';')
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        out(f"{r['datei']} S.{r['seite']}: {r['art']}, Drehung {r['drehung']}, Scanner-Ebene {r['scanner_ebene']}, "
            f"{r['ergebnis']} {r['grundcode']} {r['grund']}".rstrip())
    out(f'Geschrieben: {target} (nur Codes und Zahlen, kein Dokumenttext)')
    return target, rows


def prepare_comparison(folder, out=print):
    """R06: V4.7.3-Ergebnis aus Dateiname und XMP der Testkopien; Vorlage zum visuellen Bestaetigen."""
    import ki_scan_v480 as scan
    folder = Path(folder)
    rows = []
    for pdf in sorted(folder.glob('*.pdf')):
        x = scan.read_xmp(pdf)
        m = re.match(r'^(\d{4}-\d{2}-\d{2})_', pdf.name)
        rows.append({'datei': pdf.name, 'datum': m.group(1) if m else '', 'absender': x.get('provider', ''),
                     'dokumentart': x.get('documentType', ''), 'betreff': x.get('subject', ''), 'archivpfad': x.get('archivePath', '')})
    for name, extra in (('v473_ergebnis.csv', {}), ('erwartet_vorlage.csv', {'visuell_bestaetigt': ''})):
        target = folder / name
        if target.exists():
            out(f'{name} existiert bereits; nicht ueberschrieben.')
            continue
        with target.open('x', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, ['datei', *FIELDS, *extra], delimiter=';')
            w.writeheader()
            w.writerows([{**r, **extra} for r in rows])
        out(f'Geschrieben: {target}')
    out('Naechster Schritt: erwartet_vorlage.csv am Dokument pruefen, korrigieren, visuell_bestaetigt = ja, als erwartet.csv speichern.')
    return rows


def selftest():
    import tempfile
    import pymupdf
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, hidden in (('seite_brother.pdf', 'Muster AG Rechnung 01.12.2026'), ('seite_naps2.pdf', 'Mu$ter A# Rech%ung')):
            with pymupdf.open() as d:
                src = pymupdf.open()
                pg = src.new_page()
                pg.insert_text((72, 100), 'Muster AG Rechnung vom 01.12.2026', fontsize=14)
                png = pg.get_pixmap(dpi=150).tobytes('png')
                p = d.new_page()
                p.insert_image(p.rect, stream=png)
                p.insert_text((72, 100), hidden, fontsize=14, render_mode=3)
                d.save(folder / name)
        (folder / 'referenz.csv').write_text('datei;feld;wert\nseite_brother.pdf;absender;Muster AG\nseite_naps2.pdf;absender;Muster AG\n',
                                             encoding='utf-8-sig')
        lines = []
        target, rows, failures = ocr_benchmark(folder, root=folder, out=lines.append, configs=CONFIGS[:1])
        assert target.exists() and all(r['treffer_ocr'] == 1 for r in rows)
        assert {r['scansoftware']: r['treffer_scanner'] for r in rows} == {'brother': 1, 'naps2': 0}
        assert any(l.startswith('F53 deu_fast seite:') for l in lines), lines
        assert not failures and all('treffer_auswahl' in r for r in rows)
        # R17: tessdata_best ohne configs/tessconfigs -> Fehler und Exitcode 2 statt Kennzahl 0
        best = folder / 'Software' / 'tessdata_best'
        best.mkdir(parents=True)
        for lang in ('deu', 'eng', 'fra', 'ita'):
            (best / f'{lang}.traineddata').write_bytes(b'x')
        lines = []
        _, rows2, failures = ocr_benchmark(folder, root=folder, out=lines.append, configs=CONFIGS[2:])
        assert failures == ['deu_best'] and not rows2 and any('configs/tsv' in l and 'tessconfigs/' in l for l in lines), lines
        assert ocr.tessdata_problems(best) == ['configs/tsv', 'tessconfigs/']
        (best / 'configs').mkdir()
        (best / 'configs' / 'tsv').write_text('tessedit_create_tsv 1')
        (best / 'tessconfigs').mkdir()
        assert ocr.tessdata_problems(best) == []
        # K5-04: Textebenen-Probe, Originale unveraendert, nur Codes
        lines = []
        target, probe = textlayer_probe(folder, root=folder, out=lines.append, settings={})
        assert target.exists() and probe and all(r['ergebnis'] in ('uebernommen', 'rueckfall', 'nicht_versucht') for r in probe)
        assert all('Muster' not in v for r in probe for v in map(str, r.values()) if v != r['datei']), probe
    print('V4.8.0 OCR-Benchmark Selbsttest OK.')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--ocr', type=Path)
    g.add_argument('--vorbereiten', type=Path)
    g.add_argument('--selbsttest', action='store_true')
    g.add_argument('--textebene', type=Path, help='Ursachenpruefung der Textebene an vorhandenen PDFs (K5-04)')
    a = p.parse_args(argv)
    if a.selbsttest:
        selftest()
    elif a.ocr:
        _, _, failures = ocr_benchmark(a.ocr)
        if failures:
            return 2  # R17: Fehler nicht mit Exitcode 0 melden
    elif a.textebene:
        textlayer_probe(a.textebene)
    else:
        prepare_comparison(a.vorbereiten)
    return 0


if __name__ == '__main__':
    sys.exit(main())
