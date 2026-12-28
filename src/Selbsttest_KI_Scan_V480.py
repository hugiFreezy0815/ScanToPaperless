"""KI-Scan V4.8.0 Regressionstests. Nur synthetische Dokumente, keine Ollama-Anfragen, keine echten Dokumente.

  --portable   Windows-Ablage wird simuliert (Entwicklung, Linux)
  --windows    echte Windows-Ablage (vom Installer auf dem Zielsystem verwendet)
Benoetigt Tesseract (Deutsch) fuer die OCR-Tests. Jede Pruefung nennt die Anforderung (F.., AP.., R..).
"""
import argparse
import base64
import io
import csv
import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
RESULTS = []


def ok(req, text):
    RESULTS.append((req, text))
    print(f'  [{req}] {text}')


def portable_publish(src, folder, stem):
    for i in range(1, 100):
        d = Path(folder) / (stem + ('' if i == 1 else f'_{i:03d}') + '.pdf')
        try:
            with d.open('xb') as f:
                f.write(Path(src).read_bytes())
        except FileExistsError:
            continue
        return d
    raise RuntimeError('kein freier Name')


def portable_json(path, value):
    with Path(path).open('w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)  # mehrzeilig wie ki_scan_v46.atomic_json (R14)


def emulate_crlf():
    """R14: Windows-Textmodus nachbilden - jedes Schreiben im Textmodus wandelt \\n in \\r\\n (wie open() unter Windows)."""
    import builtins
    original = io.open

    def open_crlf(file, mode='r', buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
        if 'b' not in mode and any(c in mode for c in 'wax+') and newline is None:
            newline = '\r\n'
        return original(file, mode, buffering, encoding, errors, newline, closefd, opener)
    io.open = builtins.open = open_crlf
    os.environ['KI_SCAN_TEST_CRLF'] = '1'  # gilt auch fuer Kindprozesse


def driver(spec):
    """Kindprozess fuer Tests mit hartem Abbruch (KI_SCAN_FEHLERTEST=schritt:exit)."""
    if os.environ.get('KI_SCAN_TEST_CRLF') == '1':
        emulate_crlf()
    spec = json.loads(spec)
    sys.path.insert(0, str(HERE))
    import ki_scan_v46 as v46
    import ki_scan_base_v480 as base
    import ki_scan_v480 as scan
    import ki_scan_actions_v480 as actions
    if spec['portable']:
        scan.publish = portable_publish
        v46.atomic_json = portable_json
    root = Path(spec['root'])
    if spec['aufgabe'] == 'ruecknahme':
        base.CorrectionJournal(root).undo(spec['id'])
        return 0
    if spec['aufgabe'] == 'sperre_halten':
        import time
        with base.write_lock(root, 10):
            Path(spec['signal']).write_text('ja')
            time.sleep(spec['sekunden'])
        return 0
    if spec['aufgabe'] == 'langsame_korrektur':
        import time
        with base.CorrectionJournal(root).transaction('test', 'langsame Korrektur') as tx:
            tx.json_set(Path(spec['datei']), ['wert'], 'neu')
            Path(spec['signal']).write_text(tx.id)
            time.sleep(spec['sekunden'])
        return 0
    if spec['aufgabe'] == 'verarbeiten':
        scan.process(Path(spec['pdf']), root, FakeModel())
    else:
        settings = base.load_settings(root)
        item = next(r for r in actions.review_documents(root) if r['pdf'].name == spec['pdf'])
        actions.finalize_review(root, item, spec['werte'], scan.runtime_config(root, settings), settings)
    return 0


IDENT = {'Mustertel': ('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026', 'wohnen_telekom', None),
         'Korvi': ('Swiss lmport AG', 'Rechnung', 'Rechnung Korvi 4KT Privilege Launch Edition AWD', 'auto_kauf',
                   'Korvi 4KT Privilege Launch Edition AWD'),
         'Versicherung': ('Muster Versicherung AG', 'Versicherungsschein', 'Versicherungsschein Hausrat 2026', 'vers_hausrat', None),
         'Steueramt': ('Stadt Ruebendorf', 'Veranlagungsverfuegung',
                       'Veranlagungsverfuegung Direkte Bundessteuer Veranlagung Steuerperiode 2025', 'steuer', None)}


class FakeModel:
    """Antwortet je nach Schema wie ein gut funktionierendes Modell; zaehlt Aufrufe je Modell."""

    def __init__(self):
        self.calls = []

    def __call__(self, model, system, payload, schema):
        data = json.loads(payload)
        self.calls.append((model, system[:60]))
        src = data.get('source', data) if isinstance(data, dict) else {}
        text = json.dumps(data, ensure_ascii=False)
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        which = next((k for k in IDENT if k in text), None)
        props = schema['properties']
        if 'sender_ref' in props:
            if not which:
                return {'absender': '', 'sender_ref': '', 'dokumentart': '', 'betreff': '', 'subject_ref': ''}
            a, d, b, *_ = IDENT[which]
            if which == 'Korvi' and 'Swiss Import' in text:
                a = 'Swiss Import AG'  # wie ein echtes Modell: Aussteller so, wie er im erhaltenen Text steht
            return {'absender': a, 'sender_ref': key, 'dokumentart': d, 'betreff': b, 'subject_ref': key}
        if 'issuer' in props:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'verdict' in props:
            return {'verdict': 'confirmed'}
        if 'selection' in props:
            opts = data.get('options') or []
            first = next((o for o in opts if o['precision'] == 'day'), None)
            return {'selection': first['id'] if first else '', 'role': 'issue' if first else 'uncertain'}
        if 'route' in props:
            *_, route, entity = IDENT[which]
            return {'route': route, 'entity': entity}
        return {k: '' for k in props}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--windows', action='store_true')
    mode.add_argument('--portable', action='store_true')
    p.add_argument('config', type=Path, nargs='?', default=HERE / 'kategorien.json')
    p.add_argument('--crlf', action='store_true', help='Windows-Zeilenenden nachbilden (Pruefung unter Linux, R14)')
    args = p.parse_args()
    if args.crlf:
        emulate_crlf()
    if args.windows and os.name != 'nt':
        raise RuntimeError('Windows erforderlich')
    sys.path.insert(0, str(HERE))
    import pymupdf
    import qrcode
    import ki_scan_v45 as legacy
    import ki_scan_v46 as v46
    import ki_scan_base_v480 as base
    import ki_scan_ocr_v480 as ocr
    import ki_scan_model_v480 as model
    import ki_scan_rules_v480 as rules
    import ki_scan_naming_v480 as naming
    import ki_scan_scoring_v480 as scoring
    import ki_scan_core_v480 as core
    import ki_scan_v480 as scan
    import ki_scan_actions_v480 as actions
    import ki_scan_names_v472 as names
    import ki_scan_text_v46, ki_scan_date_v46, ki_scan_ocr_v46, ki_scan_identity_v46_r26

    print('Modultests')
    for module in (ki_scan_text_v46, ki_scan_date_v46, ki_scan_ocr_v46, ki_scan_identity_v46_r26, names):
        module.selftest()
    ok('F01-F03/F12/F15-F18', 'Namensregister V4.7.2 unveraendert (Rechtsformen, Trennregeln, gepruefte Typaenderung)')
    core.selftest()
    ok('F08/F11', 'Datumsregeln unveraendert (Briefdatum nur Kandidat, unplausible Jahre ausgeschlossen)')
    ocr.selftest()
    ok('F98-F100/F115/R03', 'OCR: Bewertung unabhaengig von Textlaenge, leere/digitale/Scanseiten, Textebene aus vorhandenem Ergebnis')
    ok('R10', 'Textebene: Rueckpruefung je Seite (Woerter, Reihenfolge, keine Verdopplung, Sonderzeichen); bei Abweichung Rueckfall ohne Textebene')
    ok('R15', 'OCR-Auswahl: abweichende Stellen fuer beide Lesarten nach gleichen Regeln beurteilt (Datum, Verwechslung, Fehlzeichen, '
              'Bestaetigung im Dokument); entscheidet vor Gesamtkennzahl, ohne Laengen- oder Modellbevorzugung')
    ok('R17', 'tessdata_best ohne configs/tessconfigs erkannt: Standardmodelle mit Hinweis bzw. Fehler; leere OCR einer Textseite = OCR_LEER')
    model.selftest()
    ok('F54/F55/R04', 'Prompt Dokument vor Aufgabe; Wiederverwendung nur bei identischem Aufruf im selben Dokument; Cache als "nicht direkt messbar"')
    rules.selftest()
    ok('AP4.01/AP4.02/AP4.06/R01', 'Datumskandidaten geordnet statt verworfen; Fahrzeugcodes getrennt; Kategorie-Gedaechtnis eindeutig und korrigierbar')
    naming.selftest()
    ok('F76-F80/AP5.04', 'Dateinamen: Dokumentart unveraendert, Wiederholungen/Fuellwoerter/Empfaenger entfernt, kein Wortabbruch, Pfadlaenge')
    ok('R12', 'Kuerzung ohne Informationsverlust: Versicherungs-/Vertrags-/Steuerarten, Fahrzeugvarianten, Nachtrag, Beilage, Monat/Jahr bleiben; sonst Pruefung PFAD_ZU_LANG')
    scoring.selftest()
    ok('F32-F34/R06', 'Vergleich: nur visuell bestaetigte Referenzen, manuelle Urteile haben Vorrang, kein Ueberschreiben')

    def qr_png(text):
        s = io.BytesIO()
        qrcode.make(text).save(s, format='PNG')
        return s.getvalue()

    def image_page(doc, lines, hidden=None):
        tmp = pymupdf.open()
        pg = tmp.new_page()
        for i, ln in enumerate(lines):
            pg.insert_text((60, 80 + 22 * i), ln, fontsize=13)
        png = pg.get_pixmap(dpi=200).tobytes('png')
        tmp.close()
        page = doc.new_page()
        page.insert_image(page.rect, stream=png)
        for i, ln in enumerate(hidden or []):
            page.insert_text((60, 80 + 22 * i), ln, fontsize=13, render_mode=3)

    def separator(doc):
        for _ in range(2):  # doppelseitiges Trennblatt
            doc.new_page().insert_image(pymupdf.Rect(150, 150, 450, 450), stream=qr_png(legacy.MARK))

    SKIP = ('Programm/Korrekturen/', 'Programm/Korrektur-Sicherungen/', 'Programm/Wiederholungen/', 'Programm/Stapel/', '05_Temp/')

    def snap(root):
        out = {}
        for f in Path(root).rglob('*'):
            rel = f.relative_to(root).as_posix()
            if f.is_file() and not rel.startswith(SKIP) and not rel.endswith(('.log', '.lock')) and 'status' not in f.name.lower():
                out[rel] = f.read_bytes()
        return out

    def diff_snap(a, b):
        return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))

    def run_driver(spec, fault):
        import subprocess
        env = dict(os.environ, KI_SCAN_FEHLERTEST=fault)
        r = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), '--treiber', json.dumps(spec)], env=env,
                           capture_output=True, text=True, timeout=1800)
        if r.returncode not in (0, 9):
            print(r.stdout[-3000:], r.stderr[-3000:])
        return r.returncode

    def start_driver(spec):
        import subprocess
        env = {k: v for k, v in os.environ.items() if k != 'KI_SCAN_FEHLERTEST'}
        return subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--treiber', json.dumps(spec)], env=env)

    def wait_for(path, limit=120):
        import time
        end = time.monotonic() + limit
        while not Path(path).exists():
            if time.monotonic() > end:
                raise AssertionError('Kindprozess hat Signal nicht gesetzt')
            time.sleep(0.05)

    def make_root(work):
        root = work / 'root'
        for n in ('00_Eingang', 'Programm'):
            (root / n).mkdir(parents=True)
        shutil.copy(args.config, root / 'Programm' / 'kategorien.json')
        return root

    print('Ablauf und Korrekturen')
    with tempfile.TemporaryDirectory(prefix='KI-Scan-V480-Test-') as tmp, ExitStack() as st:
        work = Path(tmp)
        if args.portable:
            st.enter_context(patch.object(scan, 'publish', portable_publish))
            st.enter_context(patch.object(v46, 'atomic_json', portable_json))
        root = make_root(work)
        src = root / '00_Eingang' / 'stapel.pdf'

        def make_batch(src):
            with pymupdf.open() as doc:
                image_page(doc, ['Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                                 'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'])
                doc.new_page()  # leere Rueckseite bleibt erhalten (F04)
                separator(doc)
                image_page(doc, ['Swiss Import AG', 'Industriestrasse 5, 8000 Zuerich', 'Zuerich, 3. Dezember 2026', 'Rechnung',
                                 'Korvi 4KT Privilege Launch Edition AWD', 'Kaufpreis CHF 55000.00'],
                           hidden=['Swiss lmport AG', 'Industriestrasse 5, 8000 Zuerich', 'Zuerich, 3. Dezember 2026', 'Rechnung',
                                   'Korvi 4KT Privilege Launch Edition AWD', 'Kaufpreis CHF 55000.00'])
                separator(doc)
                pg = doc.new_page()
                for i, ln in enumerate(['Muster Versicherung AG', 'Bern, 4. Dezember 2026', 'Versicherungsschein Hausrat 2026', 'Praemie CHF 300.00']):
                    pg.insert_text((60, 80 + 22 * i), ln, fontsize=13)
                separator(doc)
                pg = doc.new_page()
                for i, ln in enumerate(['Stadt Ruebendorf Steueramt', 'Ruebendorf, im Juni 2026', 'Veranlagungsverfuegung',
                                        'Direkte Bundessteuer Steuerperiode 2025', 'Steuerbares Einkommen CHF 80000']):
                    pg.insert_text((60, 80 + 22 * i), ln, fontsize=13)
                doc.save(src)
        make_batch(src)
        original_bytes = src.read_bytes()
        fake = FakeModel()
        assert scan.process(src, root, fake)
        orig = next((root / '03_Originale').glob('*.pdf'))
        assert orig.read_bytes() == original_bytes and not src.exists()
        ok('F97/F123', 'Original unveraendert in 03_Originale; Eingang erst nach Abschluss entfernt')
        fertig = sorted((root / '01_Fertig').rglob('*.pdf'))
        names_ = sorted(p.name for p in fertig)
        assert '2026-12-01_Mustertel_Monatsrechnung-November-2026.pdf' in names_, names_
        steuer = next(p for p in fertig if 'Veranlagung' in p.name)
        assert steuer.name == '0000-00-00_Stadt-Ruebendorf_Veranlagungsverfuegung-Direkte-Bundessteuer-2025.pdf', steuer.name
        x = scan.read_xmp(steuer)
        assert x['subjectFull'] == IDENT['Steueramt'][2] and x['fileNameSubject'] == 'Veranlagungsverfuegung-Direkte-Bundessteuer-2025'
        ok('AP5/F81', 'Neue Dateinamen kurz und ohne Wiederholung; vollstaendiger Betreff im XMP')
        mt = next(p for p in fertig if 'Mustertel' in p.name)
        with pymupdf.open(mt) as d:
            assert len(d) == 2 and 'Monatsrechnung' in d[0].get_text()
        xm = scan.read_xmp(mt)
        assert xm['ocrSources'] == '1:tesseract,2:scanner' and json.loads(xm['fieldProvenance'])['absender']['bestaetigt_modell']
        ok('F113-F118/F04/F60', 'OCR vor KI fuer alle Seiten, Textebene durchsuchbar, Leerseite erhalten, Herkunft je Feld im XMP')
        # K5-04: Herkunft getrennt - Analysetext und gespeicherter PDF-Text; neue Ebene tatsaechlich durchsuchbar
        assert xm['pdfTextSources'] == '1:tesseract,2:keiner', xm.get('pdfTextSources')  # Seite 2 ohne Text
        with pymupdf.open(mt) as d:
            assert d[0].search_for('Monatsrechnung') and d[0].get_text().count('Monatsrechnung') == 1  # keine doppelte Ebene
        ok('K5-04', 'Textebene: typografische Zeichen (61\u2019900, \u201e\u201c, \u2013, \u20ac) uebernommen, gedrehte Seiten 90/270, '
                    'Scanner-Ebene (auch im XObject) ersetzt ohne Verdopplung, nicht darstellbare Zeichen -> Rueckfall mit Code, '
                    'Grundcode je Seite in Protokoll und Diagnose, Herkunft Analyse/PDF-Text getrennt im XMP, Suchprobe')
        main_dirs = sorted(p.name for p in (root / '01_Fertig').iterdir())
        assert {'Arbeit', 'Autos', 'Behoerden', 'Finanzen', 'Versicherungen', 'Wohnen'} <= set(main_dirs), main_dirs
        ok('F61-F64', 'Hauptkategorieordner aus kategorien.json angelegt')
        reviews = actions.review_documents(root)
        assert len(reviews) == 1 and reviews[0]['grund_code'] == 'OCR_WIDERSPRUCH', [r['grund_code'] for r in reviews]
        side = reviews[0]['daten']
        assert side['ocr']['quellen'] == ['tesseract'], side['ocr']['quellen']  # R15: korrekt gelesene Seite gewaehlt
        assert any(c.get('bewertung') == 'ocr' and c['ocr'] == 'Import' for c in side['ocr']['abweichungen']), side['ocr']['abweichungen']
        assert [h['feld'] for h in side['ocr']['freigabe_widersprueche']] == ['absender'] and 'FAHRZEUG_UNBEKANNT' in side['eskalation']
        ok('R02/F124', 'Abweichende OCR-Lesart im Aussteller verhindert die automatische Ablage; beide Lesarten in der Pruefdatei')
        large = [c for c in fake.calls if c[0].endswith('27b')]
        assert not any('Kategorisiere' in c[1] for c in large), 'Fahrzeugvariante darf nicht an 27b eskaliert werden'
        ok('AP3.05/AP4.06', 'Fahrzeugvariante geht direkt zur Bestaetigung, kein 27b-Aufruf dafuer')
        journal = [base.read_json(j) for j in (root / 'Programm' / 'Stapel').glob('*.json')]
        assert journal[0]['status'] == 'abgeschlossen' and len(journal[0]['teile']) == 4
        ok('F36', 'Stapeljournal mit allen veroeffentlichten Teilen')
        mem = rules.CategoryMemory(root)
        assert 'mustertel ag | monatsrechnung' in mem.data['eintraege']
        cfg = scan.runtime_config(root, base.load_settings(root))

        # --- Wiederaufnahme ohne Duplikate (F36, AP6.11)
        j = base.BatchJournal.load(next((root / 'Programm' / 'Stapel').glob('*.json')))
        j.data['status'] = 'laufend'
        first_hash = next(h for h, v in j.data['teile'].items() if 'Mustertel' in v['ziel'])
        j.data['teile'] = {first_hash: j.data['teile'][first_hash]}
        j.save()
        before = sorted(p.name for p in (root / '01_Fertig').rglob('*.pdf'))
        assert scan.process(None, root, FakeModel(), resume_journal=j.path)
        after = sorted(p.name for p in (root / '01_Fertig').rglob('*.pdf'))
        assert after.count('2026-12-01_Mustertel_Monatsrechnung-November-2026.pdf') == 1
        assert len(after) == len(before)
        ok('F36/AP6.11/AP5.10', 'Wiederaufnahme: veroeffentlichte Teile uebersprungen, bereits abgelegte als Duplikat erkannt, nichts doppelt')

        # --- R09: harter Abbruch zwischen Ablage, Journal und Pruefdatei; Wiederaufnahme vollstaendig und ohne Duplikate
        for case, fault in (('nach_ablage', 'nach_ablage:exit'), ('vor_pruefdatei', 'vor_pruefdatei:exit')):
            r9 = make_root(work / ('r09-' + case))
            src9 = r9 / '00_Eingang' / 'stapel.pdf'
            make_batch(src9)
            code = run_driver({'aufgabe': 'verarbeiten', 'root': str(r9), 'pdf': str(src9), 'portable': bool(args.portable)}, fault)
            assert code == 9, (case, code)
            jpath = next((r9 / 'Programm' / 'Stapel').glob('*.json'))
            jd = base.read_json(jpath)
            assert jd['status'] != 'abgeschlossen' and any(v.get('status') == 'wird_veroeffentlicht' for v in jd['teile'].values()) \
                or case == 'vor_pruefdatei', jd
            if case == 'nach_ablage':
                # bereits veroeffentlichtes Dokument wurde vor der Wiederaufnahme verschoben und umbenannt
                done = [p for p in (r9 / '01_Fertig').rglob('*.pdf')] + [p for p in (r9 / '02_Pruefen').glob('*.pdf')]
                assert len(done) == 1, done
                moved_to = r9 / '01_Fertig' / 'Wohnen' / 'verschoben_umbenannt.pdf'
                moved_to.parent.mkdir(parents=True, exist_ok=True)
                os.replace(done[0], moved_to)
                if done[0].with_suffix(base.REVIEW_SUFFIX).exists():
                    os.replace(done[0].with_suffix(base.REVIEW_SUFFIX), moved_to.with_suffix(base.REVIEW_SUFFIX))
            assert scan.process(None, r9, FakeModel(), resume_journal=jpath)
            ids = {}
            for pdf in list((r9 / '01_Fertig').rglob('*.pdf')) + list((r9 / '02_Pruefen').glob('*.pdf')):
                ids.setdefault(scan.read_xmp(pdf).get('sourcePartId'), []).append(pdf)
            assert len(ids) == 4 and all(len(v) == 1 for v in ids.values()), (case, ids)
            reviews9 = actions.review_documents(r9)
            assert reviews9 and all(r['sidecar'] and r['sidecar'].exists() for r in reviews9), (case, reviews9)
            jd = base.read_json(jpath)
            assert jd['status'] == 'abgeschlossen' and all(v['status'] == 'veroeffentlicht' for v in jd['teile'].values()), jd
            if case == 'nach_ablage':
                assert moved_to.exists()
            assert not src9.exists() and len(list((r9 / '03_Originale').glob('*.pdf'))) == 1
        ok('R09', 'Harter Abbruch nach Ablage bzw. vor Pruefdatei: Wiederaufnahme ergaenzt Journal/Pruefdatei, verschobene Teile ueber sourcePartId erkannt, keine Duplikate')

        # --- K5-05/K5-03: Vergleichstest (evaluate) - Zusammenfassung mit Anteilen und Zustandsfolge, Testkopien unveraendert,
        # Dateiname und XMP der Testkopien fliessen nicht in die Erkennung ein
        bew = work / 'bewertung'
        bew.mkdir()
        actions.write_xmp_fields(mt, bew / '2020-01-01_Falsch-AG_Mahnung-Falsch.pdf', {'documentType': 'FALSCH', 'provider': 'Falsch AG',
                                                                                       'subject': 'FALSCH', 'documentdate': '2020-01-01'})
        shas = {p: base.sha256(p) for p in bew.glob('*.pdf')}
        (bew / 'erwartet.csv').write_text('datei;datum;absender;dokumentart;betreff;archivpfad;visuell_bestaetigt\n'
                                          '2020-01-01_Falsch-AG_Mahnung-Falsch.pdf;2026-12-01;Mustertel AG;Monatsrechnung;'
                                          'Monatsrechnung Dezember 2026;;ja\n', encoding='utf-8-sig')
        lines5 = []
        _, summ = scan.evaluate(root, bew, FakeModel(), out=lines5.append, label='k5')
        assert all(base.sha256(p) == h for p, h in shas.items())
        rep5 = next(p for p in (root / '04_Protokolle').glob('V480-k5-*.csv') if not p.stem.endswith('-Vergleich'))
        rows5 = list(csv.DictReader(rep5.open(encoding='utf-8-sig'), delimiter=';'))
        assert rows5[0]['absender'] == 'Mustertel AG' and rows5[0]['dokumentart'] != 'FALSCH' and rows5[0]['datum'] != '2020-01-01', rows5
        assert 'ki_anteile' in summ and 'verbleibende_gruende' in summ and summ['ablauf'] and 'einstellungen' in summ and rows5[0]['ablauf'] in summ['ablauf'], summ
        assert summ['build'] == base.BUILD and summ['einstellungen']['erste_seite_zuerst'] is False and summ['einstellungen']['datum_27b_versuche'] == 'unbegrenzt'
        assert any('exakt' in x and 'fachlich' in x for x in lines5), lines5
        st5 = json.loads((root / 'Programm' / base.STATUS_FILE).read_text(encoding='utf-8'))
        assert 'dokument_s' in st5 and 'laufzeit_s' in st5, st5
        ok('K5-05', 'Vergleichstest: Anteile je Modell, Zustandsfolge je Dokument, verbleibende Gruende, Einstellungen ausgewiesen; '
                    'Status mit Zeit je Dokument; Dateiname/XMP der Testkopien nicht als Eingabe; Testkopien unveraendert; '
                    'Seite-1-Start mit Erweiterung auf Seiten 1-2 vor 27b')

        # --- R16: Auswertung - scheitert nur der Dateiname (R12), bleibt der bestimmte Archivpfad sichtbar
        long_subject = 'Monatsrechnung ' + ' '.join(f'Leistungsposition{i:02d}' for i in range(14))
        idx16 = {'absender': 'Mustertel AG', 'dokumentart': 'Monatsrechnung', 'betreff': long_subject, 'datum': '2026-12-01',
                 'precision': 'day', 'date_status': 'DATE_VALID'}
        row16 = {'status': 'IDENTITY_VALID', 'index': idx16, 'classified': {**idx16, 'route': 'wohnen_telekom', 'entity': None},
                 '_source': 'Mustertel AG ' + long_subject}
        set16 = base.load_settings(root)
        auto16, rel16, stem16 = scan.proposed(root, row16, scan.runtime_config(root, set16), set16)
        assert not auto16 and rel16.startswith('Wohnen/') and stem16 == '' and row16['freigabe']['code'] == 'PFAD_ZU_LANG', (rel16, row16)
        ok('R16', 'Auswertung: Dateiname zu lang -> Grund PFAD_ZU_LANG, Archivpfad bleibt sichtbar (nicht KATEGORIE_OFFEN)')

        # --- Abnahmetest A: Korvi-Rechnung ohne KI ablegen
        reviews = actions.review_documents(root)
        korvi = next(r for r in reviews if r['grund_code'] == 'OCR_WIDERSPRUCH')
        settings = base.load_settings(root)
        values = {'absender': 'Swiss Import AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Korvi 4KT Privilege Launch Edition AWD',
                  'datum': '2026-12-03', 'route': 'auto_kauf', 'entity': 'Korvi-4KT',
                  'fahrzeug_dokument': 'Korvi 4KT Privilege Launch Edition AWD'}
        n_calls = len(fake.calls)
        dest, corr = actions.finalize_review(root, korvi, values, cfg, settings)
        assert dest.parent == root / '01_Fertig' / 'Autos' / 'Korvi-4KT' / 'Kauf', dest
        assert dest.name == '2026-12-03_Swiss-Import_Rechnung-Korvi-4KT.pdf', dest.name   # K12: Basismodell im Namen
        xz = scan.read_xmp(dest)
        assert xz['subjectFull'] == 'Rechnung Korvi 4KT Privilege Launch Edition AWD' and xz['entity'] == 'Korvi-4KT'  # K12: voll im XMP
        assert xz['categorySource'] == 'manuell' and xz['documentDateStatus'] == 'DATE_VALID' and xz['archivePath'] == 'Autos/Korvi-4KT/Kauf'
        assert not korvi['pdf'].exists() and len(fake.calls) == n_calls
        learned = json.loads((root / 'Programm' / 'kategorien.json').read_text(encoding='utf-8-sig'))['shared_auto_aliases']
        assert learned.get('Korvi 4KT Privilege Launch Edition AWD') == 'Korvi-4KT'
        cfg2 = scan.runtime_config(root, settings)
        assert rules.vehicle_status('Korvi 4KT Privilege Launch Edition AWD', 'Korvi 4KT Privilege Launch Edition AWD', cfg2)[0] == 'OK'
        ok('Abnahme A/AP6.06/AP7.06', 'Korvi-Rechnung: Autos/Korvi-4KT/Kauf, Datum ergaenzt, XMP geprueft, Fahrzeugvariante gelernt, keine KI')
        base.CorrectionJournal(root).undo(corr)
        assert korvi['pdf'].exists() and korvi['sidecar'].exists() and not dest.exists()
        learned = json.loads((root / 'Programm' / 'kategorien.json').read_text(encoding='utf-8-sig')).get('shared_auto_aliases', {})
        assert 'Korvi 4KT Privilege Launch Edition AWD' not in learned
        ok('AP6.08', 'Rueckgaengig: Pruefdokument, Pruefdatei und gelernter Fahrzeugalias wiederhergestellt')
        dest, corr = actions.finalize_review(root, actions.review_documents(root)[0], values, cfg, settings)

        # --- Abnahmetest C: offenes Datum
        sup = actions.supplement_list(root)
        assert [s['pdf'].name for s in sup] == [steuer.name] and sup[0]['grund'] in core.DATE_CODES, sup  # K5-01: genauer Grund
        new, corr = actions.set_date(root, sup[0]['pdf'], '2026-06-25', settings)
        assert new.name.startswith('2026-06-25_Stadt-Ruebendorf_') and scan.read_xmp(new)['documentDateStatus'] == 'DATE_VALID'
        assert actions.supplement_list(root) == []
        base.CorrectionJournal(root).undo(corr)
        assert steuer.exists() and not new.exists()
        actions.set_date(root, steuer, '', settings, unknown_confirmed=True)
        assert actions.supplement_list(root) == []
        ok('Abnahme C/F56/F57/AP6.07', 'Ergaenzungsliste: Datum ergaenzen (Name+XMP), rueckgaengig, bewusst unbekannt bleibt still')

        # --- Abnahmetest B: Namensoptimierung Altbestand
        old_name = '2026-06-25_Stadt-Ruebendorf_Veranlagungsverfuegung-Direkte-Bundessteuer-Veranlagung-Steuerperiode-2025.pdf'
        legacy_pdf = steuer.parent / old_name
        shutil.copy(steuer, legacy_pdf)
        prop = actions.rename_proposals(root, [legacy_pdf], settings)[0]
        assert prop['neu'] == '2026-06-25_Stadt-Ruebendorf_Veranlagungsverfuegung-Direkte-Bundessteuer-2025.pdf' and prop['aenderung']
        new, corr = actions.apply_rename(root, legacy_pdf, prop['neu'][:-4])
        assert new.exists() and not legacy_pdf.exists() and scan.read_xmp(new)['subjectFull'] == IDENT['Steueramt'][2]
        base.CorrectionJournal(root).undo(corr)
        assert legacy_pdf.exists() and not new.exists()
        ok('Abnahme B/AP5.09', 'Altbestand: Vorschau, Umbenennung mit vollem Betreff im XMP, Steuerjahr erhalten, rueckgaengig')

        # --- Abnahmetest D: Ordner zusammenfuehren
        a = root / '01_Fertig' / 'Versicherungen' / 'Leben' / 'ALTE-LEIPZIGER-Leben'
        b = root / '01_Fertig' / 'Versicherungen' / 'Leben' / 'ALTE-LEIPZIGER-Lebensversicherung-auf-Gegenseitigkeit-ALH-Gruppe'
        a.mkdir(parents=True)
        b.mkdir(parents=True)
        shutil.copy(mt, a / 'x.pdf')
        shutil.copy(mt, b / 'x.pdf')
        shutil.copy(steuer, b / 'y.pdf')
        plan = actions.merge_folders(root, b, a)
        assert [p['identisch_vorhanden'] for p in plan] == [True, False] and b.exists()
        plan = actions.merge_folders(root, b, a, apply=True)
        assert not b.exists() and sorted(p.name for p in a.iterdir()) == ['x.pdf', 'y.pdf']
        entry = base.CorrectionJournal(root).entries()[-1]
        base.CorrectionJournal(root).undo(entry['id'])
        assert sorted(p.name for p in b.iterdir()) == ['x.pdf', 'y.pdf'] and sorted(p.name for p in a.iterdir()) == ['x.pdf']
        ok('Abnahme D/AP7.08', 'Ordnerkonsolidierung mit Vorschau, Duplikaterkennung, Kollisionspruefung und Rueckgaengig')

        # --- R07: Abbruch in jedem Korrekturschritt -> Ausgangszustand
        zj = [e for e in base.CorrectionJournal(root).entries() if e['art'] == 'pruefung_abgeschlossen' and e['status'] == 'abgeschlossen'][-1]
        base.CorrectionJournal(root).undo(zj['id'])
        korvi_pdf = next(r['pdf'] for r in actions.review_documents(root) if r['grund_code'] == 'OCR_WIDERSPRUCH')
        reached = []
        for step in ('sicherung', 'ablage', 'quelle_entfernt', 'pruefdatei', 'lernregister', 'fahrzeugalias', 'ergaenzungsliste'):
            vals = dict(values, datum='0000-00-00') if step == 'ergaenzungsliste' else values
            pre = snap(root)
            item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
            with patch.object(actions, 'FAULT', step):
                try:
                    actions.finalize_review(root, item, vals, cfg, settings)
                    raise AssertionError('Fehlerpunkt nicht erreicht: ' + step)
                except RuntimeError as exc:
                    assert 'Fehlertest' in str(exc), exc
            diff = diff_snap(pre, snap(root))
            assert not diff, (step, diff)
            last = base.CorrectionJournal(root).entries()[-1]
            assert last['status'] == 'fehlgeschlagen_zurueckgesetzt', last['status']
            reached.append(step)
        # harter Prozessabbruch (os._exit) mitten in der Korrektur, danach Wiederherstellung beim Start
        for step in ('ablage', 'pruefdatei', 'fahrzeugalias'):
            pre = snap(root)
            code = run_driver({'aufgabe': 'korrektur', 'root': str(root), 'pdf': korvi_pdf.name, 'werte': values,
                               'portable': bool(args.portable)}, step + ':exit')
            assert code == 9, code
            assert base.CorrectionJournal(root).entries()[-1]['status'] == 'laufend'
            recovered = base.CorrectionJournal(root).recover()
            assert recovered, 'keine offene Transaktion erkannt'
            diff = diff_snap(pre, snap(root))
            assert not diff, (step, diff)
            assert base.CorrectionJournal(root).entries()[-1]['status'] == 'abgebrochen_zurueckgesetzt'
        ok('R07', 'Korrektur als Transaktion: Fehler in jedem der 7 Schritte und harter Abbruch (3 Schritte) hinterlassen den Ausgangszustand')

        # --- R08: mehrere Korrekturen nacheinander, Rueckgaengig ohne Datenverlust
        item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
        dest, c1 = actions.finalize_review(root, item, values, cfg, settings)
        alias_key = 'Korvi 4KT Privilege Launch Edition AWD'
        later = root / '01_Fertig' / 'Versicherungen'
        vers = next(later.rglob('*Muster-Versicherung*.pdf'))
        new_v, c3 = actions.apply_rename(root, vers, vers.stem.replace('Versicherungsschein-Hausrat-2026', 'Versicherungsschein-Hausrat'))
        # unabhaengige spaetere Korrektur bleibt bei Ruecknahme der frueheren erhalten
        base.CorrectionJournal(root).undo(c1)
        assert korvi_pdf.exists() and not dest.exists() and new_v.exists()
        aliases = json.loads((root / 'Programm' / 'kategorien.json').read_text(encoding='utf-8-sig')).get('shared_auto_aliases', {})
        assert alias_key not in aliases
        base.CorrectionJournal(root).undo(c3)
        assert vers.exists() and not new_v.exists()
        # gleiche Datei spaeter erneut geaendert -> Konflikt, nichts wird ueberschrieben
        item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
        dest, c1 = actions.finalize_review(root, item, values, cfg, settings)
        moved, c4 = actions.apply_rename(root, dest, dest.stem + '-Kauf')   # K12: spaetere Umbenennung
        pre = snap(root)
        try:
            base.CorrectionJournal(root).undo(c1)
            raise AssertionError('Konflikt nicht erkannt')
        except base.Conflict:
            pass
        assert not diff_snap(pre, snap(root))
        # gleicher Lernschluessel spaeter geaendert -> Konflikt
        cat = root / 'Programm' / 'kategorien.json'
        base.CorrectionJournal(root).undo(c4)
        data = json.loads(cat.read_text(encoding='utf-8-sig'))
        data['shared_auto_aliases'][alias_key] = 'Korvi-4KT-Neu'
        base.atomic_json(cat, data)
        try:
            base.CorrectionJournal(root).undo(c1)
            raise AssertionError('Konflikt im Lernregister nicht erkannt')
        except base.Conflict:
            pass
        assert json.loads(cat.read_text(encoding='utf-8-sig'))['shared_auto_aliases'][alias_key] == 'Korvi-4KT-Neu' and dest.exists()
        data['shared_auto_aliases'][alias_key] = 'Korvi-4KT'
        base.atomic_json(cat, data)
        base.CorrectionJournal(root).undo(c1)
        assert korvi_pdf.exists() and not dest.exists()
        dest, _ = actions.finalize_review(root, next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf), values, cfg, settings)
        ok('R08', 'Rueckgaengig: unabhaengige spaetere Korrekturen bleiben; spaetere Aenderung derselben Datei/desselben Schluessels -> Konflikt ohne Aenderung')

        # --- R07.1: fehlende/beschaedigte Sicherung -> nie ein Erfolgsstatus
        J = base.CorrectionJournal
        probe = root / 'Programm' / 'r071-probe.txt'
        probe.write_text('alt')
        tmpf = probe.with_name('r071.tmp')
        with J(root).transaction('test', 'Probe ersetzen') as tx:
            tx.keep_file(probe)
            tmpf.write_text('neu')
            tx.replace(tmpf, probe)
        cid = J(root).entries()[-1]['id']
        sic = Path(next(o['sicherung'] for o in J(root).get(cid)['schritte'] if o['art'] == 'sicherung'))
        sic.unlink()  # Reproduktion des Reviewers
        try:
            J(root).undo(cid)
            raise AssertionError('Rueckgaengig ohne Sicherung akzeptiert')
        except base.Conflict as exc:
            assert 'Sicherung' in str(exc), exc
        assert J(root).get(cid)['status'] == 'abgeschlossen' and probe.read_text() == 'neu'
        sic.write_text('beschaedigt')
        try:
            J(root).undo(cid)
            raise AssertionError('beschaedigte Sicherung akzeptiert')
        except base.Conflict as exc:
            assert 'beschaedigt' in str(exc), exc
        assert J(root).get(cid)['status'] == 'abgeschlossen' and probe.read_text() == 'neu'
        sic.write_text('alt')
        with patch.object(J, '_verify_backups', lambda self, e, tolerant: []):  # Sicherung verschwindet nach der Vorpruefung
            sic.rename(sic.with_suffix('.weg'))
            try:
                J(root).undo(cid)
                raise AssertionError('unvollstaendige Ruecknahme nicht gemeldet')
            except base.RollbackIncomplete:
                pass
        e = J(root).get(cid)
        assert e['status'] == 'ruecknahme_unvollstaendig' and probe.read_text() == 'neu' and any(o.get('problem') for o in e['schritte'])
        assert cid in [x['id'] for x in J(root).incomplete()]
        sic.with_suffix('.weg').rename(sic)
        J(root).retry(cid)
        assert J(root).get(cid)['status'] == 'rueckgaengig' and probe.read_text() == 'alt'
        try:
            with J(root).transaction('test', 'Fehler mit verlorener Sicherung') as tx:
                tx.keep_file(probe)
                tmpf.write_text('neu2')
                tx.replace(tmpf, probe)
                Path(tx.entry['schritte'][0]['sicherung']).unlink()
                raise RuntimeError('Testfehler')
        except base.RollbackIncomplete:
            pass
        e = J(root).entries()[-1]
        assert e['status'] == 'fehlgeschlagen_rueckstellung_unvollstaendig' and probe.read_text() == 'neu2', e['status']
        probe.write_text('alt')
        with J(root).transaction('test', 'Abbruch mit verlorener Sicherung') as tx:
            tx.keep_file(probe)
            tmpf.write_text('neu3')
            tx.replace(tmpf, probe)
        e = J(root).entries()[-1]
        e['status'] = 'laufend'  # wie nach hartem Abbruch vor dem Abschluss
        J(root).save(e)
        Path(e['schritte'][0]['sicherung']).unlink()
        assert (e['id'], 'abgebrochen_rueckstellung_unvollstaendig') in J(root).recover()
        assert probe.read_text() == 'neu3'
        probe.unlink()
        ok('R07.1', 'Fehlende/beschaedigte Sicherung: Rueckgaengig verweigert ohne Aenderung; Verlust waehrend der Ruecknahme, nach Fehler '
                    'oder Abbruch -> Status "unvollstaendig" (nie Erfolg), Meldung, Wiederholung nach Behebung')

        # --- R14: Windows-Schreibverhalten (Textmodus CRLF) und BOM -> Rueckstellung byte-genau
        def win_json(path, value):  # entspricht atomic_json unter Windows: Textmodus wandelt \n in \r\n
            path = Path(path)
            tmp = path.with_name('.' + path.name + '.wintmp')
            tmp.write_bytes(json.dumps(value, ensure_ascii=False, indent=1).replace('\n', '\r\n').encode('utf-8'))
            os.replace(tmp, path)
        bomf = root / 'Programm' / 'r14.json'
        raw14 = b'\xef\xbb\xbf{\r\n "a": 1\r\n}\r\n'
        bomf.write_bytes(raw14)
        with J(root).transaction('test', 'R14 BOM/CRLF') as tx:
            tx.json_file(bomf, lambda: win_json(bomf, {'a': 2}))
        J(root).undo(J(root).entries()[-1]['id'])
        assert bomf.read_bytes() == raw14 and J(root).entries()[-1]['status'] == 'rueckgaengig'
        # Journaleintrag im bisherigen Textformat (K1/K2) bleibt ruecknehmbar
        bomf.write_bytes(raw14)
        with J(root).transaction('test', 'R14 Altformat') as tx:
            tx.json_file(bomf, lambda: win_json(bomf, {'a': 3}))
        e = J(root).entries()[-1]
        op = next(o for o in e['schritte'] if o['art'] == 'datei_json')
        op['vorher'] = base64.b64decode(op.pop('vorher_b64')).decode('utf-8-sig').replace('\r\n', '\n')
        op.pop('vorher_sha')
        J(root).save(e)
        J(root).undo(e['id'])
        assert json.loads(bomf.read_text(encoding='utf-8-sig')) == {'a': 1} and J(root).get(e['id'])['status'] == 'rueckgaengig'
        bomf.unlink()
        cz = [x for x in J(root).entries() if x['art'] == 'pruefung_abgeschlossen' and x['status'] == 'abgeschlossen'][-1]['id']
        J(root).undo(cz)
        s14 = snap(root)
        with patch.object(base, 'atomic_json', win_json), patch.object(v46, 'atomic_json', win_json):
            item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
            dest, cz = actions.finalize_review(root, item, values, cfg, settings)
            J(root).undo(cz)
        s14b = snap(root)
        diff = diff_snap(s14, s14b)
        # je Schluessel zurueckgesetzte Register (R08) werden im aktuellen Format neu geschrieben: Inhalt muss gleich sein
        keyed = [k for k in diff if k in ('Programm/kategorien.json', 'Programm/kategorie_lernen_v480.json')
                 and json.loads(s14[k].decode('utf-8-sig')) == json.loads(s14b[k].decode('utf-8-sig'))]
        assert not set(diff) - set(keyed) and J(root).get(cz)['status'] == 'rueckgaengig', diff
        item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
        dest, cz = actions.finalize_review(root, item, values, cfg, settings)
        ok('R14', 'Windows-Zeilenenden (CRLF) und BOM: Pruefdatei, Register und Einstellungen werden byte-genau gesichert und '
                  'zurueckgestellt; Pruefabschluss mit Windows-Schreibverhalten + Rueckgaengig -> Ausgangszustand bytegleich')

        # --- R08.1: harter Abbruch waehrend Rueckgaengig an jeder Stelle -> recover() fuehrt die Ruecknahme zu Ende
        cz = [x for x in J(root).entries() if x['art'] == 'pruefung_abgeschlossen' and x['status'] == 'abgeschlossen'][-1]['id']
        J(root).undo(cz)
        s_before = snap(root)
        item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
        dest, cz = actions.finalize_review(root, item, values, cfg, settings)
        n_ops = sum(1 for o in J(root).get(cz)['schritte'] if o.get('erledigt'))
        runs = 0
        for k in range(1, n_ops + 1):
            for where in ('vor_markierung', 'nach_schritt'):
                code = run_driver({'aufgabe': 'ruecknahme', 'root': str(root), 'id': cz, 'portable': bool(args.portable)},
                                  f'ruecknahme_{where}_{k}:exit')
                assert code == 9, (k, where, code)
                assert J(root).get(cz)['status'] == 'ruecknahme_laufend'
                assert (cz, 'rueckgaengig') in J(root).recover()
                diff = diff_snap(s_before, snap(root))
                assert not diff, (k, where, diff)
                runs += 1
                item = next(r for r in actions.review_documents(root) if r['pdf'] == korvi_pdf)
                dest, cz = actions.finalize_review(root, item, values, cfg, settings)
        ok('R08.1', f'Rueckgaengig mit dauerhaftem Ruecknahmezustand: {runs} harte Abbrueche (vor und nach jeder Schrittmarkierung) '
                    '-> Fortsetzung beim Start, Ausgangszustand bytegleich')

        # --- R13.1: gemeinsame prozessuebergreifende Schreibsperre
        import time
        shared = root / 'Programm' / 'r131.json'
        base.atomic_json(shared, {'wert': 'alt'})
        signal = work / 'r131.signal'
        child = start_driver({'aufgabe': 'langsame_korrektur', 'root': str(root), 'datei': str(shared), 'signal': str(signal),
                              'sekunden': 4, 'portable': bool(args.portable)})
        wait_for(signal)
        cid = signal.read_text()
        assert J(root).get(cid)['status'] == 'laufend'
        try:
            J(root).recover(timeout=1)
            raise AssertionError('Wiederherstellung trotz aktiver Korrektur in anderem Prozess')
        except base.Locked:
            pass
        assert J(root).get(cid)['status'] == 'laufend' and base.read_json(shared)['wert'] == 'neu'
        for attempt in (lambda: J(root).undo(cz, timeout=0.5), lambda: actions.register_action(root, 'umbenennen', 'X AG', 'Y AG'),
                        lambda: actions.request_reanalysis(root, dest)):
            try:
                with patch.object(base, 'LOCK_TIMEOUT_UI', 0.5):
                    attempt()
                raise AssertionError('Schreiben trotz Sperre')
            except base.Locked:
                pass
        child.wait(60)
        assert child.returncode == 0 and J(root).get(cid)['status'] == 'abgeschlossen' and J(root).recover() == []
        signal.unlink()
        child = start_driver({'aufgabe': 'sperre_halten', 'root': str(root), 'signal': str(signal), 'sekunden': 1.5,
                              'portable': bool(args.portable)})
        wait_for(signal)
        t0 = time.monotonic()
        src3 = root / '00_Eingang' / 'r131.pdf'
        make_batch(src3)
        with patch.object(scan, 'PIPE_LOCK_S', 0.3):
            try:
                scan.process(src3, root, FakeModel())
                raise AssertionError('Verarbeitung ohne Sperre')
            except base.Locked:
                pass
        assert src3.exists() and not any(p.name.startswith('r131') for p in (root / '03_Originale').iterdir())
        with base.write_lock(root, 30):  # normale Bedienung: kurz warten statt Fehler
            waited = time.monotonic() - t0
        child.wait(60)
        assert waited > 0.5, waited
        src3.unlink()
        (root / 'Programm' / base.INSTALL_LOCK).write_text('{}')
        try:
            with base.write_lock(root, 1):
                raise AssertionError('Installationssperre unter der Schreibsperre nicht geprueft')
        except base.Locked:
            pass
        (root / 'Programm' / base.INSTALL_LOCK).unlink()
        shared.unlink()
        ok('R13.1', 'Schreibsperre: Wiederherstellung beruehrt keine in anderem Prozess aktive Korrektur; Rueckgaengig, Register, '
                    'erneute Analyse und Verarbeitung warten bzw. melden belegt ohne Aenderung; Installationssperre unter der Sperre geprueft')

        # --- Manueller Split und erneute Analyse
        two = root / '02_Pruefen' / 'Stapel_Dokument-009.pdf'
        with pymupdf.open() as d:
            for t in ('Teil eins', 'Teil eins weiter', 'Teil zwei'):
                d.new_page().insert_text((50, 50), t)
            d.save(two)
        parts = actions.manual_split(root, two, [1, 3])
        assert [pymupdf.open(x).page_count for x in parts] == [2, 1] and not two.exists()
        entry = base.CorrectionJournal(root).entries()[-1]
        base.CorrectionJournal(root).undo(entry['id'])
        assert two.exists() and not any(x.exists() for x in parts)
        ok('AP6.10', 'Manueller Split mit Seitenpruefung und Rueckgaengig')

        # --- R11: kontrollierte erneute Analyse (Pruef- und Archivdokument)
        mem_file = root / 'Programm' / 'kategorie_lernen_v480.json'
        guarded = [mem_file, root / 'Programm' / base.NAMES_FILE, root / 'Programm' / 'kategorien.json']
        before_files = {p: (p.read_bytes() if p.exists() else None) for p in guarded}
        before_tree = snap(root)
        rid_a = actions.request_reanalysis(root, steuer)
        rid_p = actions.request_reanalysis(root, two)
        try:
            actions.request_reanalysis(root, steuer)
            raise AssertionError('Doppelter Auftrag')
        except actions.ActionError:
            pass
        try:
            actions.request_reanalysis(root, orig)
            raise AssertionError('Original darf nicht erneut analysiert werden')
        except actions.ActionError:
            pass
        assert scan.reanalyse_pending(root, FakeModel()) == 2
        assert {p: (p.read_bytes() if p.exists() else None) for p in guarded} == before_files, 'Lernen vor Bestaetigung'
        diff = diff_snap(before_tree, snap(root))
        assert not diff, diff  # keine Ablage, keine Umbenennung, Dokumente unveraendert
        rq = {r['id']: r for r in actions.requests(root)}
        assert rq[rid_a]['status'] == rq[rid_p]['status'] == 'ergebnis_bereit' and rq[rid_a]['alt']['absender'] and rq[rid_a]['neu']['absender']
        actions.reject_reanalysis(root, rid_p)
        assert two.exists() and actions.requests(root)[-1]['status'] in ('verworfen', 'ergebnis_bereit')
        try:
            actions.apply_reanalysis(root, rid_p, cfg, settings)
            raise AssertionError('verworfenes Ergebnis uebernommen')
        except actions.ActionError:
            pass
        values = dict(rq[rid_a]['neu'], datum='2025-06-30')
        dest_a, corr_a = actions.apply_reanalysis(root, rid_a, cfg, settings,
                                                  {k: values[k] for k in ('absender', 'dokumentart', 'betreff', 'datum', 'route', 'entity')})
        assert dest_a.exists() and not steuer.exists() and dest_a.name.startswith('2025-06-30_Stadt-Ruebendorf_')
        assert scan.read_xmp(dest_a)['manualCorrection'] == corr_a
        base.CorrectionJournal(root).undo(corr_a)
        assert steuer.exists() and not dest_a.exists() and base.sha256(steuer) == rq[rid_a]['quelle_sha']
        mt_sha = base.sha256(mt)
        rid_m = actions.request_reanalysis(root, mt)
        assert scan.reanalyse_pending(root, FakeModel()) == 1
        neu = {r['id']: r for r in actions.requests(root)}[rid_m]['neu']
        dest_m, corr_m = actions.apply_reanalysis(root, rid_m, cfg, settings)
        assert dest_m == mt and len(list(mt.parent.glob('*.pdf'))) == 1 and scan.read_xmp(mt)['manualCorrection'] == corr_m, neu
        base.CorrectionJournal(root).undo(corr_m)
        assert base.sha256(mt) == mt_sha
        ok('R11/AP6.09', 'Erneute Analyse: Dokument bleibt am Ort, kein Lernen/Ablegen vor Bestaetigung, alt/neu, Uebernehmen, Verwerfen, Rueckgaengig')

        # --- Installationssperre (R05)
        with base.install_lock(root):
            try:
                scan.process(src, root, fake)
                raise AssertionError('Sperre ignoriert')
            except base.Locked:
                pass
            try:
                actions.set_date(root, steuer, '2026-06-25', settings)
                raise AssertionError('Sperre ignoriert')
            except base.Locked:
                pass
        ok('R05', 'Installationssperre blockiert Verarbeitung und Korrekturen')

    print('Weitere Pruefungen')
    extra_tests(base, scan, core, rules, ocr, model)
    print('K7-Pruefungen')
    k7_tests(base, core, rules, ocr)
    print('K8-Pruefungen')
    k8_tests(base, core, rules, scan, v46, args)
    print('K10-Pruefungen')
    k10_tests(base, core, rules)
    print('K11-Pruefungen')
    k11_tests(base, scan, v46, args)
    print('K12-Pruefungen')
    k12_tests(base, scan, v46, args)
    print('K13-Pruefungen')
    k13_tests(base, scan, core, rules)
    print('K14-Pruefungen')
    k14_tests(base, core, rules)
    print(f'V4.8.0 Regressionstests OK: {len(RESULTS)} Pruefungen ('
          + ('Windows-Ablage' if args.windows else 'portable Simulation der Windows-Ablage') + ').')


def extra_tests(base, scan, core, rules, ocr, model):
    import archive_v4 as archive
    from ki_scan_quality_v46_r24 import SMALL, LARGE
    import ki_scan_names_v472 as names
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    # Feldbezogene Eskalation: Aussteller vom 9b bestaetigt, Dokumentart nicht -> 27b erkennt nur die Dokumentart neu
    calls = []

    def fake(m, system, payload, schema):
        data = json.loads(payload)
        calls.append((m, system, payload))
        src = data.get('source', data)
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        props = schema['properties']
        if 'sender_ref' in props:
            return {'absender': 'Muster AG' if m == SMALL else 'Falscher Name', 'sender_ref': key, 'dokumentart': 'Monatsrechnung',
                    'betreff': 'Monatsrechnung Dezember 2026', 'subject_ref': key}
        if 'issuer' in props:
            if m == SMALL:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'uncertain', 'subject_beleg': ''}
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'verdict' in props:
            return {'verdict': 'confirmed'}
        if 'selection' in props:
            return {'selection': '', 'role': 'uncertain'}
        if 'route' in props:
            return {'route': 'wohnen_telekom', 'entity': None}
        return {k: '' for k in props}
    pages = ['Muster AG\nBahnhofstrasse 1\nMonatsrechnung Dezember 2026\n' + 'Telefon Abo Leistung ' * 40, 'Seite 2 Details']
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        item = dict(n=1, pages=list(pages), report=[{'status': 'UNCHANGED'}] * 2, sha256='x', hints=rules.preanalysis(pages),
                    ocr_sources=['tesseract', 'scanner'])
        core.stage_small(item, cfg, fake, reg, lambda **k: None, {'feld_eskalation': True, 'erste_seite_zuerst': True})
        assert item['todo'] == {'identity'} and list(item['known']) == ['issuer'] and core.escalation_kind(item) == 'feld'
        assert item['eskalation'] == ['DOKUMENTART_NICHT_BESTAETIGT']
        small_extract = [c for c in calls if c[0] == SMALL and 'Phase ERKENNUNG' in c[1]]
        # F48/K5-05: Start auf Seite 1; Feld nicht bestaetigt -> Erweiterung auf Seiten 1-2 im 9b, erst dann 27b
        assert len(small_extract) == 2 and '"P2:' not in small_extract[0][2] and '"P2:' in small_extract[1][2], small_extract
        core.stage_large(item, None, cfg, fake, reg, lambda **k: None, {'feld_eskalation': True})
        assert item['row']['index']['absender'] == 'Muster AG' and item['row']['status'] in core.VALID
        h = item['row']['herkunft']['absender']
        assert h['vorschlag_modell'] == SMALL and h['gegengeprueft_von'] == LARGE and h['belegseite'] == 1 and h['ocr_quelle'] == 'tesseract'
    ok('AP3.05/AP3.06/F51/F58/F60', 'Bestaetigter 9b-Aussteller bleibt; 27b prueft ihn mit, ermittelt nur die Dokumentart neu; Grundcode und Herkunft')
    # Widerspruch zu einem uebernommenen Feld sperrt weiterhin
    calls.clear()

    def contra(m, system, payload, schema):
        r = fake(m, system, payload, schema)
        if 'issuer' in schema['properties'] and m == LARGE:
            data = json.loads(payload)
            quote = next(iter(data['source'].values()))[:20]
            return {'issuer': 'contradiction', 'issuer_beleg': quote, 'subject': 'confirmed', 'subject_beleg': ''}
        return r
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        item = dict(n=1, pages=list(pages), report=[{'status': 'UNCHANGED'}] * 2, sha256='x', hints=rules.preanalysis(pages),
                    alt_pages=list(pages))
        core.stage_small(item, cfg, contra, reg, lambda **k: None, {'feld_eskalation': True})
        core.stage_large(item, None, cfg, contra, reg, lambda **k: None, {'feld_eskalation': True})
        assert item['row']['status'] == 'REVIEW' and item['row']['teilergebnisse']['9b_bestaetigt']['issuer']['absender'] == 'Muster AG'
    ok('AP3.08/F07', 'Belegter Widerspruch zu einem vom 9b uebernommenen Feld sperrt; Teilergebnis bleibt erhalten')
    # Kategorie-Gedaechtnis mit Gegenpruefung (R01)
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / 'Programm').mkdir()
        mem = rules.CategoryMemory(t)
        mem.record('Muster AG', 'Monatsrechnung', 'wohnen_telekom', None, 'manuell')
        verdicts = iter(['confirmed', 'contradiction', 'confirmed'])
        seen = []

        def mcall(m, system, payload, schema):
            seen.append(system)
            if 'verdict' in schema['properties']:
                return {'verdict': next(verdicts)}
            if 'route' in schema['properties']:
                return {'route': 'wohnen_telekom', 'entity': None}
            raise AssertionError
        item = {'pages': ['Muster AG Monatsrechnung Dezember 2026 Telefon'], 'row': {'index': {'absender': 'Muster AG', 'dokumentart': 'Monatsrechnung',
                                                                                            'betreff': 'Monatsrechnung Dezember 2026'}}}
        assert core.run_category(item, cfg, SMALL, mcall, lambda **k: None, mem) and item['row']['category_source'] == 'gedaechtnis_manuell'
        assert sum('Kritische Gegenpruefung' in s for s in seen) == 1 and not any('Kategorisiere' in s and 'Kritische' not in s for s in seen)
        seen.clear()
        item['row'].pop('category_source')
        item['row'].pop('classified')
        assert core.run_category(item, cfg, SMALL, mcall, lambda **k: None, mem) and item['row']['category_source'] == 'ki'
    ok('R01/AP4.05', 'Kategorie aus dem Gedaechtnis nur mit bestaetigender Gegenpruefung; bei Einwand regulaere Kategorisierung')
    # Begrenzte Datumssuche (AP3.10)
    n = []

    def dcall(m, system, payload, schema):
        n.append(system)
        if 'selection' in schema['properties']:
            return {'selection': '', 'role': 'uncertain'}
        return {'verdict': 'uncertain'}
    many = ['Muster AG\nRechnung\n' + '\n'.join(f'Position {d:02d}.{m:02d}.2025' for m in range(1, 13) for d in (1, 10, 20, 28))]
    r = core.date_search_limited(many, {'absender': 'Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}, LARGE, dcall, lambda **k: None)
    assert r['date_status'] == 'DATE_PENDING' and len(n) == 1
    ok('AP3.10/AP4.02', 'Begrenzte Datumssuche (schaltbar): grosses Inventar geordnet, ein Versuch, dann DATE_PENDING')

    # --- K5-01: Datumserkennung und Datumsrolle (Referenzdaten nur hier im Test)
    ref = '2026-11-30'
    # Reproduktion aus dem Auftrag: Beschriftung auf der Vorzeile
    for text in ('Rechnungsdatum: 30.11.2026', 'Rechnungsdatum:\n30.11.2026', 'Kunde   Rechnungsdatum   Seite\n4711   30.11.2026   1',
                 'Muster AG\nZuerich, 30. November 2026\nRechnung'):
        r = core.rule_date([text], core.date_candidates([text]))
        assert r and r['datum'] == ref, (text, r)
    assert core.rule_date(['Rechnungsdatum:\nKunde\nTotal\n30.11.2026'], core.date_candidates(['Rechnungsdatum:\nKunde\nTotal\n30.11.2026'])) is None
    roles = core.date_candidates(['Zahlbar bis 15.12.2026\nRechnungsdatum:\n30.11.2026\nSteuerperiode 2025\nVertragsbeginn   Seite\n01.01.2026   1'])
    assert [(o['value'], o['hinweis'], o['hinweis_quelle']) for o in roles] == [
        ('2026-12-15', 'zahlungsfrist', 'zeile'), ('2026-11-30', 'ausstellung', 'vorzeile'), ('2026-01-01', 'beginn', 'spalte'),
        ('2025-00-00', 'periode', 'zeile')], roles
    tax = ['Stadt Ruebendorf\nSteuerperiode 2025\nVerfuegungsdatum:\n25.06.2026\nZahlbar bis 31.07.2026']
    assert core.rule_date(tax, core.date_candidates(tax))['datum'] == '2026-06-25'
    assert core.date_candidates(['Rechnungsdatum: 31.11.2026']) == [] and core.date_candidates(['Rechnungsdatum: 30.13.2026']) == []
    idx0 = {'absender': 'Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}
    calls5 = []

    def m5(m, system, payload, schema):
        calls5.append((m, json.loads(payload)))
        props = schema['properties']
        if 'selection' in props:
            data = json.loads(payload)
            hit = next((o for o in data['options'] if o['value'] == ref), None)
            return {'selection': hit['id'] if hit else '', 'role': 'issue' if hit else 'uncertain'}
        return {'verdict': 'confirmed'}
    # unterschiedliche OCR-Lesarten derselben Beschriftung -> Konflikt, keine Modellentscheidung darueber
    res = core.date_search(['Rechnungsdatum: 30.11.2026'], idx0, SMALL, m5, lambda **k: None, alt_pages=['Rechnungsdatum: 30.11.2025'])
    # K7: Lesarten-Widerspruch -> keine Regelabkuerzung, Auswahl wie V4.7.3 durch das Modell; die Feldsperre R02 (ocr_gate)
    # verhindert danach die automatische Ablage (eigener Test). Kein Datumsverlust durch die Heuristik.
    assert res['date_status'] == 'DATE_VALID' and res['date_source'] == 'modell' and 'date_rule' not in res, res
    calls5.clear()
    res = core.date_search(['Rechnungsdatum: 3O.11.2O26'], idx0, SMALL, m5, lambda **k: None, alt_pages=['Rechnungsdatum: 30.11.2026'])
    assert res['date_grund'] == 'DATUM_NUR_ZWEITE_LESART' and res['datum_hinweise'] == [{'seite': 1, 'wert': ref}] and not calls5, res
    res = core.date_search(['Rechnung ohne Datum'], idx0, SMALL, m5, lambda **k: None)
    assert res['date_grund'] == 'DATUM_KEINE_KANDIDATEN' and res['datum'] == '0000-00-00' and not calls5
    # gleiche Lesart in beiden: Regelkandidat mit Rollenpruefung
    res = core.date_search(['Rechnungsdatum:\n30.11.2026'], idx0, SMALL, m5, lambda **k: None, alt_pages=['Rechnungsdatum:\n30.11.2026'])
    assert res['date_status'] == 'DATE_VALID' and res['datum'] == ref and res['date_rule'] == 'vorzeile' and len(calls5) == 1
    # K7 (K6-R04): konkurrierende Rollen ohne Regel - das Modell sieht wie in V4.7.3 alle Kandidaten mit vollem Kontext,
    # ohne heuristische Rollenhinweise; nichts wird anhand eines Hinweises ausgeblendet
    calls5.clear()
    item5 = {'pages': ['Zahlbar bis 15.12.2026\nGedruckt am 01.12.2026\nMuster AG Zuerich 30.11.2026'], 'row': {'index': dict(idx0)}}
    core.run_date(item5, LARGE, m5, lambda **k: None, True, limited=False)
    sel = next(p for m, p in calls5 if 'choice' not in p and 'candidate' not in p)
    chk = next(p for m, p in calls5 if 'choice' in p)
    assert len(sel['options']) == 3 and len(chk['options']) == 3, (sel, chk)
    assert all(set(o) == {'id', 'value', 'precision', 'page', 'context'} for o in sel['options'] + chk['options'])
    assert item5['row']['index']['datum'] == ref
    kand = item5['row']['index']['datum_kandidaten']   # lokal nachvollziehbar: Kandidaten mit Hinweis (nicht an das Modell)
    assert [k['wert'] for k in kand] == ['2026-12-15', '2026-12-01', '2026-11-30'] and kand[0]['hinweis'] == 'zahlungsfrist'
    # 27b wird nicht mit unveraendertem Material befragt, wenn das 9b ohne Modellentscheidung scheiterte
    item6 = {'pages': ['Rechnung ohne Datum'], 'row': {'index': dict(idx0)}}
    core.run_date(item6, SMALL, m5, lambda **k: None, True, limited=False)
    calls5.clear()
    core.run_date(item6, LARGE, m5, lambda **k: None, True, limited=False)
    assert not calls5 and item6['row']['index']['date_grund'] == 'DATUM_KEINE_KANDIDATEN'
    # Ausnahmen werden nicht verschluckt: Grundcode und Ausnahmetyp sichtbar
    for exc, code in ((RuntimeError('Netz'), 'DATUM_TECHNISCHER_FEHLER'), (ValueError('kaputt'), 'DATUM_ANTWORT_UNGUELTIG')):
        def boom(*a, _e=exc):
            raise _e
        item7 = {'pages': ['Muster AG\nRechnungsdatum 30.11.2026 Zahlbar bis 15.12.2026'], 'row': {'index': dict(idx0)}}
        with patch.object(core, 'date_search', side_effect=exc):
            core.run_date(item7, SMALL, boom, lambda **k: None, True, limited=False)
        got = item7['row']['index']
        assert got['date_status'] == 'DATE_PENDING' and got['date_grund'] == code, got
        assert code != 'DATUM_TECHNISCHER_FEHLER' or got['date_fehler'] == 'RuntimeError'
    # --- R19: raeumliche Naehe begrenzt (hoechstens eine Leerzeile), Mehrdeutigkeit -> keine Regel, Hinweis ebenso begrenzt
    def r19(t):
        return core.rule_date([t], core.calendar_options([t]))
    assert r19('Rechnungsdatum:\n12.03.2026\nText')['datum'] == '2026-03-12'
    assert r19('Rechnungsdatum:\n\n12.03.2026\nText')['date_rule'] == 'vorzeile'           # eine OCR-Leerzeile zulaessig
    assert r19('Rechnungsdatum:\n\n\n12.03.2026\nText') is None                          # mehrere Leerzeilen: kein Bezug
    assert r19('Rechnungsdatum:\n\n\n\n12.03.2026\nText') is None
    assert r19('Kunde   Rechnungsdatum   Betrag\n\n\n\nMeier   12.03.2026   100') is None  # Tabellenkopf zu weit weg
    assert r19('Kunde   Rechnungsdatum   Betrag\nMeier   12.03.2026   100')['date_rule'] == 'spalte'
    assert r19('Datum:\n12.03.2026\n15.03.2026\nText') is None                            # zwei Werte unter einer Beschriftung
    assert r19('01.02.2026\nDatum:\n12.03.2026\nText') is None                             # Beschriftung zwischen zwei Daten
    far = 'Rechnungsdatum:\n\n\n\n12.03.2026'
    o19 = core.date_candidates([far])
    assert all(o.get('hinweis_quelle') != 'vorzeile' for o in o19), o19
    # --- Datum ohne unnoetige 27b-Eskalation: technischer Fehler und unveraenderte, nicht aufloesbare Inventare
    #     werden im 9b abgeschlossen (offenes Datum, Ergaenzungsliste); mehrdeutige Rollen eskalieren weiter wie V4.7.3
    esc_calls = []

    def mesc(m, system, payload, schema):
        esc_calls.append((m, schema))
        props = schema['properties']
        data = json.loads(payload)
        key = next(iter(data.get('source', data)))
        if 'sender_ref' in props:
            return {'absender': 'Muster AG', 'sender_ref': key, 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Mai', 'subject_ref': key}
        if 'issuer' in props:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'route' in props:
            return {'route': 'einkauf', 'entity': None}
        if 'selection' in props:
            return {'selection': '', 'role': 'uncertain'}
        return {'verdict': 'confirmed', 'subject': 'confirmed', 'subject_beleg': ''}
    pesc = ['Muster AG\nRechnung\n\nPosition Mai Betrag CHF 100']
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        for label, effect, escalate in (('keine_kandidaten', None, False),
                                        ('technisch', RuntimeError('Ollama nicht erreichbar'), False),
                                        ('mehrdeutig', core.pending('DATUM_ROLLE_MEHRDEUTIG'), True)):
            esc_calls.clear()
            it = dict(n=1, pages=list(pesc), report=[{'status': 'UNCHANGED'}], sha256='x', hints=rules.preanalysis(pesc), alt_pages=list(pesc))
            if effect is None:
                core.stage_small(it, cfg, mesc, reg, lambda **k: None, dict(base.DEFAULTS))
            elif isinstance(effect, Exception):
                with patch.object(core, 'date_search', side_effect=effect):
                    core.stage_small(it, cfg, mesc, reg, lambda **k: None, dict(base.DEFAULTS))
            else:
                with patch.object(core, 'date_search', return_value=effect):
                    core.stage_small(it, cfg, mesc, reg, lambda **k: None, dict(base.DEFAULTS))
            assert ('date' in it['todo']) == escalate and ('DATUM_OFFEN' in it['eskalation']) == escalate, (label, it['todo'], it['eskalation'])
            if not escalate:
                assert it['row']['index']['date_status'] == 'DATE_PENDING' and it['row']['index']['date_grund'] in core.NO_DATE_ESCALATION
                esc_calls.clear()
                core.run_date(it, LARGE, mesc, lambda **k: None, True, limited=False)   # auch direkt: kein 27b ohne neue Information
                assert not esc_calls, (label, esc_calls)
    ok('R19', 'Datumszuordnung: Beschriftung nur auf der direkt vorangehenden Zeile (hoechstens eine Leerzeile) bzw. im direkt '
              'darueberliegenden Tabellenkopf; ueber mehrere Leerzeilen keine Verknuepfung, auch nicht als Rollenhinweis; '
              'mehrdeutige Beschriftung (zwei Werte, Datum davor) -> keine Regel, Entscheidung mit Rollenpruefung; '
              'keine 27b-Eskalation bei technischem Datumsfehler oder unveraendertem, nicht aufloesbarem Inventar '
              '(mehrdeutige Rolle eskaliert weiter)')
    ok('K5-01', 'Datum: Beschriftung auf Vorzeile/Spalte/Zeile, keine ferne Verknuepfung; Rollenhinweise (Frist, Beginn, Periode); '
                'ungueltige Tage/Monate; OCR-Lesarten-Konflikt und nur zweite Lesart ohne Modellentscheid; strukturierte Grundcodes; '
                '27b nur mit Ausstellungs-Kandidaten und kleinem Kontext, keine Wiederholung ohne neue Information')

    # --- K5-02: Fahrzeugbeleg und Varianten
    name = 'Korvi 4KT Privilege Launch Edition AWD'
    assert rules.literal_in_text(name, name) == name
    got = rules.literal_in_text('Korvi\n4KT Privilege    Launch Edition AWD', name)  # Reproduktion aus dem Auftrag
    assert got == 'Korvi\n4KT Privilege    Launch Edition AWD', got
    assert rules.literal_in_text('Korvi 7X Privilege Launch Edition AWD', name) is None
    assert rules.literal_in_text('Kauf KORVI\u00a04 KT\u2009Privilege Launch\nEdition AWD, Farbe', name) == 'KORVI\u00a04 KT\u2009Privilege Launch\nEdition AWD'
    for neg in ('Korvi 4KT\n\nPrivilege Launch Edition AWD',      # Leerzeile: anderer Textblock
                'Korvi 4KT Privilege Launch Edition AWDX',          # Wortgrenze
                'Korvi 4KTX Privilege Launch Edition AWD',          # anderes Modell
                'Korvi 4 K T Privilege Launch Edition AWD',         # Modellbezeichnung in mehr als zwei Teilen
                'Korvi 4KT Privilege Launch Ausgabe Edition AWD',   # fremdes Wort dazwischen
                'Korvi 4KT Privilege' + ' ' * 20 + 'Launch Edition AWD'):  # zu grosse Luecke
        assert rules.literal_in_text(neg, name) is None, neg
    vcfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    st = rules.vehicle_status
    assert st(name, 'Kaufvertrag Korvi\n4KT Privilege    Launch Edition AWD', vcfg)[:2] == ('FAHRZEUG_UNBEKANNT', 'Korvi-4KT')
    assert st(name, 'Kaufvertrag Korvi 4KT Privilege Launch Edition AWD', vcfg, mode='automatisch')[0] == 'OK'
    assert st('Korvi 4KT Privilege AWD', 'Korvi 4KT Privilege AWD Kaufvertrag', vcfg) == ('OK', 'Korvi-4KT', 'Korvi 4KT Privilege AWD')  # bestaetigte Variante
    assert st(name, 'Kaufvertrag Korvi 4KT, Farbe Schwarz', vcfg) == ('OK', 'Korvi-4KT', 'Korvi 4KT')   # Variante unbelegt -> nur Basis
    assert st(name, 'Kaufvertrag Korvi 7X Privilege Launch Edition AWD', vcfg)[0] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert st('Korvi 4KT', 'Rechnung Korvi 7X AWD\nBeilage: Prospekt Korvi 001', vcfg)[0] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert st('QX Kolt VII Cup', 'Korvi 4KT Kaufvertrag', vcfg)[0] == 'FAHRZEUG_NICHT_IM_TEXT'  # anderes Fahrzeug
    assert st(name, 'Kaufvertrag Korvi 7GI Privilege Launch Edition AWD', vcfg,
              alt_text='Kaufvertrag Korvi 4KT Privilege Launch Edition AWD')[0] == 'FAHRZEUG_OCR_WIDERSPRUCH'
    assert st('Tesla Model Y', 'Kaufvertrag Tesla Model Y', vcfg) == ('NEU', None, 'Tesla Model Y')
    assert st('', 'Kaufvertrag', vcfg)[0] == 'FAHRZEUG_NICHT_ERKANNT'
    # Ablauf: neue Variante mit Zeilenumbruch/Mehrfachleerzeichen -> einmalige Bestaetigung, Vorschlag Autos/Korvi-4KT/Kauf,
    # keine 27b-Runde nur wegen fehlender Aliasfreigabe
    vcalls = []

    def mveh(m, system, payload, schema):
        vcalls.append(m)
        props = schema['properties']
        if 'route' in props:
            return {'route': 'auto_kauf', 'entity': name}
        return {'verdict': 'confirmed'}
    item8 = {'pages': ['Swiss Import AG\nRechnung\nFahrzeug: Korvi\n4KT Privilege    Launch Edition AWD\nTotal CHF 61900'],
             'row': {'index': {'absender': 'Swiss Import AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Korvi 4KT',
                               'datum': '2026-11-30', 'precision': 'day', 'date_status': 'DATE_VALID'}},
             'report': [{'status': 'UNCHANGED'}], 'todo': set(), 'eskalation': []}
    assert not core.run_category(item8, archive.load(HERE / 'kategorien.json'), SMALL, mveh, lambda **k: None)
    fr = item8['row']['freigabe']
    assert fr['code'] == 'FAHRZEUG_UNBEKANNT' and item8['row']['category_proposal']['pfad'] == 'Autos/Korvi-4KT/Kauf', item8['row']
    assert set(vcalls) == {SMALL}
    # nach bestaetigter Variante: Folgedokument ohne Rueckfrage
    vcfg2 = dict(archive.load(HERE / 'kategorien.json'))
    vcfg2['shared_auto_aliases'] = {**vcfg2['shared_auto_aliases'], name: 'Korvi-4KT'}
    item9 = {**item8, 'row': {'index': dict(item8['row']['index'])}}
    assert core.run_category(item9, vcfg2, SMALL, mveh, lambda **k: None)
    assert item9['row']['proposed_path'] == 'Autos/Korvi-4KT/Kauf' and item9['row']['classified']['fahrzeug_beleg'].startswith('Korvi\n4KT')
    ok('K5-02', 'Fahrzeug: Wortfolge mit Wortgrenzen trotz Mehrfach-/Unicode-Leerzeichen und Zeilenumbruch (kein Verknuepfen ueber '
                'Leerzeile, keine fremden Woerter); 4KT/7X und andere Fahrzeuge getrennt; Basis und Variante einzeln belegt; '
                'OCR-Widerspruch eigener Code; neue Variante: einmalige Bestaetigung ohne 27b, Folgedokument nach Bestaetigung automatisch')
    # --- R20: OCR-Widerspruch symmetrisch, gleich welche Lesart gewaehlt wurde; nachgelagerter Schutz (R02) unveraendert
    good20, bad20 = 'Kaufvertrag Korvi 4KT Privilege Launch Edition AWD', 'Kaufvertrag Korvi 7GI Privilege Launch Edition AWD'
    assert st(name, bad20, vcfg, alt_text=good20)[0] == 'FAHRZEUG_OCR_WIDERSPRUCH'   # gewaehlt falsch, andere richtig
    assert st(name, good20, vcfg, alt_text=bad20)[0] == 'FAHRZEUG_OCR_WIDERSPRUCH'   # gewaehlt richtig, andere falsch
    assert st(name, good20, vcfg, alt_text=good20, mode='automatisch')[0] == 'OK'      # beide gleich -> wie bisher
    assert st(name, 'Korvi 4KT, schwarz', vcfg, alt_text='Korvi 7GI, schwarz')[0] == 'FAHRZEUG_OCR_WIDERSPRUCH'  # auch Basismodell
    assert st(name, 'Korvi 7GI, schwarz', vcfg, alt_text='Korvi 4KT, schwarz')[0] == 'FAHRZEUG_OCR_WIDERSPRUCH'
    r20 = []

    def m20(m, system, payload, schema):
        r20.append(m)
        props = schema['properties']
        if 'route' in props:
            return {'route': 'auto_kauf', 'entity': name}
        return {'verdict': 'confirmed'}
    idx20 = {'absender': 'Korvi Switzerland AG', 'dokumentart': 'Kaufvertrag', 'betreff': 'Kaufvertrag Korvi 4KT'}
    acfg = dict(vcfg, shared_auto_aliases={**vcfg['shared_auto_aliases'], name: 'Korvi-4KT'})
    for chosen, other in (([good20], [bad20]), ([bad20], [good20])):
        it20 = {'pages': chosen, 'alt_pages': other, 'row': {'index': dict(idx20)}}
        assert not core.run_category(it20, acfg, SMALL, m20, lambda **k: None)
        assert it20['row']['freigabe']['code'] == 'FAHRZEUG_OCR_WIDERSPRUCH' and 'classified' not in it20['row'], it20['row']
        assert it20['row']['category_proposal']['pfad'] == 'Autos/Korvi-4KT/Kauf'
    it20 = {'pages': [good20], 'alt_pages': [''], 'row': {'index': dict(idx20)}}   # keine zweite Lesart auf der Seite
    assert core.run_category(it20, acfg, SMALL, m20, lambda **k: None) and it20['row']['proposed_path'] == 'Autos/Korvi-4KT/Kauf'
    assert all(m == SMALL for m in r20)
    ok('R20', 'Fahrzeug: OCR-Widerspruch symmetrisch (Bezeichnung oder Basismodell nur in einer Lesart, gleich welche gewaehlt '
              'ist) -> Pruefung mit eigenem Code, kein 27b; Seiten ohne zweite Lesart kein Widerspruch; R02-Feldsperre unveraendert')


    # --- K5-03: Dokumentart gegen Ueberschrift belegt; keine generische Art, wenn die spezifische dokumentiert ist
    ev = rules.doctype_evidence
    taxdoc = ['Stadt Ruebendorf\nSteueramt\n\nSTEUERVERANLAGUNG\nLiegenschaften 2025\n\nSehr geehrte Damen und Herren\n'
              'Mit dieser Mitteilung erhalten Sie die Veranlagung.\nVerfuegungsdatum: 25.06.2026']
    assert ev(taxdoc, 'Steuerveranlagung')['urteil'] == 'belegt' and ev(taxdoc, 'Veranlagungsverfuegung')['urteil'] == 'belegt'
    e1 = ev(taxdoc, 'Steuermitteilung')
    assert e1['urteil'] == 'abweichend' and e1['vorschlag'] == 'Steuerveranlagung Liegenschaften' and (e1['seite'], e1['zeile']) == (1, 4), e1
    # --- R18: Vergleich ueber die vollstaendige Bezeichnung, nicht nur ueber das letzte Wort (Reproduktion Review)
    r18 = ev(['Steuerveranlagung Liegenschaften'], 'Steuermitteilung Liegenschaften')
    assert r18['urteil'] == 'abweichend' and r18['vorschlag'] == 'Steuerveranlagung Liegenschaften', r18
    for d, sj, want in (('Steuerveranlagung Liegenschaften', 'Steuerveranlagung Liegenschaften 2025', 'belegt'),
                        ('Steuerveranlagung', 'Steuerveranlagung Liegenschaften 2025', 'belegt'),   # Zusatz im Betreff erhalten
                        ('Steuerveranlagung', 'Steuerveranlagung 2025', 'belegt'),   # K7: fehlender Zusatz nur vermerkt
                        ('Steuerveranlagung Gewerbe', 'Steuerveranlagung Gewerbe 2025', 'belegt'),  # gleiche Art (Kopfwort)
                        ('Steuermitteilung', 'Steuermitteilung Liegenschaften 2025', 'abweichend')):
        got = ev(['Steuerveranlagung Liegenschaften\n\nText'], d, sj)
        assert got['urteil'] == want and (want == 'belegt' or got['vorschlag'] == 'Steuerveranlagung Liegenschaften'), (d, sj, got)
    # unveraendert: Ruebendorf (R16) mit vollstaendigem Betreff, Umlaut/ue gleichwertig, Nummern/Daten kein Zusatz
    p16t = ['Stadt Ruebendorf\nVeranlagungsverfügung Staats- und Gemeindesteuern 2025\nSteuerbares Einkommen CHF 80000']
    assert ev(p16t, 'Veranlagungsverfuegung', 'Veranlagungsverfuegung Staats- und Gemeindesteuern 2025')['urteil'] == 'belegt'
    assert ev(['Ihre Rechnung vom 12.03.2026\nKundennummer 4711'], 'Rechnung', 'Rechnung Maerz 2026')['urteil'] == 'belegt'
    assert ev(['Mitteilung\n\nText'], 'Mitteilung', 'Mitteilung')['urteil'] == 'belegt'
    assert ev(['Steuerveranlagung Liegenschaften\n\nText'], 'Steuerveranlagung', 'Steuerveranlagung 2025')['zusaetze_nicht_uebernommen'] == 1
    pol = ['HanseMerkur Lebensversicherung AG\nVersicherungsschein\nNr 123\nBeilage: Beitragsrechnung 2026']
    assert ev(pol, 'Versicherungsschein')['urteil'] == 'belegt' and ev(pol, 'Beitragsrechnung')['urteil'] == 'abweichend'
    assert ev(['Swiss Import AG\nRechnung Nr 4711'], 'Rechnung')['urteil'] == 'belegt'
    assert ev(['Fliesstext ohne Ueberschrift ' * 8], 'Rechnung')['urteil'] == 'unbelegt'
    verdict = {'subject': 'confirmed'}

    def mdoc(m, system, payload, schema):
        props = schema['properties']
        data = json.loads(payload)
        key = next(iter(data.get('source', data)))
        if 'sender_ref' in props:
            return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': 'Steuermitteilung',
                    'betreff': 'Steuermitteilung Liegenschaften 2025', 'subject_ref': key}
        if 'issuer' in props:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'subject' in props:  # Gegenpruefung der Ueberschriftsbezeichnung (F17)
            return {'subject': verdict['subject'], 'subject_beleg': ''}
        if 'selection' in props:
            return {'selection': '', 'role': 'uncertain'}
        if 'route' in props:
            return {'route': 'steuer', 'entity': None}
        return {'verdict': 'confirmed'}
    mcalls = []

    def mdoc_counted(m, system, payload, schema):
        mcalls.append((m, tuple(sorted(schema['properties']))))
        return mdoc(m, system, payload, schema)
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        mk = lambda: dict(n=1, pages=list(taxdoc), report=[{'status': 'UNCHANGED'}], sha256='x', hints=rules.preanalysis(taxdoc),
                          alt_pages=list(taxdoc))
        # tatsaechlicher K4/K6-Fehler 'Steuermitteilung' bei Ueberschrift 'STEUERVERANLAGUNG / Liegenschaften':
        # K7 aendert den Wert NICHT selbst und fragt kein Modell; Pruefung mit Beleg und vollstaendigem Vorschlag
        it = mk()
        core.stage_small(it, cfg, mdoc_counted, reg, lambda **k: None, dict(base.DEFAULTS))
        row = it['row']
        assert row['index']['dokumentart'] == 'Steuermitteilung' and 'identity' not in it['todo'], (row['index'], it['todo'])
        assert row['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT' and row['freigabe']['vorschlag'] == 'Steuerveranlagung Liegenschaften', row.get('freigabe')
        assert 'classified' not in row and row['category_status'] == 'PENDING' and row['category_proposal']['route'] == 'steuer'
        assert not any(props == ('subject', 'subject_beleg') for _, props in mcalls)   # keine Typwechsel-Gegenpruefung
        assert all(m == SMALL for m, _ in mcalls)                                       # keine 27b-Neuerkennung
        assert row['herkunft']['dokumentart']['vorschlag_ueberschrift'] == 'Steuerveranlagung Liegenschaften'
        assert row['herkunft']['dokumentart']['geaendert'] is False and row['herkunft']['dokumentart']['endgueltig'] == 'Steuermitteilung'
    with tempfile.TemporaryDirectory() as t:  # R18: vom Benutzer bestaetigte Art des Absenders bleibt (gleicher Name)
        verdict['subject'] = 'confirmed'
        reg = names.Registry.load(Path(t) / 'n.json')
        reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
            'Steuermitteilung': {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []}}}
        it = mk()
        core.stage_small(it, cfg, mdoc, reg, lambda **k: None, dict(base.DEFAULTS))
        assert it['row']['index']['dokumentart'] == 'Steuermitteilung' and it['row']['dokumentart_beleg']['urteil'] == 'register_bestaetigt', \
            (it['row']['index'], it['row'].get('dokumentart_beleg'))
    ok('R18', 'Dokumentart: Steuermitteilung Liegenschaften gegen Ueberschrift Steuerveranlagung Liegenschaften -> abweichend mit '
              'vollstaendigem Vorschlag; K7: Ablauf ohne Wertaenderung und ohne KI-Aufruf -> Pruefung mit Beleg; bestaetigte Art bleibt')
    ok('K5-03', 'Dokumentart: Ueberschrift mit Seite/Zeile als Beleg; generische/unbelegte Art gegen spezifische Ueberschrift '
                '(Steuermitteilung/Steuerveranlagung, Beitragsrechnung/Versicherungsschein); Uebernahme nur nach Modellbestaetigung, '
                'sonst Pruefung mit Beleg und Vorschlag, Kategorie bleibt Vorschlag; Bewertung exakt und fachlich getrennt')

    # --- R16: Verhalten wie V4.7.3 bei Erkennungsumfang, Dokumentart/Betreff im 27b und Datumssuche
    seen16 = []

    def fake16(m, system, payload, schema):
        props = schema['properties']
        seen16.append((m, 'erkennung' if 'sender_ref' in props else 'andere', payload))
        data = json.loads(payload)
        key = next(iter(data.get('source', data)))
        if 'sender_ref' in props:
            if m == SMALL:  # 9b liest das Begleitschreiben auf Seite 1 als Hauptdokument
                return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': 'Begleitschreiben',
                        'betreff': 'Begleitschreiben Steuerunterlagen', 'subject_ref': key}
            return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': 'Veranlagungsverfuegung',
                    'betreff': 'Veranlagungsverfuegung Staats- und Gemeindesteuern 2025', 'subject_ref': key}
        if 'issuer' in props:
            if m == SMALL:  # Dokumentart vom 9b "bestaetigt", Aussteller nicht
                return {'issuer': 'uncertain', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'verdict' in props:
            return {'verdict': 'confirmed'}
        if 'selection' in props:
            return {'selection': '', 'role': 'uncertain'}
        if 'route' in props:
            return {'route': 'steuer', 'entity': None}
        return {k: '' for k in props}
    pages16 = ['Stadt Ruebendorf Steueramt\nBegleitschreiben zu Ihren Steuerunterlagen\n' + 'Beilage Hinweise zur Verfuegung ' * 30,
               'Stadt Ruebendorf\nVeranlagungsverfuegung Staats- und Gemeindesteuern 2025\nSteuerbares Einkommen CHF 80000']
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        item = dict(n=1, pages=list(pages16), report=[{'status': 'UNCHANGED'}] * 2, sha256='x', hints=rules.preanalysis(pages16),
                    alt_pages=list(pages16))
        assert item['hints']['seite1_genuegt']
        core.stage_small(item, cfg, fake16, reg, lambda **k: None, dict(base.DEFAULTS))
        extract = [p for m, kind, p in seen16 if m == SMALL and kind == 'erkennung']
        assert extract and any('"P2:' in p for p in extract), 'Erkennung muss Seite 2 einschliessen (wie V4.7.3)'
        assert item['todo'] == {'identity'} and not item.get('known'), item.get('known')  # 9b-Dokumentart wird nicht uebernommen
        core.stage_large(item, None, cfg, fake16, reg, lambda **k: None, dict(base.DEFAULTS))
        assert item['row']['index']['dokumentart'] == 'Veranlagungsverfuegung', item['row']['index']['dokumentart']
    # Datum: Standard ist die vollstaendige Suche wie V4.7.3 (Teilinventare bei grossem Inventar), im 9b und 27b
    target = '2025-06-20'
    tcalls = []

    def dfull(m, system, payload, schema):
        tcalls.append(system)
        data = json.loads(payload)
        if 'selection' in schema['properties']:
            hit = next((o for o in data.get('options', []) if o['value'] == target), None)
            return {'selection': hit['id'] if hit else '', 'role': 'issue' if hit else 'uncertain'}
        if 'candidate' in data:
            return {'verdict': 'confirmed' if data['candidate'].get('value') == target else 'neutral'}
        return {'verdict': 'uncertain'}
    item = {'pages': list(many), 'row': {'index': {'absender': 'Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}}}
    with patch.object(core, 'date_search_limited', side_effect=AssertionError('begrenzte Suche als Standard')):
        core.run_date(item, SMALL, dfull, lambda **k: None, True,
                      limited=base.DEFAULTS['datum_27b_versuche'] != 'unbegrenzt')
    assert item['row']['index']['datum'] == target and any('Teilinventar' in x for x in tcalls), item['row']['index']
    ok('R16', 'Wie V4.7.3: Erkennung ueber Seiten 1-2, 27b ermittelt Dokumentart/Betreff selbst (nur bestaetigter Aussteller '
              'wird uebernommen), vollstaendige Datumssuche mit Teilinventaren im 9b und 27b')
    # Einstellungen und Migration der Werte
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / 'Programm').mkdir()
        (Path(t) / 'Programm' / 'ki_scan_v473_einstellungen.json').write_text(json.dumps({'modell_strategie': 'nur_27b', 'cpu_threads': 6}))
        s = base.load_settings(t)
        assert s['modell_strategie'] == 'nur_27b' and s['cpu_threads'] == 6 and s['ocr_strategie'] == 'immer_neu' and s['abkuerzungen'] is False
        try:
            base.validate_settings({'ocr_parallel': 99})
            raise AssertionError
        except base.SettingsError:
            pass
    ok('F111/F89', 'Einstellungen: V4.7.3-Werte uebernommen, neue Schalter mit Standardwerten, ungueltige Werte abgelehnt')




def k7_tests(base, core, rules, ocr):
    """K7: Reproduktion der Fehlerbilder K6-R01 bis K6-R06 mit synthetischen Daten und Nachweis der Behebung.
    Referenzwerte stehen nur hier; die Erkennungslogik kennt sie nicht. Keine Sonderfaelle fuer Korvi oder Testdokumente."""
    import re as _re
    from ki_scan_quality_v46_r24 import SMALL, LARGE
    import ki_scan_names_v472 as names
    import ki_scan_v480 as scanmod
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    W = lambda t, x, y, b, ln: ocr.Word(t, 90.0, x, y, 18 * len(t), 30, b, 1, ln)

    def words(rows):
        """Woerter wie Tesseract --psm 3 sie liefert: jede Spalte ein eigener Block (Block = Spaltenposition x),
        Zeilen innerhalb des Blocks fortlaufend; Bloecke in Spaltenreihenfolge."""
        out, line_no = [], {}
        for y, cols in rows:
            for x, text in cols:
                blk = x if x != 200 else 200 + y // 1000
                line_no[blk] = line_no.get(blk, 0) + 1
                xx = x
                for w in text.split():
                    out.append(W(w, xx, y, blk, line_no[blk]))
                    xx += 18 * len(w) + 14
        return sorted(out, key=lambda w: (w.block, w.line, w.left))
    # Rechnungskopf zweispaltig (Adresse links, Angaben rechts), Titel, Fahrzeugtabelle; Steuerveranlagung analog
    inv_w = words([(80, [(200, 'Autohaus Muster AG')]), (300, [(200, 'Herr'), (1380, 'Rechnungsnummer'), (1870, 'RE-2026-1187')]),
                   (350, [(200, 'Alexander Beispiel'), (1380, 'Rechnungsdatum'), (1870, '30.11.2026')]),
                   (400, [(200, '8000 Zuerich'), (1380, 'Zahlbar bis'), (1870, '30.12.2026')]),
                   (600, [(200, 'Neufahrzeugrechnung')]),
                   (700, [(200, 'Marke'), (650, 'Modell'), (1100, 'Ausfuehrung')]),
                   (750, [(200, 'Korvi'), (650, '4KT'), (1100, 'Privilege Launch Edition AWD')]),
                   (900, [(200, 'Kaufpreis CHF 58 900.00')])])
    tax_w = words([(80, [(200, 'Stadt Ruebendorf')]), (130, [(200, 'Steueramt')]),
                   (300, [(200, 'Herr und Frau'), (1380, 'Verfuegungsdatum'), (1870, '25.06.2026')]),
                   (350, [(200, 'Alexander Beispiel'), (1380, 'Steuerjahr'), (1870, '2025')]),
                   (550, [(200, 'Steuerveranlagung Liegenschaften')]),
                   (650, [(200, 'Steuerperiode 01.01.2025 - 31.12.2025')])])
    # Tesseract-Blockfolge (K4-K6) vs. raeumlicher Analysetext (K7)
    inv_block, inv_lay = ocr.words_to_text(inv_w), ocr.words_to_layout(inv_w)
    tax_block, tax_lay = ocr.words_to_text(tax_w), ocr.words_to_layout(tax_w)
    assert 'Rechnungsdatum   30.11.2026' in inv_lay and 'Verfuegungsdatum   25.06.2026' in tax_lay
    assert 'Rechnungsdatum   30.11.2026' not in inv_block

    LABEL = _re.compile(r'(rechnungsdatum|verfuegungsdatum|verfugungsdatum)\s+(\d\d\.\d\d\.\d{4})')
    calls = []

    def model_v(answers):
        """Mock-Modell mit gleichem Verhalten auf beiden Textformen: Rolle nur bei sichtbarer Beschriftung vor dem Wert."""
        def call(m, system, payload, schema):
            calls.append((m, system, tuple(sorted(schema['properties']))))
            props = schema['properties']
            data = json.loads(payload)
            src = data.get('source', data)
            key = next(iter(src))
            if 'sender_ref' in props:
                return {'absender': answers['absender'], 'sender_ref': key, 'dokumentart': answers['dokumentart'],
                        'betreff': answers['betreff'], 'subject_ref': key}
            if 'issuer' in props:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}

            def labelled(ctx, value):
                d = '.'.join(reversed(value.split('-')))
                return any(m_.group(2) == d for m_ in LABEL.finditer(ctx))
            if 'selection' in props:
                hit = next((o for o in data['options'] if labelled(o['context'], o['value'])), None)
                return {'selection': hit['id'], 'role': 'issue'} if hit else {'selection': '', 'role': 'uncertain'}
            if isinstance(data.get('candidate'), dict) and 'value' in data['candidate'] and 'options' not in data:
                c = data['candidate']
                return {'verdict': 'confirmed' if labelled(c.get('context', ''), c.get('value', '')) else 'uncertain'}
            if 'route' in props:
                return {'route': answers['route'], 'entity': answers.get('entity')}
            return {'verdict': 'confirmed'}
        return call

    def run(pages, answers, reg=None, alt=None, settings=None):
        calls.clear()
        with tempfile.TemporaryDirectory() as t:
            reg = reg or names.Registry.load(Path(t) / 'n.json')
            it = dict(n=1, pages=list(pages), report=[{'status': 'UNCHANGED'}] * len(pages), sha256='x',
                      hints=rules.preanalysis(pages), alt_pages=list(alt or pages))
            core.stage_small(it, cfg, model_v(answers), reg, lambda **k: None, settings or dict(base.DEFAULTS))
            return it
    inv_ans = {'absender': 'Autohaus Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Korvi 4KT Privilege Launch Edition AWD',
               'route': 'auto_kauf', 'entity': 'Korvi 4KT Privilege Launch Edition AWD'}
    tax_ans = {'absender': 'Stadt Ruebendorf', 'dokumentart': 'Steuerveranlagung', 'betreff': 'Liegenschaften 2025', 'route': 'steuer'}

    # --- K6-R04 Datum: Fehlerbild reproduziert (Blockfolge -> DATUM_ROLLE_MEHRDEUTIG) und behoben (raeumlich -> Regel+Rolle)
    for blk, lay, ref, ans in ((inv_block, inv_lay, '2026-11-30', inv_ans), (tax_block, tax_lay, '2026-06-25', tax_ans)):
        old = run([blk], ans)
        assert old['row']['index']['date_status'] == 'DATE_PENDING' and old['row']['index']['date_grund'] == 'DATUM_ROLLE_MEHRDEUTIG'
        new = run([lay], ans)
        ix = new['row']['index']
        assert ix['date_status'] == 'DATE_VALID' and ix['datum'] == ref and ix['date_rule'] == 'zelle' and 'date' not in new['todo'], ix
        assert not any(m == LARGE for m, _, _ in calls)
        assert ix['datum_kandidaten'] and all(set(k) == {'seite', 'zeile', 'wert', 'genauigkeit', 'hinweis', 'lesart'} for k in ix['datum_kandidaten'])
    # Rollen unterscheiden (lokale Hinweise): Rechnungsdatum, Zahlungsfrist, Steuerperiode, Vertragsbeginn; 'vom' ist keine Periode
    hint = {o['value']: o.get('hinweis') for o in core.date_candidates([inv_lay + '\n' + tax_lay +
            '\nVersicherungsbeginn   01.01.2026\nRechnung vom 15.11.2026'])}
    assert hint['2026-11-30'] == 'ausstellung' and hint['2026-12-30'] == 'zahlungsfrist' and hint['2025-01-01'] == 'periode'
    assert hint['2026-01-01'] == 'beginn' and hint['2026-11-15'] != 'periode', hint
    # mehrdeutig: zwei beschriftete Ausstellungsdaten -> keine Regel; nichts erfunden: kein Kandidat -> offen
    two = 'Rechnungsdatum   30.11.2026\nDatum   01.12.2026'
    assert core.rule_date([two], core.calendar_options([two])) is None
    none = run(['Autohaus Muster AG\nRechnung ohne Datum'], inv_ans)['row']['index']
    assert none['date_status'] == 'DATE_PENDING' and none['datum'] == '0000-00-00' and none['date_grund'] == 'DATUM_KEINE_KANDIDATEN'
    # abgelehnter Regelkandidat wird mit Grund festgehalten (lokal)
    rej = core.date_search(['Rechnungsdatum   30.11.2026'], {'absender': 'A', 'dokumentart': 'R', 'betreff': 'B'}, SMALL,
                           lambda m, s_, p_, sc: {'verdict': 'uncertain'} if 'verdict' in sc['properties'] else {'selection': '', 'role': 'uncertain'},
                           lambda **k: None)
    assert rej['date_status'] == 'DATE_PENDING' and rej['datum_regel_abgelehnt']['grund'] == 'ROLLE_NICHT_BESTAETIGT'
    ok('K6-R04', 'Datum: Ursache reproduziert (Tesseract-Blockfolge trennt Beschriftung und Wert -> DATUM_ROLLE_MEHRDEUTIG); '
                 'raeumlicher Analysetext -> Beschriftungszelle + Rollenpruefung, 30.11.2026 und 25.06.2026 ohne 27b; '
                 'Rollenhinweise nur lokal, nicht an das Modell; Mehrdeutigkeit ohne Regel; nichts erfunden; Ablehnungsgrund protokolliert')

    # --- K6-R01/R02 Dokumentart: bestaetigte 'Rechnung' bleibt trotz Adresszeile 'Herr' neben dem Titel
    for title_row in ('Herr   Neufahrzeugrechnung', 'Herr Neufahrzeugrechnung'):
        page = inv_lay.replace('Neufahrzeugrechnung', '').replace('\nHerr   ', '\n' + title_row + '   ', 1)
        it = run([page], inv_ans)
        row = it['row']
        assert row['index']['dokumentart'] == 'Rechnung', (title_row, row['index'])
        assert (row.get('freigabe') or {}).get('code') != 'DOKUMENTART_NICHT_BELEGT', row.get('freigabe')
        assert row['herkunft']['dokumentart']['geaendert'] is False and row['herkunft']['dokumentart']['endgueltig'] == 'Rechnung'
        assert not any(props == ('subject', 'subject_beleg') for _, _, props in calls) and not any(m == LARGE for m, _, _ in calls)
    it = run([inv_lay], inv_ans)
    assert it['row']['dokumentart_beleg']['urteil'] == 'belegt' and it['row']['dokumentart_beleg']['ueberschrift'] == 'Neufahrzeugrechnung'
    ev = rules.doctype_evidence
    assert ev(['Herr   Rechnungsnummer   RE-1\nKunde'], 'Mahnung', '')['urteil'] in ('unbelegt', 'nur_text')   # Feldbeschriftung
    assert ev(['Familie Muster\nSehr geehrte Damen und Herren\nRechnung'], 'Rechnung', '')['ueberschrift'] == 'Rechnung'
    # Steuerveranlagung wird nicht ohne Beleg zur Steuermitteilung; 'Mitteilung' im Fliesstext ist kein Gegenbeleg
    stx = tax_lay + '\n\nMit dieser Mitteilung erhalten Sie die Veranlagung.'
    assert ev([stx], 'Steuerveranlagung', 'Liegenschaften 2025')['urteil'] == 'belegt'
    t2 = run([stx], tax_ans)
    assert t2['row']['index']['dokumentart'] == 'Steuerveranlagung' and not t2['row'].get('dokumentart_konflikt')
    # Gegenbeleg: andere spezifische Art in der Ueberschrift, erkannte Art steht nirgends -> Pruefung, Wert bleibt
    t3 = run([tax_lay], dict(tax_ans, dokumentart='Rechnung', betreff='Rechnung Liegenschaften'))
    assert t3['row']['index']['dokumentart'] == 'Rechnung' and t3['row']['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT'
    assert t3['row']['dokumentart_konflikt']['gegenbeleg'] == 'art_nicht_im_text' and 'classified' not in t3['row']
    # andere spezifische Ueberschrift, erkannte Art aber im Text belegt -> kein Gegenbeleg
    assert ev(['Mahnung\n\nIhre Rechnung Nr. 4 ist noch offen.'], 'Rechnung', 'Rechnung 4')['urteil'] == 'nur_text'
    # bestaetigtes, nicht betroffenes Feld bleibt bei Eskalation; nur belegter Widerspruch sperrt
    def esc(m, system, payload, schema):
        props = schema['properties']
        data = json.loads(payload)
        key = next(iter(data.get('source', data)))
        if 'sender_ref' in props:
            return {'absender': '', 'sender_ref': '', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Mai', 'subject_ref': key}
        return {'issuer': 'uncertain', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
    pg = ['Muster AG\nRechnung Mai\nBetrag CHF 10']
    known = {'issuer': {'absender': 'Muster AG', 'sender_ref': 'P1:1'}}
    cand = core.identity_pass(pg, LARGE, esc, lambda **k: None, known=known)
    assert cand['absender'] == 'Muster AG' and cand['dokumentart'] == 'Rechnung'
    ok('K6-R01/R02', 'Bestaetigte Dokumentart bleibt (Rechnung trotz "Herr" neben "Neufahrzeugrechnung", mit und ohne Spaltenluecke); '
                     'Ueberschrift nur Beleg: keine Wertaenderung, kein KI-Aufruf, kein 27b; Anrede/Adresse/Feldbeschriftungen keine '
                     'Dokumentart; Steuerveranlagung bleibt; echter Gegenbeleg -> Pruefung mit Vorschlag; uebernommenes Feld bleibt erhalten')

    # --- K6-R03 Fahrzeug: Marke, Basismodell, Variante getrennt; Tabellen, beschriftete Felder, Umbrueche, raeumliche Naehe
    vc = rules.vehicle_check
    vcfg = dict(cfg, shared_auto_aliases={**cfg['shared_auto_aliases'], 'Korvi 4KT': 'Korvi-4KT', 'Mercedes-Benz GLC': 'Mercedes-GLC'})
    full = 'Korvi 4KT Privilege Launch Edition AWD'
    layouts = {'tabelle': 'Marke   Modell   Ausfuehrung\nKorvi   4KT   Privilege Launch Edition AWD',
               'felder': 'Marke: Korvi\nModell: 4KT\nAusfuehrung: Privilege Launch Edition AWD',
               'umbruch': 'Fahrzeug Korvi\n4KT Privilege\nLaunch Edition AWD'}
    # K8 (R21): getrennte Textbloecke (Leerzeile) sind KEIN gemeinsamer Fahrzeugeintrag mehr
    assert vc(full, 'Korvi\n\nTyp 4KT\nPrivilege Launch Edition AWD', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    for k_, t_ in layouts.items():
        r = vc(full, t_, vcfg)
        assert r['code'] == 'FAHRZEUG_UNBEKANNT' and r['kanonisch'] == 'Korvi-4KT' and r['basis'] and r['variante'], (k_, r)
    assert vc(full, 'Marke: Korvi\n\n\n\n\n\nModell: 4KT Privilege Launch Edition AWD', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert vc(full, 'Marke: Korvi\nModell: 7X\nAusfuehrung: Privilege Launch Edition AWD', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert vc(full, 'Korvi 4 K T Privilege Launch Edition AWD', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert vc('Korvi 7X', 'Marke: Korvi\nModell: 4KT', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    b = vc(full, 'Marke: Korvi\nModell: 4KT\nFarbe schwarz', vcfg)
    assert b['code'] == 'OK' and b['kanonisch'] == 'Korvi-4KT' and b['variante'] is False and b['bezeichnung'] == 'Korvi 4KT'
    assert vc('Mercedes-Benz GLC 300 4MATIC', 'Marke   Mercedes-Benz\nModell   GLC\nVariante   300 4MATIC', vcfg)['code'] == 'FAHRZEUG_UNBEKANNT'
    assert vc('Mercedes-Benz GLC 300', 'Marke   Mercedes-Benz\nModell   GLE\nVariante   300', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert vc('BMW X3 xDrive20d', 'Marke BMW\nModell X3\nTyp xDrive20d', vcfg)['code'] == 'NEU'
    assert vc('BMW X3 xDrive20d', 'Marke BMW\nModell X5\nTyp xDrive20d', vcfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    # Ablauf: unbekannte Variante -> einmalige Bestaetigung mit Pfadvorschlag, nur 9b; bestaetigte Variante -> Ablage
    for k_, t_ in layouts.items():
        it = run([inv_lay.split('Marke')[0] + t_], inv_ans, settings=dict(base.DEFAULTS))
        row = it['row']
        assert row['freigabe']['code'] == 'FAHRZEUG_UNBEKANNT' and row['category_proposal']['pfad'] == 'Autos/Korvi-4KT/Kauf', (k_, row.get('freigabe'))
        assert row['fahrzeug_pruefung']['code'] == 'FAHRZEUG_UNBEKANNT' and 'category' not in it['todo']
        assert not any(m == LARGE for m, _, _ in calls)
    learned = dict(vcfg, shared_auto_aliases={**vcfg['shared_auto_aliases'], full: 'Korvi-4KT'})
    item = {'pages': ['Marke: Korvi\nModell: 4KT\nAusfuehrung: Privilege Launch Edition AWD'], 'row': {'index': dict(inv_ans)}}
    assert core.run_category(item, learned, SMALL, model_v(inv_ans), lambda **k: None)
    assert item['row']['proposed_path'] == 'Autos/Korvi-4KT/Kauf' and item['row']['fahrzeug_pruefung']['art'] == 'feld'
    assert item['row']['_source'] == full   # Archivpruefung nur mit den tatsaechlichen Belegstellen (K8, R21)
    assert item['row']['classified']['entity'] == full and 'Modell: 4KT' in item['row']['classified']['fahrzeug_beleg']
    ok('K6-R03', 'Fahrzeug: Marke, Basismodell und Variante einzeln belegt in Tabelle, beschrifteten Feldern, Umbruechen und '
                 'getrennten Bloecken (hoechstens 3 Zeilen Abstand); 4KT/7X/4 K T, GLC/GLE, X3/X5 unterschieden; Variante ohne Beleg '
                 '-> nur Basismodell; unbekannte Variante einmal bestaetigen (Pfad Autos/Korvi-4KT/Kauf, kein 27b); danach Ablage')

    # --- K6-R05: KI-Aufrufe begrenzt, keine 27b-Runde fuer Ueberschrift, Schreibvarianten oder offene Fahrzeugvariante
    it = run([inv_lay], inv_ans)
    n_small = sum(m == SMALL for m, _, _ in calls)
    assert n_small <= 5 and not any(m == LARGE for m, _, _ in calls), [(m, s_[:30]) for m, s_, _ in calls]
    assert it['todo'] == set()
    with tempfile.TemporaryDirectory() as t:
        # K10: Registerabgleich wie V4.7.3 - nur EINE bekannte Art (Schreibvariante): Regel, kein KI-Aufruf
        reg = names.Registry.load(Path(t) / 'n.json')
        reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
            'Steuerveranlagung': {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []}}}
        run([tax_lay], dict(tax_ans, dokumentart='steuerveranlagung'), reg=reg)
        assert not any('auswahl' in props for _, _, props in calls)
        assert not any(props == ('subject', 'subject_beleg') for _, _, props in calls)
    ok('K6-R05', 'KI-Aufrufe: sauberes Dokument hoechstens 5 Aufrufe im 9b, kein 27b; kein KI-Abgleich fuer eine Schreibvariante '
                 'der einzigen bekannten Art; Ueberschriften-Gegenbeleg ohne 27b-Neuerkennung')

    # --- K6-R06: Herkunft nach allen Aenderungen; Diagnose-Ereignis nur mit Codes, Wahrheitswerten und Zahlen
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
            'Steuerveranlagung': {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []}}}
        it = run([tax_lay], dict(tax_ans, dokumentart='Steuer-Veranlagung'), reg=reg)
        h = it['row']['herkunft']['dokumentart']
        assert it['row']['index']['dokumentart'] == 'Steuerveranlagung' and h['geaendert'] is True
        assert h['ursprung'] == 'Steuer-Veranlagung' and h['endgueltig'] == 'Steuerveranlagung' and h['aenderungsgrund'] == 'register'
    codes = scanmod.trace_codes(t3['row'])
    assert codes['dokumentart_urteil'] == 'abweichend' and codes['dokumentart_gegenbeleg'] == 'art_nicht_im_text'
    assert all(isinstance(v, (bool, int)) or (isinstance(v, str) and _re.fullmatch(r'[a-z_A-Z]*', v)) or
               (isinstance(v, dict) and all(isinstance(x, bool) for x in v.values())) for v in codes.values()), codes
    fz = scanmod.trace_codes(run([inv_lay.split('Marke')[0] + layouts['felder']], inv_ans)['row'])
    assert fz['fahrzeug_code'] == 'FAHRZEUG_UNBEKANNT' and fz['fahrzeug_beleg_art'] == 'feld' and fz['datum_kandidaten'] == 2, fz
    ok('K6-R06', 'Herkunft nach saemtlichen Aenderungen (Ursprung, Vorschlag, endgueltig, Grund); Ueberschriftenbeleg, '
                 'Datumskandidaten und Ablehnungsgruende lokal; Diagnose-Ereignis nur Codes/Zahlen/Wahrheitswerte')



def k8_tests(base, core, rules, scan, v46, args):
    """K8: Restmaengel R21 (Fahrzeugbestandteile verschiedener Fahrzeuge kombiniert) und R22 (Datum in erster
    Tabellenzelle uebersprungen). Negativ- und Positivfaelle, Kategorie und vollstaendiger Ablagepfad."""
    import pymupdf
    from ki_scan_quality_v46_r24 import SMALL
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    vcfg = dict(cfg, shared_auto_aliases={**cfg['shared_auto_aliases'], 'Mercedes-Benz GLC': 'Mercedes-GLC'})
    vc = rules.vehicle_check
    full = 'Korvi 4KT Privilege Launch Edition AWD'

    # --- R21 Negativfaelle aus dem Review und weitere
    neg = [('BMW GLC', 'BMW X3\nMercedes-Benz GLC', 'FAHRZEUG_NICHT_IM_TEXT'),                      # Review 1
           ('Korvi 4KT', 'Korvi 7X\n\n4KT', 'FAHRZEUG_NICHT_IM_TEXT'),                               # Review 2
           (full, 'Korvi 4KT Basisausstattung\nKorvi 7X Privilege Launch Edition AWD', 'FAHRZEUG_MEHRDEUTIG'),  # Review 3
           ('BMW GLC', 'Marke: BMW\nModell: X3\n\nMarke: Mercedes-Benz\nModell: GLC', 'FAHRZEUG_NICHT_IM_TEXT'),
           ('Mercedes-Benz X3', 'Marke   Modell\nBMW   X3\nMercedes-Benz   GLC', 'FAHRZEUG_MEHRDEUTIG'),   # Tabellenzeilen, keine Freigabe
           (full, 'Marke   Modell   Ausfuehrung\nKorvi   4KT   Basis\nKorvi   7X   Privilege Launch Edition AWD', 'FAHRZEUG_MEHRDEUTIG'),
           (full, 'Marke: Korvi\nModell: 4KT\nModell: 7X\nAusfuehrung: Privilege Launch Edition AWD', 'FAHRZEUG_MEHRDEUTIG'),
           (full, 'Rechnung Servicearbeiten\nBeilage: Kaufvertrag Korvi 4KT Privilege Launch Edition AWD', 'FAHRZEUG_NICHT_IM_TEXT'),
           ('Korvi 4KT', 'Kaufvertrag Korvi 4KT\nZubehoer fuer Korvi 7X', 'FAHRZEUG_MEHRDEUTIG'),
           (full, 'Marke: Korvi\nModell: 4KT', 'OK'),                                                # nur Basis, Variante nicht
           ('Korvi 4KT', 'Marke: Korvi\n\n\n\nModell: 4KT', 'FAHRZEUG_NICHT_IM_TEXT'),               # Seitengrenze/Leerzeile
           ('Korvi 4KT', 'Seite 1 Marke: Korvi\n\nModell: 4KT Seite 2', 'FAHRZEUG_NICHT_IM_TEXT'),
           ('BMW X3 xDrive20d', 'Marke BMW\nModell X5\nTyp xDrive20d', 'FAHRZEUG_NICHT_IM_TEXT')]
    for ent, text, want in neg:
        r = vc(ent, text, vcfg)
        assert r['code'] == want, (ent, text, r)
        if want == 'OK':
            assert r['variante'] is False and r['bezeichnung'] == 'Korvi 4KT'
    # Positivfaelle: getrennte Felder, Tabelle, Umbruch, Feld mit Spaltenluecke
    pos = [(full, 'Marke: Korvi\nModell: 4KT\nAusfuehrung: Privilege Launch Edition AWD', 'feld'),
           (full, 'Marke   Korvi\nModell   4KT\nVariante   Privilege Launch Edition AWD', 'feld'),
           (full, 'Marke   Modell   Ausfuehrung\nKorvi   4KT   Privilege Launch Edition AWD', 'wortfolge'),
           (full, 'Marke   Modell   Farbe   Ausfuehrung\nKorvi   4KT   schwarz   Privilege Launch Edition AWD', 'tabelle'),
           (full, 'Fahrzeug Korvi\n4KT Privilege\nLaunch Edition AWD', 'wortfolge'),
           ('Mercedes-Benz GLC 300 4MATIC', 'Marke   Mercedes-Benz\nModell   GLC\nVariante   300 4MATIC', 'feld'),
           ('BMW X3 xDrive20d', 'Marke BMW\nModell X3\nTyp xDrive20d', 'feld')]
    for ent, text, art in pos:
        r = vc(ent, text, vcfg)
        assert r['code'] in ('FAHRZEUG_UNBEKANNT', 'NEU') and r['art'] == art and r['bezeichnung'] == ' '.join(ent.split()), (ent, text, r)
        if art in ('feld', 'tabelle'):
            assert set(r['teile']) >= {'marke', 'modell'} and all(v['text'] in text.split('\n')[v['zeile'] - 1] for v in r['teile'].values())
    # Belegstellen bis zur Archivpruefung: nur echte Stellen, nie der KI-Vorschlag
    r = vc(full, pos[0][1], vcfg)
    assert rules.verify_vehicle_parts(pos[0][1], r['teile']) == full
    assert rules.verify_vehicle_parts(pos[0][1].replace('4KT', '7X'), r['teile']) is None
    assert core.selection_text({'fahrzeug_art': 'feld', 'fahrzeug_teile': r['teile'], 'entity': 'BMW GLC'}, 'BMW X3') == 'BMW X3'
    assert core.selection_text({'fahrzeug_art': 'wortfolge', 'entity': 'BMW GLC'}, 'BMW X3\nMercedes-Benz GLC') == 'BMW X3\nMercedes-Benz GLC'

    # --- R21 Kategorie: KI-Vorschlag 'BMW GLC' wird trotz bestaetigender Mock-Antwort nicht angenommen
    def mcat(entity):
        def call(m, system, payload, schema):
            if 'route' in schema['properties']:
                return {'route': 'auto_kauf', 'entity': entity}
            return {'verdict': 'confirmed'}
        return call
    idx = {'absender': 'Autohaus AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Fahrzeug'}
    for ent, text, want in neg[:3] + neg[5:7]:
        it = {'pages': [text], 'row': {'index': dict(idx)}}
        assert not core.run_category(it, vcfg, SMALL, mcat(ent), lambda **k: None), (ent, it['row'])
        assert 'classified' not in it['row'] and it['row']['freigabe']['code'] == want, it['row'].get('freigabe')
    try:
        core.category(['BMW X3\nMercedes-Benz GLC'], idx, vcfg, SMALL, mcat('BMW GLC'), lambda **k: None)
        raise AssertionError('BMW GLC angenommen')
    except core.CategoryReview as exc:
        assert exc.code == 'FAHRZEUG_NICHT_IM_TEXT'

    # --- R21 vollstaendiger Freigabe- und Ablagepfad (scan.process)
    def make_pdf(path, lines):
        with pymupdf.open() as d:
            pg = d.new_page()
            for i, ln in enumerate(lines):
                pg.insert_text((60, 80 + 22 * i), ln, fontsize=12)
            d.save(path)

    def fake_for(entity):
        def call(m, system, payload, schema):
            data = json.loads(payload)
            src = data.get('source', data) if isinstance(data, dict) else {}
            key = next(iter(src)) if isinstance(src, dict) and src else ''
            props = schema['properties']
            if 'sender_ref' in props:
                return {'absender': 'Autohaus Muster AG', 'sender_ref': key, 'dokumentart': 'Rechnung',
                        'betreff': 'Rechnung Fahrzeugkauf', 'subject_ref': key}
            if 'issuer' in props:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            if 'verdict' in props:
                return {'verdict': 'confirmed'}
            if 'selection' in props:
                o = next((x for x in data.get('options') or [] if x['precision'] == 'day'), None)
                return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
            if 'route' in props:
                return {'route': 'auto_kauf', 'entity': entity}
            return {k: '' for k in props}
        return call
    head = ['Autohaus Muster AG', 'Industriestrasse 5, 8600 Ruebendorf', 'Ruebendorf, 30. November 2026', 'Rechnung Fahrzeugkauf']
    cases = [('neg_bmw_glc', head + ['BMW X3', 'Mercedes-Benz GLC', 'Kaufpreis CHF 50000.00'], 'BMW GLC', None),
             ('neg_korvi_7x', head + ['Korvi 7X', '', '4KT', 'Kaufpreis CHF 50000.00'], 'Korvi 4KT', None),
             ('neg_variante', head + ['Korvi 4KT Basisausstattung', 'Korvi 7X Privilege Launch Edition AWD'], full, None),
             ('k9_fall1', head + ['Korvi 4KT', 'Marke: Korvi', 'Modell: 7X', 'Modell: 4KT'], 'Korvi 4KT', None),
             ('k9_fall2', head + ['Korvi 4KT', 'Marke: Korvi', 'Modell: 4KT', 'Variante: Basis', 'Variante: Premium'], 'Korvi 4KT', None),
             ('pos_felder', head + ['Marke: Korvi', 'Modell: 4KT', 'Ausfuehrung: Privilege Launch Edition AWD', 'Kaufpreis CHF 55000.00'],
              full, 'Autos/Korvi-4KT/Kauf')]
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K8-') as tmp, ExitStack() as st:
        if args.portable:
            st.enter_context(patch.object(scan, 'publish', portable_publish))
            st.enter_context(patch.object(v46, 'atomic_json', portable_json))
        for name, lines, entity, want in cases:
            root = Path(tmp) / name
            for n in ('00_Eingang', 'Programm'):
                (root / n).mkdir(parents=True)
            c2 = dict(cfg, shared_auto_aliases={**cfg['shared_auto_aliases'], full: 'Korvi-4KT'})  # Variante bestaetigt
            (root / 'Programm' / 'kategorien.json').write_text(json.dumps(c2, ensure_ascii=False, indent=2), encoding='utf-8')
            src = root / '00_Eingang' / (name + '.pdf')
            make_pdf(src, [ln if ln else ' ' for ln in lines])
            scan.process(src, root, fake_for(entity))
            autos = sorted(p.relative_to(root / '01_Fertig').as_posix() for p in (root / '01_Fertig').rglob('*.pdf')) \
                if (root / '01_Fertig').exists() else []
            review = sorted((root / '02_Pruefen').rglob('*.pdf')) if (root / '02_Pruefen').exists() else []
            if want:
                assert len(autos) == 1 and autos[0].startswith(want + '/') and not review, (name, autos, review)
                assert '2026-11-30' in autos[0]
            else:
                assert not autos and len(review) == 1, (name, autos, review)
                autos_dir = root / '01_Fertig' / 'Autos'   # Hauptkategorieordner besteht (F61), aber kein Fahrzeugordner
                assert not autos_dir.exists() or not any(autos_dir.iterdir()), list(autos_dir.iterdir())
    ok('R21', 'Fahrzeug: Marke, Modell und Variante nur aus EINEM Eintrag (Wortfolge, Tabellenzeile, Feldblock); keine Kombination '
              'verschiedener Fahrzeuge (BMW X3 + Mercedes GLC -> kein BMW GLC; Korvi 7X/Leerzeile/4KT; Variante des 7X nicht dem 4KT); '
              'mehrere Modelle oder doppelte Felder -> FAHRZEUG_MEHRDEUTIG ohne Freigabe; Beilagen und Leerzeilen/Seitengrenzen trennen; '
              'Archivpruefung nur mit tatsaechlichen Belegstellen; vollstaendiger Ablagepfad: Negativfaelle in die Pruefung, '
              'getrennte Felder mit bestaetigter Variante nach Autos/Korvi-4KT/Kauf')

    # --- K9 (R21, Release-Review K8): Mehrdeutigkeit auch bei direktem Wortfolgetreffer und in beiden OCR-Lesarten
    k9 = [('Fall 1 widerspruechliche Modellfelder', 'Korvi 4KT\nMarke: Korvi\nModell: 7X\nModell: 4KT', None),
          ('Fall 2 doppelte Variantenfelder', 'Korvi 4KT\nMarke: Korvi\nModell: 4KT\nVariante: Basis\nVariante: Premium', None),
          ('Fall 3 widerspruechliche OCR-Lesarten', 'Korvi 4KT', 'Korvi 4KT\nKorvi 7X')]
    for name, text, alt in k9:
        assert vc('Korvi 4KT', text, vcfg, alt_text=alt)['code'] == 'FAHRZEUG_MEHRDEUTIG', name
        if alt:   # symmetrisch: Widerspruch in der gewaehlten statt in der anderen Lesart
            assert vc('Korvi 4KT', alt, vcfg, alt_text=text)['code'] == 'FAHRZEUG_MEHRDEUTIG', name
        k9calls = []

        def k9model(m, system, payload, schema):
            k9calls.append(m)
            return {'route': 'auto_kauf', 'entity': 'Korvi 4KT'} if 'route' in schema['properties'] else {'verdict': 'confirmed'}
        it = {'pages': [text], 'alt_pages': [alt] if alt else None, 'row': {'index': dict(idx)}}
        assert not core.run_category(it, vcfg, SMALL, k9model, lambda **k: None), name
        assert 'classified' not in it['row'] and 'proposed_path' not in it['row'] and it['row']['freigabe']['code'] == 'FAHRZEUG_MEHRDEUTIG'
    # unveraendert eindeutig: gleiche Angabe doppelt ist kein Widerspruch; Wortfolge ohne weiteres Modell bleibt OK
    assert vc('Korvi 4KT', 'Korvi 4KT\nMarke: Korvi\nModell: 4KT\nModell: 4KT', vcfg)['code'] == 'OK'
    assert vc('Korvi 4KT', 'Korvi 4KT', vcfg, alt_text='Korvi 4KT\nKorvi Switzerland AG')['code'] == 'OK'
    # Freigabepfad mit zweiter Lesart (Fall 3): 9b-Ablauf ohne 27b, keine Ablage
    with tempfile.TemporaryDirectory() as t:
        import ki_scan_names_v472 as names
        reg = names.Registry.load(Path(t) / 'n.json')
        lines = ['Autohaus Muster AG', 'Ruebendorf, 30. November 2026', 'Rechnung Fahrzeugkauf']
        page, alt_page = '\n'.join(lines + ['Korvi 4KT']), '\n'.join(lines + ['Korvi 4KT', 'Korvi 7X'])
        calls3 = []
        f3 = fake_for('Korvi 4KT')

        def counted(m, *a):
            calls3.append(m)
            return f3(m, *a)
        it = dict(n=1, pages=[page], alt_pages=[alt_page], report=[{'status': 'UNCHANGED'}], sha256='x', hints=rules.preanalysis([page]))
        core.stage_small(it, cfg, counted, reg, lambda **k: None, dict(base.DEFAULTS))
        assert it['row']['freigabe']['code'] == 'FAHRZEUG_MEHRDEUTIG' and 'classified' not in it['row'] and 'category' not in it['todo']
        assert all(m == SMALL for m in calls3)   # kein 27b zur Aufloesung
    ok('R21-K9', 'Fahrzeug-Mehrdeutigkeit auch bei direktem Wortfolgetreffer und in beiden OCR-Lesarten: widerspruechliche '
                 'Modellfelder, doppelte Variantenfelder, weiteres Modell nur in der anderen Lesart -> FAHRZEUG_MEHRDEUTIG, '
                 'keine Ablage (Fahrzeugpruefung, Kategorie, 9b-Ablauf, vollstaendiger Ablagepfad), kein 27b')

    # --- R22 Datum in erster Tabellenzelle
    for text in ('Rechnungsdatum   30.11.2026', 'Herr   Rechnungsdatum   30.11.2026   Kundennummer   2079525',
                 'Rechnungsdatum   30.11.2026   Kundennummer   2079525', 'Rechnungsdatum: 30.11.2026   Kundennummer   2079525',
                 'Rechnungsdatum 30.11.2026 Kundennummer 2079525', 'Zahlbar bis   15.12.2026   Rechnungsdatum   30.11.2026',
                 'Rechnungsdatum   30.11.2026   Lieferdatum   28.11.2026'):
        r = core.rule_date([text], core.calendar_options([text]))
        assert r and r['datum'] == '2026-11-30', (text, r)
        found = core._labelled_dates(text)
        assert len([f for f in found if f[0] == '2026-11-30']) == 1, found   # dedupliziert
    for text in ('Rechnungsdatum   30.11.2026   Datum   01.12.2026',      # zwei Ausstellungsbeschriftungen -> mehrdeutig
                 'Datum 30.11.2026 bis 31.12.2026', 'Kundennummer   2079525   Lieferdatum   30.11.2026'):
        assert core.rule_date([text], core.calendar_options([text])) is None, text
    ok('R22', 'Datum: erste Tabellenzelle und Beschriftung mit weiteren Feldern derselben Zeile ausgewertet (mit/ohne Doppelpunkt, '
              'Spaltenluecke oder einfache Leerzeichen); nur ermittelte Kandidaten dedupliziert; zwei Ausstellungsdaten, Zeitraum '
              'und reine Lieferdaten ohne Regel; Rollenunterscheidung unveraendert')


def k10_tests(base, core, rules):
    """K10: Feldpaare des Reviewers (Rechnung / Datum, Fahrzeug/Modell), Lernpfad der Variante, Registerabgleich wie V4.7.3,
    Dateiname ohne wiederholte Dokumentart. Nur synthetische Daten."""
    import ki_scan_names_v472 as names
    import ki_scan_naming_v480 as naming
    from ki_scan_quality_v46_r24 import SMALL
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))

    # --- K10-01 Datum: 'Rechnung / Datum: <Nr>/<Datum>' (Schraegstrich direkt vor dem Tag) - Befund 1
    def date(s):
        return core.rule_date([s], core.calendar_options([s]))
    for sep in ('/', ' / '):
        row = 'Muster   Rechnung / Datum:   AB123' + sep + '30.11.2026'
        assert date(row)['datum'] == '2026-11-30', row
        assert not date(row + '\nRechnungsdatum: 01.12.2026')            # zwei Ausstellungsdaten -> keine Regel
        assert not date(row.replace('30.11', '31.11'))                     # ungueltiges Datum
        for other in ('Auftrag', 'Lieferung'):
            assert not date(row.replace('Rechnung', other)), other         # nur die Rechnungsbeschriftung
        assert not date(row.replace('Rechnung / Datum:', ''))              # ohne Beschriftung kein Feldpaar
        r = date('Lieferung: 30.11.2026\n' + 'x' * 200 + '\n' + row)
        assert r and 'rechnung / datum' in r['date_context']              # beschriftete Stelle, nicht das Lieferdatum
    # unveraendert: Schraegstrich ohne Feldpaar bleibt ausgeschlossen (Bruch/Pfad/Nummer)
    assert not date('Vertrag AB123/30.11.2026')
    assert not core.calendar_options(['Dokument 12/30.11.2026']) or all(
        o.get('value') != '2026-11-30' for o in core.calendar_options(['Dokument 12/30.11.2026']))
    ok('K10-01', 'Datum: Feldpaar "Rechnung / Datum: Nummer/Datum" erkannt (Schraegstrich vor dem Tag), nur bei '
                 'Rechnungsbeschriftung am Zeilen- oder Zellende; zweites Ausstellungsdatum, ungueltige Daten, Auftrag/Lieferung '
                 'und Schraegstrich ohne Feldpaar weiterhin ohne Regel; beschriftete Stelle vor gleichem Lieferdatum')

    # --- K10-02 Fahrzeug: 'Fahrzeug: <Marke>' direkt ueber 'Modell: ...' als Feldblock - Befund 2
    model_ = 'Korvi 4KT'
    full = model_ + ' Privilege Launch Edition AWD'
    s = 'Fahrzeug:   Korvi\nModell:   ' + full.split(' ', 1)[1]
    for entity in (model_, full):
        v = rules.vehicle_check(entity, s, cfg)
        assert v['code'] == 'FAHRZEUG_UNBEKANNT' and v['kanonisch'] == 'Korvi-4KT' and v['bezeichnung'] == full, v
        assert rules.vehicle_check(entity, s.replace('\n', '\n\n'), cfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
        assert rules.vehicle_check(entity, s + '\nModell: 7X', cfg)['code'] == 'FAHRZEUG_MEHRDEUTIG'
        assert rules.vehicle_check(entity, s, cfg, alt_text='Korvi 7X')['code'] == 'FAHRZEUG_OCR_WIDERSPRUCH'
    c2 = dict(cfg, shared_auto_aliases={**cfg['shared_auto_aliases'], full: 'Korvi-4KT'})
    assert rules.vehicle_check(full, s, c2)['code'] == 'OK'
    assert rules.vehicle_check(model_, 'Fahrzeug:   Korvi Switzerland AG\nModell:   4KT', cfg)['code'] != 'OK'   # kein Einzelwort
    ok('K10-02', 'Fahrzeug: Feld "Fahrzeug: <Marke>" unmittelbar ueber "Modell:" belegt die Marke; nur Basis-Vorschlag mit '
                 'unbekannter Variante im Feldblock -> FAHRZEUG_UNBEKANNT (Pruefung); Leerzeile, zweites Modell und '
                 'widerspruechliche OCR-Lesart unveraendert ohne Freigabe; gelernte Variante -> OK')

    # --- K10-03 Lernpfad: Pruefvorschlag traegt die im Dokument belegte Variante, nicht den kuerzeren KI-Vorschlag
    def mcat(entity):
        def call(m, system, payload, schema):
            if 'route' in schema['properties']:
                return {'route': 'auto_kauf', 'entity': entity}
            return {'verdict': 'confirmed'}
        return call
    idx = {'absender': 'Autohaus AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung Fahrzeug'}
    try:
        core.category([s], idx, cfg, SMALL, mcat(model_), lambda **k: None)
        raise AssertionError('Variante ohne Bestaetigung angenommen')
    except core.CategoryReview as exc:
        assert exc.code == 'FAHRZEUG_UNBEKANNT', exc.code
        assert exc.proposal['fahrzeug_dokument'] == full and exc.proposal['entity'] == 'Korvi-4KT', exc.proposal
        notes = [x for r in exc.details for x in r.get('vorschlaege', []) if x.get('ergebnis') == 'FAHRZEUG_UNBEKANNT']
        assert notes and notes[0]['fahrzeug'] == full and notes[0]['fahrzeug_vorschlag'] == model_, notes
        # Bestaetigung in der Pruefoberflaeche lernt damit den Alias (actions: learn_alias)
        assert rules.tokens(exc.proposal['fahrzeug_dokument']) != rules.tokens(exc.proposal['entity'])
    try:   # bei Mehrdeutigkeit bleibt es beim KI-Vorschlag (keine Lesart wird bevorzugt)
        core.category([s], idx, cfg, SMALL, mcat(model_), lambda **k: None, alt_pages=['Korvi 7X'])
        raise AssertionError('Widerspruch angenommen')
    except core.CategoryReview as exc:
        assert exc.code == 'FAHRZEUG_OCR_WIDERSPRUCH' and exc.proposal['fahrzeug_dokument'] == model_, exc.proposal
    ok('K10-03', 'Lernpfad: Pruefvorschlag und Pruefhinweis nennen bei FAHRZEUG_UNBEKANNT die im Dokument belegte Variante '
                 '(KI-Vorschlag separat); Bestaetigung lernt damit die Variante statt endloser Pruefschleife; bei OCR-Widerspruch '
                 'unveraendert der KI-Vorschlag')

    # --- K10-04 Registerabgleich wie V4.7.3: spezifischere bekannte Art desselben Absenders (Befund 4)
    page = ('Stadt Ruebendorf\nSteueramt\n\nRuebendorf, 25. Juni 2026\n\nSteuerveranlagung Liegenschaften\n'
            'Steuerperiode 2025\nGrundstueckgewinn Parzelle\n')
    calls = []

    def tax(m, system, payload, schema):
        p = schema['properties']
        data = json.loads(payload)
        calls.append((m, tuple(sorted(p))))
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        if 'sender_ref' in p:
            return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': 'Steuerveranlagung',
                    'betreff': 'Steuerveranlagung 2025', 'subject_ref': key}
        if 'issuer' in p:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'auswahl' in p:
            return {'auswahl': next(i for i, v in data['bekannte_arten'].items()
                                    if v['dokumentart'] == 'Steuerveranlagung Liegenschaften')}
        if 'subject' in p:
            return {'subject': 'confirmed', 'subject_beleg': ''}
        if 'selection' in p:
            o = next((x for x in data['options'] if x['value'] == '2026-06-25'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'route' in p:
            return {'route': 'steuer', 'entity': None}
        if 'verdict' in p:
            return {'verdict': 'confirmed'}
        return {k: '' for k in p}

    def run_tax(types):
        calls.clear()
        with tempfile.TemporaryDirectory() as t:
            reg = names.Registry.load(Path(t) / 'n.json')
            reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
                k: {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': [b]} for k, b in types.items()}}
            it = dict(n=1, pages=[page], alt_pages=[page], report=[{'status': 'UNCHANGED'}], sha256='x',
                      hints=rules.preanalysis([page]))
            core.stage_small(it, cfg, tax, reg, lambda **k: None, dict(base.DEFAULTS))
            return it['row']['index']
    ix = run_tax({'Steuerveranlagung': 'Steuerveranlagung 2024',
                  'Steuerveranlagung Liegenschaften': 'Steuerveranlagung Liegenschaften Grundstueckgewinn 2024',
                  'Steuerrechnung': 'Steuerrechnung 2024'})
    assert ix['dokumentart'] == 'Steuerveranlagung Liegenschaften' and 'Liegenschaften' in ix['betreff'], ix
    assert ix['dokumentart_abgleich'] == 'modell_inhalt_geprueft', ix.get('dokumentart_abgleich')
    assert sum('auswahl' in p for _, p in calls) == 1 and all(m == SMALL for m, _ in calls)
    ix = run_tax({'Steuerveranlagung': 'Steuerveranlagung 2024'})     # nur eine bekannte Art: kein KI-Abgleich
    assert ix['dokumentart'] == 'Steuerveranlagung' and not any('auswahl' in p for _, p in calls)
    ok('K10-04', 'Registerabgleich der Dokumentart wieder wie V4.7.3: erkannte Art mit spezifischerer bekannter Art desselben '
                 'Absenders (Steuerveranlagung -> Steuerveranlagung Liegenschaften) nur nach Vertraeglichkeitsregel und belegter '
                 'Gegenpruefung, Betreff angeglichen, nur 9b; einzige bekannte Art ohne KI-Aufruf')

    # --- K10-05 Dateiname: Dokumentart nicht als Grundwort im Betreff wiederholt (Befund 3)
    folder = Path('H:/KI-Scan/01_Fertig/Autos/Korvi-4KT/Kauf')
    for kind, subject, want in [('Rechnung', 'Neufahrzeugrechnung Korvi 4KT Privilege Launch Edition AWD',
                                 'Rechnung-Neufahrzeug-4KT-Privilege-Launch-Edition-AWD'),
                                ('Rechnung', 'Monatsrechnung November 2026', 'Rechnung-Monatsrechnung-November-2026'),
                                ('Monatsrechnung', 'Monatsrechnung Dezember 2026', 'Monatsrechnung-Dezember-2026')]:
        stem, _ = naming.stem_for({'datum': '2026-11-30', 'precision': 'day', 'absender': 'Korvi Switzerland AG',
                                   'dokumentart': kind, 'betreff': subject}, folder, {'dateiname_obergrenze': 120}, protect=[full])
        assert stem.split('_', 2)[2] == want, (stem, want)
        assert stem.split('_', 2)[2].startswith(kind.replace(' ', '-'))     # Dokumentart unveraendert und vorne
    ok('K10-05', 'Dateiname: Betreffwort mit der Dokumentart als Grundwort (Neufahrzeugrechnung nach Rechnung) wird auf den '
                 'unterscheidenden Teil reduziert; nur eindeutige Zerlegungen, Dokumentart unveraendert und vollstaendig')


def k11_tests(base, scan, v46, args):
    """K11: Dateiname - Gesamtlaenge 60/80 inkl. '.pdf', Rechtsform, Kurznamensregister, Rangfolge, XMP vollstaendig,
    Kollision, Transaktion/Ruecknahme, keine Umbenennung des Bestands, keine zusaetzlichen KI-Aufrufe."""
    import pymupdf
    import ki_scan_actions_v480 as actions
    import ki_scan_naming_v480 as naming

    def make_pdf(path, lines):
        with pymupdf.open() as d:
            pg = d.new_page()
            for i, ln in enumerate(lines):
                pg.insert_text((60, 80 + 22 * i), ln, fontsize=12)
            d.save(path)
    sender = 'Kantonales Steueramt Zuerich AG'
    subject = ('Steuerausscheidung Interkantonale und internationale Steuerausscheidung Staats- und Gemeindesteuern '
               'Periode 2025')
    calls = []

    def fake(m, system, payload, schema):
        calls.append(m)
        data = json.loads(payload)
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        p = schema['properties']
        if 'sender_ref' in p:
            return {'absender': sender, 'sender_ref': key, 'dokumentart': 'Steuerausscheidungsbescheid', 'betreff': subject,
                    'subject_ref': key}
        if 'issuer' in p:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'selection' in p:
            o = next((x for x in data.get('options') or [] if x['precision'] == 'day'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'route' in p:
            return {'route': 'steuer', 'entity': None}
        if 'verdict' in p:
            return {'verdict': 'confirmed'}
        return {k: '' for k in p}
    lines = [sender, 'Bahnhofstrasse 1, 8000 Zuerich', 'Zuerich, 25. Juni 2026', 'Steuerausscheidungsbescheid',
             'Interkantonale und internationale Steuerausscheidung', 'Staats- und Gemeindesteuern Periode 2025']
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K11-') as tmp, ExitStack() as st:
        if args.portable:
            st.enter_context(patch.object(scan, 'publish', portable_publish))
            st.enter_context(patch.object(v46, 'atomic_json', portable_json))
        root = Path(tmp) / 'root'
        for n in ('00_Eingang', 'Programm'):
            (root / n).mkdir(parents=True)
        shutil.copy(HERE / 'kategorien.json', root / 'Programm' / 'kategorien.json')

        def run(name):
            src = root / '00_Eingang' / (name + '.pdf')
            make_pdf(src, lines + [name])   # verschiedener Inhalt, gleiche Identitaet
            calls.clear()
            scan.process(src, root, fake)
            return len(calls)

        # --- K11-01 Gesamtlaenge, Rechtsform, Rangfolge, XMP vollstaendig, keine abgeschnittenen Woerter
        n1 = run('a')
        done = sorted((root / '01_Fertig').rglob('*.pdf'))
        assert len(done) == 1, done
        f1 = done[0]
        assert f1.name == '2026-06-25_Kantonales-Steueramt-Zuerich_Steuerausscheidungsbescheid-2025.pdf', f1.name
        assert len(f1.name) <= 80 and f1.parent.name == 'Kantonales-Steueramt-Zuerich-AG', f1   # Ordner: voller Name
        x = scan.read_xmp(f1)
        assert x['provider'] == sender and x['subjectFull'] == subject and x['documentType'] == 'Steuerausscheidungsbescheid', x
        assert x['fileNameProvider'] == 'Kantonales-Steueramt-Zuerich' and x['fileNameProviderForm'] == 'rechtsform'
        assert x['fileNameShortened'] == 'true'
        ok('K11-01', 'Dateiname: Ziel 60 / Obergrenze 80 Zeichen fuer den GANZEN Namen inkl. .pdf; Rechtsform entfernt (nur Name, '
                     'Ordner unveraendert); ueber 80 entfallen Betreffwoerter nach Rangfolge, Kern (Datum, Absender, Dokumentart, '
                     'Jahr) bleibt; keine abgeschnittenen Woerter; XMP mit vollem Absender, Betreff und Kuerzungsangabe')

        # --- K11-02 Kurznamensregister ueber die Aktion (Transaktion), nur kuenftige Namen, Bestand unveraendert
        before = sorted(p.relative_to(root).as_posix() for p in (root / '01_Fertig').rglob('*.pdf'))
        try:
            actions.set_short_name(root, 'Andere Behoerde', 'Steueramt ZH')
            actions.set_short_name(root, sender, 'Steueramt ZH')
            raise AssertionError('doppelter Kurzname angenommen')
        except actions.ActionError as exc:
            assert 'doppelt' in str(exc)
        actions.set_short_name(root, 'Andere Behoerde', '')   # entfernen
        tx = actions.set_short_name(root, sender, 'Steueramt ZH')
        assert actions.short_names(root) == {sender: 'Steueramt ZH'}
        assert actions.short_name_preview(root, sender, 'Steueramt ZH', {})[0] == '2026-01-31_Steueramt-ZH_Rechnung.pdf'
        assert sorted(p.relative_to(root).as_posix() for p in (root / '01_Fertig').rglob('*.pdf')) == before  # nichts umbenannt
        n2 = run('b')
        new = [p for p in (root / '01_Fertig').rglob('*.pdf') if p != f1]
        assert len(new) == 1 and new[0].parent == f1.parent, new                     # gleicher Ordner (voller Name)
        assert new[0].name == '2026-06-25_Steueramt-ZH_Steuerausscheidungsbescheid-Gemeindesteuern-2025.pdf', new[0].name
        x2 = scan.read_xmp(new[0])
        assert x2['provider'] == sender and x2['fileNameProviderForm'] == 'kurzname' and x2['subjectFull'] == subject
        assert n2 == n1, (n1, n2)   # keine zusaetzlichen KI-Aufrufe durch Kurzname/Rechtsform/Kuerzung
        ok('K11-02', 'Kurznamensregister: Pflege als Transaktion, doppelte Kurznamen abgelehnt, Entfernen moeglich, Vorschau; '
                     'wirkt nur auf kuenftige Dateinamen (Bestand unveraendert), Ordner und XMP mit vollem Namen; keine '
                     'zusaetzlichen KI-Aufrufe')

        # --- K11-03 Namenskonflikt: gleiche Identitaet -> eindeutige Nummer, nichts ueberschrieben
        run('c')
        names_ = sorted(p.name for p in f1.parent.glob('*.pdf'))
        assert '2026-06-25_Steueramt-ZH_Steuerausscheidungsbescheid-Gemeindesteuern-2025_002.pdf' in names_, names_
        assert len(names_) == 3 and len(set(names_)) == 3
        ok('K11-03', 'Namenskonflikt: gleicher Dateiname -> eindeutige Nummer (_002), keine Datei ueberschrieben')

        # --- K11-04 Ruecknahme der Kurznamen-Aenderung; Einstellungen; Rechtsform abschaltbar
        base.CorrectionJournal(root).undo(tx)
        assert actions.short_names(root) == {}
        try:
            base.validate_settings({'dateiname_ziellaenge': 70, 'dateiname_obergrenze': 60})
            raise AssertionError('Obergrenze unter Ziel angenommen')
        except base.SettingsError:
            pass
        d = base.validate_settings({'betreff_ziellaenge': 60})
        assert (d['dateiname_ziellaenge'], d['dateiname_obergrenze'], d['rechtsform_entfernen']) == (60, 80, True)
        assert naming.sender_for_name(sender, {'rechtsform_entfernen': False}, root)[0] == 'Kantonales-Steueramt-Zuerich-AG'
        ok('K11-04', 'Kurzname rueckgaengig (Korrekturjournal); Einstellungen dateiname_ziellaenge/-obergrenze/rechtsform_entfernen '
                     'mit Standard 60/80/ein, Obergrenze nie unter Ziel; Rechtsform-Entfernung abschaltbar')


def k12_tests(base, scan, v46, args):
    """K12: Fahrzeug im Dateinamen (fahrzeug_im_dateinamen basismodell/vollstaendig). Nur Namensbildung; XMP, Pruefvorschlag,
    Fahrzeugregister und Analyse unveraendert vollstaendig; keine zusaetzlichen KI-Aufrufe."""
    import pymupdf
    import ki_scan_actions_v480 as actions
    full = 'Korvi 4KT Privilege Launch Edition AWD'
    calls = []

    def fake(m, system, payload, schema):
        calls.append(m)
        data = json.loads(payload)
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        p = schema['properties']
        if 'sender_ref' in p:
            return {'absender': 'Garage von Moos AG', 'sender_ref': key, 'dokumentart': 'Rechnung',
                    'betreff': 'Rechnung ' + full, 'subject_ref': key}
        if 'issuer' in p:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'selection' in p:
            o = next((x for x in data.get('options') or [] if x['precision'] == 'day'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'route' in p:
            return {'route': 'auto_kauf', 'entity': full}
        if 'verdict' in p:
            return {'verdict': 'confirmed'}
        return {k: '' for k in p}
    lines = ['Garage von Moos AG', 'Industriestrasse 5, 8600 Ruebendorf', 'Ruebendorf, 30. November 2026', 'Rechnung',
             'Marke: Korvi', 'Modell: 4KT', 'Ausfuehrung: Privilege Launch Edition AWD', 'Kaufpreis CHF 55000.00']
    results = {}
    for mode in ('basismodell', 'vollstaendig', None):
        with tempfile.TemporaryDirectory(prefix='KI-Scan-K12-') as tmp, ExitStack() as st:
            if args.portable:
                st.enter_context(patch.object(scan, 'publish', portable_publish))
                st.enter_context(patch.object(v46, 'atomic_json', portable_json))
            root = Path(tmp) / 'root'
            for n in ('00_Eingang', 'Programm'):
                (root / n).mkdir(parents=True)
            cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
            cfg['shared_auto_aliases'][full] = 'Korvi-4KT'   # Variante bereits bestaetigt (Fahrzeugregister)
            (root / 'Programm' / 'kategorien.json').write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
            base.atomic_json(root / 'Programm' / 'kurznamen_v480.json', {'version': 1, 'eintraege': {'Garage von Moos': 'von Moos'}})
            if mode:
                base.atomic_json(root / 'Programm' / base.SETTINGS_FILE, {'fahrzeug_im_dateinamen': mode})
            src = root / '00_Eingang' / 'z.pdf'
            with pymupdf.open() as d:
                pg = d.new_page()
                for i, ln in enumerate(lines):
                    pg.insert_text((60, 80 + 22 * i), ln, fontsize=12)
                d.save(src)
            calls.clear()
            scan.process(src, root, fake)
            done = sorted((root / '01_Fertig').rglob('*.pdf'))
            assert len(done) == 1 and done[0].parent.relative_to(root / '01_Fertig').as_posix() == 'Autos/Korvi-4KT/Kauf', done
            x = scan.read_xmp(done[0])
            assert x['subjectFull'] == 'Rechnung ' + full and x['entity'] == 'Korvi-4KT', x      # XMP vollstaendig
            assert json.loads((root / 'Programm' / 'kategorien.json').read_text(encoding='utf-8'))['shared_auto_aliases'][full] == 'Korvi-4KT'
            results[mode] = (done[0].name, len(calls))
    assert results['basismodell'][0] == '2026-11-30_von-Moos_Rechnung-Korvi-4KT.pdf', results
    assert results[None][0] == results['basismodell'][0]                         # Standard = basismodell
    assert results['vollstaendig'][0] == '2026-11-30_von-Moos_Rechnung-Korvi-4KT-Privilege-Launch-Edition-AWD.pdf', results
    assert len({n for _, n in results.values()}) == 1, results                    # keine zusaetzlichen KI-Aufrufe
    assert base.validate_settings({})['fahrzeug_im_dateinamen'] == 'basismodell'
    try:
        base.validate_settings({'fahrzeug_im_dateinamen': 'kurz'})
        raise AssertionError('ungueltiger Wert angenommen')
    except base.SettingsError:
        pass
    # Pruefoberflaeche: Vorschau mit Basismodell, Pruefwerte (fahrzeug_dokument) unveraendert vollstaendig
    root = Path(tempfile.mkdtemp(prefix='KI-Scan-K12b-'))
    try:
        (root / 'Programm').mkdir(parents=True)
        shutil.copy(HERE / 'kategorien.json', root / 'Programm' / 'kategorien.json')
        cfg = scan.runtime_config(root, base.load_settings(root))
        values = {'absender': 'Garage von Moos AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung ' + full, 'datum': '2026-11-30',
                  'route': 'auto_kauf', 'entity': 'Korvi-4KT', 'fahrzeug_dokument': full}
        pv = actions.preview_review(root, {}, dict(values), cfg, base.load_settings(root))
        assert pv['stem'] == '2026-11-30_Garage-von-Moos_Rechnung-Korvi-4KT' and values['fahrzeug_dokument'] == full, pv['stem']
        pv = actions.preview_review(root, {}, dict(values), cfg, {**base.load_settings(root), 'fahrzeug_im_dateinamen': 'vollstaendig'})
        assert pv['stem'].endswith('Rechnung-Korvi-4KT-Privilege-Launch-Edition-AWD'), pv['stem']
    finally:
        shutil.rmtree(root, ignore_errors=True)
    ok('K12', 'Fahrzeug im Dateinamen: Standard basismodell -> 2026-11-30_von-Moos_Rechnung-Korvi-4KT.pdf (Kurzname auch ohne '
              'Rechtsform gefunden); vollstaendig -> ganze Bezeichnung; XMP-Betreff, Fahrzeugordner, Fahrzeugregister und '
              'Pruefwerte vollstaendig; gleiche KI-Aufrufe; ungueltiger Wert abgelehnt')


def k13_tests(base, scan, core, rules):
    """K13: Datum (Unsicherheit vs. Widerspruch, Belege, Vorschlag), Hauptdokumentart vs. Abschnittsueberschrift,
    Plausibilitaet der Freigabe. Synthetische Daten nach dem Muster des realen Falls."""
    import ki_scan_names_v472 as names
    from ki_scan_quality_v46_r24 import SMALL
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    section = 'Details zu den Liegenschaften'
    page = ('Stadt Ruebendorf\nSteueramt\nUsterstrasse 2\n8600 Ruebendorf\n\nHerr Max Muster\nMusterweg 1\n8600 Ruebendorf\n\n'
            'Steuerveranlagung Liegenschaften\nSteuerperiode 01.01.2025 - 31.12.2025\n\n'
            'Steueramt Ruebendorf   25.06.2026\n\n' + section + ' für Staats- und Gemeindesteuern 2025\n'
            'Parzelle 4711   Vermoegenssteuerwert   512000\nZahlbar bis 31.07.2026\n')
    calls = []

    def model(doc_type=section, subject=section, verdict='uncertain'):
        def call(m, system, payload, schema):
            p = schema['properties']
            data = json.loads(payload)
            calls.append((m, tuple(sorted(p))))
            src = data.get('source', data) if isinstance(data, dict) else {}
            key = next(iter(src)) if isinstance(src, dict) and src else ''
            if 'sender_ref' in p:
                return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': doc_type, 'betreff': subject,
                        'subject_ref': key}
            if 'issuer' in p:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            if 'auswahl' in p:
                return {'auswahl': ''}          # wie im realen Lauf: Modell waehlt keine bekannte Art
            if 'selection' in p:
                o = next((x for x in data['options'] if x['value'] == '2026-06-25'), None)
                return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
            if 'verdict' in p:
                return {'verdict': verdict if 'ausgewaehlte Datum' in system else 'confirmed'}
            if 'route' in p:
                return {'route': 'steuer', 'entity': None}
            return {k: '' for k in p}
        return call

    def run(types=None, alt=None, **kw):
        calls.clear()
        with tempfile.TemporaryDirectory() as t:
            reg = names.Registry.load(Path(t) / 'n.json')
            if types is not None:
                reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
                    k: {'status': st, 'synonyme': {}, 'beispiele': []} for k, st in types.items()}}
            it = dict(n=1, pages=[page], alt_pages=[alt if alt is not None else page], report=[{'status': 'UNCHANGED'}],
                      sha256='x', hints=rules.preanalysis([page]))
            core.stage_small(it, cfg, model(**kw), reg, lambda **k: None, dict(base.DEFAULTS))
            return it
    known = {'Steuerveranlagung Liegenschaften': names.CONFIRMED, 'Steuerveranlagung': names.CONFIRMED,
             'Steuerrechnung': names.CONFIRMED}

    # --- K13-01 Datum: 'uncertain' mit uebereinstimmenden Lesarten und Kontext belegt; Widerspruch nie
    it = run(known)
    ix = it['row']['index']
    assert ix['date_status'] == 'DATE_VALID' and ix['datum'] == '2026-06-25' and ix['date_source'] == 'modell_belegt', ix
    assert ix['datum_gegenpruefung'] == 'uncertain' and 'lesarten_gleich' in ix['datum_belege']
    assert all(m == SMALL for m, _ in calls) and 'date' not in it['todo']           # kein 27b noetig
    it = run(known, alt=page.replace('25.06.2026', '26.06.2026'))                     # Lesarten uneinig
    ix = it['row']['index']
    assert ix['date_status'] == 'DATE_PENDING' and ix['date_grund'] == 'DATUM_ROLLE_UNSICHER', ix
    assert ix['datum_vorschlag']['wert'] == '2026-06-25' and ix['datum_abgelehnt']['beleg_fehlt'] == 'lesarten_ungleich'
    assert scan.date_hints(it)[0] == {'seite': 1, 'wert': '2026-06-25', 'hinweis': 'vorgeschlagen'}   # zur Bestaetigung zuerst
    assert it['row']['status'] in core.VALID and not it['row'].get('dokumentart_konflikt')   # fehlendes Datum allein sperrt nicht
    it = run(known, verdict='contradiction')
    ix = it['row']['index']
    assert ix['date_grund'] == 'DATUM_ROLLE_MEHRDEUTIG' and not ix.get('datum_vorschlag'), ix
    competing = page.replace('Steueramt Ruebendorf   25.06.2026', 'Steueramt Ruebendorf   25.06.2026\nDatum: 20.06.2026')
    opts = core.date_candidates([competing], [competing])
    chosen = next(o for o in opts if o['value'] == '2026-06-25')
    assert core.date_corroboration(chosen, opts, [competing], 'issue') == (False, ['lesarten_gleich', 'konkurrierendes_ausstellungsdatum'])
    assert core.date_corroboration(chosen, opts, [competing], 'transmission')[0] is False
    ok('K13-01', 'Datum: Gegenpruefung "uncertain" getrennt von "contradiction"; Uebernahme nur mit Belegen (beide OCR-Lesarten '
                 'gleich, Rolle Ausstellung ohne Gegenkontext, kein konkurrierendes Ausstellungsdatum), Quelle modell_belegt, kein 27b; '
                 'sonst DATUM_ROLLE_UNSICHER mit Vorschlag zur Bestaetigung (Ergaenzungsliste zuerst, Pruefung vorbelegt); '
                 'Widerspruch nie uebernommen; fehlendes Datum allein sperrt die Ablage nicht')

    # --- K13-02 Hauptdokumentart statt Abschnittsueberschrift (Register + Dokumentkontext), Betreff aus der Zeile
    it = run(known)
    ix, row = it['row']['index'], it['row']
    assert ix['dokumentart'] == 'Steuerveranlagung Liegenschaften', ix
    assert ix['betreff'] == 'Details zu den Liegenschaften für Staats- und Gemeindesteuern 2025', ix['betreff']
    assert ix['dokumentart_abgleich'] == 'abschnitt_register' and ix['dokumentart_abschnitt'] == section
    assert not row.get('dokumentart_konflikt') and row['status'] in core.VALID and row.get('classified', {}).get('route') == 'steuer'
    assert not any(op[0] == 'type_new' for op in it['learn']), it['learn']                       # Abschnitt nicht gelernt
    assert sum('auswahl' in p for _, p in calls) == 1                                              # keine zusaetzliche KI
    it = run(None)                                     # unbekannter Absender: Ueberschrift nur als Vorschlag -> Pruefung
    row = it['row']
    assert row['index']['dokumentart'] == 'Steuerveranlagung Liegenschaften' and row['dokumentart_konflikt']['gegenbeleg'] == 'abschnitt'
    assert row['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT' and 'classified' not in row, row.get('freigabe')
    it = run({section: names.CONFIRMED, **known})      # vom Benutzer bestaetigte Art bleibt
    assert it['row']['index']['dokumentart'] == section and not it['row'].get('dokumentart_konflikt')
    it = run({section: names.AUTO, **known})           # automatisch gelernte Abschnittsart wird korrigiert
    assert it['row']['index']['dokumentart'] == 'Steuerveranlagung Liegenschaften'
    it = run(known, doc_type='Steuerveranlagung Liegenschaften', subject='Steuerveranlagung Liegenschaften 2025')
    assert it['row']['index']['dokumentart'] == 'Steuerveranlagung Liegenschaften' and 'dokumentart_abschnitt' not in it['row']['index']
    assert rules.section_like(section) and not rules.section_like('Steuerveranlagung Liegenschaften')
    assert not rules.section_like('Nachtrag zum Versicherungsschein') and not rules.section_like('Detailhandelsrechnung')
    ok('K13-02', 'Dokumentart: Abschnittsueberschrift (Details/Uebersicht/Berechnung ...) nicht als Hauptart; Hauptart aus '
                 'Registerarten desselben Absenders, die woertlich im Dokument stehen (spezifischste), Betreff aus der '
                 'vollstaendigen Dokumentzeile; ohne Registertreffer Hauptueberschrift nur als Vorschlag -> Pruefung; '
                 'bestaetigte Registerart bleibt; Abschnitt nicht gelernt; keine zusaetzlichen KI-Aufrufe')

    # --- K13-03 Plausibilitaet: offenes Datum + neue Art + Betreff gleich Art ohne Ueberschriftsbeleg -> Pruefung
    def gate(doc_type, subject, date_ok, neu=True, text='Absender AG\n\nSehr geehrte Damen und Herren\n'):
        item = {'pages': [text], 'report': [{'status': 'UNCHANGED'}], 'todo': set(),
                'row': {'index': {'absender': 'Absender AG', 'dokumentart': doc_type, 'betreff': subject,
                                  'datum': '2026-06-25' if date_ok else '0000-00-00', 'precision': 'day' if date_ok else 'unknown',
                                  'date_status': 'DATE_VALID' if date_ok else 'DATE_PENDING'},
                        'dokumentart_neu': neu, 'classified': {'route': 'steuer', 'entity': None}, 'visual': False}}
        core.refresh_status(item)
        return item['row']
    r = gate('Grundstueckgewinnsteuer', 'Grundstueckgewinnsteuer', False)
    assert r['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT' and r['dokumentart_konflikt']['gegenbeleg'] == 'plausibilitaet', r
    assert 'freigabe' not in gate('Grundstueckgewinnsteuer', 'Grundstueckgewinnsteuer', True)            # Datum vorhanden
    assert 'freigabe' not in gate('Grundstueckgewinnsteuer', 'Grundstueckgewinnsteuer Parzelle 4711', False)  # Betreff anders
    assert 'freigabe' not in gate('Grundstueckgewinnsteuer', 'Grundstueckgewinnsteuer', False, neu=False)   # registrierte Art
    assert 'freigabe' not in gate('Grundstueckgewinnsteuer', 'Grundstueckgewinnsteuer', False,
                                  text='Absender AG\n\nGrundstueckgewinnsteuer\n\nSehr geehrte Damen und Herren\n')  # Ueberschrift
    ok('K13-03', 'Freigabe: offenes Datum + neue Dokumentart + Betreff gleich Dokumentart -> Plausibilitaetspruefung; ohne '
                 'vollstaendige Ueberschrift -> Pruefung mit Vorschlag; ein fehlendes Datum allein, eine registrierte Art, ein '
                 'abweichender Betreff oder ein Ueberschriftsbeleg sperren nicht')


def k14_tests(base, core, rules):
    """K14: R23 (Hauptueberschrift vor Fliesstext, kein Uebernehmen bei Widerspruch) und R24 (Gegenbelege aus allen
    vorhandenen Datumskandidaten aller Seiten, Hauptdokument und Beilagen). Positive und negative Faelle, ohne KI-Zusatz."""
    import ki_scan_names_v472 as names
    from ki_scan_quality_v46_r24 import SMALL
    cfg = json.loads((HERE / 'kategorien.json').read_text(encoding='utf-8-sig'))
    section = 'Details zu den Liegenschaften'
    head = 'Stadt Ruebendorf\nSteueramt\nUsterstrasse 2\n8600 Ruebendorf\n\nHerr Max Muster\nMusterweg 1\n8600 Ruebendorf\n\n'
    tail = ('Steueramt Ruebendorf   25.06.2026\n\n' + section + ' für Staats- und Gemeindesteuern 2025\n'
            'Parzelle 4711   Vermoegenssteuerwert   512000\nZahlbar bis 31.07.2026\n')
    calls = []

    def call(m, system, payload, schema):
        p = schema['properties']
        data = json.loads(payload)
        calls.append(m)
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        if 'sender_ref' in p:
            return {'absender': 'Stadt Ruebendorf', 'sender_ref': key, 'dokumentart': section, 'betreff': section, 'subject_ref': key}
        if 'issuer' in p:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'auswahl' in p:
            return {'auswahl': ''}
        if 'selection' in p:
            o = next((x for x in data['options'] if x['value'] == '2026-06-25'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'verdict' in p:
            return {'verdict': 'uncertain' if 'ausgewaehlte Datum' in system else 'confirmed'}
        if 'route' in p:
            return {'route': 'steuer', 'entity': None}
        return {k: '' for k in p}

    def run(pages, types):
        calls.clear()
        with tempfile.TemporaryDirectory() as t:
            reg = names.Registry.load(Path(t) / 'n.json')
            reg.senders['Stadt Ruebendorf'] = {'status': names.CONFIRMED, 'varianten': {}, 'dokumentarten': {
                k: {'status': names.CONFIRMED, 'synonyme': {}, 'beispiele': []} for k in types}}
            it = dict(n=1, pages=pages, alt_pages=list(pages), report=[{'status': 'UNCHANGED'}] * len(pages), sha256='x',
                      hints=rules.preanalysis(pages))
            core.stage_small(it, cfg, call, reg, lambda **k: None, dict(base.DEFAULTS))
            return it['row']
    svl = 'Steuerveranlagung Liegenschaften'

    # --- R23 positiv: Registerart als Hauptueberschrift (auch weniger spezifische, im Kopf enthaltene Art)
    r = run([head + svl + '\nSteuerperiode 2025\n\n' + tail], [svl, 'Steuerveranlagung'])
    assert r['index']['dokumentart'] == svl and r['index']['dokumentart_abgleich'] == 'abschnitt_register'
    assert not r.get('dokumentart_konflikt') and r['status'] in core.VALID
    r = run([head + svl + '\nSteuerperiode 2025\n\n' + tail], ['Steuerveranlagung'])
    assert r['index']['dokumentart'] == 'Steuerveranlagung' and r['index']['dokumentart_abgleich'] == 'abschnitt_register', r['index']
    # R23 negativ 1: Registerart nur im Fliesstext -> keine automatische Uebernahme, Pruefung mit Vorschlag
    body = head + ('Gemaess der ' + svl + ' vom Vorjahr wurden die Werte unveraendert uebernommen und neu berechnet.\n\n') + tail
    r = run([body], [svl])
    assert r['index']['dokumentart_abgleich'] == 'abschnitt_fliesstext' and r['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT', r
    assert 'classified' not in r and r['dokumentart_konflikt']['vorschlag'] == svl
    # R23 negativ 2: widersprechende Hauptueberschrift (Seite 1) -> keine Uebernahme, Hauptueberschrift als Vorschlag
    r = run([head + 'Steuerrechnung\n\n' + svl + '\nSteuerperiode 2025\n\n' + tail], [svl, 'Steuerveranlagung'])
    assert r['index']['dokumentart_abgleich'] == 'abschnitt_widerspruch' and r['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT', r['index']
    assert r['dokumentart_konflikt']['vorschlag'] == 'Steuerrechnung' and 'classified' not in r
    # R23 negativ 3: zwei verschiedene Registerarten als Ueberschrift -> mehrdeutig, Pruefung
    r = run([head + 'Steuerrechnung\n\n' + svl + '\nSteuerperiode 2025\n\n' + tail], [svl, 'Steuerrechnung'])
    assert r['index']['dokumentart_abgleich'] == 'abschnitt_mehrdeutig' and r['freigabe']['code'] == 'DOKUMENTART_NICHT_BELEGT'
    assert all(m == SMALL for m in calls)
    assert rules.types_agree('Steuerveranlagung', svl) and not rules.types_agree('Steuerrechnung', svl)
    ok('R23', 'Dokumentart: Registerart nur automatisch, wenn sie als Ueberschrift steht und der Hauptueberschrift der Seite 1 '
              'nicht widerspricht; reiner Fliesstexttreffer, widersprechende Hauptueberschrift oder mehrere Treffer -> keine '
              'Uebernahme, Pruefung mit Vorschlag (Hauptueberschrift hat Vorrang); positive Faelle unveraendert; keine KI-Zusatzaufrufe')

    # --- R24 Datum: alle vorhandenen Kandidaten aller Seiten, Hauptdokument und Beilagen
    p1 = head + svl + '\n\n' + tail                                   # 25.06.2026 ohne Beschriftung (Kriterium 4)
    p1_issue = p1.replace('Steueramt Ruebendorf   25.06.2026', 'Ruebendorf, 25. Juni 2026')   # eigener Ausstellungskontext
    filler = 'Fortsetzung\n' + 'Position 1   Wert   1000\n' * 3

    def corr(pages, value='2026-06-25'):
        opts = core.date_candidates(pages, pages)
        chosen = next(o for o in opts if o['value'] == value)
        return core.date_corroboration(chosen, opts, pages, 'issue')
    assert corr([p1]) == (True, ['lesarten_gleich', 'einziges_datum_ohne_andere_rolle'])
    # negativ: Ausstellungsdatum bzw. unbestimmtes Datum auf Seite 3 des Hauptdokuments (bisher nicht geprueft)
    n1 = [p1, filler, filler + 'Datum: 20.06.2026\n']
    assert corr(n1) == (False, ['lesarten_gleich', 'konkurrierendes_ausstellungsdatum']), corr(n1)
    n2 = [p1, filler, filler + 'Steuerausweis   15.05.2026\n']
    assert corr(n2) == (False, ['lesarten_gleich', 'konkurrierende_daten_ohne_rolle']), corr(n2)
    # Beilagen: eigenes Ausstellungsdatum der Beilage sperrt ein im Hauptdokument belegtes Ausstellungsdatum nicht ...
    att = 'Beilage 1\nRechnung Schaetzung\nRechnungsdatum: 12.03.2026\n'
    assert corr([p1_issue, filler, att]) == (True, ['lesarten_gleich', 'ausstellungskontext', 'beilagen_daten_geprueft'])
    # ... ist aber Gegenbeleg, wenn das gewaehlte Datum nur als einziges Datum ohne Rolle gilt
    assert corr([p1, filler, att]) == (False, ['lesarten_gleich', 'konkurrierende_daten_beilage'])
    # das gewaehlte Datum steht auf einer Beilagenseite -> nie Hauptdokumentdatum
    assert corr([head + svl + '\n', 'Beilage 2\nKopie\nRuebendorf, 25. Juni 2026\n'])[1][-1] == 'datum_in_beilage'
    # 'Anlagekonto' oder ein Verweis im Text machen keine Beilagenseite
    assert not core.attachment_page('Anlagekonto 2025\n') and not core.attachment_page('Text\nsiehe Beilage 1\n')
    # vollstaendige Kandidaten statt priorisierter Auswahl (date_pass): Gegenbeleg ausserhalb der Auswahl wirkt
    opts = core.date_candidates(n1, n1)
    chosen = [o for o in opts if o['value'] == '2026-06-25']
    for o in chosen:
        o['id'] = '1'
    r = core.date_pass(n1, {'absender': 'x', 'dokumentart': 'y', 'betreff': 'z'}, SMALL, call, lambda **k: None, chosen,
                       all_options=opts)
    assert r['date_grund'] == 'DATUM_ROLLE_UNSICHER' and r['datum_abgelehnt']['beleg_fehlt'] == 'konkurrierendes_ausstellungsdatum', r
    # Ende-zu-Ende (9b-Ablauf, Standardpfad mit priorisierter Liste): Seite 3 sperrt die Uebernahme, Vorschlag bleibt
    r = run(n1, [svl])
    assert r['index']['date_status'] == 'DATE_PENDING' and r['index']['date_grund'] == 'DATUM_ROLLE_UNSICHER', r['index']
    assert r['index']['datum_vorschlag']['wert'] == '2026-06-25'
    r = run([p1], [svl])
    assert r['index']['date_status'] == 'DATE_VALID' and r['index']['date_source'] == 'modell_belegt'
    ok('R24', 'Datum: Gegenbelege aus saemtlichen vorhandenen Kandidaten aller Seiten (auch ausserhalb der priorisierten '
              'Auswahl); konkurrierendes Ausstellungs- oder unbestimmtes Datum im Hauptdokument (auch Seite 3+) -> Vorschlag statt '
              'Uebernahme; Beilagen (Seitenkopf) beruecksichtigt: eigenes Beilagendatum sperrt nur ohne eigenen Ausstellungskontext, '
              'Datum auf Beilagenseite nie Hauptdatum; positive Faelle unveraendert; keine KI-Zusatzaufrufe')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--treiber']:
        sys.exit(driver(sys.argv[2]))
    main()
