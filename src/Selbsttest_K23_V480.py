"""K23-Regressionstests (Entwicklungsauftrag K23). Nur synthetische Daten in eigenen Temp-Ordnern.
Wird von Selbsttest_KI_Scan_V480.py aufgerufen; Isolationswache und Windows-Namenswache gelten."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HIER = Path(__file__).resolve().parent


# ---------------------------------------------------------------- gemeinsame Helfer
def stapel_pdf(pfad, kopf='Mustertel AG', betrag='49.00'):
    import pymupdf
    with pymupdf.open() as d:
        page = d.new_page()
        for n, zeile in enumerate((kopf, 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                                   f'Abo monatlich CHF {betrag}', 'Besten Dank fuer Ihre Zahlung')):
            page.insert_text((60, 90 + n * 34), zeile, fontsize=16)
        d.save(pfad)


def wurzel(tmp):
    import Selbsttest_K22_V480 as k22
    root = k22.neue_wurzel(tmp)
    (root / '00_Eingang').mkdir()
    return root


def ergebnisse(root):
    return sorted(p for o in ('01_Fertig', '02_Pruefen') for p in (root / o).rglob('*.pdf'))


def kind_start(aufgabe, root, *rest, fehler=None):
    env = {k: v for k, v in os.environ.items() if k != 'KI_SCAN_FEHLERTEST'}
    env['KI_SCAN_ROOT'] = str(root)
    if fehler:
        env['KI_SCAN_FEHLERTEST'] = fehler
    return subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), '--kind', aufgabe, str(root), *map(str, rest)],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                            errors='replace')


def kind_ende(proc, erwartet=0):
    out, _ = proc.communicate(timeout=900)
    assert proc.returncode == erwartet, ('Kindprozess', proc.returncode, erwartet, out[-2000:])
    return out


def warte_auf(pfad, proc, frist=600):
    ende = time.monotonic() + frist
    while not Path(pfad).exists():
        assert proc.poll() is None, ('Kindprozess vorzeitig beendet', proc.communicate()[0][-2000:])
        assert time.monotonic() < ende, 'Kindprozess hat das Signal nicht gesetzt'
        time.sleep(0.05)


def journale(root):
    return sorted((root / 'Programm' / 'Stapel').glob('*.json'))


# ---------------------------------------------------------------- F11: laufender Stapel ist nicht unterbrochen
def f11_zustand(base, fx):
    import ki_scan_v480 as scan
    import ki_scan_betrieb_v480 as betrieb
    import Selbsttest_K22_V480 as k22
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        a, b = root / '00_Eingang' / 'a.pdf', root / '00_Eingang' / 'b.pdf'
        stapel_pdf(a)
        stapel_pdf(b, betrag='55.00')
        roh_a, roh_b = a.read_bytes(), b.read_bytes()
        # verwaist: harter Abbruch waehrend der ersten KI-Anfrage (vor jeder Ablage)
        kind_ende(kind_start('abbruch_modell', root, a), 9)
        assert len(journale(root)) == 1
        verwaist = journale(root)[0]
        assert base.batch_state(root, verwaist) == 'verwaist', base.batch_state(root, verwaist)
        assert a.read_bytes() == roh_a and not ergebnisse(root)
        # aktiv: ein zweiter Stapel wartet mitten in der Verarbeitung
        signal, weiter = Path(tmp) / 'aktiv.signal', Path(tmp) / 'weiter.signal'
        proc = kind_start('langsam', root, b, signal, weiter)
        try:
            warte_auf(signal, proc)
            aktiv = next(p for p in journale(root) if p != verwaist)
            lage = base.stapel_lage(root)
            assert lage == {'aktiv': [aktiv], 'verwaist': [verwaist], 'unklar': []}, lage
            befunde = [x for x in betrieb.startpruefung(root)['befunde'] if x['code'] == 'OFFENE_STAPEL']
            assert [x['anzahl'] for x in befunde] == [1], befunde
            faelle = [x for x in betrieb.fehleruebersicht(root) if x['gruppe'] == 'Verarbeitung']
            assert [(x['kennung'], x['wiederholen']) for x in faelle] == [(verwaist.stem, 'fortsetzen')], faelle
            vorher = aktiv.read_bytes()
            try:
                with k22.ablage_portabel():
                    scan.process(None, root, fx.FakeModel(), resume_journal=aktiv)
                raise AssertionError('laufender Stapel wurde fortgesetzt')
            except base.Locked:
                pass
            assert aktiv.read_bytes() == vorher and b.read_bytes() == roh_b and not ergebnisse(root)
            # "als geklaert markieren" laesst den laufenden Stapel unveraendert
            out = kind_ende(kind_start('klaeren', root), 0)
            assert 'wird gerade verarbeitet' in out, out
            assert aktiv.read_bytes() == vorher
            assert base.read_json(verwaist)['status'] == 'manuell_geklaert'
        finally:
            weiter.write_text('ja', encoding='utf-8')
            if proc.poll() is None:
                kind_ende(proc, 0)
        assert base.read_json(aktiv)['status'] == 'abgeschlossen' and len(ergebnisse(root)) == 1 and not b.exists()
        assert not aktiv.with_suffix('.aktiv').exists()
        assert base.batch_state(root, aktiv) == 'beendet'
    fx.ok('K23-F11-ZUSTAND', 'Laufender Stapel und verwaistes Journal gleichzeitig: nur der verwaiste wird gemeldet und zur '
                             'Wiederaufnahme angeboten; der laufende ist gegen Fortsetzen und "als geklaert markieren" gesperrt')


def f11_abbruch(base, fx):
    """Echter Abbruch (os._exit) vor und nach der Veroeffentlichung; Fortsetzen genau einmal."""
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    faelle = (('abbruch_modell', None, 0), ('verarbeiten', 'nach_ablage:exit', 1), ('verarbeiten', 'vor_abschluss:exit', 1))
    for aufgabe, fehler, schon in faelle:
        with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
            root = wurzel(tmp)
            a = root / '00_Eingang' / 'a.pdf'
            stapel_pdf(a)
            roh = a.read_bytes()
            kind_ende(kind_start(aufgabe, root, a, fehler=fehler), 9)
            vorhanden = ergebnisse(root)
            assert len(vorhanden) == schon and a.read_bytes() == roh, (fehler, vorhanden)
            bytes_vorher = {p: p.read_bytes() for p in vorhanden}
            jp = journale(root)[0]
            assert base.batch_state(root, jp) == 'verwaist', (fehler, base.batch_state(root, jp))
            with k22.ablage_portabel():
                assert scan.process(None, root, fx.FakeModel(), resume_journal=jp)
                nachher = ergebnisse(root)
                assert len(nachher) == 1 and not a.exists(), (fehler, nachher)
                assert all(p.read_bytes() == x for p, x in bytes_vorher.items()), 'abgelegte Datei veraendert'
                originale = list((root / '03_Originale').glob('*.pdf'))
                assert originale and all(p.read_bytes() == roh for p in originale), 'Original veraendert oder fehlt'
                try:
                    scan.process(None, root, fx.FakeModel(), resume_journal=jp)       # zweiter Aufruf
                    raise AssertionError('abgeschlossener Stapel erneut verarbeitet')
                except base.Locked:
                    pass
                assert ergebnisse(root) == nachher
    fx.ok('K23-F11-ABBRUCH', 'Harter Abbruch vor der Ablage, direkt nach der Ablage und vor dem Abschluss: Fortsetzen genau '
                             'einmal; Quelle erhalten bis zum Abschluss, keine doppelte Zieldatei')


def f11_oberflaeche(base, fx):
    """Anzeige und Schaltflaechen: nur eindeutig Verwaistes ist schreibend bedienbar."""
    import ki_scan_gui_v480 as gui
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        stapel = root / 'Programm' / 'Stapel'
        stapel.mkdir(parents=True, exist_ok=True)
        alt = base.BatchJournal(root, 'alt-1', 'x.pdf')
        alt.save()                                     # aelteres Journal ohne Sperrdatei
        neu = base.BatchJournal(root, 'neu-1', 'y.pdf')
        app = SimpleNamespace()
        zustand = lambda running: gui.App.recovery_state(app, running)
        with patch.object(gui, 'ROOT', root), patch.object(gui, 'PROGRAM', root / 'Programm'):
            with patch.object(base, 'watcher_running', lambda r: None):
                text, fortsetzen, klaeren = zustand(False)
                assert 'unklar' in text and not fortsetzen and not klaeren, (text, fortsetzen, klaeren)
            with patch.object(base, 'watcher_running', lambda r: False):
                text, fortsetzen, klaeren = zustand(False)
                assert 'alt-1' in text and fortsetzen and klaeren, (text, fortsetzen, klaeren)
                neu.claim()
                try:
                    neu.save()
                    text, fortsetzen, klaeren = zustand(False)
                    assert 'wird gerade verarbeitet' in text and 'neu-1' not in text and not fortsetzen and not klaeren, text
                finally:
                    neu.release()
                text, fortsetzen, klaeren = zustand(True)
                assert 'sobald KI-Scan beendet ist' in text and not fortsetzen and not klaeren, text
            # Vermerk ohne Journal (z.B. unlesbare Datei): als geklaert markierbar, nichts zum Fortsetzen
            shutil.rmtree(stapel)
            (root / 'Programm' / 'processing.pending.json').write_text('{}', encoding='utf-8')
            text, fortsetzen, klaeren = zustand(False)
            assert 'Eingang' in text and not fortsetzen and klaeren, (text, fortsetzen, klaeren)
    fx.ok('K23-F11-GUI', 'Anzeige unterscheidet "in Arbeit", "unterbrochen" und "unklar"; bei laufendem KI-Scan oder unklarem '
                         'Zustand sind Fortsetzen und "als geklaert markieren" gesperrt')


# ---------------------------------------------------------------- F03: nachtraegliche OCR
SEITE_DE = [
    (40, 14, 'Muster Zürich Versicherungs-AG'), (60, 9, 'Gartenstraße 12, 8002 Zürich, info@muster-zürich.ch'),
    (110, 11, 'Jürg Müller-Ögren'), (140, 11, 'Bahnhofstraße 5/3, 9500 Wil'), (180, 13, 'Lohnabrechnung März 2026'),
    (200, 10, 'Personal-Nr. 004711   AHV-Nr. 756.1234.5678.97   Eintritt 01.02.2021'),
    (246, 10, "Monatslohn            1.00    8'450.00      8'450.00"), (260, 10, '13. Monatslohn (8.33%)    704.15'),
    (274, 10, 'Überstunden 25%      12.50       61.05        953.90'), (288, 10, 'AHV/IV/EO-Beitrag 5.30%     -535.45'),
    (316, 10, 'BVG Pensionskasse §14       -512.30'), (330, 10, "Auszahlung IBAN CH93 0076 2011 6238 5295 7   8'967.35"),
    (360, 10, 'Besten Dank für Ihren Einsatz & freundliche Grüße')]
SUCHWOERTER = ('Gartenstraße', 'Bahnhofstraße', 'Müller-Ögren', 'Überstunden', "8'967.35", '004711', 'Lohnabrechnung')


def _scanbild(zeilen, flecken=0, tabelle=True):
    """Graustufenbild wie vom Scanner: Text gerendert, keine Textebene, optional Schmutz."""
    import io
    import random
    import pymupdf
    from PIL import Image, ImageDraw
    with pymupdf.open() as d:
        p = d.new_page()
        for y, size, text in zeilen:
            p.insert_text((50, y), text, fontsize=size, fontname='helv')
        if tabelle and zeilen:
            for y in (232, 340):
                p.draw_line((45, y), (550, y), width=0.8)
            for x in (45, 200, 550):
                p.draw_line((x, 232), (x, 340), width=0.8)
        pix = p.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
    bild = Image.frombytes('L', (pix.width, pix.height), pix.samples)
    if flecken:
        zufall, stift = random.Random(1), ImageDraw.Draw(bild)
        for _ in range(flecken):
            x, y = zufall.randrange(bild.width), zufall.randrange(bild.height)
            stift.ellipse((x, y, x + 2, y + 2), fill=zufall.randrange(0, 120))
    puffer = io.BytesIO()
    bild.save(puffer, 'JPEG', quality=80)
    return puffer.getvalue()


def _scan_archiv(root, rel, bilder):
    import pymupdf
    import ki_scan_archive_v480 as arc
    pfad = root / '01_Fertig' / rel
    pfad.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as d:
        for daten in bilder:
            page = d.new_page()
            page.insert_image(page.rect, stream=daten)
        d.set_xml_metadata(arc.xmp_with_updates(None, {'provider': 'Muster Zürich Versicherungs-AG', 'documentType': 'Lohnabrechnung',
                                                      'documentId': 'k23-' + Path(rel).stem, 'archivePath': Path(rel).parent.as_posix()}))
        d.save(pfad)
    return pfad


def _bildstand(pfad):
    import hashlib
    import pymupdf
    with pymupdf.open(pfad) as d:
        return [hashlib.sha256(s.get_pixmap(dpi=60, colorspace=pymupdf.csGRAY).samples).hexdigest() for s in d]


def f03_textebene(base, fx):
    """Ohne Tesseract: die Textebene aus vorgegebenen Wortfeldern (schmale Felder, doppelte Zeichen, andere Alphabete)."""
    import pymupdf
    import ki_scan_ocr_v480 as ocr
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-') as tmp:
        quelle = Path(tmp) / 'q.pdf'
        with pymupdf.open() as d:
            seite = d.new_page()
            seite.insert_image(seite.rect, stream=_scanbild([(100, 11, 'x')], tabelle=False))
            d.save(quelle)
        worte = []
        for n, (text, breite, hoehe) in enumerate((('Straße', 300, 40), ('1100', 40, 600), ('Lohnzettel', 25, 90), ("8'000.00", 60, 300),
                                                   ('Kovač', 200, 40), ('Łódź', 150, 40), ('Gartenstraße', 5, 40), ('00azı', 120, 40),
                                                   ('Betrag', 2000, 4), ('Summe', 1, 40))):
            worte.append(ocr.Word(text, 95.0, 100, 100 + n * 250, breite, hoehe, 1, 1, n))
        worte.append(ocr.Word('\u2713', 5.0, 900, 100, 60, 40, 1, 1, 20))           # unsicheres Fragment ohne Glyphe
        res = ocr.DocResult(quelle, [ocr.PageResult(page=1, kind='scan', words=worte, source='tesseract', image_px=(2480, 3508))])
        best, geaendert, hinweise = ocr.embed_text_layer(quelle, Path(tmp) / 'neu.pdf', res)
        assert geaendert == [1], hinweise
        assert [h['hinweis'] for h in hinweise] == ['textebene_ausgelassen'] and hinweise[0]['anzahl'] == 1, hinweise
        with pymupdf.open(best) as d:
            text = d[0].get_text()
            for wort in ('Straße', '1100', 'Lohnzettel', "8'000.00", 'Kovač', 'Łódź', '00azı', 'Betrag'):
                assert wort in text, (wort, text)
        assert len(res.pages[0].words) == len(worte), 'Erkennungsergebnis veraendert'
        # ein sicher erkanntes Wort ohne Glyphe: Seite bleibt unveraendert, mit Grund
        res.pages[0].words = worte[:2] + [ocr.Word('\u5c71\u7530', 96.0, 900, 100, 90, 40, 1, 1, 30)]
        best, geaendert, hinweise = ocr.embed_text_layer(quelle, Path(tmp) / 'neu2.pdf', res)
        assert not geaendert and Path(best) == quelle and hinweise[0]['code'] == 'TEXTEBENE_ZEICHEN', hinweise
    fx.ok('K23-F03-TEXTEBENE', 'Textebene: scharfes s, schmale und hohe Wortfelder mit gleichen Ziffern, andere Alphabete '
                               'werden zurueckgelesen; unsichere Fragmente werden gemeldet ausgelassen, sichere nicht '
                               'darstellbare Woerter lehnen die Seite ab')


def f03_nachtraeglich(base, fx):
    import shutil as sh
    import pymupdf
    import ki_scan_archive_v480 as arc
    import ki_scan_db_v480 as kdb
    import ki_scan_ocr_v480 as ocr
    import Selbsttest_K22_V480 as k22
    try:
        exe = ocr.tesseract_exe()
        sprachen = subprocess.run([str(exe), '--list-langs'], capture_output=True, text=True, timeout=60).stdout.split()
    except Exception:
        exe, sprachen = None, []
    if 'deu' not in sprachen:
        fx.ok('K23-F03-OCR', 'NICHT GEPRUEFT - Tesseract mit Deutsch nicht gefunden')
        return
    einstellungen = {'ocr_strategie': 'immer_neu', 'ocr_parallel': 2}
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        rel = 'Arbeit/scan.pdf'
        pdf = _scan_archiv(root, rel, [_scanbild(SEITE_DE), _scanbild([]), _scanbild([], flecken=4000)])
        kdb.startup(root)
        vorher, bilder = pdf.read_bytes(), _bildstand(pdf)
        pv = arc.reocr_preview(root, rel, einstellungen)
        s1, s2, s3 = pv['seiten']
        assert pv['uebernehmbar'] and pv['geaendert'] == [1] and s1['status'] == 'uebernehmbar', pv['seiten']
        assert s2['code'] == 'LEER' and s3['code'] == 'OCR_UNGUELTIG' and s3['status'] == 'unveraendert', (s2, s3)
        assert pdf.read_bytes() == vorher, 'Vorschau hat die Quelle veraendert'
        # Verwerfen, Schreibfehler und Sperre: Original bytegleich
        arc.reocr_discard(root, pv['id'])
        assert arc.reocr_apply(root, pv['id']) is None and pdf.read_bytes() == vorher
        for fehler in (PermissionError(13, 'gesperrt'), OSError(28, 'kein Platz')):
            pv = arc.reocr_preview(root, rel, einstellungen)

            def scheitert(self, neu, ziel, _f=fehler):
                raise _f
            with patch.object(base.Transaction, 'replace', scheitert):
                try:
                    arc.reocr_apply(root, pv['id'])
                    raise AssertionError('Schreibfehler nicht gemeldet')
                except (OSError, arc.ArchiveOpError):
                    pass
            assert pdf.read_bytes() == vorher, type(fehler).__name__
        pv = arc.reocr_preview(root, rel, einstellungen)
        korrektur = arc.reocr_apply(root, pv['id'])
        assert korrektur
        with pymupdf.open(pdf) as d:                      # nach Speichern und Wiederoeffnen
            fehlt = [w for w in SUCHWOERTER if not d[0].search_for(w)]
            assert not fehlt and len(d) == 3, (fehlt, len(d))
            xmp = arc.xmp_fields(d.get_xml_metadata())
            assert xmp['ocrPerformed'] == 'true' and xmp['documentId'] == 'k23-scan' and xmp['provider'].startswith('Muster'), xmp
        assert _bildstand(pdf) == bilder, 'Seitenbild veraendert'
        for anfrage in ('Gartenstraße', 'Überstunden', 'Pensionskasse'):
            assert kdb.fulltext(kdb.path(root), anfrage) == {rel}, anfrage
        base.CorrectionJournal(root).undo(korrektur)
        assert pdf.read_bytes() == vorher, 'Rueckgaengig nicht bytegleich'
        assert not list((root / '05_Temp').iterdir())
    fx.ok('K23-F03-OCR', 'Nachtraegliche OCR mit Tesseract (Deutsch, ß, Umlaute, Zahlen, Tabelle, leere und verschmutzte '
                         'Folgeseite): Vorschau aendert nichts; Verwerfen und Schreibfehler lassen das Original bytegleich; '
                         'nach Uebernahme Seitenbild, Seitenzahl, XMP, Suche und Volltext geprueft; Rueckgaengig bytegleich')


# ---------------------------------------------------------------- F12/F14/F16: Serienverarbeitung
ARBEITGEBER_A, ARBEITGEBER_B = 'Alpenblick Treuhand AG', 'Seewald Logistik AG'
MONATE = ('Januar', 'Februar', 'Maerz', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November')
# Zeiten aus dem K22-Praxisprotokoll (Sekunden): Ladezeit je Modell und mittlere Dauer je KI-Aufruf
LADEN = {'9b': 76.8, '27b': 201.6}
AUFRUF = {'9b': (105.2 + 34.4) / 5, '27b': (231.0 + 20.3) / 2}


def monatsabrechnung(pfad, monat, firma, extra=''):
    import pymupdf
    nr = MONATE.index(monat) + 1
    with pymupdf.open() as d:
        page = d.new_page()
        zeilen = (firma, 'Seestrasse 7, 6300 Zug', f'Zug, {24 + nr % 4}. {monat} 2026', f'Lohnabrechnung {monat} 2026',
                  'Mitarbeiterin Erika Beispiel', f'Personalnummer 00{nr:02d}', f'Monatslohn CHF 7{nr:02d}0.00',
                  "AHV/IV/EO-Beitrag CHF -375.00", 'Auszahlung Ende Monat auf Ihr Konto' + extra)
        for n, zeile in enumerate(zeilen):
            page.insert_text((60, 90 + n * 30), zeile, fontsize=14)
        d.save(pfad)


def serie(root, anzahl=11):
    pfade = []
    for i, monat in enumerate(MONATE[:anzahl]):
        firma = ARBEITGEBER_B if monat == 'November' else ARBEITGEBER_A
        p = root / '00_Eingang' / f'{i + 1:02d}_{monat}.pdf'
        monatsabrechnung(p, monat, firma)
        pfade.append(p)
    return pfade


def simulation():
    """Echte Modellklasse (Wechsel, Messwerte), nur der Zugriff auf Ollama ist ersetzt. Zeiten werden gerechnet, nicht
    abgewartet."""
    import re
    import ki_scan_model_v480 as model

    class Sim(model.Model):
        def __init__(self):
            super().__init__(None, 'direkt')
            self.geladen, self.ladungen, self.aufrufe, self.sekunden = '', [], [], 0.0

        def api(self, path, data=None, timeout=None):
            data = data or {}
            name = '27b' if '27b' in str(data.get('model', '')) else '9b'
            if not data.get('prompt'):
                if path == '/api/generate' and data.get('keep_alive') == 0:
                    self.geladen = ''
                return {'models': []}
            laden = 0.0
            if self.geladen != name:
                laden, self.geladen = LADEN[name], name
                self.ladungen.append(name)
            self.aufrufe.append(name)
            self.sekunden += laden + AUFRUF[name]
            antwort = self.antwort(name, json.loads(data['prompt']), data['format'])
            return {'done_reason': 'stop', 'response': json.dumps(antwort), 'load_duration': int(laden * 1e9),
                    'prompt_eval_count': 1000, 'prompt_eval_duration': int(AUFRUF[name] * 0.8e9), 'eval_count': 50,
                    'eval_duration': int(AUFRUF[name] * 0.2e9)}

        def antwort(self, name, payload, schema):
            props = schema['properties']
            text = json.dumps(payload, ensure_ascii=False)
            quelle = payload.get('source', payload) if isinstance(payload, dict) else {}
            key = next(iter(quelle)) if isinstance(quelle, dict) and quelle else ''
            firma = ARBEITGEBER_B if ARBEITGEBER_B in text else ARBEITGEBER_A
            if 'sender_ref' in props:
                betreff = re.search(r'Lohnabrechnung (\w+) 2026', text)
                return {'absender': firma, 'sender_ref': key, 'dokumentart': 'Lohnabrechnung',
                        'betreff': betreff.group(0) if betreff else 'Lohnabrechnung', 'subject_ref': key}
            if 'issuer' in props:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            if 'verdict' in props:
                return {'verdict': 'confirmed'}
            if 'selection' in props:
                optionen = payload.get('options') or []
                erste = next((o for o in optionen if o['precision'] == 'day'), None)
                return {'selection': erste['id'] if erste else '', 'role': 'issue' if erste else 'uncertain'}
            if 'route' in props:
                angeboten = [x for x in json.dumps(props['route']).split('"') if x.startswith('arbeit')]
                if name == '9b' and len(re.findall(r'"[a-z]+_[a-z]+"', json.dumps(props['route']))) > 5:
                    return {'route': None, 'entity': None}     # 9b unsicher bei voller Kategorienliste (wie im Praxislauf)
                return {'route': 'arbeit_lohn' if 'arbeit_lohn' in angeboten or not angeboten else angeboten[0], 'entity': None}
            return {k: '' for k in props}
    return Sim()


def regel_anlegen(base, root):
    import ki_scan_db_v480 as kdb
    import ki_scan_learning_v480 as learning
    kdb.startup(root)
    with base.CorrectionJournal(root).transaction('test', 'bestaetigte Regel') as tx:
        learning.create_rule(tx, root, learning.SPECIFIC, ARBEITGEBER_A, 'Lohnabrechnung', 'arbeit_lohn')


def stand_nach(base, root):
    import ki_scan_archive_v480 as arc
    import pymupdf
    out = []
    for p in ergebnisse(root):
        with pymupdf.open(p) as d:
            x = arc.xmp_fields(d.get_xml_metadata())
        out.append((p.relative_to(root).parts[0], p.parent.relative_to(root).as_posix(), p.name.split('_', 1)[-1] if p.parts[-2] != '02_Pruefen' else '',
                    x.get('provider', ''), x.get('documentType', ''), len(pymupdf.open(p))))
    return sorted(out)


def serienlauf(base, gruppiert, regel, anzahl=11, reihenfolge=None):
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        if regel:
            regel_anlegen(base, root)
        pfade = serie(root, anzahl)
        if reihenfolge:
            pfade = [pfade[i] for i in reihenfolge]
        sim = simulation()
        with k22.ablage_portabel():
            if gruppiert:
                assert scan.process_group(pfade, root, sim)
            else:
                for p in pfade:
                    assert scan.process(p, root, sim)
        daten = [base.read_json(j) for j in journale(root)]
        assert len(daten) == anzahl and all(d['status'] == 'abgeschlossen' and len(d['teile']) == 1 for d in daten), daten
        assert not list((root / '00_Eingang').iterdir()) and not list((root / '05_Temp').iterdir())
        assert not list((root / 'Programm' / 'Stapel').glob('*.aktiv'))
        return stand_nach(base, root), sim


def f12_gruppe(base, fx):
    zeilen = {}
    for regel in (False, True):
        einzeln, s1 = serienlauf(base, False, regel)
        gruppe, s2 = serienlauf(base, True, regel)
        assert einzeln == gruppe, ('Ergebnis weicht ab', einzeln, gruppe)
        assert len(gruppe) == 11 and len({(z[1], z[2]) for z in gruppe}) == 11, gruppe
        falsch = [z for z in gruppe if ('November' in z[2]) != (z[3] == ARBEITGEBER_B)]
        assert not falsch, ('Arbeitgeberwechsel nicht erkannt', falsch)
        assert s2.ladungen.count('9b') == 1 and s2.ladungen.count('27b') <= 1, s2.ladungen
        zeilen[regel] = (s1, s2)
    (s1, s2), (r1, r2) = zeilen[False], zeilen[True]
    assert s1.ladungen.count('9b') == 11 and s1.ladungen.count('27b') == 11, s1.ladungen
    assert r2.aufrufe.count('27b') < s2.aufrufe.count('27b'), (r2.aufrufe, s2.aufrufe)
    fx.ok('K23-F12', 'Elf Monatsabrechnungen mit Arbeitgeberwechsel: gruppiert dieselben 11 Ziele wie einzeln, je ein '
                     'Journal; Modell-Ladevorgaenge %d -> %d; gerechnete KI-Zeit ohne Regel %.0f s -> %.0f s, mit '
                     'bestaetigter Regel einzeln %.0f s -> gruppiert %.0f s (Zeiten aus dem K22-Protokoll, simuliert)'
          % (len(s1.ladungen), len(s2.ladungen), s1.sekunden, s2.sekunden, r1.sekunden, r2.sekunden))


def f12_abbruch(base, fx):
    """Harter Abbruch beim ersten 27b-Aufruf der Gruppe: kein Teilstand, alles genau einmal fortsetzbar; Anhalten auf
    Wunsch laesst nicht abgelegte Dateien im Eingang; inhaltsgleiche Dateien in einer Gruppe -> eine Ablage."""
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        pfade = serie(root, 4)
        roh = {p.name: p.read_bytes() for p in pfade}
        kind_ende(kind_start('abbruch_gross', root, pfade[0], *pfade[1:]), 9)
        assert not ergebnisse(root) and all(p.read_bytes() == roh[p.name] for p in pfade)
        lage = base.stapel_lage(root)
        assert len(lage['verwaist']) == 4 and not lage['aktiv'] and not lage['unklar'], lage
        with k22.ablage_portabel():
            sim = simulation()
            for j in lage['verwaist']:
                d = base.read_json(j)
                assert scan.process(Path(d['eingang']), root, sim, resume_journal=j)
        assert len(ergebnisse(root)) == 4 and not list((root / '00_Eingang').iterdir())
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        pfade = serie(root, 4)
        gesehen = []
        with k22.ablage_portabel():
            assert scan.process_group(pfade, root, simulation(), stop=lambda: len(gesehen) >= 2 or gesehen.append(1))
        stände = sorted(base.read_json(j)['status'] for j in journale(root))
        assert stände == ['zurueckgestellt'] * 2 and len(list((root / '00_Eingang').iterdir())) == 4, stände
        assert not ergebnisse(root) and not base.stapel_lage(root)['verwaist']
        with k22.ablage_portabel():
            assert scan.process_group(pfade, root, simulation())
        assert len(ergebnisse(root)) == 4 and not list((root / '00_Eingang').iterdir())
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        a = serie(root, 1)[0]
        b = a.with_name('doppelt.pdf')
        shutil.copy(a, b)
        with k22.ablage_portabel():
            assert scan.process_group([a, b], root, simulation())
        assert len(ergebnisse(root)) == 1 and not list((root / '00_Eingang').iterdir()), ergebnisse(root)
    fx.ok('K23-F12-ABBRUCH', 'Harter Abbruch in der Gruppe: kein Teilstand, jede Datei genau einmal fortgesetzt; Anhalten '
                             'laesst Dateien im Eingang und stellt ihre Journale zurueck; inhaltsgleiche Datei nur einmal '
                             'abgelegt')


def _einzeldoc(base, zeilen, art, bestaetigt=False, regel=False):
    """Ein synthetisches Blatt ablegen; die simulierte KI nennt fest die Dokumentart 'art'. Rueckgabe: Zielordner,
    Protokollereignis des Teils und Pruefgrund aus dem Index."""
    import logging
    from unittest.mock import patch
    import pymupdf
    import ki_scan_v46 as v46
    import Selbsttest_KI_Scan_V480 as fx
    import ki_scan_names_v472 as names
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    ereignisse = []

    class Sammler(logging.Handler):
        def emit(self, record):
            if isinstance(record.args, tuple) and len(record.args) == 3:
                ereignisse.append((record.args[1], json.loads(record.args[2])))
    sim = simulation()
    echt = sim.antwort

    def antwort(name, payload, schema):
        r = echt(name, payload, schema)
        if 'dokumentart' in r:
            r.update(dokumentart=art, betreff=art)
        return r
    sim.antwort = antwort
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        if regel:
            regel_anlegen(base, root)
        if bestaetigt:
            reg = names.Registry.load(root / 'Programm' / scan.NAMES_FILE)
            reg.apply([('sender_new', ARBEITGEBER_A), ('type_new', ARBEITGEBER_A, art)])
            reg.senders[ARBEITGEBER_A]['dokumentarten'][art]['status'] = names.CONFIRMED
            reg.save()
        p = root / '00_Eingang' / 'blatt.pdf'
        with pymupdf.open() as d:
            page = d.new_page()
            for n, zeile in enumerate((ARBEITGEBER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', *zeilen)):
                page.insert_text((60, 90 + n * 30), zeile, fontsize=14)
            d.save(p)
        h = Sammler()
        logging.getLogger().addHandler(h)
        alt = logging.getLogger().level
        logging.getLogger().setLevel(logging.INFO)
        try:
            with k22.ablage_portabel(), patch.object(v46, 'atomic_json', v46.atomic_json if os.name == 'nt'
                                                     else fx.portable_json):
                assert scan.process(p, root, sim)
        finally:
            logging.getLogger().removeHandler(h)
            logging.getLogger().setLevel(alt)
        ziele = ergebnisse(root)
        assert len(ziele) == 1, ziele
        teil = [d for a, d in ereignisse if a in ('Part finished', 'Part indexed review')]
        assert len(teil) == 1, ereignisse
        return ziele[0].relative_to(root).parts[0], teil[0]


def f15_dokumentart(base, fx):
    ordner, klar = _einzeldoc(base, ('Lohnabrechnung Maerz 2026', 'Monatslohn CHF 7000.00', 'AHV/IV/EO-Beitrag CHF -375.00'),
                              'Lohnabrechnung')
    assert ordner == '01_Fertig' and klar['metadata_verified'] and klar['fachlich_freigegeben'], (ordner, klar)
    assert klar['dokumentart_urteil'] == 'belegt', klar
    ohne = ('Angaben fuer den Monat Maerz', 'Betrag CHF 7000.00', 'Abzug CHF -375.00')
    ordner, offen = _einzeldoc(base, ohne, 'Lohnabrechnung')
    assert ordner == '02_Pruefen' and offen['metadata_verified'] and not offen['fachlich_freigegeben'], (ordner, offen)
    assert offen['dokumentart_gegenbeleg'] == 'unbelegt' and offen['hindernis'] == 'DOKUMENTART_NICHT_BELEGT', offen
    ordner, wider = _einzeldoc(base, ('Arbeitsvertrag', 'Zwischen den Parteien wird vereinbart', 'Beginn am 1. Maerz 2026'),
                               'Lohnabrechnung')
    assert ordner == '02_Pruefen' and not wider['fachlich_freigegeben'] and wider['hindernis'] == 'DOKUMENTART_NICHT_BELEGT', \
        (ordner, wider)
    assert wider['dokumentart_gegenbeleg'] in ('art_nicht_im_text', 'generisch'), wider
    ordner, reg = _einzeldoc(base, ohne, 'Lohnabrechnung', bestaetigt=True)
    assert reg['dokumentart_urteil'] == 'register_bestaetigt' and reg['hindernis'] != 'DOKUMENTART_NICHT_BELEGT', (ordner, reg)
    fx.ok('K23-F15', 'Klare Ueberschrift: abgelegt; ohne Beleg und bei widerspruechlichem Inhalt: Pruefen mit Grund '
                     '(Metadaten dabei technisch geprueft, fachlich nicht freigegeben); vom Benutzer bestaetigte Art gilt '
                     'als Beleg')


def _lohnstapel(base, blaetter, profil=True):
    """Synthetische Abrechnungen nacheinander ablegen. blaetter: Liste (Name, Zeilen). Die simulierte KI nennt als
    Betreff 'Lohnabrechnung Erika Beispiel' (mit Empfaengername, wie im Praxislauf). Rueckgabe je Ergebnisdatei:
    (Ordner, Dateiname, Betreff, Datum, sha256)."""
    import hashlib
    from unittest.mock import patch
    import pymupdf
    import ki_scan_archive_v480 as arc
    import ki_scan_naming_v480 as naming
    import ki_scan_v46 as v46
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    import Selbsttest_KI_Scan_V480 as fx
    sim = simulation()
    echt = sim.antwort

    def antwort(name, payload, schema):
        r = echt(name, payload, schema)
        if 'dokumentart' in r:
            r.update(betreff='Lohnabrechnung Erika Beispiel')
        return r
    sim.antwort = antwort
    stand, erste = [], {}
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        if profil:
            base.atomic_json(root / 'Programm' / naming.PROFILE_FILE, {'lohnabrechnung': True})
        for name, zeilen in blaetter:
            p = root / '00_Eingang' / f'{name}.pdf'
            with pymupdf.open() as d:
                page = d.new_page()
                for n, zeile in enumerate(zeilen):
                    page.insert_text((60, 90 + n * 30), zeile, fontsize=14)
                d.set_metadata({})
                d.save(p, no_new_id=True)
            if name.startswith('gleich'):
                p.write_bytes(erste.setdefault('gleich', p.read_bytes()))
            with k22.ablage_portabel(), patch.object(v46, 'atomic_json', v46.atomic_json if os.name == 'nt'
                                                     else fx.portable_json):
                assert scan.process(p, root, sim)
            for z in ergebnisse(root):           # nichts wird je ueberschrieben
                h = hashlib.sha256(z.read_bytes()).hexdigest()
                assert erste.setdefault(z.name, h) == h, ('Ergebnis veraendert', z.name)
        for z in ergebnisse(root):
            with pymupdf.open(z) as d:
                x = arc.xmp_fields(d.get_xml_metadata())
            stand.append((z.relative_to(root).parts[0], z.name, x.get('subject', ''), x.get('documentdate', '')))
    return stand


def _blatt(kopf, datum, *mehr):
    return (ARBEITGEBER_A, 'Seestrasse 7, 6300 Zug', f'Zug, {datum}', kopf, 'Mitarbeiterin Erika Beispiel', *mehr,
            'AHV/IV/EO-Beitrag CHF -375.00', 'Auszahlung auf Ihr Konto')


def f18_namensprofil(base, fx):
    import ki_scan_naming_v480 as naming
    for zeile, soll in (('Lohnabrechnung März 2026', [(2026, 3)]), ('Abrechnungsperiode: 04.2026', [(2026, 4)]),
                        ('Periode 01.04.2026 - 30.04.2026', [(2026, 4)]), ('Salärabrechnung für April 2026', [(2026, 4)]),
                        ('Zug, 25. April 2026', []), ('Korrektur Lohn März 2026', []), ('Zahlbar bis 30.04.2026', []),
                        ('Periode 01.01.2026 - 31.12.2026', [])):
        assert naming.payroll_periods([zeile]) == soll, (zeile, naming.payroll_periods([zeile]), soll)
    assert naming.payroll_profile('Rechnung', ['Lohnabrechnung April 2026']) is None
    april = _blatt('Lohnabrechnung April 2026', '17. April 2026', 'Monatslohn CHF 7000.00')
    stand = _lohnstapel(base, [('a', april)])
    assert [s[:3] for s in stand] == [('01_Fertig', '2026-04-17_Alpenblick-Treuhand_Lohnabrechnung-April-2026.pdf',
                                       'Lohnabrechnung April 2026')], stand
    assert stand[0][3] == '2026-04-17', stand
    stand = _lohnstapel(base, [('a', _blatt('Lohnabrechnung April 2026', '5. Mai 2026', 'Monatslohn CHF 7000.00'))])
    assert stand[0][2] == 'Lohnabrechnung April 2026' and stand[0][3] == '2026-05-05', ('Monat weicht vom Datum ab', stand)
    stand = _lohnstapel(base, [('a', _blatt('Lohnabrechnung März 2026', '25. April 2026', 'Abrechnungsperiode: April 2026'))])
    assert [s[0] for s in stand] == ['02_Pruefen'], ('widerspruechlicher Monat', stand)
    stand = _lohnstapel(base, [('a', _blatt('Lohnabrechnung', '25. April 2026', 'Monatslohn CHF 7000.00'))])
    assert stand[0][0] == '01_Fertig' and not any(m in stand[0][2] + stand[0][1] for m in MONATE), ('Monat erfunden', stand)
    stand = _lohnstapel(base, [('gleich1', april), ('gleich2', april)])
    assert len(stand) == 1, ('echtes Duplikat', stand)
    stand = _lohnstapel(base, [('a', april), ('b', _blatt('Lohnabrechnung April 2026', '17. April 2026',
                                                          'Monatslohn CHF 8123.00', 'Nachweis zweites Pensum'))])
    assert len(stand) == 2 and len({s[1] for s in stand}) == 2 and any('_002' in s[1] for s in stand), ('Kollision', stand)
    stand = _lohnstapel(base, [('a', april)], profil=False)
    assert 'Erika' in stand[0][2], ('ohne Profil unveraendert', stand)
    try:
        import tkinter  # noqa: F401
    except ImportError:
        fx.ok('K23-F18-GUI', 'NICHT GEPRUEFT - ohne tkinter')
    else:
        from types import SimpleNamespace
        from unittest.mock import patch
        import ki_scan_db_v480 as kdb
        import ki_scan_gui_v480 as gui
        with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
            root = wurzel(tmp)
            kdb.startup(root)
            fehler = []
            app = SimpleNamespace(payroll_profile=SimpleNamespace(get=lambda: True, set=lambda v: None), error=fehler.append)
            with patch.object(gui, 'ROOT', root), patch.object(gui, 'PROGRAM', root / 'Programm'):
                gui.App.save_payroll_profile(app)
            assert not fehler and naming.load_profiles(root)['lohnabrechnung'], fehler
    fx.ok('K23-F18', 'Profil Lohnabrechnung: Betreff und Name "Lohnabrechnung <Monat> <Jahr>" ohne Empfaenger; '
                     'Ausstellungsdatum und Abrechnungsmonat getrennt; widerspruechlicher Monat -> Pruefen; fehlender Monat '
                     'nicht erfunden; echtes Duplikat nur einmal; Namenskollision -> _002 ohne Ueberschreiben; ohne Profil '
                     'bisheriges Verhalten')


def f19_regel(base, fx):
    """Arbeitgeberwechsel in gemischter Reihenfolge; bestaetigte Regel nie ungeprueft auf Widersprueche anwenden."""
    mix = (10, 3, 0, 7, 1, 9, 2, 8, 4, 6, 5)              # November zuerst, Rest durcheinander
    for gruppiert in (False, True):
        stand, _sim = serienlauf(base, gruppiert, True, reihenfolge=mix)
        falsch = [z for z in stand if ('November' in z[2]) != (z[3] == ARBEITGEBER_B)]
        assert len(stand) == 11 and not falsch, ('Arbeitgeberwechsel', gruppiert, falsch)
        assert [z for z in stand if z[3] == ARBEITGEBER_B][0][1].startswith('01_Fertig/Arbeit/Seewald-Logistik'), stand
    ordner, teil = _einzeldoc(base, ('Arbeitsvertrag', 'Zwischen den Parteien wird vereinbart', 'Beginn am 1. Maerz 2026'),
                              'Lohnabrechnung', regel=True)
    assert ordner == '02_Pruefen' and teil['kategorie_quelle'] != 'regel_geprueft', (ordner, teil)
    fx.ok('K23-F19', 'Arbeitgeberwechsel in gemischter Reihenfolge (einzeln und gruppiert) richtig getrennt')
    fx.ok('K23-F13', 'Bestaetigte Regel: bei widersprechender Ueberschrift nicht angewendet, sondern Pruefung')


def f06_status(base, fx):
    """Statusdatei waehrend der KI-Aufrufe: jede Datei zaehlt genau einmal, Beginn der Anfrage und letzte Antwort
    stehen drin. Anzeige: alter Stand heisst 'letzter Lauf'; Wartezeit, Modell und Schritt bei laufender Anfrage."""
    import datetime as dt
    import ki_scan_v480 as scan
    import Selbsttest_K22_V480 as k22
    gesehen = []
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        pfade = serie(root, 3)
        sim = simulation()
        echt = sim.antwort

        def antwort(name, payload, schema):
            gesehen.append((name, base.read_json(root / 'Programm' / base.STATUS_FILE)))
            return echt(name, payload, schema)
        sim.antwort = antwort
        with k22.ablage_portabel():
            assert scan.process_group(pfade, root, sim)
        ende = base.read_json(root / 'Programm' / base.STATUS_FILE)
    for name, s in gesehen:
        g = s['gruppe']
        assert g['fertig'] + g['aktiv'] + g['wartet'] + g['wartet_27b'] == g['gesamt'] == 3 and g['aktiv'] == 1, g
        assert s['anfrage_seit'] and s['modell'] == name, (name, s)
    assert any(s['gruppe']['wartet_27b'] == 2 for _n, s in gesehen), [s['gruppe'] for _n, s in gesehen]
    assert ende['letzte_antwort'] and 'anfrage_seit' not in ende, ende
    try:
        import ki_scan_gui_v480 as gui
    except ImportError:
        fx.ok('K23-F06', 'Statusdatei geprueft; Anzeige NICHT GEPRUEFT - ohne tkinter')
        return
    jetzt = dt.datetime.now().astimezone()
    vor = lambda s: (jetzt - dt.timedelta(seconds=s)).isoformat(timespec='seconds')
    daten = {'zeit': vor(5), 'phase': 'Analyse', 'dokument': 1, 'gesamt': 1, 'fertig': 0, 'modell': '27b',
             'schritt': 'Kategorie', 'anfrage_seit': vor(200), 'letzte_antwort': vor(260), 'laufzeit_s': 900,
             'gruppe': {'gesamt': 11, 'fertig': 4, 'aktiv': 1, 'wartet': 2, 'wartet_27b': 4}, 'zaehler': {'abgelegt': 4}}
    text = '\n'.join(gui.status_zeilen(daten, True, 11, jetzt))
    for soll in ('Gesamt: 11 Dateien | fertig 4 | in Arbeit 1 | warten auf 9b 2 | warten auf 27b 4', 'Modell 27b',
                 'Schritt Kategorie', 'wartet seit 3:20 min', 'Letzte KI-Antwort vor 4:20 min', 'Teil 1 von 1'):
        assert soll in text, (soll, text)
    alt = '\n'.join(gui.status_zeilen(dict(daten, zeit=vor(4000)), False, 0, jetzt))
    assert alt.startswith('LETZTER LAUF') and 'Restzeit' not in alt and 'wartet seit' not in alt, alt
    assert gui.status_frisch(daten, jetzt) and not gui.status_frisch({'zeit': vor(4000)}, jetzt)
    # F07: fertige Neuanalyse und erneute Analyse werden in der Statusanzeige gemeldet
    from types import SimpleNamespace
    from unittest.mock import patch
    anzeige = []
    app = SimpleNamespace(watcher_active=lambda: False, settings={}, show_recovery=lambda r: None, after=lambda *a: None,
                          poll_status=None,
                          status_text=SimpleNamespace(delete=lambda *a: None, insert=lambda _w, t: anzeige.append(t)))
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = wurzel(tmp)
        fertig = {'status': {'ergebnis_bereit': 3}, 'offen': 0}
        anfragen = [{'art': 'erneut', 'status': 'ergebnis_bereit'}]
        with patch.object(gui, 'ROOT', root), patch.object(gui, 'PROGRAM', root / 'Programm'), \
                patch.object(gui.bestand, 'progress', lambda r: fertig), patch.object(gui.actions, 'requests', lambda r: anfragen):
            gui.App.poll_status(app)
    for soll in ('ARCHIV-NEUANALYSE ABGESCHLOSSEN - 3 Ergebnis(se)', 'ERNEUTE ANALYSE ABGESCHLOSSEN - 1 Ergebnis(se)'):
        assert soll in anzeige[-1], (soll, anzeige)
    fx.ok('K23-F06', 'Status: 11 Dateien eindeutig als fertig/in Arbeit/wartend gezaehlt, Modell, Schritt, Wartezeit und '
                     'letzte Antwort sichtbar; alter Stand als letzter Lauf gekennzeichnet; fertige (erneute) Analyse gemeldet')


def f02_datum(base, fx):
    """Alte Entscheidung nur im Register (Dokument DATE_PENDING): in der Standardliste sichtbar. Nach Bestaetigen ist sie
    im Dokument, als Hinweis gezaehlt - auch nach Neuaufbau des Index; Ruecknahme stellt den alten Stand her."""
    import Selbsttest_K22_V480 as k22
    import ki_scan_actions_v480 as actions
    import ki_scan_archive_v480 as arc
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        pdf = k22.pdf_mit_xmp(root, 'Finanzen/0000-00-00_Muster-AG_Schreiben.pdf', ['ohne Datum'],
                              {'documentdate': '0000-00-00', 'documentDatePrecision': 'unknown', 'subject': 'x',
                               'documentDateStatus': 'DATE_PENDING', 'fileNameProvider': 'Muster-AG', 'fileNameSubject': 'Schreiben'})
        base.atomic_json(root / 'Programm' / base.SUPPLEMENT_FILE,
                         {'eintraege': {}, 'bewusst_unbekannt': {pdf.name: '2026-12-20T18:00:00+01:00'}})
        kdb.startup(root)
        liste = lambda **kw: [e['grund'] for e in actions.supplement_list(root, **kw)]
        assert liste() == ['ALTE_ENTSCHEIDUNG_BESTAETIGEN'], liste()
        vorher = pdf.read_bytes()
        _p, tx = actions.set_date(root, pdf, '', base.load_settings(root), unknown_confirmed=True)
        assert liste() == [] and liste(include_unknown=True) == ['BEWUSST_UNBEKANNT'] and actions.supplement_unknown_count(root) == 1
        arc.ArchiveIndex(root).refresh(full=True)
        assert liste() == [] and actions.supplement_unknown_count(root) == 1
        base.CorrectionJournal(root).undo(tx)
        assert pdf.read_bytes() == vorher and liste() == ['ALTE_ENTSCHEIDUNG_BESTAETIGEN'], liste()
    fx.ok('K23-F02', 'Alte Datumsentscheidung sichtbar bis zur Bestaetigung; danach als Hinweis, auch nach Neuaufbau des '
                     'Index; Ruecknahme byte-genau')


def f04_kurzform(base, fx):
    """Ausstellerordner mit Kurznamen: ohne Bestaetigung blockiert; nach bestaetigter Kurzform nur die sieben markierten
    Dateien angepasst, die achte byte-gleich, nichts verschoben. Unklare Zuordnungen bleiben blockiert."""
    import hashlib
    import Selbsttest_K22_V480 as k22
    import ki_scan_actions_v480 as actions
    import ki_scan_archive_v480 as arc
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    import ki_scan_names_v472 as names
    voll = 'ASSEPRO Berufliche Vorsorge AG'
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        kdb.startup(root)
        rels = []
        for n in range(1, 9):
            rel = f'Versicherungen/Sonstiges/Assepro/2026-0{n}-01_Assepro_Ausweis-{n}.pdf'
            k22.pdf_mit_xmp(root, rel, [f'Ausweis {n}'], {'provider': voll, 'documentType': 'Ausweis', 'subject': f'Ausweis {n}',
                                                          'category': 'Finanzen', 'archivePath': 'Finanzen/Bank/Assepro',
                                                          'documentdate': f'2026-0{n}-01', 'documentDateStatus': 'DATE_VALID'})
            rels.append(rel)
        cfg = cats.load_config(root, base.load_settings(root))
        reg = lambda: names.Registry.load(root / 'Programm' / base.NAMES_FILE)
        stand = lambda: {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in (root / '01_Fertig').rglob('*.pdf')}
        vorher = stand()
        plan = arc.align_plan(root, rels[:7], cfg, reg())
        assert [i['ausgeschlossen'] for i in plan] == ['anderer_aussteller'] * 7, plan
        ok, grund = actions.folder_alias_check(reg(), 'Assepro', voll)
        assert ok, grund
        for ordner in ('Zeta', 'Vorsorgewerk', 'A'):
            assert not actions.folder_alias_check(reg(), ordner, voll)[0], ordner
        r2 = reg()
        r2.apply([('sender_new', 'Assepro Treuhand GmbH')])
        ok2, grund2 = actions.folder_alias_check(r2, 'Assepro-Treuhand', voll)
        assert not ok2, grund2
        actions.confirm_folder_alias(root, 'Assepro', voll)
        assert stand() == vorher, 'Bestaetigen aendert keine Datei'
        plan = arc.align_plan(root, rels[:7], cfg, reg())
        assert not any(i['ausgeschlossen'] for i in plan), plan
        _res, corr = arc.align_apply(root, plan, cfg)
        nach = stand()
        assert set(nach) == set(vorher), 'nichts verschoben oder umbenannt'
        geaendert = sorted(k for k in nach if nach[k] != vorher[k])
        assert geaendert == sorted('01_Fertig/' + r for r in rels[:7]), geaendert
        assert len(arc.align_plan(root, rels[:7], cfg, reg())) == 7 and all(
            i['unveraendert'] for i in arc.align_plan(root, rels[:7], cfg, reg())), 'Wiederholung ohne weitere Aenderung'
        base.CorrectionJournal(root).undo(corr)
        assert stand() == vorher
    fx.ok('K23-F04', 'Kurzname-Ordner erst nach bestaetigter Kurzform; 7 markierte angepasst, 8. unveraendert, nichts '
                     'verschoben; unklare Kurzformen blockiert; Ruecknahme byte-genau')


def f10_rueckgaengig(base, fx):
    """Vorschau vor Einzel- und Sammelruecknahme; Abbrechen ohne Wirkung; spaeter veraenderte Datei wird nie
    ueberschrieben."""
    import hashlib
    from types import SimpleNamespace
    from unittest.mock import patch
    import Selbsttest_K22_V480 as k22
    import ki_scan_actions_v480 as actions
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        kdb.startup(root)
        settings = base.load_settings(root)
        pdfs = [k22.pdf_mit_xmp(root, f'Finanzen/0000-00-00_Muster-AG_Schreiben-{n}.pdf', [f'Blatt {n}'],
                                {'documentdate': '0000-00-00', 'documentDatePrecision': 'unknown', 'subject': f'Schreiben {n}',
                                 'documentDateStatus': 'DATE_PENDING', 'fileNameProvider': 'Muster-AG',
                                 'fileNameSubject': f'Schreiben-{n}'}) for n in (1, 2, 3)]
        stand = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / '01_Fertig').rglob('*.pdf')}
        vorher = stand()
        journal = base.CorrectionJournal(root)
        with k22.ablage_portabel():
            txs = [actions.set_date(root, p, f'2026-01-0{n}', settings)[1] for n, p in enumerate(pdfs, 1)]
        nachher = stand()
        einzeln = journal.preview_undo(txs[0])
        folgen = sorted(f for _p, f in einzeln['dateien'])
        assert folgen == ['wird wieder entfernt', 'wird wiederhergestellt'] and not einzeln['probleme'], einzeln
        assert stand() == nachher, 'Vorschau aendert nichts'
        try:
            import ki_scan_gui_v480 as gui
        except ImportError:
            gui = None
        if gui:
            text = gui.undo_summary([journal.preview_undo(t) for t in reversed(txs)])
            assert '3 Korrektur(en) zuruecknehmen: 6 Datei(en)' in text and 'NICHT' not in text, text
            app = SimpleNamespace(journal_tree=SimpleNamespace(selection=lambda: tuple(reversed(txs))), load_journal=lambda: None,
                                  error=lambda e: (_ for _ in ()).throw(e))
            with patch.object(gui, 'ROOT', root), patch.object(gui.messagebox, 'askokcancel', lambda *a: False):
                gui.App.undo(app)
            assert stand() == nachher, 'Abbrechen hat Dateien geaendert'
        # spaetere Aenderung: zweite Datei nach der Korrektur veraendert -> diese Korrektur bleibt, nichts ueberschrieben
        neu = next(p for p in (root / '01_Fertig').rglob('*Schreiben-2.pdf'))
        neu.write_bytes(neu.read_bytes() + b'\n% spaetere Aenderung')
        spaet = journal.preview_undo(txs[1])
        assert spaet['probleme'] and 'veraendert' in spaet['probleme'][0], spaet
        geaendert = neu.read_bytes()
        for t in (txs[2], txs[1], txs[0]):
            try:
                journal.undo(t)
            except base.Conflict:
                assert t == txs[1]
        assert neu.read_bytes() == geaendert
        jetzt = stand()
        assert jetzt[pdfs[0].name] == vorher[pdfs[0].name] and jetzt[pdfs[2].name] == vorher[pdfs[2].name], jetzt
    fx.ok('K23-F10', 'Rueckgaengig zeigt vorher Dateien, Anzahl und Folgen; Abbrechen wirkungslos; spaeter veraenderte '
                     'Datei bleibt, die uebrigen byte-genau zurueck')


def f09_oberflaeche(base, fx):
    """Detailansicht nennt vollen Pfad, Datum, Betreff, Schutz, beide IDs, Aenderungen; Schreibpruefung und Freigabe
    getrennt. In der Oberflaeche: nach Neuladen bzw. Auswahlwechsel keine alten Werte; bei 100 % und 150 % Skalierung
    bleiben alle Reiter bedienbar."""
    import Selbsttest_K22_V480 as k22
    import ki_scan_actions_v480 as actions
    import ki_scan_bestand_v480 as bestand
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        kdb.startup(root)
        lang = 'Sehr ausfuehrlicher Betreff ' * 6
        pdf = k22.pdf_mit_xmp(root, 'Finanzen/0000-00-00_Muster-AG_Schreiben.pdf', ['Blatt'],
                              {'documentId': '', 'sourcePartId': 'teil-0001', 'documentdate': '0000-00-00', 'subject': lang,
                               'documentDatePrecision': 'unknown', 'documentDateStatus': 'DATE_PENDING', 'archiveStatus': 'assigned'})
        d = dict(bestand.document_details(root, pdf))
        assert d['Pfad'] == str(pdf) and d['Betreff'] == lang and 'keine' == d['PDF-Dokument-ID'], d
        assert d['Index-ID (wirksam)'] == 'teil-0001 (Ersatz: Teilkennung)' and d['Fachliche Freigabe'].startswith('automatisch'), d
        assert d['Technische Schreibpruefung'] == 'Metadaten im PDF lesbar' and d['Aenderungen'] == 'keine', d
        with k22.ablage_portabel():
            neu, _tx = actions.set_date(root, pdf, '2026-01-05', base.load_settings(root))
        d = dict(bestand.document_details(root, neu))
        assert 'Datum' in d['Geschuetzt'] and d['Fachliche Freigabe'] == 'manuell bestaetigt' and 'keine' != d['Aenderungen'], d
        if os.environ.get('KI_SCAN_INSTALLTEST'):
            fx.ok('K23-F09', 'Detailangaben geprueft; Oberflaeche NICHT GEPRUEFT waehrend der Installation (oeffnet ein '
                             'Fenster); wird vom Windows-Pruefskript ausgefuehrt')
            return
        try:
            import tkinter as tk
            tk.Tk().destroy()
            import ki_scan_gui_v480 as gui
        except Exception as exc:                                       # ohne tkinter bzw. ohne Anzeige
            fx.ok('K23-F09', f'Detailangaben geprueft; Oberflaeche NICHT GEPRUEFT - ohne Anzeige bzw. tkinter ({type(exc).__name__})')
            return
        from unittest.mock import patch
        for skala in (96, 144):
            with patch.object(gui, 'ROOT', root), patch.object(gui, 'PROGRAM', root / 'Programm'), \
                    patch.object(gui.App, 'ROOT', root), patch.object(gui.App, 'PROGRAM', root / 'Programm'), \
                    patch.object(gui.App, 'start_reconcile', lambda *a, **k: None), \
                    patch.object(gui.App, 'poll_status', lambda self: None), \
                    patch.object(gui.App, 'startup_recover', lambda self: None):
                app = gui.App()
                try:
                    app.tk.call('tk', 'scaling', skala / 72)
                    app.update()
                    app.fields['betreff'].set('alt')
                    app.current = {'pdf': neu}
                    app.load_reviews()
                    assert app.current is None and not app.fields['betreff'].get(), 'alte Pruefwerte'
                    app.sup_date.set('2001-01-01')
                    app.load_supplement()
                    assert not app.sup_date.get(), 'altes Datum'
                    win = app.show_document_details(neu)
                    app.update()
                    assert win.winfo_width() <= app.winfo_screenwidth(), win.winfo_width()
                    win.destroy()
                finally:
                    app.destroy()
    fx.ok('K23-F09', 'Detailansicht mit Pfad, Datum, Betreff, Schutz, beiden IDs, Aenderungen und getrennter Freigabe; keine '
                     'alten Formularwerte; 100 %/150 % Skalierung (Tk) ohne Ueberbreite')


def f08_abgleich(base, fx):
    """23 Dokumente ohne ID und 20 mit Ersatz-ID: nach dem Ergaenzen sind die Meldungen Historie, die 20 Ersatz-IDs
    bleiben, keine neuen Doppel, Wiederholung ohne Aenderung; ignorierte Meldungen bleiben ignoriert."""
    import hashlib
    import Selbsttest_K22_V480 as k22
    import ki_scan_archive_v480 as arc
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    import ki_scan_ids_v480 as ids
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        kdb.startup(root)
        for n in range(23):
            k22.pdf_mit_xmp(root, f'Finanzen/Sonstiges/Muster/2026-01-01_Muster_Ohne-{n:02d}.pdf', [f'ohne {n}'],
                            {'documentId': '', 'sourcePartId': ''})
        for n in range(20):
            k22.pdf_mit_xmp(root, f'Finanzen/Sonstiges/Muster/2026-01-01_Muster_Ersatz-{n:02d}.pdf', [f'ersatz {n}'],
                            {'documentId': '', 'sourcePartId': f'teil-{n:02d}'})
        cfg = cats.load_config(root, base.load_settings(root))
        stand = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (root / '01_Fertig').rglob('*.pdf')}
        arc.reconcile(root, cfg, base.load_settings(root), stable_seconds=0)
        q = arc.load_queue(root)
        offen = [e for e in q.values() if e['status'] == 'offen' and e['art'] == 'bericht_ohne_id']
        assert len(offen) == 23, len(offen)
        vorher = stand()
        n, _corr = ids.apply(root, ids.plan(root))
        assert n == 23
        q = arc.load_queue(root)
        stati = [e['status'] for e in q.values() if e['art'] == 'bericht_ohne_id']
        assert stati == ['behoben'] * 23, stati
        assert not [e for e in q.values() if e['status'] == 'offen'], q
        nach = stand()
        assert sum(nach[k] == vorher[k] for k in vorher if 'Ersatz' in k) == 20, 'Ersatz-IDs unveraendert'
        inv = ids.inventory(root)
        assert inv['anzahl']['doppelt'] == 0 and inv['anzahl']['ersatz'] == 20 and inv['anzahl']['eindeutig'] == 23, inv['anzahl']
        arc.reconcile(root, cfg, base.load_settings(root), stable_seconds=0)
        zweite = arc.load_queue(root)
        arc.reconcile(root, cfg, base.load_settings(root), stable_seconds=0)
        assert arc.load_queue(root) == zweite and stand() == nach and ids.plan(root) == [], 'Wiederholung aendert nichts'
    fx.ok('K23-F08', '23 Meldungen ohne Dokument-ID nach Ergaenzung als Historie; 20 Ersatz-IDs unveraendert; keine Doppel; '
                     'Wiederholung ohne Aenderung')


def keep_sammelkorrektur(base, fx):
    """Sammelkorrektur nur des gewaehlten Feldes, auch bei alten, frueher manuell korrigierten Werten (ohne
    Feldvermerk); PDF, SQLite-Index, Pruefsumme, Verlauf und Ruecknahme stimmen ueberein."""
    import hashlib
    import pymupdf
    import Selbsttest_K22_V480 as k22
    import ki_scan_archive_v480 as arc
    import ki_scan_bestand_v480 as bestand
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K23-', ignore_cleanup_errors=True) as tmp:
        root = k22.neue_wurzel(tmp)
        kdb.startup(root)
        rels = []
        for n in range(1, 5):
            rel = f'Finanzen/Bank/Musterbank/2026-0{n}-01_Musterbank_Beleg-{n}.pdf'
            alt = {'manualCorrection': 'alte-korrektur', 'manualFields': ''} if n <= 2 else {}
            k22.pdf_mit_xmp(root, rel, [f'Beleg {n}'], {'provider': 'Musterbank', 'documentType': 'Beleg',
                            'subject': f'Von Hand gesetzt {n}', 'subjectFull': f'Von Hand gesetzt {n}', 'tags': f'alt{n}',
                            'documentdate': f'2026-0{n}-01', 'documentDateStatus': 'DATE_VALID', 'archiveRoute': 'bank',
                            'archivePath': 'Finanzen/Bank/Musterbank', 'category': 'Finanzen', **alt})
            rels.append(rel)
        cfg = cats.load_config(root, base.load_settings(root))
        settings = base.load_settings(root)
        lesen = lambda p: arc.xmp_fields(pymupdf.open(p).get_xml_metadata())
        vorher = {r: (lesen(arc.fertig(root) / r), (arc.fertig(root) / r).read_bytes()) for r in rels}
        items = arc.plan(root, rels, {'dokumentart': 'Kontoauszug'}, cfg, settings)
        assert all(i['felder'] == ['dokumentart', 'dateiname'] or i['felder'] == ['dokumentart'] for i in items), \
            [i['felder'] for i in items]
        with k22.ablage_portabel():
            res, corr = arc.apply(root, items, 'korrektur', 'Test Sammelkorrektur')
        assert len(res) == 4
        arc.ArchiveIndex(root).refresh()
        index = kdb.documents(root, with_text=False)
        for r, it in zip(rels, res):
            p = Path(it['pfad'])
            x, alt_x = lesen(p), vorher[r][0]
            assert x['documentType'] == 'Kontoauszug', x
            for feld in ('subject', 'subjectFull', 'tags', 'documentdate', 'provider', 'archivePath'):
                assert x.get(feld) == alt_x.get(feld), (feld, x.get(feld), alt_x.get(feld))
            if alt_x.get('manualCorrection'):
                assert 'betreff' in bestand.protected_fields(x) or 'unklar' in x.get('manualFields', ''), x
            rel = arc.rel_of(root, p)
            assert index[rel]['sha'] == hashlib.sha256(p.read_bytes()).hexdigest(), 'Index-Pruefsumme'
        base.CorrectionJournal(root).undo(corr)
        for r in rels:
            assert (arc.fertig(root) / r).read_bytes() == vorher[r][1], r
    fx.ok('K23-KEEP', 'Sammelkorrektur aendert nur das gewaehlte Feld; alte manuelle Werte bleiben und gelten weiter als '
                      'geschuetzt; Index-Pruefsummen stimmen; Ruecknahme byte-genau')


def run(base, fx):
    keep_sammelkorrektur(base, fx)
    f08_abgleich(base, fx)
    f09_oberflaeche(base, fx)
    f10_rueckgaengig(base, fx)
    f04_kurzform(base, fx)
    f02_datum(base, fx)
    f06_status(base, fx)
    f12_gruppe(base, fx)
    f19_regel(base, fx)
    f15_dokumentart(base, fx)
    f18_namensprofil(base, fx)
    f12_abbruch(base, fx)
    f03_textebene(base, fx)
    f03_nachtraeglich(base, fx)
    f11_zustand(base, fx)
    f11_abbruch(base, fx)
    try:
        import tkinter  # noqa: F401
    except ImportError:
        fx.ok('K23-F11-GUI', 'NICHT GEPRUEFT - ohne tkinter')
    else:
        f11_oberflaeche(base, fx)


# ---------------------------------------------------------------- Kindprozesse
def _kind(aufgabe, root, rest):
    import Selbsttest_KI_Scan_V480 as fx
    import ki_scan_v46 as v46
    import ki_scan_v480 as scan
    if os.name != 'nt':
        scan.publish = fx.portable_publish
        v46.atomic_json = fx.portable_json
    if aufgabe == 'klaeren':
        ersatz = os.name != 'nt' and 'msvcrt' not in sys.modules
        if ersatz:                                     # nur die Verarbeitungssperre; unter Windows das echte Modul
            import fcntl
            modul = types.ModuleType('msvcrt')
            modul.LK_NBLCK, modul.LK_UNLCK = 2, 0

            def locking(fd, modus, anzahl):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if modus == modul.LK_NBLCK else fcntl.LOCK_UN)
            modul.locking = locking
            sys.modules['msvcrt'] = modul
        import ki_scan_control_v480 as control
        if ersatz:
            del sys.modules['msvcrt']
            control.msvcrt = modul
        raise SystemExit(0 if control.reset_open_batch() in (0, 1) else 2)

    if aufgabe == 'abbruch_gross':
        sim = simulation()
        echt = sim.api

        def api(path, data=None, timeout=None):
            if data and data.get('prompt') and '27b' in data.get('model', ''):
                os._exit(9)
            return echt(path, data, timeout)
        sim.api = api
        assert scan.process_group([Path(p) for p in rest], Path(root), sim)
        return

    class Abbruch(fx.FakeModel):
        def __call__(self, *a):
            os._exit(9)

    class Langsam(fx.FakeModel):
        def __call__(self, *a):
            signal, weiter = Path(rest[1]), Path(rest[2])
            if not signal.exists():
                signal.write_text('ja', encoding='utf-8')
            ende = time.monotonic() + 600
            while not weiter.exists() and time.monotonic() < ende:
                time.sleep(0.05)
            return super().__call__(*a)

    modell = {'abbruch_modell': Abbruch, 'langsam': Langsam, 'verarbeiten': fx.FakeModel}[aufgabe]()
    assert scan.process(Path(rest[0]), Path(root), modell)


if __name__ == '__main__' and len(sys.argv) >= 4 and sys.argv[1] == '--kind':
    sys.path.insert(0, str(HIER))
    _kind(sys.argv[2], sys.argv[3], sys.argv[4:])
