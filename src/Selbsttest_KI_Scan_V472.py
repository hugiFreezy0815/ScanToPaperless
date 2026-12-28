"""KI-Scan V4.7.2 Regressionstests. Nur synthetische Dokumente, keine Ollama-Anfragen, keine echten Dokumente.
--windows   echte QR-Erkennung und echte Windows-Ablage (vom Installer verwendet)
--portable  Windows-spezifische Ablage wird in einem Wegwerfordner simuliert
Jeder Test ist mit dem Review-Finding (F01..F21) gekennzeichnet. Ist V4.7.1 installiert,
wird bei F15/F18 zusaetzlich der alte Fehler vorgefuehrt.
"""
import argparse
import csv
import io
import json
import os
import shutil
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

RESULTS = []


def ok(finding, text):
    RESULTS.append((finding, text))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--windows', action='store_true')
    mode.add_argument('--portable', action='store_true')
    p.add_argument('config', type=Path)
    args = p.parse_args()
    if args.windows and os.name != 'nt':
        raise RuntimeError('Windows required')
    import pymupdf
    import qrcode
    import archive_v4 as archive
    import ki_scan_v472 as scan
    import ki_scan_v46 as v46
    import ki_scan_core_v472 as core
    import ki_scan_names_v472 as names
    import ki_scan_review_v46 as review
    from ki_scan_quality_v46_r24 import SMALL, LARGE
    import ki_scan_text_v46, ki_scan_date_v46, ki_scan_ocr_v46, ki_scan_identity_v46_r26
    for module in (ki_scan_text_v46, ki_scan_date_v46, ki_scan_ocr_v46, ki_scan_identity_v46_r26, names, core):
        module.selftest()
    ok('F01/F02/F03/F12/F15/F17/F18', 'Namensregister-Einzeltests (Rechtsformen, Migration mit Neupruefung, Trennregeln, gepruefte Typaenderung)')
    archive.load(args.config)

    DOCS = {
        'A': ['Mustertel AG\nHerr Max Muster\nWil, 1. Dezember 2026\nMonatsrechnung November 2026\nmonatlich wiederkehrend Abo', 'QR:other'],
        'B': ['Mustertel AG\nHerr Max Muster\nWil, 1. November 2026\nRechnung Oktober 2026\nmonatlich wiederkehrend Abo', ''],
        'F': ['Mustertel AG\nHerr Max Muster\nBern, 5. Dezember 2026\nBegleitschreiben zur Rechnung Geraetekauf einmalig',
              'KI-SCAN TRENNBLATT\nRechnung Geraetekauf Position 1'],
        'C': ['Unklare Unterlagen mit genuegend Text fuer Testzwecke ohne Absender.'],
        'D': ['Musterbank AG\nKontoauszug Dezember 2026\nStand per 3. Dezember 2026\nSaldo CHF 100.00'],
        'E': ['Mustertel GmbH\nHerr Max Muster\nBern, 2. Dezember 2026\nRechnung Dezember 2026\nGeraetemiete CHF 10.00'],
        'H': ['Musterfirma GmbH\nZuerich, 2. Dezember 2026\nOfferte Gartenbau\nPreis CHF 500.00'],
        'K': ['Mustertel AG\nHerr Max Muster\nWil, 3. Dezember 2026\nRechnung Aktivierung\nmonatlich Abo ab Januar, einmalige Aktivierungsgebuehr'],
    }
    IDENT = {'A': ('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026'),
             'B': ('Mustertel AG', 'Rechnung', 'Rechnung Oktober 2026'),
             'F': ('Mustertel AG', 'Rechnung', 'Rechnung Geraetekauf'),
             'D': ('Musterbank AG', 'Kontoauszug', 'Kontoauszug Dezember 2026'),
             'E': ('Mustertel GmbH', 'Rechnung', 'Rechnung Dezember 2026'),
             'H': ('Musterfirma GmbH', 'Offerte', 'Offerte Gartenbau'),
             'K': ('Mustertel AG', 'Rechnung', 'Rechnung Aktivierung')}

    def which(text):
        for key, word in (('C', 'Unklare'), ('D', 'Musterbank'), ('H', 'Musterfirma'), ('E', 'Mustertel GmbH'), ('F', 'Geraetekauf'),
                          ('K', 'Aktivierung'), ('B', 'Oktober')):
            if word in text:
                return key
        return 'A' if 'Mustertel' in text else None

    class Fake:
        def __init__(self, doubt=None):
            self.calls, self.doubt, self.finished = [], doubt or {}, False

        def close(self):
            pass

        def finish(self):
            self.finished = True

        def __call__(self, model, prompt, payload, schema):
            data = json.loads(payload)
            self.calls.append(model)
            doc = which(json.dumps(data, ensure_ascii=False))
            if 'Phase ERKENNUNG' in prompt:
                ref = next(iter(data))
                if doc in IDENT:
                    s, t, b = IDENT[doc]
                    return dict(absender=s, sender_ref=ref, dokumentart=t, betreff=b, subject_ref=ref)
                return dict(absender='', sender_ref='', dokumentart='', betreff='', subject_ref='')
            if 'Phase GEGENPRUEFUNG DOKUMENTART' in prompt:
                text = json.dumps(data['source'], ensure_ascii=False)
                if 'einmalige Aktivierungsgebuehr' in text:
                    return dict(subject='contradiction', subject_beleg='einmalige Aktivierungsgebuehr')
                return dict(subject='confirmed' if 'monatlich' in text else 'neutral', subject_beleg='')
            if 'Phase GEGENPRUEFUNG' in prompt:
                q = self.doubt.get((doc, model))
                if q is not None:
                    return dict(issuer='confirmed', issuer_beleg='', subject='uncertain', subject_beleg=q)
                return dict(issuer='confirmed', issuer_beleg='', subject='confirmed', subject_beleg='')
            if 'Phase DOKUMENTART-ABGLEICH' in prompt:
                monthly = 'monatlich' in json.dumps(data['aktuelles_dokument'], ensure_ascii=False)
                return dict(auswahl=next((i for i, v in data['bekannte_arten'].items() if monthly and v['dokumentart'] == 'Monatsrechnung'), ''))
            if 'Phase DATUMSROLLE' in prompt:
                return dict(verdict='uncertain' if 'begleitschreiben' in data['candidate']['context'] else 'confirmed')
            if 'Kritische Gegenpruefung:' in prompt:
                return dict(verdict='confirmed')
            if 'Phase DATUM' in prompt:
                chosen = '' if model == SMALL else next((x['id'] for x in data['options'] if x['value'] == '2026-12-03'), '')
                return dict(selection=chosen, role='issue' if chosen else 'uncertain')
            if 'route' in schema.get('properties', {}):
                return dict(route={'D': 'bank', 'H': None}.get(doc, 'wohnen_telekom'), entity=None)
            if 'verdict' in schema.get('properties', {}):
                return dict(verdict='confirmed')
            raise AssertionError('Unerwartete Anfrage: ' + prompt[:80])

    def qr_png(text):
        stream = io.BytesIO()
        qrcode.make(text).save(stream, format='PNG')
        return stream.getvalue()

    def add_page(doc, text):
        page = doc.new_page()
        if text == 'QR:other':
            page.insert_image(pymupdf.Rect(150, 150, 450, 450), stream=qr_png('https://example.org/einzahlung'))
        elif text:
            page.insert_text((40, 50), text)

    def make_batch(path, keys):
        with pymupdf.open() as doc:
            for i, key in enumerate(keys):
                if i:  # Trennblatt beidseitig bedruckt
                    for _ in range(2):
                        doc.new_page().insert_image(pymupdf.Rect(150, 150, 450, 450), stream=qr_png(scan.MARK))
                for text in DOCS[key]:
                    add_page(doc, text)
            doc.save(path)

    def make_single(path, key):
        with pymupdf.open() as doc:
            for text in DOCS[key]:
                add_page(doc, text)
            doc.save(path)

    def make_root(work):
        root = work / 'root'
        for name in ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', 'Programm'):
            (root / name).mkdir(parents=True)
        shutil.copyfile(args.config, root / 'Programm' / 'kategorien.json')
        return root

    def portable_publish(src, folder, stem):
        for i in range(1, 100):
            d = folder / (stem + ('' if i == 1 else f'_{i:03d}') + '.pdf')
            try:
                with d.open('xb') as f:
                    f.write(src.read_bytes())
            except FileExistsError:
                continue
            return d
        raise RuntimeError('No free name')

    def portable_json(path, value):
        with path.open('x', encoding='utf-8') as f:
            json.dump(value, f)

    def pages_of(p):
        with pymupdf.open(p) as d:
            return len(d)

    old_names = None
    try:
        import ki_scan_names_v471 as old_names  # nur zur Vorfuehrung des alten Fehlers
    except ImportError:
        pass

    def sidecar(path):
        return json.loads(path.with_suffix('.v472.json').read_text(encoding='utf-8'))

    with tempfile.TemporaryDirectory(prefix='KI-Scan-V472-selftest-') as tmp, ExitStack() as stack:
        work = Path(tmp)
        if args.portable:
            stack.enter_context(patch.object(scan, 'publish', portable_publish))
            stack.enter_context(patch.object(v46, 'atomic_json', portable_json))
            real_recover = scan.recover_pages
            stack.enter_context(patch.object(scan.legacy, 'ocr_if_needed', lambda p, w: (p, '', False)))
            stack.enter_context(patch.object(scan, 'recover_pages', lambda path: real_recover(path, ocr=lambda page: '')))

        # ---------------- F05
        with pymupdf.open() as doc:
            add_page(doc, 'QR:other')
            add_page(doc, 'KI-SCAN TRENNBLATT')
            doc.new_page().insert_image(pymupdf.Rect(150, 150, 450, 450), stream=qr_png(scan.MARK))
            doc.new_page().insert_image(pymupdf.Rect(250, 250, 330, 330), stream=qr_png(scan.MARK))
            assert [scan.is_marker(p) for p in doc] == [False, False, True, True]
        ok('F05', 'Fremder QR-Code und Text "Trennblatt" trennen nicht; exakter QR (auch klein) trennt')

        # ---------------- F15 / F18: alter Fehler (falls V4.7.1 vorhanden) und Korrektur
        legacy47 = {'format': 'ki-scan-namen-v47-1', 'absender': {'Muster AG': {'varianten': ['Muster GmbH'], 'dokumentarten': {}}}, 'protokoll': []}
        if old_names is not None:
            assert old_names.Registry(old_names.migrate_v47(legacy47)).match_sender('Muster GmbH')[1] == 'exakt'
            ok('F15', 'Alter Fehler V4.7.1 vorgefuehrt: "Muster GmbH" nach Migration = "Muster AG"')
        assert names.Registry(names.migrate_v47(legacy47)).match_sender('Muster GmbH')[1] == 'zweifel'
        ok('F15', 'V4.7.2: falsch gelernte Altzuordnung wird nicht uebernommen, sondern zur Bestaetigung vorgelegt')
        if old_names is not None:
            r_old = old_names.Registry()
            r_old.apply([('sender_new', 'Muster AG')])
            r_old.confirm_separate('Muster GmbH', 'Muster AG')
            r_old.confirm_same('Muster GmbH', 'Muster AG')
            assert r_old.data['getrennt'] == []
            ok('F18', 'Alter Fehler V4.7.1 vorgefuehrt: Trennregel still geloescht')
        r_new = names.Registry()
        r_new.apply([('sender_new', 'Muster AG')])
        r_new.confirm_separate('Muster GmbH', 'Muster AG')
        try:
            r_new.confirm_same('Muster GmbH', 'Muster AG')
        except names.NamesError:
            pass
        assert r_new.data['getrennt']
        ok('F18', 'V4.7.2: Zusammenfuehren gegen Trennregel abgelehnt, Register unveraendert')

        # ---------------- F19
        rootS = make_root(work / 'rs')
        sp = rootS / 'Programm' / scan.SETTINGS_FILE
        sp.write_text(json.dumps({'leere_seiten_entfernen': True}), encoding='utf-8')
        assert scan.load_settings(rootS)['leere_seiten_entfernen'] is False
        sp.write_text(json.dumps({'leere_seiten_entfernen': True, '_leere_seiten_freigabe': scan.BLANK_CONSENT}), encoding='utf-8')
        assert scan.load_settings(rootS)['leere_seiten_entfernen'] is True
        ok('F19', 'Leerseitenentfernung ohne ausdrueckliche Freigabe wirkungslos')

        # ---------------- F16: Reihenfolge-Unabhaengigkeit, kein Lernen innerhalb des Stapels
        def run(keys, sub):
            r = make_root(work / sub)
            s_ = r / '00_Eingang' / 'stapel.pdf'
            make_batch(s_, keys)
            assert scan.process(s_, r, Fake())
            return r, sorted(p.name for p in (r / '01_Fertig').rglob('*.pdf'))
        _, n1 = run(['A', 'B'], 'o1')
        _, n2 = run(['B', 'A'], 'o2')
        assert n1 == n2 == ['2026-11-01_Mustertel-AG_Rechnung-Oktober-2026.pdf', '2026-12-01_Mustertel-AG_Monatsrechnung-November-2026.pdf'], (n1, n2)
        ok('F16', 'Reihenfolge A,B und B,A ergibt identische Ergebnisse; A beeinflusst B im selben Stapel nicht')

        # ---------------- Hauptlauf: Stapel 1 lernt, Stapel 2 nutzt das Gelernte
        root = make_root(work / 'main')
        s1 = root / '00_Eingang' / 'stapel1.pdf'
        make_batch(s1, ['A'])
        assert scan.process(s1, root, Fake())
        s2 = root / '00_Eingang' / 'stapel2.pdf'
        make_batch(s2, ['B', 'F', 'K', 'C', 'D', 'E', 'H'])
        h2 = scan.digest(s2)
        fake = Fake(doubt={('D', SMALL): 'Kontoauszug Dezember 2026'})
        before_second = (root / 'Programm' / scan.NAMES_FILE).read_bytes()
        assert scan.process(s2, root, fake)
        assert not s2.exists() and not fake.finished
        originals = sorted((root / '03_Originale').glob('*.pdf'))
        assert len(originals) == 2 and h2 in {scan.digest(o) for o in originals}
        ok('Basis', 'Originale gesichert und unveraendert, Eingang erst nach Abschluss entfernt')
        done = {p.name: p for p in (root / '01_Fertig').rglob('*.pdf')}
        assert sorted(done) == ['0000-00-00_Mustertel-AG_Rechnung-Geraetekauf.pdf',
                                '2026-11-01_Mustertel-AG_Monatsrechnung-Oktober-2026.pdf',
                                '2026-12-01_Mustertel-AG_Monatsrechnung-November-2026.pdf',
                                '2026-12-03_Musterbank-AG_Kontoauszug-Dezember-2026.pdf',
                                '2026-12-03_Mustertel-AG_Rechnung-Aktivierung.pdf'], sorted(done)
        ok('Basis', 'Dateinamenmuster und Archivpfade unveraendert')
        b = done['2026-11-01_Mustertel-AG_Monatsrechnung-Oktober-2026.pdf']
        f = done['0000-00-00_Mustertel-AG_Rechnung-Geraetekauf.pdf']
        k = done['2026-12-03_Mustertel-AG_Rechnung-Aktivierung.pdf']
        assert pages_of(b) == 2 and pages_of(f) == 2
        ok('F04', 'Leerseite bleibt erhalten; beidseitiges Trennblatt vollstaendig entfernt')
        fb, ff, fk = review.xmp_fields(b), review.xmp_fields(f), review.xmp_fields(k)
        assert (fb['documentTypeAsFound'], fb['documentType'], fb['documentTypeMatch']) == ('Rechnung', 'Monatsrechnung', 'modell_inhalt_geprueft')
        ok('F17', 'Monatliche Rechnung -> Monatsrechnung nur nach bestandener Gegenpruefung; Original und Endwert im XMP')
        assert (fk['documentType'], fk['subject'], fk['documentTypeMatch']) == ('Rechnung', 'Rechnung Aktivierung', 'aenderung_nicht_bestaetigt')
        ok('F17', 'Vorgeschlagene Aenderung mit Gegenbeleg widerlegt -> gepruefte Dokumentart bleibt')
        assert ff['documentType'] == 'Rechnung' and ff['documentdate'] == '' and ff['documentDateStatus'] == 'DATE_PENDING'
        ok('F03/F08', 'Einmalige Rechnung bleibt Rechnung; Datum unbekannt sperrt nicht (0000-00-00)')
        assert review.xmp_fields(done['2026-12-03_Musterbank-AG_Kontoauszug-Dezember-2026.pdf'])['aiModel'] == LARGE
        ok('F07', 'Belegter Zweifel mit 9b -> Eskalation auf 27b -> bestaetigt')
        models = fake.calls
        assert LARGE in models and SMALL not in models[models.index(LARGE):]
        ok('F10', 'Phase A (9b) vollstaendig vor Phase B (27b)')
        rejected = {p.name: sidecar(p) for p in (root / '02_Pruefen').glob('*.pdf')}
        assert sorted(x['status'] for x in rejected.values()) == ['IDENTITY_VALID', 'REVIEW', 'REVIEW_SENDER']
        e = next(x for x in rejected.values() if x['status'] == 'REVIEW_SENDER')
        h = next(x for x in rejected.values() if x['status'] == 'IDENTITY_VALID')
        assert e['schema'] == scan.REVIEW_SCHEMA and e['batch_sha256'] == h2 and len(e['part_sha256']) == 64
        assert e['felder']['absender'] == {'wert': 'Mustertel GmbH', 'status': 'konflikt', 'original': 'Mustertel GmbH'}
        assert e['felder']['dokumentart']['status'] == 'geprueft' and e['absender_konflikt']['aehnlich_wie'] == ['Mustertel AG']
        assert h['grund_code'] == 'KATEGORIE_OFFEN' and h['felder']['absender']['status'] == 'geprueft'
        assert h['felder']['kategorie']['status'] == 'offen' and h['felder']['datum']['status'] == 'geprueft'
        ok('F21', 'Pruefdatei-Schema: Status je Feld, Grundcode, Stapel-/Teil-Hash, Absenderkonflikt strukturiert')
        ok('F21', 'Kategoriefehler verwirft weder Absender noch Dokumentart noch Datum')
        reg = names.Registry.load(root / 'Programm' / scan.NAMES_FILE)
        assert set(reg.senders) == {'Mustertel AG', 'Musterbank AG'} and set(reg.types('Mustertel AG')) == {'Monatsrechnung', 'Rechnung'}
        assert [q['absender'] for q in reg.data['offene_fragen']] == ['Mustertel GmbH']
        ok('F02/F16', 'Gelernt nur aus abgelegten Dokumenten; Pruefdokumente lernen nicht')
        backups = list((root / 'Programm' / 'Namen-Sicherungen').glob('*.json'))
        assert len(backups) == 1 and backups[0].read_bytes() == before_second
        reg.undo()
        assert (root / 'Programm' / scan.NAMES_FILE).read_bytes() == before_second
        ok('F02/F12', 'Register vor Aenderung gesichert; Rueckgaengig stellt Stand wieder her')

        # ---------------- F21: unerwarteter Fehler nach gepruefter Identitaet
        rootX = make_root(work / 'rx')
        sx = rootX / '00_Eingang' / 'stapel.pdf'
        make_batch(sx, ['D'])
        with patch.object(core, 'run_category', side_effect=RuntimeError('Simuliert')):
            assert scan.process(sx, rootX, Fake())
        x = [sidecar(p) for p in (rootX / '02_Pruefen').glob('*.pdf')]
        assert len(x) == 1 and x[0]['status'] == 'REVIEW_TECHNICAL' and x[0]['grund_code'] == 'TECHNISCHER_FEHLER'
        assert x[0]['felder']['absender'] == {'wert': 'Musterbank AG', 'status': 'geprueft', 'original': 'Musterbank AG'}
        assert x[0]['fehler'] == 'RuntimeError'
        ok('F21', 'Unerwarteter Fehler: gepruefte Identitaet bleibt in der Pruefdatei erhalten')

        # ---------------- F02: fehlgeschlagene Ablage
        root3 = make_root(work / 'r3')
        src3 = root3 / '00_Eingang' / 'stapel.pdf'
        make_batch(src3, ['D'])
        real_publish = scan.publish

        def failing(src_, folder, stem):
            if folder.is_relative_to(root3 / '01_Fertig'):
                raise OSError('Simulierter Schreibfehler')
            return real_publish(src_, folder, stem)
        with patch.object(scan, 'publish', failing):
            try:
                scan.process(src3, root3, Fake())
            except OSError:
                pass
        assert src3.exists() and not (root3 / 'Programm' / scan.NAMES_FILE).exists()
        ok('F02', 'Fehlgeschlagene Ablage: kein Lernen, Eingang bleibt erhalten')

        # ---------------- F07
        pages = ['Muster Versicherung AG\nPolice Hausrat 2027\nBeilage: Allgemeine Bedingungen']
        state = {'fixed': False}

        def corr(model, prompt, payload, schema):
            data = json.loads(payload)
            if 'Phase ERKENNUNG' in prompt:
                ref = next(iter(data))
                if 'widerlegt' in prompt:
                    state['fixed'] = True
                    return dict(absender='Muster Versicherung AG', sender_ref=ref, dokumentart='Police', betreff='Police Hausrat 2027', subject_ref=ref)
                return dict(absender='Muster Versicherung AG', sender_ref=ref, dokumentart='Allgemeine Bedingungen', betreff='Allgemeine Bedingungen', subject_ref=ref)
            if 'Phase GEGENPRUEFUNG' in prompt:
                if data['index']['dokumentart'] == 'Allgemeine Bedingungen':
                    return dict(issuer='confirmed', issuer_beleg='', subject='contradiction', subject_beleg='Police Hausrat 2027')
                return dict(issuer='confirmed', issuer_beleg='', subject='confirmed', subject_beleg='')
            raise AssertionError(prompt[:60])
        assert core.identity_pass(pages, LARGE, corr, core.quiet)['dokumentart'] == 'Police' and state['fixed']
        ok('F07', 'Belegter Widerspruch -> gezielte Selbstkorrektur -> erneut vollstaendig geprueft')

        def unsupported(model, prompt, payload, schema):
            if 'Phase GEGENPRUEFUNG' in prompt:
                return dict(issuer='confirmed', issuer_beleg='', subject='uncertain', subject_beleg='')
            ref = next(iter(json.loads(payload)))
            return dict(absender='Muster Versicherung AG', sender_ref=ref, dokumentart='Police', betreff='Police Hausrat 2027', subject_ref=ref)
        try:
            core.identity_pass(pages, SMALL, unsupported, core.quiet)
        except core.Review:
            pass
        else:
            raise AssertionError('Unsicherheit ignoriert')
        ok('F07', 'Unsicherheit sperrt und fuehrt zu 27b')

        # ---------------- nur_27b
        root2 = make_root(work / 'r2')
        (root2 / 'Programm' / scan.SETTINGS_FILE).write_text(json.dumps({'modell_strategie': 'nur_27b'}), encoding='utf-8')
        src2 = root2 / '00_Eingang' / 'stapel.pdf'
        make_batch(src2, ['B'])
        fake2 = Fake()
        assert scan.process(src2, root2, fake2) and set(fake2.calls) == {LARGE}
        ok('F10', 'Strategie nur_27b verwendet ausschliesslich 27b')

        # ---------------- F09: Bewertung = Produktion, nichts veraendert
        bew = work / 'bew'
        bew.mkdir()
        for key in ('B', 'F', 'H'):
            make_single(bew / f'{key}.pdf', key)
        with (bew / 'erwartet.csv').open('w', encoding='utf-8', newline='') as fh:
            w = csv.writer(fh, delimiter=';')
            w.writerow(['datei', 'datum', 'absender', 'dokumentart', 'betreff', 'archivpfad'])
            w.writerow(['B.pdf', '2026-11-01', 'Mustertel AG', 'Monatsrechnung', 'Monatsrechnung Oktober 2026', 'Wohnen/Telekommunikation/Mustertel-AG'])
            w.writerow(['F.pdf', '2026-12-05', 'Mustertel AG', 'Rechnung', 'Rechnung Geraetekauf', 'Wohnen/Telekommunikation/Mustertel-AG'])
            w.writerow(['H.pdf', '2026-12-02', 'Musterfirma GmbH', 'Offerte', 'Offerte Gartenbau', 'Sonstiges'])
        before_files = sorted(str(p) for p in (root / '01_Fertig').rglob('*'))
        before_reg = (root / 'Programm' / scan.NAMES_FILE).read_bytes()
        lines = []
        report, summary = scan.evaluate(root, bew, Fake(), out=lines.append, strategy='nur_27b')
        rows = {r['datei']: r for r in csv.DictReader(report.open(encoding='utf-8-sig'), delimiter=';')}
        assert rows['B.pdf']['dateiname'] == '2026-11-01_Mustertel-AG_Monatsrechnung-Oktober-2026'
        assert rows['B.pdf']['ok_dateiname'] == '1' and rows['F.pdf']['ok_datum'] == '0' and rows['H.pdf']['automatisch'] == '0'
        assert summary['KERNKENNZAHL_auto_und_aussteller_und_dokumentart_korrekt'].startswith('2/3')
        assert summary['FALSCH_automatisch_freigegeben_(aussteller_oder_dokumentart)'].startswith('0/2')
        assert sorted(str(p) for p in (root / '01_Fertig').rglob('*')) == before_files
        assert (root / 'Programm' / scan.NAMES_FILE).read_bytes() == before_reg
        assert sorted(p.name for p in bew.iterdir()) == ['B.pdf', 'F.pdf', 'H.pdf', 'erwartet.csv']
        ok('F09', 'Bewertung: gleiche Erkennung/Dateinamen wie produktiv; Archiv, Register, Bewertungsordner unveraendert')
    print('\n'.join(f'  [{f}] {t}' for f, t in RESULTS))
    print('V4.7.2 Regressionstests OK (' + ('Windows QR/Ablage' if args.windows else 'portable Simulation; keine Windows-Dateisperren') + ').')


if __name__ == '__main__':
    main()
