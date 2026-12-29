"""K22-Regressionstests (Entwicklungsauftrag K22, W01-W28, soweit automatisierbar). Nur synthetische Daten in eigenen
Temp-Ordnern. Wird von Selbsttest_KI_Scan_V480.py aufgerufen; Isolationswache und Windows-Namenswache gelten."""
import hashlib
import json
import os
import shutil
import time
import threading
import contextlib
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HIER = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def neue_wurzel(tmp):
    root = Path(tmp) / 'KI-Scan'
    for folder in ('Programm', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp'):
        (root / folder).mkdir(parents=True)
    shutil.copy(HIER / 'Selbsttest_Kategorien_V480.json', root / 'Programm' / 'kategorien.json')
    return root


def pdf_mit_xmp(root, rel, seiten, extra=None):
    """Archiv-PDF mit Identitaet; seiten: je Seite Text ('' = leere Seite) oder ('bild', text, drehung)."""
    import pymupdf
    import ki_scan_archive_v480 as arc
    p = Path(root) / '01_Fertig' / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as d:
        for inhalt in seiten:
            quer = isinstance(inhalt, tuple) and inhalt[2] in (90, 270)
            page = d.new_page(width=842, height=595) if quer else d.new_page()
            if isinstance(inhalt, tuple):
                _bild, text, drehung = inhalt
                with pymupdf.open() as vorlage:
                    v = vorlage.new_page()
                    for n, zeile in enumerate(text.split('\n')):
                        v.insert_text((60, 90 + n * 34), zeile, fontsize=18)
                    png = v.get_pixmap(dpi=200).tobytes('png')
                # wie ein Scanner mit /Rotate: Bild liegt quer in der Seite, die Anzeige ist aufrecht
                page.insert_image(page.rect, stream=png, rotate=drehung)
                if drehung:
                    page.set_rotation(drehung)
            elif inhalt:
                page.insert_text((60, 80), inhalt, fontsize=11)
        d.set_xml_metadata(arc.xmp_with_updates(None, {'provider': 'Muster AG', 'documentType': 'Brief', 'documentId': 'k22-' + Path(rel).stem,
                                                      'archivePath': Path(rel).parent.as_posix(), **(extra or {})}))
        d.save(p)
    return p


class Loeschwache:
    """Zeichnet jeden Loesch-, Umbenenn- und Ersetzungsaufruf auf - auch solche, die am Dateisystem scheitern wuerden."""

    def __init__(self):
        self.aufrufe = []

    def __enter__(self):
        echte = {'unlink': os.unlink, 'remove': os.remove, 'replace': os.replace, 'rename': os.rename, 'punlink': Path.unlink}

        def merke(art, ziel):
            self.aufrufe.append((art, os.path.abspath(os.fsdecode(ziel))))

        self.patches = [
            patch.object(os, 'unlink', lambda p, *a, **k: (merke('loeschen', p), echte['unlink'](p, *a, **k))[1]),
            patch.object(os, 'remove', lambda p, *a, **k: (merke('loeschen', p), echte['remove'](p, *a, **k))[1]),
            patch.object(os, 'replace', lambda a_, b, *a, **k: (merke('ersetzen', b), echte['replace'](a_, b, *a, **k))[1]),
            patch.object(os, 'rename', lambda a_, b, *a, **k: (merke('verschieben', a_), echte['rename'](a_, b, *a, **k))[1]),
            patch.object(Path, 'unlink', lambda s, *a, **k: (merke('loeschen', s), echte['punlink'](s, *a, **k))[1]),
        ]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()

    def auf(self, pfad):
        ziel = os.path.abspath(pfad)
        return [a for a, z in self.aufrufe if os.path.normcase(z) == os.path.normcase(ziel)]


def falsche_engine(seitenworte):
    """OCR-Ersatz: seitenworte = je Seite Anzahl erkannter Woerter, None = leere Seite (deterministisch, ohne Tesseract)."""
    import ki_scan_ocr_v480 as ocr

    class Engine:
        problem = []

        def __init__(self, *a, **k):
            pass

        def run(self, parts, progress=None):
            pages = []
            for i, n in enumerate(seitenworte, 1):
                if n is None:
                    pages.append(ocr.PageResult(page=i, kind='leer'))
                    continue
                words = [ocr.Word(f'wort{i}x{k}', 90, 100 + (k % 6) * 200, 100 + (k // 6) * 30, 150, 24, 1, 1, k // 6) for k in range(n)]
                text = ' '.join(w.text for w in words)
                pages.append(ocr.PageResult(page=i, kind='scan', ocr_text=text, words=words, source='tesseract' if n else 'scanner',
                                            image_px=(1654, 2339)))
            return [ocr.DocResult(Path(parts[0]), pages)]

    return Engine


def w01_bis_w04(base, fx):
    import pymupdf
    import tkinter as tk
    import ki_scan_archive_v480 as arc
    import ki_scan_ocr_v480 as ocr
    import ki_scan_temp_v480 as tempjobs
    from ki_scan_gui_k15_v480 import K15Mixin
    from tkinter import messagebox

    class App(K15Mixin, tk.Tk):
        def __init__(self, root, rel):
            tk.Tk.__init__(self)
            self.withdraw()
            self.ROOT, self.settings, self.fehler = root, {}, []
            self.rel = rel

        def arc_selected(self):
            return [self.rel]

        def error(self, exc):
            self.fehler.append(exc)

    def fenster_aktion(art):
        def tun(win):
            if art == 'x':
                win.tk.call(win.protocol('WM_DELETE_WINDOW'))            # genau der Aufruf des Fensterkreuzes
            elif art == 'escape':
                win.focus_force()
                win.event_generate('<Escape>')
                win.after(200, lambda: win.winfo_exists() and win.destroy() and None)
            else:
                knoepfe = [w for f in win.winfo_children() for w in f.winfo_children() if w.winfo_class() == 'TButton']
                texte = [str(w.cget('text')) for w in knoepfe]
                if art == 'nur_schliessen':
                    assert texte == ['Schliessen'], texte
                    knoepfe[0].invoke()
                else:
                    next(w for w, t in zip(knoepfe, texte) if t.startswith(art)).invoke()
        return tun

    def klick(app, art):
        echt = K15Mixin.reocr_dialog
        with patch.object(App, 'reocr_dialog', lambda s, pv: echt(s, pv, on_open=fenster_aktion(art))), \
             patch.object(messagebox, 'showinfo'):
            app.arc_reocr()

    # ---------------- W01: null Aenderungen, alle Abbruchwege
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        for fall, engine, extra in (('einbettung_scheitert', falsche_engine([318, None]), {'verify_page_text': lambda *a, **k: (False, 'abweichung_0.50')}),
                                    ('keine_ocr_seiten', falsche_engine([0, 0]), {})):
            pdf = pdf_mit_xmp(root, f'Finanzen/{fall}.pdf', ['', ''])
            vorher = sha(pdf)
            app = App(root, f'Finanzen/{fall}.pdf')
            try:
                for art in ('x', 'escape', 'nur_schliessen', 'x'):
                    with patch.object(ocr, 'OcrEngine', engine), patch.object(ocr, 'verify_page_text', extra.get('verify_page_text', ocr.verify_page_text)), \
                         Loeschwache() as wache:
                        klick(app, art)
                    assert not wache.auf(pdf), (fall, art, wache.auf(pdf))
                    assert pdf.is_file() and sha(pdf) == vorher, (fall, art)
                assert not app.fehler, app.fehler
                with patch.object(ocr, 'OcrEngine', engine), patch.object(ocr, 'verify_page_text', extra.get('verify_page_text', ocr.verify_page_text)):
                    pv = arc.reocr_preview(root, f'Finanzen/{fall}.pdf', {})
                assert not pv['uebernehmbar'] and pv['geaendert'] == [] and 'tmp' not in pv, pv
                assert not any(str(root) in str(v) for v in pv.values()), 'Vorschau gibt Dateipfade heraus'
                assert arc.reocr_apply(root, pv['id']) is None and sha(pdf) == vorher
                if fall == 'einbettung_scheitert':
                    s1 = pv['seiten'][0]
                    assert s1['erkannt'] == 318 and s1['status'] == 'abgelehnt' and s1['code'] == 'TEXTEBENE_ABWEICHUNG' and s1['grund'], s1
                    assert pv['seiten'][1]['status'] == 'unveraendert' and pv['seiten'][1]['code'] == 'LEER', pv['seiten'][1]
                else:
                    assert [s['code'] for s in pv['seiten']] == ['OCR_UNGUELTIG'] * 2, pv['seiten']   # null Woerter ist keine Leerseite
            finally:
                app.destroy()
        assert base.CorrectionJournal(root).entries() == []
        assert list((root / '05_Temp').iterdir()) == []
    fx.ok('K22-W01', 'Nachtraegliche OCR ohne uebernehmbare Seite: Fenster-X, Escape und Schliessen ohne jeden Loesch- oder '
                     'Schreibaufruf auf die Quelle, Hash gleich, kein Journaleintrag, keine temporaeren Reste; 318 erkannte '
                     'Woerter werden als abgelehnt mit Grund gezeigt')

    # ---------------- W02: gueltige Vorschau
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        pdf = pdf_mit_xmp(root, 'Finanzen/gueltig.pdf', ['', ''])
        rel, vorher = 'Finanzen/gueltig.pdf', sha(pdf)
        engine = falsche_engine([30, None])
        app = App(root, rel)
        try:
            with patch.object(ocr, 'OcrEngine', engine):
                for art in ('x', 'escape', 'Schliessen'):
                    with Loeschwache() as wache:
                        klick(app, art)
                    assert sha(pdf) == vorher and not wache.auf(pdf), art
                assert list((root / '05_Temp').iterdir()) == []

                def aendern_und_bestaetigen(s, pv):
                    with pymupdf.open(pdf) as d:
                        d[1].insert_text((50, 50), 'fremde Aenderung')
                        d.saveIncr()
                    return True
                with patch.object(App, 'reocr_dialog', aendern_und_bestaetigen), patch.object(messagebox, 'showinfo'):
                    app.arc_reocr()
                assert len(app.fehler) == 1 and isinstance(app.fehler.pop(), arc.PlanOutdated)
                geaendert = sha(pdf)
                assert all(e['status'] != 'abgeschlossen' for e in base.CorrectionJournal(root).entries())
                pv = arc.reocr_preview(root, rel, {})
                assert pv['uebernehmbar'] and pv['geaendert'] == [1] and pv['seiten'][0]['nachher'] >= 30, pv
                assert sha(pdf) == geaendert
                korr = arc.reocr_apply(root, pv['id'])
                assert korr and arc.reocr_apply(root, pv['id']) is None            # genau einmal
                assert sum(e['status'] == 'abgeschlossen' for e in base.CorrectionJournal(root).entries()) == 1
                assert 'wort1x3' in pymupdf.open(pdf)[0].get_text() and 'fremde Aenderung' in pymupdf.open(pdf)[1].get_text()
                assert 'Finanzen/gueltig.pdf' in {h for h in kdb_suche(root, 'wort1x3')} and not arc.index_pending(root)
                base.CorrectionJournal(root).undo(korr)
                assert sha(pdf) == geaendert and not kdb_suche(root, 'wort1x3')
                assert list((root / '05_Temp').iterdir()) == []
        finally:
            app.destroy()
    fx.ok('K22-W02', 'Gueltige Vorschau: Abbruch ohne Aenderung; Aenderung der Quelle waehrend des Dialogs verwirft den Plan; '
                     'bestaetigter Plan schreibt genau einmal, Suchwort in PDF und Volltextindex; Ruecknahme stellt Hash und '
                     'Index wieder her')

    # ---------------- W03: fremde Objekte, Verknuepfungen, Schreibfehler, Abbruch
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        pdf = pdf_mit_xmp(root, 'Finanzen/w03.pdf', [''])
        rel, vorher = 'Finanzen/w03.pdf', sha(pdf)
        fremd_aussen = Path(tmp) / 'fremd.pdf'
        fremd_aussen.write_bytes(b'fremder Inhalt')
        with patch.object(ocr, 'OcrEngine', falsche_engine([12])):
            def vorschau():
                pv = arc.reocr_preview(root, rel, {})
                return pv, arc._VORSCHAUEN[pv['id']]['job']

            pv, job = vorschau()                                    # fremde Datei im Auftragsordner bleibt
            (job.dir / 'fremd.txt').write_text('x')
            arc.reocr_discard(root, pv['id'])
            assert (job.dir / 'fremd.txt').read_text() == 'x' and not (job.dir / 'vorschau.pdf').exists()
            (job.dir / 'fremd.txt').unlink()
            job.dir.rmdir()

            for fall in ('ersetzt', 'hardlink_auf_quelle', 'hardlink', 'symlink', 'verzeichnis_verknuepft'):
                pv, job = vorschau()
                v = job.dir / 'vorschau.pdf'
                aufraeumen = []
                try:
                    if fall == 'ersetzt':
                        v.unlink()
                        v.write_bytes(b'fremde Fassung')
                    elif fall == 'hardlink_auf_quelle':
                        v.unlink()
                        os.link(pdf, v)
                    elif fall == 'hardlink':
                        os.link(v, root / '05_Temp' / 'zweiter_name.pdf')
                    elif fall == 'symlink':
                        v.unlink()
                        os.symlink(pdf, v)
                        if not os.path.islink(v):                # manche Umgebungen melden Erfolg ohne Verknuepfung
                            raise NotImplementedError('symlink ohne Wirkung')
                    else:
                        ziel = Path(tmp) / 'woanders'
                        shutil.move(str(job.dir), str(ziel))
                        _verknuepfe_ordner(ziel, job.dir)
                        aufraeumen.append(job.dir)
                        if not (os.path.islink(job.dir) or os.path.isjunction(job.dir)):
                            raise NotImplementedError('Ordnerverknuepfung ohne Wirkung')
                except (OSError, NotImplementedError):
                    arc.reocr_discard(root, pv['id'])
                    fx.ok('K22-W03', f'NICHT GEPRUEFT - Fall {fall} ist auf diesem System nicht herstellbar')
                    continue
                try:
                    with Loeschwache() as wache:
                        try:
                            arc.reocr_apply(root, pv['id'])
                            raise AssertionError(f'{fall}: manipulierte Vorschau uebernommen')
                        except arc.ArchiveOpError:
                            pass
                    assert not wache.auf(pdf) and sha(pdf) == vorher, fall
                    assert (job.dir / 'vorschau.pdf').exists(), f'{fall}: unsichere Datei wurde entfernt'
                    assert fremd_aussen.read_bytes() == b'fremder Inhalt'
                finally:
                    for a in aufraeumen:
                        _loese_ordner(a)
                    for p in (root / '05_Temp' / 'zweiter_name.pdf',):
                        if p.exists():
                            p.unlink()
                    shutil.rmtree(job.dir, ignore_errors=True)
            protokoll = (root / '04_Protokolle' / tempjobs.LOG).read_text(encoding='utf-8')
            assert 'belassen' in protokoll and 'w03.pdf' not in protokoll

            for wo in ('schreiben', 'ersetzen'):                    # Schreibfehler und Abbruch: Quelle bleibt
                pv, job = vorschau()
                ziel = patch.object(arc, 'write_pdf', side_effect=OSError('Platte voll')) if wo == 'schreiben' else \
                    patch.object(base.Transaction, 'replace', side_effect=KeyboardInterrupt())
                try:
                    with ziel, Loeschwache() as wache:
                        arc.reocr_apply(root, pv['id'])
                    raise AssertionError(wo)
                except (OSError, KeyboardInterrupt):
                    pass
                assert sha(pdf) == vorher and not wache.auf(pdf), wo
                assert not job.dir.exists(), (wo, list(job.dir.iterdir()))
        assert list((root / '05_Temp').iterdir()) == []
    fx.ok('K22-W03', 'Temporaere Dateien: nur eigene, unveraenderte Dateien werden bereinigt; fremde Datei, ersetzte Datei, '
                     'Hardlink (auch auf die Quelle), Verknuepfung bleiben erhalten und werden protokolliert; Schreibfehler '
                     'und Abbruch lassen die Quelle unveraendert')


def _verknuepfe_ordner(ziel, link):
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(ziel), str(link))
    else:
        os.symlink(ziel, link, target_is_directory=True)


def _loese_ordner(link):
    try:
        if os.name == 'nt':
            os.rmdir(link)
        else:
            os.unlink(link)
    except OSError:
        pass


def kdb_suche(root, wort):
    import ki_scan_db_v480 as kdb
    return kdb.fulltext(root, wort) or set()


def w04_ocr(base, fx):
    """W04 / K22-02 mit echtem Tesseract: Textseite plus Leerseite, digitale Seite, Sonderzeichen, Drehung, TSV fehlt."""
    import pymupdf
    import ki_scan_archive_v480 as arc
    text = ('Rechnung Zürich Muster AG\nBetrag 61900 CHF vom 25.06.2026\nVertragsnummer AB-4711 Prüfung\n'
            'Please keep this invoice for your records')
    franz = ('Facture établie à Genève\nNous vous remercions pour votre paiement\nLe montant est payable dans les trente jours\n'
             'Veuillez agréer nos salutations distinguées')
    settings = {}
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        for drehung in (0, 90, 270):
            rel = f'Finanzen/scan{drehung}.pdf'
            pdf = pdf_mit_xmp(root, rel, [('bild', text, drehung), ''])
            vorher = sha(pdf)
            pv = arc.reocr_preview(root, rel, settings)
            s1, s2 = pv['seiten']
            assert s2['status'] == 'unveraendert' and s2['grund'], s2
            assert pv['uebernehmbar'], (drehung, pv['seiten'])
            korr = arc.reocr_apply(root, pv['id'])
            with pymupdf.open(pdf) as d:
                for wort in ('Rechnung', '4711', 'Zürich', 'Prüfung', 'invoice'):
                    assert d[0].search_for(wort), (drehung, wort)
                assert d[0].rotation == drehung and not d[1].get_text().strip()
            assert rel in kdb_suche(root, 'Vertragsnummer') and rel in kdb_suche(root, 'records'), drehung
            base.CorrectionJournal(root).undo(korr)
            assert sha(pdf) == vorher and rel not in kdb_suche(root, 'Vertragsnummer')
        mehr = pdf_mit_xmp(root, 'Finanzen/mehrsprachig.pdf', [('bild', text, 0), ('bild', franz, 0), ''])
        pv = arc.reocr_preview(root, 'Finanzen/mehrsprachig.pdf', settings)
        assert pv['geaendert'] == [1, 2] and pv['seiten'][2]['code'] == 'LEER', pv['seiten']
        korr = arc.reocr_apply(root, pv['id'])
        with pymupdf.open(mehr) as d:
            assert d[1].search_for('Genève') and d[1].search_for('remercions') and d[0].search_for('Vertragsnummer')
        assert 'Finanzen/mehrsprachig.pdf' in kdb_suche(root, 'Geneve')
        base.CorrectionJournal(root).undo(korr)
        # Text in einem Form-XObject zaehlt als vorhandener Text und bleibt erhalten
        xo = pdf_mit_xmp(root, 'Finanzen/xobjekt.pdf', [''])
        with pymupdf.open() as v, pymupdf.open(xo) as d:
            v.new_page().insert_text((60, 80), 'Text im XObjekt mit genuegend Woertern fuer eine digitale Seite im Dokument')
            d[0].show_pdf_page(d[0].rect, v, 0)
            d.saveIncr()
        vorher = sha(xo)
        pv = arc.reocr_preview(root, 'Finanzen/xobjekt.pdf', settings)
        assert pv['seiten'][0]['vorher'] >= 10 and not pv['uebernehmbar'] and sha(xo) == vorher, pv['seiten']
        digital = pdf_mit_xmp(root, 'Finanzen/digital.pdf', ['Digitaler Text mit ausreichend vielen Woertern fuer die Erkennung '
                                                            'einer digitalen Seite ohne Bildanteil im Dokument'])
        vorher = sha(digital)
        pv = arc.reocr_preview(root, 'Finanzen/digital.pdf', settings)
        assert not pv['uebernehmbar'] and pv['seiten'][0]['grund'], pv['seiten']
        assert sha(digital) == vorher
        pdf = pdf_mit_xmp(root, 'Finanzen/ohnemodell.pdf', [('bild', text, 0)])
        vorher = sha(pdf)
        pv = arc.reocr_preview(root, 'Finanzen/ohnemodell.pdf', {'ocr_modelle': 'best'})
        assert pv['modelle_fehlen'], pv
        arc.reocr_discard(root, pv['id'])
        assert sha(pdf) == vorher and list((root / '05_Temp').iterdir()) == []
    fx.ok('K22-W04', 'OCR mit Tesseract: Textseite mit leerer Rueckseite uebernehmbar und per PDF-Suche und Volltext '
                     'auffindbar (auch 90 und 270 Grad, Umlaute, deutsche und franzoesische Seite in einem Dokument, englische Zeile), digitale Seite und XObjekt-Text '
                     'unveraendert, fehlende OCR-Modelle gemeldet')


def bestand_abbild(root):
    """Alle fachlichen Zustaende: Dateien mit Hash, Ergaenzungsliste, Datenbankindex (Pfad -> Hash)."""
    import ki_scan_base_v480 as base
    import ki_scan_db_v480 as kdb
    root = Path(root)
    dateien = {p.relative_to(root).as_posix(): sha(p) for p in sorted((root / '01_Fertig').rglob('*')) if p.is_file()}
    erg = base.read_json(root / 'Programm' / base.SUPPLEMENT_FILE, {})
    index = {r: e['sha'] for r, e in kdb.documents(root, False).items()}
    return {'dateien': dateien, 'ergaenzungen': erg, 'index': index}


def aendern(root, rel):
    """Ein Vorgang mit allen Schrittarten: Sicherung, Ablage, Entfernen, JSON-Patch, Index."""
    import ki_scan_archive_v480 as arc
    import ki_scan_base_v480 as base
    import ki_scan_categories_v480 as cats
    settings = base.load_settings(root)
    cfg = cats.load_config(root, settings)
    plan = arc.plan(root, [rel], {'betreff': 'Neuer Betreff'}, cfg, settings)
    assert not plan[0]['ausgeschlossen'] and not plan[0]['unveraendert'], plan[0]
    with ablage_portabel():
        return arc.apply(root, plan, 'aenderung', 'Test W06')


def ablage_portabel():
    """Die produktive Ablage braucht Windows; ausserhalb davon dieselbe portable Ablage wie in den uebrigen Tests."""
    import ki_scan_v480 as scan
    import Selbsttest_KI_Scan_V480 as fx
    return patch.object(scan, 'publish', scan.publish if os.name == 'nt' else fx.portable_publish)


W06_SCHRITTE = ('tx_nach_sicherung', 'veroeffentlicht', 'tx_entfernt_unmarkiert', 'tx_nach_entfernen', 'tx_nach_json',
                'dokument1', 'tx_vor_abschluss')


def w06_aufbau(tmp):
    import ki_scan_archive_v480 as arc
    import ki_scan_base_v480 as base
    import ki_scan_db_v480 as kdb
    root = neue_wurzel(tmp)
    rel = 'Finanzen/2026-01-05_Muster-AG_Brief.pdf'
    pdf = pdf_mit_xmp(root, rel, ['Ein Dokument fuer den Abbruchtest'],
                      {'documentdate': '2026-01-05', 'documentDatePrecision': 'day', 'category': 'Finanzen',
                       'fileNameProvider': 'Muster-AG', 'fileNameSubject': 'Brief', 'subject': 'Brief'})
    base.atomic_json(root / 'Programm' / base.SUPPLEMENT_FILE,
                     {'eintraege': {'x': {'pfad': str(pdf), 'grund': 'DATUM_OFFEN', 'status': 'offen'}}, 'bewusst_unbekannt': {}})
    kdb.startup(root)
    arc.ArchiveIndex(root).refresh()
    return root, rel


def w06_kind(root, rel):
    """Unterprozess: bricht an der per Umgebungsvariable gesetzten Stelle hart ab (wie Stromausfall)."""
    aendern(Path(root), rel)


def w06(base, fx):
    import subprocess
    import ki_scan_archive_v480 as arc
    for schritt in W06_SCHRITTE:
        with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
            root, rel = w06_aufbau(tmp)
            vorher = bestand_abbild(root)
            env = dict(os.environ)
            env['KI_SCAN_ARCHIV_FEHLERTEST' if schritt in ('veroeffentlicht', 'dokument1') else 'KI_SCAN_FEHLERTEST'] = schritt + ':exit'
            code = ('import sys; sys.path.insert(0, sys.argv[1]); import Selbsttest_Pruefbericht_V480 as pb; pb.wache(); '
                    'import Selbsttest_K22_V480 as t; t.w06_kind(sys.argv[2], sys.argv[3])')
            r = subprocess.run([sys.executable, '-B', '-c', code, str(HIER), str(root), rel], env=env, capture_output=True,
                               text=True, timeout=120)
            assert r.returncode == 9, (schritt, r.returncode, r.stderr[-600:])
            journal = base.CorrectionJournal(root)
            assert [e['status'] for e in journal.entries()] in (['laufend'], ['vorbereitet']), schritt
            journal.recover()                                          # wie beim naechsten Programmstart
            assert journal.entries()[0]['status'] == 'abgebrochen_zurueckgesetzt', (schritt, journal.entries()[0])
            nachher = bestand_abbild(root)
            assert nachher == vorher, (schritt, vorher, nachher)
            assert not arc.index_pending(root), schritt
            res, korr = aendern(root, rel)                             # Wiederholung: genau einmal
            assert korr and res[0]['rel'] != rel and not (root / '01_Fertig' / rel).exists()
            fertig_stand = bestand_abbild(root)
            assert list(fertig_stand['index']) == [res[0]['rel']] and len(fertig_stand['dateien']) == 1, fertig_stand
            assert fertig_stand['ergaenzungen']['eintraege']['x']['pfad'].endswith(Path(res[0]['pfad']).name)
            journal.undo(korr)
            assert bestand_abbild(root) == vorher, (schritt, 'Ruecknahme')
    fx.ok('K22-W06', f'Harter Abbruch an {len(W06_SCHRITTE)} Stellen (Unterprozess): Wiederherstellung beim Start fuehrt exakt '
                     'zum Ausgangsstand (Dateien, Ergaenzungsliste, Index); Wiederholung genau einmal; Gruppenruecknahme exakt')

    # ---------------- Indexfehler wird sichtbar und wiederholt (F09)
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rel = w06_aufbau(tmp)
        os.environ['KI_SCAN_INDEXTEST'] = '1'
        try:
            res, korr = aendern(root, rel)
            assert res[0].get('index_ausstehend') and set(arc.index_pending(root)) == {rel, res[0]['rel']}, arc.index_pending(root)
            assert arc.index_retry(root), 'Fehler noch aktiv: muss offen bleiben'
            assert base.CorrectionJournal(root).get(korr).get('index_hinweis')
        finally:
            del os.environ['KI_SCAN_INDEXTEST']
        assert arc.index_retry(root) == [] and not arc.index_pending(root)
        stand = bestand_abbild(root)
        assert stand['index'] == {res[0]['rel']: sha(res[0]['pfad'])}, stand['index']
    fx.ok('K22-W06', 'Fehler beim Indexabgleich: Vorgang nennt "Indexabgleich ausstehend", Eintrag bleibt ueber Neustart '
                     'erhalten und wird nachgeholt, sobald die Datenbank wieder schreibbar ist')


def w06_pfade(base, fx):
    """Lange Pfade (235/240/273 Zeichen) auch fuer Sicherung und Ruecknahme."""
    import ki_scan_archive_v480 as arc
    for laenge in (235, 240, 273):
        with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
            root = neue_wurzel(tmp)
            ordner = root / '01_Fertig' / 'Finanzen'
            rest = laenge - len(str(ordner.resolve())) - 1 - len('2026-01-05_Muster-AG_.pdf')
            if rest < 1 or rest > 225:
                fx.ok('K22-W06', f'NICHT GEPRUEFT - Pfadlaenge {laenge} ist in diesem Temp-Ordner nicht herstellbar')
                continue
            rel = f'Finanzen/2026-01-05_Muster-AG_{"a" * rest}.pdf'
            try:
                pdf = pdf_mit_xmp(root, rel, ['Langer Pfad'], {'documentdate': '2026-01-05', 'documentDatePrecision': 'day',
                                                             'category': 'Finanzen', 'subject': 'x'})
            except Exception as exc:
                fx.ok('K22-W06', f'NICHT GEPRUEFT - Pfadlaenge {laenge}: Datei nicht anlegbar ({type(exc).__name__})')
                continue
            assert len(str(pdf.parent.resolve() / pdf.name)) == laenge    # nur den kurzen Ordner aufloesen
            vorher = sha(pdf)
            with base.CorrectionJournal(root).transaction('test', 'lang') as tx:
                op = tx.keep_file(pdf)
                neu = root / '05_Temp' / 'neu.pdf'
                neu.write_bytes(pdf.read_bytes() + b'\n')
                tx.replace(neu, pdf)
                korr = tx.id
            assert len(str(Path(op['sicherung']).resolve())) <= base.BACKUP_PATH_MAX, len(op['sicherung'])
            base.CorrectionJournal(root).undo(korr)
            assert sha(pdf) == vorher
            import ki_scan_betrieb_v480 as betrieb      # F11: Vollsicherung und Rueckstellprobe mit demselben Pfad
            sicherung = betrieb.vollsicherung(root, Path(tmp) / 'Sicherung')
            kopie = sicherung / '01_Fertig' / rel
            assert base.sha256(kopie) == vorher, ('Kopie in der Vollsicherung', len(str(kopie)))
            probe = betrieb.rueckstellprobe(sicherung, Path(tmp) / 'probe')
            assert probe['ok'], probe['fehler'][:3]
    fx.ok('K22-W06', 'Pfade mit 235, 240 und 273 Zeichen: Sicherung innerhalb 240 Zeichen, Ruecknahme bytegenau; Vollsicherung '
                     'und Rueckstellprobe mit ueber 300 Zeichen in der Kopie')


class Sperre:
    """Datei wie von einem anderen Programm geoeffnet: unter Windows echte Zugriffssperre, sonst Pruefergebnis 'gesperrt'."""

    def __init__(self, pfad):
        self.pfad = str(pfad)

    def __enter__(self):
        import ki_scan_archive_v480 as arc
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL('kernel32', use_last_error=True)
            k32.CreateFileW.restype = wintypes.HANDLE
            self.handle = k32.CreateFileW(self.pfad, 0x80000000, 0, None, 3, 0x80, None)
            assert self.handle not in (None, wintypes.HANDLE(-1).value), 'Sperre nicht herstellbar'
            self.k32 = k32
        else:
            echt = arc.write_check
            self.patch = patch.object(arc, 'write_check',
                                      lambda p: 'gesperrt' if os.path.abspath(p) == os.path.abspath(self.pfad) else echt(p))
            self.patch.start()
        return self

    def __exit__(self, *exc):
        if os.name == 'nt':
            self.k32.CloseHandle(self.handle)
        else:
            self.patch.stop()


def w05_aufbau(tmp, n=3):
    """n Archivdokumente mit fertigem Neuanalyse-Vorschlag (ohne KI: Ergebnis wird als Testdatum eingetragen)."""
    import ki_scan_archive_v480 as arc
    import ki_scan_base_v480 as base
    import ki_scan_bestand_v480 as best
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    root = neue_wurzel(tmp)
    rels = []
    cfg = cats.load_config(root, base.load_settings(root))
    route = cats.route_for_folder(cfg, 'Finanzen')[0]
    for i in range(n):
        rel = f'Finanzen/2026-01-0{i + 1}_Muster-AG_Brief-{i}.pdf'
        pdf_mit_xmp(root, rel, [f'Dokument {i}'], {'documentdate': f'2026-01-0{i + 1}', 'documentDatePrecision': 'day',
                                                   'category': 'Finanzen', 'subject': f'Brief {i}', 'subjectFull': f'Brief {i}',
                                                   'archiveRoute': route or '', 'fieldProvenance': '{}',
                                                   'ocrSources': '1:scanner', 'fileNameProvider': 'Muster-AG',
                                                   'fileNameSubject': f'Brief-{i}'})
        rels.append(rel)
    kdb.startup(root)
    arc.ArchiveIndex(root).refresh()
    gruppe, ids = best.request(root, rels)
    for rid in ids:
        rec = base.read_json(root / 'Programm' / 'Wiederholungen' / f'{rid}.json')
        rec.update(status='ergebnis_bereit', analysiert=best.now(),
                   neu=dict(absender='Neu AG', dokumentart='Brief', betreff=rec['alt'].get('betreff', ''),
                            datum=rec['alt'].get('datum', ''), route='', entity=''))
        base.atomic_json(root / 'Programm' / 'Wiederholungen' / f'{rid}.json', rec)
    ids = sorted(ids, key=lambda i: base.read_json(root / 'Programm' / 'Wiederholungen' / f'{i}.json')['rel'])
    return root, gruppe, ids, cfg


def auftrag(root, rid):
    import ki_scan_base_v480 as base
    return base.read_json(root / 'Programm' / 'Wiederholungen' / f'{rid}.json')


def pfad_von(root, rid):
    return Path(auftrag(root, rid)['quelle'])


def w05(base, fx):
    import ki_scan_archive_v480 as arc
    import ki_scan_bestand_v480 as best
    import ki_scan_db_v480 as kdb
    eingaben = {'absender': 'Hand Eingabe AG', 'dokumentart': 'Vertrag', 'betreff': 'Eigener Betreff', 'datum': '2026-03-09'}
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, gruppe, ids, cfg = w05_aufbau(tmp)
        settings = base.load_settings(root)
        rid = ids[0]
        pdf, vorher = pfad_von(root, rid), sha(pfad_von(root, rid))
        entscheid = {rid: {'felder': sorted(eingaben), 'werte': dict(eingaben), 'ueberschreiben_bestaetigt': True}}
        n_journal = len(base.CorrectionJournal(root).entries())
        with Sperre(pdf):
            r = best.accept(root, cfg, settings, entscheid)
        assert r['geaendert'] == 0 and r['ausgeschlossen'] == {rid: 'gesperrt'} and r['korrektur'] is None, r
        best.mark_blocked(root, r['ausgeschlossen'])
        assert auftrag(root, rid)['status'] == 'ergebnis_bereit' and best.state(auftrag(root, rid), cfg) == 'blockiert'
        assert sha(pdf) == vorher and len(base.CorrectionJournal(root).entries()) == n_journal
        r = best.accept(root, cfg, settings, {rid: {'felder': []}})                     # leere Auswahl
        assert r['ausgeschlossen'] == {rid: 'keine_auswahl'} and auftrag(root, rid)['status'] == 'ergebnis_bereit', r
        gleich = {rid: {'felder': ['absender'], 'werte': {'absender': 'Muster AG'}, 'ueberschreiben_bestaetigt': True}}
        r = best.accept(root, cfg, settings, gleich)                                    # identische Werte
        assert r['ohne_unterschied'] == [rid] and r['korrektur'] is None and auftrag(root, rid)['status'] == 'ergebnis_bereit', r
        assert len(base.CorrectionJournal(root).entries()) == n_journal and sha(pdf) == vorher
        with ablage_portabel():
            r = best.accept(root, cfg, settings, entscheid)                             # entsperrt: wiederholen
        assert r['angewendet'] == [rid] and r['geaendert'] == 1 and auftrag(root, rid)['status'] == 'uebernommen', r
        r2 = best.accept(root, cfg, settings, entscheid)                                # zweiter Lauf: kein Schreiben
        assert r2['geaendert'] == 0 and r2['ausgeschlossen'] == {rid: 'kein_ergebnis'}
        neue = [p for p in (root / '01_Fertig').rglob('2026-03-09_*.pdf')]
        assert len(neue) == 1 and not pdf.exists(), neue
        x = arc.xmp_fields(__import__('pymupdf').open(neue[0]).get_xml_metadata())
        assert (x['provider'], x['documentType'], x['subjectFull'], x['documentdate']) == \
            ('Hand Eingabe AG', 'Vertrag', 'Eigener Betreff', '2026-03-09'), x
        e = kdb.documents(root, False)[neue[0].relative_to(root / '01_Fertig').as_posix()]    # nach Neustart: aus der DB
        assert e['xmp']['provider'] == 'Hand Eingabe AG' and e['sha'] == sha(neue[0])
        # gemischte Gruppe: ein gesperrtes, ein bearbeitbares Dokument
        werte = {'felder': ['absender'], 'werte': {'absender': 'Sammel AG'}, 'ueberschreiben_bestaetigt': True}
        with Sperre(pfad_von(root, ids[1])), ablage_portabel():
            r = best.accept(root, cfg, settings, {ids[1]: dict(werte), ids[2]: dict(werte)})
        assert r['angewendet'] == [ids[2]] and r['ausgeschlossen'] == {ids[1]: 'gesperrt'}, r
        assert best.group_counts(best.records(root, gruppe), cfg).startswith('3 ausgewaehlt: ')
        # direkte Archivkorrektur macht den alten Vorschlag veraltet
        rel1 = auftrag(root, ids[1])['rel']
        plan = arc.plan(root, [rel1], {'betreff': 'Direkt korrigiert'}, cfg, settings)
        with ablage_portabel():
            _res, korr = arc.apply(root, plan, 'aenderung', 'direkt')
        assert best.state(auftrag(root, ids[1]), cfg) == 'veraltet'
        r = best.accept(root, cfg, settings, {ids[1]: dict(werte)})
        assert r['geaendert'] == 0 and r['ausgeschlossen'] == {ids[1]: 'kein_ergebnis'}, r
        base.CorrectionJournal(root).undo(korr)
        assert auftrag(root, ids[1])['status'] == 'ergebnis_bereit' and best.state(auftrag(root, ids[1]), cfg) != 'veraltet'
    fx.ok('K22-W05', 'Gesperrte Datei: nichts geaendert, Zustand blockiert, Wiederholung nach Entsperren schreibt vier manuelle '
                     'Werte genau einmal (XMP und Index); leere Auswahl und identische Werte ergeben kein "uebernommen"; '
                     'gemischte Gruppe; direkte Korrektur macht den Vorschlag veraltet, Ruecknahme stellt ihn wieder her')


def w05_oberflaeche(base, fx):
    """Die Eingaben bleiben in der Oberflaeche erhalten (Sperre, Neuladen) und Sammeluebernahme nutzt genau den Entwurf."""
    import tkinter as tk
    from tkinter import ttk, messagebox
    import ki_scan_actions_v480 as actions
    import ki_scan_archive_v480 as arc
    import ki_scan_bestand_v480 as best
    from ki_scan_gui_k16_v480 import K16Mixin

    class Vorschau(ttk.Frame):
        def show(self, path, page=0):
            self.path = path

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, gruppe, ids, cfg = w05_aufbau(tmp)

        class App(K16Mixin, tk.Tk):
            PagePreviewClass = Vorschau

        app = App()
        app.withdraw()
        app.ROOT, app.settings, app.config_data = root, base.load_settings(root), cfg
        app.tabs = {'bestand': ttk.Frame(app)}
        app.arc_registry = lambda: None
        fehler = []
        app.error = fehler.append
        try:
            app.build_bestand()
            app.bst_load_groups()
            app.bst_groups.selection_set(gruppe)
            app.bst_load_results()
            app.bst_results.selection_set(ids[0])
            app.bst_show()
            ch = app.bst_choice[ids[0]]
            ch['werte']['absender'] = 'Entwurf AG'
            ch['felder'] = {'absender'}
            ch['bestaetigt'].add('absender')
            ch['bearbeitet'] = True                                  # wie nach "Wert manuell korrigieren"
            antworten = []
            with Sperre(pfad_von(root, ids[0])), patch.object(messagebox, 'askyesno', return_value=True), \
                    patch.object(messagebox, 'askretrycancel', lambda *a, **k: antworten.append(a[1]) or False), \
                    patch.object(messagebox, 'showinfo'):
                app.bst_accept_selected()
            assert antworten and 'gesperrt' in antworten[0] and ids[0] in app.bst_choice, (antworten, fehler)
            assert app.bst_choice[ids[0]]['werte'] == {'absender': 'Entwurf AG'}
            assert app.bst_results.selection() == (ids[0],)                              # Auswahl bleibt nach Neuladen
            assert 'blockiert' in app.bst_results.item(ids[0], 'values')[1], app.bst_results.item(ids[0], 'values')
            app.bst_results.selection_set(ids[0], ids[1])                                # Sammeluebernahme mit Entwurf
            with patch.object(messagebox, 'askyesno', return_value=True), patch.object(messagebox, 'showinfo'), ablage_portabel():
                app.bst_accept_all()
            assert not fehler, fehler
            x = arc.xmp_fields(__import__('pymupdf').open(next((root / '01_Fertig' / 'Finanzen').glob('2026-01-01_*.pdf'))).get_xml_metadata())
            assert x['provider'] == 'Entwurf AG', x['provider']
            assert ids[0] not in app.bst_choice and auftrag(root, ids[0])['status'] == 'uebernommen'
            # blosses Ansehen ist kein Entwurf: Geschuetztes wird mit Begruendung zurueckgehalten
            actions._save_request(root, dict(auftrag(root, ids[2]), geschuetzt=['absender']))
            app.bst_load_results()
            app.bst_results.selection_set(ids[2])
            app.bst_show()
            pfad = pfad_von(root, ids[2])
            vorher, meldungen = sha(pfad), []
            with patch.object(messagebox, 'askyesno', return_value=True), \
                    patch.object(messagebox, 'showinfo', lambda *a, **k: meldungen.append(a[1])), ablage_portabel():
                app.bst_accept_all()
            assert meldungen and 'Zurueckgehalten' in meldungen[-1], meldungen
            assert sha(pfad) == vorher and auftrag(root, ids[2])['status'] == 'ergebnis_bereit'
        finally:
            app.destroy()
    fx.ok('K22-W05', 'Oberflaeche: nach Sperre bleiben Eingabe und Auswahl erhalten, Zustand "blockiert", erneuter Versuch '
                     'angeboten; Sammeluebernahme verwendet den sichtbaren Entwurf; blosses Ansehen haelt Geschuetztes mit '
                     'Begruendung zurueck')


PK = {'path': ['Finanzen', 'Pensionskasse', '{entity}'], 'description': 'Vorsorge (Testkategorie)', 'entity': 'provider'}


def seitenbilder(pdf):
    import pymupdf
    with pymupdf.open(pdf) as d:
        return [hashlib.sha256(p.get_pixmap(dpi=50).samples).hexdigest() for p in d]


def vorsorge_aufbau(tmp, anzahl=7):
    """Testkategorie Finanzen/Pensionskasse/{Aussteller}; Dateien liegen richtig, das XMP nennt Arbeit/... ."""
    import pymupdf
    import Selbsttest_KI_Scan_V480 as fx
    import ki_scan_archive_v480 as arc
    import ki_scan_base_v480 as base
    import ki_scan_db_v480 as kdb
    root = neue_wurzel(tmp)
    cfg_pfad = root / 'Programm' / 'kategorien.json'
    cfg = json.loads(cfg_pfad.read_text(encoding='utf-8-sig'))
    cfg['routes']['pensionskasse'] = PK
    cfg_pfad.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding='utf-8')
    rels = []
    for i in range(1, anzahl + 1):
        rel = f'Finanzen/Pensionskasse/ASSEPRO/2026-02-0{i}_ASSEPRO_Vorsorgeausweis-{i}.pdf'
        pdf = fx.k15_pdf(root, rel, 'ASSEPRO', 'Vorsorgeausweis', f'Ausweis {i}', f'2026-02-0{i}', 'pensionskasse', 'ASSEPRO',
                         f'pk-{i}', text=f'Vorsorgeausweis Nummer {i}')
        with pymupdf.open(pdf) as d:
            d.set_xml_metadata(arc.xmp_with_updates(d.get_xml_metadata(), {
                'category': 'Arbeit', 'subcategory': 'Sonstiges', 'archivePath': 'Arbeit/ASSEPRO/Sonstiges',
                'archiveRoute': 'arbeit_sonst', 'manualFields': 'betreff'}))
            d.saveIncr()
        rels.append(rel)
    kdb.startup(root)
    arc.ArchiveIndex(root).refresh()
    return root, rels


def befunde(root):
    import ki_scan_base_v480 as base
    import ki_scan_bestand_v480 as best
    import ki_scan_categories_v480 as cats
    settings = base.load_settings(root)
    best.index_archive(root)
    r = best.consistency(root, cats.load_config(root, settings), settings)
    return {k: v for k, v in r['befunde'].items() if best.CODES[k][0] == 'fehler'}


def w07(base, fx):
    import ki_scan_archive_v480 as arc
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rels = vorsorge_aufbau(tmp)
        cfg = cats.load_config(root, base.load_settings(root))
        fertig = root / '01_Fertig'
        vorher = {r: (sha(fertig / r), seitenbilder(fertig / r)) for r in rels}
        liste = sorted(p.relative_to(root).as_posix() for p in fertig.rglob('*'))
        soll = befunde(root)
        assert soll.get('PFAD_ABWEICHEND') == 7 and soll.get('ORDNER_KATEGORIE_ABWEICHEND') == 7, soll
        assert arc.reconcile(root, cfg, {}, stable_seconds=0)['erstlauf']                          # Erstlauf: nur berichten
        assert {r: sha(fertig / r) for r in rels} == {r: v[0] for r, v in vorher.items()}
        keys = [k for k, e in arc.load_queue(root).items() if e['art'] == 'bericht_pfad_abweichend']
        assert len(keys) == 7, arc.load_queue(root)
        plan = arc.align_plan(root, rels, cfg)
        assert all(not i['ausgeschlossen'] and not i['unveraendert'] for i in plan), plan
        x = plan[0]['xmp']                                              # nur die abweichenden Schluessel
        assert x == {'category': 'Finanzen', 'subcategory': 'Pensionskasse', 'archivePath': 'Finanzen/Pensionskasse/ASSEPRO',
                     'archiveRoute': 'pensionskasse', 'archiveStatus': 'assigned'}, x

        arc.FAULT = 'dokument3'                                      # Fehler nach der dritten PDF
        try:
            try:
                arc.resolve_many(root, keys, 'nachfuehren', cfg, {}, items=plan)
                raise AssertionError('Fehlertest wirkte nicht')
            except RuntimeError:
                pass
        finally:
            arc.FAULT = ''
        assert {r: sha(fertig / r) for r in rels} == {r: v[0] for r, v in vorher.items()}, 'Gruppenrueckstellung'
        assert all(e['status'] == 'offen' for k, e in arc.load_queue(root).items() if k in keys)

        items, korr = arc.resolve_many(root, keys, 'nachfuehren', cfg, {})
        assert korr and sorted(p.relative_to(root).as_posix() for p in fertig.rglob('*')) == liste     # nichts verschoben
        for r in rels:
            with __import__('pymupdf').open(fertig / r) as d:
                xml = d.get_xml_metadata()
                x = arc.xmp_fields(xml)
                text = d[0].get_text()
            assert (x['category'], x['subcategory'], x['entity'], x['archivePath'], x['archiveRoute']) == \
                ('Finanzen', 'Pensionskasse', 'ASSEPRO', 'Finanzen/Pensionskasse/ASSEPRO', 'pensionskasse'), x
            assert x['provider'] == 'ASSEPRO' and x['originalSHA256'] == 'a' * 64 and x['sourcePartId'].startswith('pk-')
            assert set(x['manualFields'].split(',')) == {'betreff', 'kategorie'}, x['manualFields']
            assert fx.K15_FOREIGN in xml and 'Vorsorgeausweis Nummer' in text
            assert seitenbilder(fertig / r) == vorher[r][1]
            assert kdb.documents(root, False)[r]['sha'] == sha(fertig / r)
            assert kdb.documents(root, False)[r]['xmp']['archiveRoute'] == 'pensionskasse'
        assert set(rels) <= kdb.fulltext(root, 'Vorsorgeausweis')
        assert all(arc.load_queue(root)[k]['status'] == 'erledigt' for k in keys)
        nach = befunde(root)
        assert not nach.get('PFAD_ABWEICHEND') and not nach.get('ORDNER_KATEGORIE_ABWEICHEND'), nach
        assert sum(soll.values()) - sum(nach.values()) == 14, (soll, nach)
        n_journal = len(base.CorrectionJournal(root).entries())
        plan2 = arc.align_plan(root, rels, cfg)
        assert all(i['unveraendert'] for i in plan2) and arc.align_apply(root, plan2, cfg) == ([], None)
        r = arc.reconcile(root, cfg, {}, stable_seconds=0)
        assert not r['nachgefuehrt'] and not r['zur_pruefung'] and len(base.CorrectionJournal(root).entries()) == n_journal, r
        base.CorrectionJournal(root).undo(korr)                      # nach Neustart: Journal aus Dateien
        assert {r: sha(fertig / r) for r in rels} == {r: v[0] for r, v in vorher.items()}
        assert befunde(root) == soll
    fx.ok('K22-W07', 'Sieben Vorsorgedokumente: Ablageangaben aus dem Ordner (Route, Unterkategorie, Aussteller gemeinsam), '
                     '14 Befunde behoben, keine Datei verschoben, Seitenbilder/Aussteller/Herkunft/fremdes XMP erhalten, '
                     'Index und Volltext aktuell; Fehler nach der 3. PDF setzt alle zurueck; zweiter Lauf ohne Aenderung; '
                     'Gruppenruecknahme bytegenau')


def w08(base, fx):
    import pymupdf
    import ki_scan_archive_v480 as arc
    import ki_scan_categories_v480 as cats
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        cfg = cats.load_config(root, base.load_settings(root))
        fertig = root / '01_Fertig'
        a = fx.k15_pdf(root, 'Arbeit/Muster-AG/Sonstiges/2026-03-01_Muster-AG_Vertrag.pdf', 'Muster AG', 'Vertrag', 'Vertrag',
                       '2026-03-01', 'arbeit_sonst', 'Muster-AG', 'w8-a')
        b = fx.k15_pdf(root, 'Finanzen/Bank/Muster-AG/2026-03-02_Muster-AG_Auszug.pdf', 'Muster AG', 'Kontoauszug', 'Auszug',
                       '2026-03-02', 'bank', 'Muster-AG', 'w8-b')
        assert arc.reconcile(root, cfg, {}, stable_seconds=0)['erstlauf']
        ziel = fertig / 'Arbeit' / 'Muster-AG' / 'Vertraege' / a.name
        ziel.parent.mkdir(parents=True)
        a.rename(ziel)                                                     # spaetere eindeutige Verschiebung
        r = arc.reconcile(root, cfg, {}, stable_seconds=0)
        assert len(r['nachgefuehrt']) == 1 and not r['zur_pruefung'], r
        x = arc.xmp_fields(pymupdf.open(ziel).get_xml_metadata())
        assert (x['category'], x['subcategory'], x['entity'], x['archiveRoute']) == ('Arbeit', 'Vertraege', 'Muster-AG', 'arbeit_vertrag'), x
        shutil.copy2(b, fertig / 'Finanzen' / b.name)                      # Kopie -> Pruefung, nichts schreiben
        h = sha(fertig / 'Finanzen' / b.name)
        fremd = fertig / 'Irgendwo' / 'Neu' / b.name
        r = arc.reconcile(root, cfg, {}, stable_seconds=0)
        assert [art for art, _p in r['zur_pruefung']] == ['kopie'] and sha(fertig / 'Finanzen' / b.name) == h, r
        (fertig / 'Finanzen' / b.name).unlink()
        arc.reconcile(root, cfg, {}, stable_seconds=0)
        fremd.parent.mkdir(parents=True)
        b.rename(fremd)                                                    # unbekannter Ordner
        h = sha(fremd)
        r = arc.reconcile(root, cfg, {}, stable_seconds=0)
        assert [art for art, _p in r['zur_pruefung']] == ['unbekannter_ordner'] and sha(fremd) == h, r
        plan = arc.align_plan(root, ['Irgendwo/Neu/' + b.name], cfg)
        assert plan[0]['ausgeschlossen'] == 'ordner_unbekannt', plan
        falsch = fertig / 'Finanzen' / 'Bank' / 'Andere-Firma' / b.name    # Ordner eines anderen Ausstellers
        falsch.parent.mkdir(parents=True)
        fremd.rename(falsch)
        plan = arc.align_plan(root, ['Finanzen/Bank/Andere-Firma/' + b.name], cfg)
        assert plan[0]['ausgeschlossen'] == 'anderer_aussteller', plan
        assert arc.align_apply(root, plan, cfg) == ([], None) and sha(falsch) == h
    fx.ok('K22-W08', 'Explorer: Erstlauf berichtet nur; eindeutige Verschiebung wird mit Unterkategorie aus der Vorlage '
                     'nachgefuehrt; Kopie, unbekannter Ordner und Ordner eines anderen Ausstellers bleiben unveraendert zur '
                     'Pruefung')


def w09(base, fx):
    import pymupdf
    import ki_scan_actions_v480 as actions
    import ki_scan_archive_v480 as arc
    import ki_scan_db_v480 as kdb
    import ki_scan_ids_v480 as ids

    def ohne_id(root, rel, text, extra=None):
        p = pdf_mit_xmp(root, rel, [text], extra)
        with pymupdf.open(p) as d:
            d.set_xml_metadata(arc.xmp_with_updates(d.get_xml_metadata(), {'documentId': None, **(extra or {})}))
            d.saveIncr()
        return p

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        datum = {'documentdate': '2026-01-01', 'documentDatePrecision': 'day', 'subject': 'Brief'}
        fehlend = [ohne_id(root, f'Finanzen/alt-{i}.pdf', f'Altdokument {i}', datum) for i in range(3)]
        ohne_id(root, 'Finanzen/leer-id.pdf', 'leerer Schluessel', {'documentId': ''})        # F28: leer = fehlt
        ersatz = ohne_id(root, 'Finanzen/ersatz.pdf', 'mit Teilkennung', {'sourcePartId': 'teil-1'})
        eigen = pdf_mit_xmp(root, 'Finanzen/eigen.pdf', ['mit eigener ID'])
        d1 = pdf_mit_xmp(root, 'Finanzen/dopp-1.pdf', ['doppelte ID eins'], {'documentId': 'gleich'})
        d2 = pdf_mit_xmp(root, 'Finanzen/dopp-2.pdf', ['doppelte ID zwei'], {'documentId': 'gleich'})
        k1 = ohne_id(root, 'Finanzen/kopie-1.pdf', 'gleicher Inhalt')
        shutil.copy2(k1, k1.with_name('kopie-2.pdf'))
        signiert = ohne_id(root, 'Finanzen/signiert.pdf', 'signiert')
        kdb.startup(root)
        arc.ArchiveIndex(root).refresh()
        echt = arc.write_check
        with patch.object(arc, 'write_check', lambda p: 'signiert' if Path(p).name == 'signiert.pdf' else echt(p)):
            alle = sorted((root / '01_Fertig').rglob('*.pdf'))
            h0 = {p: sha(p) for p in alle}
            inv = ids.inventory(root)
            assert inv['gesamt'] == len(alle) == sum(inv['anzahl'].values()), inv['anzahl']
            assert inv['anzahl'] == {'eindeutig': 1, 'ersatz': 1, 'fehlt': 4, 'doppelt': 2, 'ausgenommen': 3}, inv['anzahl']
            assert {r['grund'] for r in inv['dokumente'] if r['gruppe'] == 'ausgenommen'} == {'gleicher_inhalt', 'signiert'}
            plan = ids.plan(root, inv)
            assert len(plan) == 4 and len({i['neu_id'] for i in plan}) == 4
            assert {p: sha(p) for p in alle} == h0, 'Inventar und Vorschau schreiben nie'
            actions.FAULT = 'id_dokument'
            try:
                try:
                    ids.apply(root, plan)
                    raise AssertionError('Fehlertest wirkte nicht')
                except RuntimeError:
                    pass
            finally:
                actions.FAULT = ''
            assert {p: sha(p) for p in alle} == h0
            n, korr = ids.apply(root, plan)
            assert n == 4 and {p for p in alle if sha(p) != h0[p]} == {*fehlend, root / '01_Fertig' / 'Finanzen' / 'leer-id.pdf'}
            for i in plan:
                p = root / '01_Fertig' / i['rel']
                x = arc.xmp_fields(pymupdf.open(p).get_xml_metadata())
                assert x['documentId'] == i['neu_id'] and len(i['neu_id']) == 36 and 'manualCorrection' not in x
                assert kdb.documents(root, False)[i['rel']]['id'] == i['neu_id']
            inv2 = ids.inventory(root)
            assert inv2['anzahl']['fehlt'] == 0 and ids.plan(root, inv2) == [] and ids.apply(root, []) == (0, None)
            h1 = {p: sha(p) for p in alle}
            try:
                ids.apply(root, plan)                                   # veralteter Plan: nichts
                raise AssertionError('veralteter Plan ausgefuehrt')
            except arc.PlanOutdated:
                pass
            assert {p: sha(p) for p in alle} == h1
            # Umbenennen behaelt die ID
            with ablage_portabel():
                neu, _c = actions.apply_rename(root, fehlend[0], '2026-01-01_Muster-AG_Umbenannt')
            x = arc.xmp_fields(pymupdf.open(neu).get_xml_metadata())
            assert x['documentId'] == next(i['neu_id'] for i in plan if i['rel'] == 'Finanzen/alt-0.pdf')
            base.CorrectionJournal(root).undo(_c)
            base.CorrectionJournal(root).undo(korr)
            assert {p: sha(p) for p in alle} == h0
            assert ids.inventory(root)['anzahl'] == inv['anzahl']
    fx.ok('K22-W09', 'Dokument-IDs: Inventar bilanziert jedes Dokument genau einmal (eigene, Ersatz-, fehlende, doppelte, '
                     'ausgenommene); nur fehlende erhalten nach Vorschau eine UUIDv4; Signatur, Kopien und Doppelte bleiben; '
                     'leerer Schluessel gilt als fehlend; Abbruch setzt zurueck; zweiter Lauf 0; Ruecknahme bytegenau')


def w12(base, fx):
    import pymupdf
    import ki_scan_actions_v480 as actions
    import ki_scan_archive_v480 as arc
    import ki_scan_bestand_v480 as best
    import ki_scan_ids_v480 as ids

    def offen(root):
        return befunde(root).get('DATUM_FEHLT', 0)

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        settings = base.load_settings(root)
        pdf = pdf_mit_xmp(root, 'Arbeit/Muster-AG/Sonstiges/0000-00-00_Muster-AG_Zugangsdaten.pdf', ['Zugang ohne Datum'],
                          {'documentdate': '0000-00-00', 'documentDatePrecision': 'unknown', 'documentDateStatus': 'DATE_PENDING',
                           'subject': 'Zugangsdaten', 'fileNameProvider': 'Muster-AG', 'fileNameSubject': 'Zugangsdaten'})
        verlauf = [offen(root)]
        assert verlauf == [1]
        actions.set_date(root, pdf, '', settings, unknown_confirmed=True)
        verlauf = [offen(root)]                                                  # bestaetigt unbekannt
        with ablage_portabel():
            neu, _c = actions.apply_rename(root, pdf, '0000-00-00_Muster-AG_Umbenannt')
        verlauf.append(offen(root))                                              # umbenannt
        arc.ArchiveIndex(root).refresh(full=True)
        verlauf.append(offen(root))                                              # Index neu aufgebaut
        assert befunde(root) is not None and actions.supplement_list(root) == []
        liste = actions.supplement_list(root, include_unknown=True)
        assert [e['grund'] for e in liste] == ['BEWUSST_UNBEKANNT'], liste
        assert 'datum' in best.protected_fields(arc.xmp_fields(pymupdf.open(neu).get_xml_metadata()))
        actions.revoke_unknown(root, neu)
        verlauf.append(offen(root))                                              # widerrufen
        with ablage_portabel():
            dest, _c = actions.set_date(root, neu, '2025-02-03', settings)
        verlauf.append(offen(root))                                              # Datum gesetzt
        assert verlauf == [0, 0, 0, 1, 0], verlauf

    # Aeltere Entscheidung nur im Register (Stand bis K21), Dokument ohne IDs, danach umbenannt
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        pdf = pdf_mit_xmp(root, 'Finanzen/0000-00-00_Muster-AG_Schreiben.pdf', ['ohne Datum'],
                          {'documentId': '', 'documentdate': '0000-00-00', 'documentDatePrecision': 'unknown', 'subject': 'x',
                           'documentDateStatus': 'DATE_PENDING', 'fileNameProvider': 'Muster-AG', 'fileNameSubject': 'Schreiben'})
        base.atomic_json(root / 'Programm' / base.SUPPLEMENT_FILE,
                         {'eintraege': {}, 'bewusst_unbekannt': {pdf.name: '2026-12-22T18:00:00+01:00'}})
        assert offen(root) == 0
        with ablage_portabel():
            neu, _c = actions.apply_rename(root, pdf, '0000-00-00_Muster-AG_Neuer-Name')
        assert offen(root) == 0, 'fruehere Schluessel'
        ids.apply(root, ids.plan(root))
        assert offen(root) == 0, 'nach ID-Ergaenzung'
        actions.revoke_unknown(root, neu)
        assert offen(root) == 1
    fx.ok('K22-W12', 'Datum bewusst unbekannt: nach Bestaetigen, Umbenennen, Neuaufbau des Index, Widerruf und Datum setzen '
                     'offene Befunde 0,0,0,1,0; aeltere Registerentscheidung bleibt ueber Umbenennen und ID-Ergaenzung wirksam')


def w21(base, fx):
    import pymupdf
    import ki_scan_archive_v480 as arc
    import ki_scan_actions_v480 as actions

    def abbild(root):
        return {p.relative_to(root).as_posix(): sha(p) for p in (root / '01_Fertig').rglob('*.pdf')}

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        pdfs = [pdf_mit_xmp(root, f'Finanzen/2026-01-0{n}_Muster-AG_Schreiben-{n}.pdf', [f'Schreiben {n}'],
                            {'documentdate': f'2026-01-0{n}T00:00:00', 'documentDatePrecision': 'day', 'subject': f'Schreiben {n}',
                             'fileNameProvider': 'Muster-AG', 'fileNameSubject': f'Schreiben-{n}'}) for n in (1, 2, 3)]
        base.atomic_json(root / 'Programm' / base.SUPPLEMENT_FILE, {'eintraege': {}, 'bewusst_unbekannt': {}})
        arc.ArchiveIndex(root).refresh()
        vorher = abbild(root)
        wahl = [(p, f'2026-02-0{n}_Muster-AG_Neu-{n}') for n, p in enumerate(pdfs, 1)]
        nutzung = shutil.disk_usage
        with patch.object(base.shutil, 'disk_usage', lambda p: nutzung(p)._replace(free=1000)):
            try:
                with ablage_portabel():
                    actions.apply_renames(root, wahl)
                raise AssertionError('Platzmangel nicht erkannt')
            except base.SpeicherplatzMangel:
                pass
        assert abbild(root) == vorher
        kopie, zaehler = shutil.copy2, []

        def kaputt(src, dst, *a, **kw):
            kopie(src, dst, *a, **kw)
            zaehler.append(src)
            if len(zaehler) == 3:          # dritte Sicherungskopie weicht ab
                with open(dst, 'ab') as f:
                    f.write(b'x')
        with patch.object(base.shutil, 'copy2', kaputt):
            try:
                with ablage_portabel():
                    actions.apply_renames(root, wahl)
                raise AssertionError('Hashfehler nicht erkannt')
            except RuntimeError as exc:
                assert 'Sicherung' in str(exc)
        assert abbild(root) == vorher, 'bei abweichendem Sicherungshash null Aenderungen'
        assert not [e for e in base.CorrectionJournal(root).entries() if e['status'] == 'abgeschlossen']
        with ablage_portabel():
            anzahl, ids = actions.apply_renames(root, wahl)
        assert anzahl == 3 and len(ids) == 1
        entry = base.CorrectionJournal(root).get(ids[0])
        manifest = base.read_json(Path(entry['manifest']))
        assert manifest['gruppe'] == ids[0] and sorted(d['sha256'] for d in manifest['dateien']) == sorted(vorher.values())
        assert all(sha(Path(entry['manifest']).parent / d['sicherung']) == d['sha256'] for d in manifest['dateien'])
        assert [r['pfad'] for r in manifest['register']] == ['Programm/kategorien.json', 'Programm/' + base.SUPPLEMENT_FILE]
        assert manifest['datenbank'] and (Path(entry['manifest']).parent / manifest['datenbank']).is_file()
        base.CorrectionJournal(root).undo(ids[0])
        assert abbild(root) == vorher, 'Gruppenruecknahme'
    fx.ok('K22-W21', 'Sammelaenderung: Platzmangel und abweichender Sicherungshash -> null Aenderungen; sonst verifizierte '
                     'Sicherung aller Dateien, Register und Datenbank mit Manifest und Gruppen-ID, gemeinsam ruecknehmbar')


@contextlib.contextmanager
def ki_server():
    """Nachgebildeter lokaler KI-Dienst (eigener Port): Verhalten ueber zustand['modus']."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    zustand = {'modus': 'ok', 'anfragen': 0, 'dauer': 3.0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def antwort(self, code, daten):
            body = json.dumps(daten).encode()
            try:
                self.send_response(code)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        def do_GET(self):
            self.antwort(200, {'models': []})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if not data.get('prompt'):
                return self.antwort(200, {})
            zustand['anfragen'] += 1
            if zustand['modus'] == 'langsam':
                time.sleep(zustand['dauer'])
            if zustand['modus'] == 'fehler':
                return self.antwort(500, {'error': 'intern'})
            self.antwort(200, {'done_reason': 'stop', 'response': '{"verdict":"confirmed"}'})
    server = ThreadingHTTPServer(('127.0.0.1', 0), H)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}', zustand
    finally:
        server.shutdown()
        server.server_close()


def w23(base, fx):
    import ki_scan_model_v480 as model
    import ki_scan_v480 as scan
    import Selbsttest_KI_Scan_V480 as st
    schema = {'type': 'object', 'properties': {'verdict': {'type': 'string'}}, 'required': ['verdict']}

    def neues_modell(url, **kw):
        stoerungen = []
        m = model.Model(None, 'cache', on_call=stoerungen.append, **kw)
        m.URL = url
        return m, stoerungen

    def ruf(m):
        m.begin_document()
        return m(model.SMALL, 'Phase GEGENPRUEFUNG. x', '{"source":{}}', schema)

    def angehalten(m):
        try:
            try:
                ruf(m)
            except Exception as exc:   # darf nicht als fachlicher Fehler eines Dokuments enden
                raise AssertionError(f'als Dokumentfehler behandelbar: {type(exc).__name__}')
        except model.ModelUnavailable as exc:
            return exc.grund
        raise AssertionError('nicht angehalten')

    with ki_server() as (url, z):
        m, stoer = neues_modell(url, frist=10, wiederholungen=1)
        assert ruf(m) == {'verdict': 'confirmed'}
        z.update(modus='langsam', dauer=2.0)
        assert ruf(m) == {'verdict': 'confirmed'}, 'langsam, aber innerhalb der Frist'
        m, stoer = neues_modell(url, frist=1, wiederholungen=1)
        z['anfragen'] = 0
        assert angehalten(m) == 'frist'
        assert z['anfragen'] == 2 and [s['versuch'] for s in stoer if s['zweck'] == 'stoerung'] == [1, 2], (z, stoer)
        abbruch = []
        m, stoer = neues_modell(url, frist=60, wiederholungen=2, abbruch=lambda: bool(abbruch))
        z['dauer'] = 8.0
        threading.Timer(0.6, abbruch.append, args=(1,)).start()
        t = time.monotonic()
        assert angehalten(m) == 'abgebrochen' and time.monotonic() - t < 4
        z['modus'] = 'fehler'
        m, stoer = neues_modell(url, frist=10)
        try:
            ruf(m)
        except OSError:   # Dienst antwortet mit Fehler: wie bisher je Dokument behandelt
            pass
    m, stoer = neues_modell(url, frist=5, wiederholungen=1)   # Dienst beendet
    assert angehalten(m) == 'nicht_erreichbar'

    class Weg(st.FakeModel):
        def __call__(self, *a, **kw):
            raise model.ModelUnavailable('nicht_erreichbar')

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        (root / '00_Eingang').mkdir()
        src = root / '00_Eingang' / 'stapel.pdf'
        import pymupdf
        with pymupdf.open() as vorlage, pymupdf.open() as d:
            v = vorlage.new_page()
            for i, zeile in enumerate(['Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026',
                                       'Monatsrechnung November 2026', 'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung']):
                v.insert_text((60, 80 + 22 * i), zeile, fontsize=13)
            seite = d.new_page()
            seite.insert_image(seite.rect, stream=v.get_pixmap(dpi=200).tobytes('png'))
            d.save(src)
        inhalt = sha(src)
        with ablage_portabel():
            try:
                scan.process(src, root, Weg())
                raise AssertionError('Verarbeitung haette anhalten muessen')
            except model.ModelUnavailable:
                pass
            assert src.is_file() and sha(src) == inhalt, 'Scan bleibt im Eingang'
            assert not list((root / '01_Fertig').rglob('*.pdf')) and not list((root / '02_Pruefen').glob('*.pdf'))
            offen = base.open_batches(root)
            assert len(offen) == 1
            assert scan.process(None, root, st.FakeModel(), resume_journal=offen[0])
        fertig = list((root / '01_Fertig').rglob('*.pdf')) + list((root / '02_Pruefen').glob('*.pdf'))
        assert len(fertig) == 1 and not src.exists() and not base.open_batches(root), fertig
    # Archiv-Neuanalyse: Auftrag bleibt wartend (nicht 'fehlgeschlagen')
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        import ki_scan_bestand_v480 as best
        import ki_scan_db_v480 as kdb
        import ki_scan_archive_v480 as arc
        root = neue_wurzel(tmp)
        rel = 'Finanzen/2026-01-01_Muster-AG_Brief.pdf'
        pdf_mit_xmp(root, rel, ['Mustertel AG Monatsrechnung November 2026'],
                    {'documentdate': '2026-01-01T00:00:00', 'subject': 'Brief', 'fileNameProvider': 'Muster-AG',
                     'fileNameSubject': 'Brief'})
        kdb.startup(root)
        arc.ArchiveIndex(root).refresh()
        _gruppe, (rid,) = best.request(root, [rel])
        try:
            scan.reanalyse_pending(root, Weg(), limit=1)
            raise AssertionError('Neuanalyse haette anhalten muessen')
        except model.ModelUnavailable:
            pass
        rec = auftrag(root, rid)
        assert rec['status'] == 'angefordert' and 'laeuft_seit' not in rec, rec
    fx.ok('K22-W23', 'Lokale KI langsam, haengend, abgebrochen, nicht erreichbar: konfigurierbare Frist, begrenzte Wiederholungen; '
                     'Stapel bleibt mit Eingang erhalten und wird einmal abgeschlossen; Neuanalyse bleibt wartend')


def bestand_mit_index(tmp, n=3):
    import ki_scan_archive_v480 as arc
    import ki_scan_base_v480 as base
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    root = neue_wurzel(tmp)
    rels = []
    for i in range(1, n + 1):
        rel = f'Finanzen/2026-01-0{i}_Muster-AG_Schreiben-{i}.pdf'
        pdf_mit_xmp(root, rel, [f'Schreiben Nummer {i}' + ' x' * i * 40],
                    {'documentdate': f'2026-01-0{i}T00:00:00', 'documentDatePrecision': 'day', 'subject': f'Schreiben {i}',
                     'fileNameProvider': 'Muster-AG', 'fileNameSubject': f'Schreiben-{i}'})
        rels.append(rel)
    kdb.startup(root)
    arc.ArchiveIndex(root).refresh()
    arc.reconcile(root, cats.load_config(root, base.load_settings(root)), base.load_settings(root), stable_seconds=0)
    return root, rels


def w20(base, fx):
    import ki_scan_archive_v480 as arc
    import ki_scan_betrieb_v480 as betrieb
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb

    def muss_ablehnen(fn):
        try:
            fn()
        except base.StorageUnavailable:
            return
        raise AssertionError('leeres/fehlendes Archiv wurde uebernommen')

    def codes(root):
        pr = betrieb.startpruefung(root)
        return pr['blockiert'], sorted(b['code'] for b in pr['befunde'])

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rels = bestand_mit_index(tmp)
        assert codes(root) == (False, [])
        cfg, settings = cats.load_config(root, base.load_settings(root)), base.load_settings(root)
        stamps, snapshot = kdb.document_stamps(root), kdb.load_bestand(root)
        fertig = root / '01_Fertig'

        def unveraendert():
            muss_ablehnen(lambda: arc.ArchiveIndex(root).refresh())
            muss_ablehnen(lambda: arc.ArchiveIndex(root).refresh(full=True))
            muss_ablehnen(lambda: arc.reconcile(root, cfg, settings, stable_seconds=0))
            assert kdb.document_stamps(root) == stamps and kdb.load_bestand(root) == snapshot
            assert not arc.load_queue(root)
        fertig.rename(root / '_weg')                       # Laufwerk/Ordner nicht erreichbar
        assert codes(root) == (True, ['ARCHIV_FEHLT'])
        unveraendert()
        fertig.mkdir()                                     # leerer Einhaengepunkt
        assert codes(root) == (True, ['ARCHIV_LEER'])
        unveraendert()
        fertig.rmdir()
        (root / '_weg').rename(fertig)

        def gesperrt(wurzel, onerror=None, **kw):
            onerror(PermissionError(13, 'gesperrt'))
            return iter(())
        with patch.object(base.os, 'walk', gesperrt):
            muss_ablehnen(lambda: arc.ArchiveIndex(root).refresh())
        assert kdb.document_stamps(root) == stamps
        vorher = len(kdb.backups(root))
        arc.ArchiveIndex(root).refresh(full=True)
        assert len(kdb.backups(root)) == vorher + 1 and 'vor-indexaufbau' in kdb.backups(root)[0][0].name
        assert codes(root) == (False, [])
        for f in (root / 'Programm').glob('ki_scan_v480.sqlite*'):
            f.write_bytes(b'kaputt' * 100)
        blockiert, c = codes(root)
        assert blockiert and c == ['DATENBANK'], c
    fx.ok('K22-W20', 'Fehlender, leerer oder nicht lesbarer Archivordner: Start blockiert, Index und Abgleichbestand unveraendert; '
                     'Sicherung vor Indexneuaufbau; defekte Datenbank wird beim Start erkannt')


def w22(base, fx):
    import ki_scan_archive_v480 as arc
    import ki_scan_betrieb_v480 as betrieb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, (a, b, c) = bestand_mit_index(tmp)
        fertig = root / '01_Fertig'
        eigene = Path(tmp) / 'eigene-sicherung'
        eigene.mkdir()
        inhalt = {r: sha(fertig / r) for r in (a, b, c)}
        (fertig / 'Wohnen').mkdir(exist_ok=True)
        os.replace(fertig / a, fertig / 'Wohnen' / Path(a).name)                    # extern verschoben
        kopie = (fertig / b).read_bytes()
        (fertig / b).unlink()                                                      # extern geloescht
        pdf_mit_xmp(root, c, ['neuere Fremdfassung mit anderem Inhalt'], {'subject': 'fremd'})   # extern ersetzt
        fremd = sha(fertig / c)

        def pruefen():
            x = betrieb.bestandsabweichungen(root)
            assert [(e['rel'], e['nach']) for e in x['verschoben']] == [(a, 'Wohnen/' + Path(a).name)], x
            assert [e['rel'] for e in x['fehlt']] == [b], x
            return x
        x = pruefen()
        assert [e['rel'] for e in x['veraendert']] == [c]
        pr = betrieb.startpruefung(root)
        assert not pr['blockiert'] and sorted(z['code'] for z in pr['befunde']) == ['DATEIEN_FEHLEN', 'FREMD_GEAENDERT'], pr
        arc.ArchiveIndex(root).refresh()          # Index folgt dem Ordner; der Vermerk bleibt
        pruefen()

        def abgelehnt(fn, wort):
            try:
                fn()
            except betrieb.BetriebError as exc:
                assert wort in str(exc), exc
                return
            raise AssertionError('nicht abgelehnt: ' + wort)
        abgelehnt(lambda: betrieb.wiederherstellen_vorschau(root, b), 'Keine Sicherung')
        abgelehnt(lambda: betrieb.wiederherstellen_vorschau(root, a), 'verschoben')
        abgelehnt(lambda: betrieb.wiederherstellen_vorschau(root, c), 'fehlt nicht')
        (eigene / 'alt.pdf').write_bytes(kopie)
        pv = betrieb.wiederherstellen_vorschau(root, b, eigene)
        (fertig / b).write_bytes(b'inzwischen fremd')
        try:
            betrieb.wiederherstellen(root, pv)
            raise AssertionError('Fremddatei ueberschrieben')
        except arc.PlanOutdated:
            pass
        assert (fertig / b).read_bytes() == b'inzwischen fremd'
        (fertig / b).unlink()
        corr = betrieb.wiederherstellen(root, pv)
        assert sha(fertig / b) == inhalt[b] and sha(fertig / c) == fremd and not (fertig / a).exists()
        assert betrieb.bestandsabweichungen(root)['fehlt'] == []
        base.CorrectionJournal(root).undo(corr)
        assert not (fertig / b).exists()
    fx.ok('K22-W22', 'Extern verschoben/geloescht/ersetzt wird beim Start erkannt; Wiederherstellung nur aus inhaltsgleicher '
                     'Sicherung mit Vorschau, ruecknehmbar; Verschobenes nicht dupliziert, Fremdfassung nie ueberschrieben')


def w11(base, fx):
    import ki_scan_archive_v480 as arc
    import ki_scan_betrieb_v480 as betrieb
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rels = bestand_mit_index(tmp)
        kdb.kv_set(root, 'regeln', 'r-test', {'route': 'x', 'status': 'aktiv'})
        kdb.kv_set(root, 'geprueft', 'g-test', {'code': 'PFAD_ABWEICHT'})
        (root / 'Programm' / 'schreiben.lock').write_bytes(b'0')
        try:
            betrieb.vollsicherung(root, root / 'Sicherungen')
            raise AssertionError('Sicherung innerhalb der Installation')
        except betrieb.BetriebError:
            pass
        leser = kdb.connect(root)                       # Leser haelt die Datenbank offen, WAL nicht zurueckgeschrieben
        offen = leser.__enter__()
        offen.execute('BEGIN')
        offen.execute('SELECT count(*) FROM kv').fetchone()
        kdb.kv_set(root, 'regeln', 'r-spaet', {'route': 'y'})
        ziel = betrieb.vollsicherung(root, Path(tmp) / 'sicherungen')
        leser.__exit__(None, None, None)
        abbild = {p.relative_to(root).as_posix(): sha(p) for p in (root / '01_Fertig').rglob('*.pdf')}
        # danach kommt ein neuer Testscan dazu
        neu = pdf_mit_xmp(root, 'Finanzen/2026-02-01_Muster-AG_Neu.pdf', ['neu nach der Sicherung'], {'subject': 'neu'})
        arc.ArchiveIndex(root).refresh()
        bericht = betrieb.rueckstellprobe(ziel, Path(tmp) / 'probe')
        assert bericht['ok'] and bericht['suchprobe'] is True and bericht['dokumente_archiv'] == 3 == bericht['dokumente_index'], bericht
        probe = Path(tmp) / 'probe' / 'KI-Scan'
        assert kdb.kv_get(probe, 'regeln', 'r-spaet') == {'route': 'y'} and kdb.kv_get(probe, 'geprueft', 'g-test')
        assert {p.relative_to(probe).as_posix(): sha(p) for p in (probe / '01_Fertig').rglob('*.pdf')} == abbild
        assert neu.is_file() and len(list((root / '01_Fertig').rglob('*.pdf'))) == 4, 'Bestand unveraendert'
        # beschaedigte Sicherung wird erkannt
        f = next(ziel.rglob('*.pdf'))
        f.write_bytes(f.read_bytes() + b'x')
        assert not betrieb.rueckstellprobe(ziel, Path(tmp) / 'probe2')['ok']
        # Indexneuaufbau verliert keine Benutzerentscheidungen
        arc.ArchiveIndex(root).refresh(full=True)
        assert kdb.kv_get(root, 'regeln', 'r-test') and kdb.kv_get(root, 'geprueft', 'g-test')
    fx.ok('K22-W11', 'Vollsicherung bei offener Datenbank (WAL), Rueckstellprobe in separatem Ordner mit Integritaet, '
                     'Fremdschluesseln, Volltextsuche und Hashes; spaetere Scans bleiben; Neuaufbau behaelt Entscheidungen')


# Auslieferungsstand der Basisdateien (seit V4.7.3 unveraendert; der Installer bricht bei Abweichung ab)
BASIS = {'archive_v4.py': 'f332c554a136275d', 'ki_scan_v45.py': '795642bfe821fa15', 'ki_scan_v46.py': 'e2ef84aec57edfff',
         'ki_scan_v473.py': '8e6cf5f7f44ce1a2', 'ki_scan_core_v473.py': '4cbaa2d406e8ccdb',
         'ki_scan_progress_v473.py': '53cb31d681f3bd20', 'ki_scan_names_v472.py': '846484540159c9de',
         'ki_scan_date_v46.py': 'f81b79d0768e3308', 'ki_scan_final_v46.py': 'fb23ad542708acea',
         'ki_scan_identity_v46_r26.py': '6aea75121158e53f', 'ki_scan_ocr_repair_v46.py': 'baa00b7b7dffe9b8',
         'ki_scan_ocr_v46.py': 'cce9262d1f885397', 'ki_scan_quality_v46_r24.py': 'd72e8643490047c5',
         'ki_scan_review_v46.py': 'f772e84e2a228a28', 'ki_scan_text_v46.py': 'fcfe9204b0d970dc',
         'ki_scan_scoring_v473.py': 'fa9da8c36f0fca20'}


def basisdateien(base, fx):
    abweichend = []
    for name, erwartet in BASIS.items():
        if (HIER / name).is_file():
            text = (HIER / name).read_bytes().decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
            if hashlib.sha256(text.encode('utf-8')).hexdigest()[:16] != erwartet:
                abweichend.append(name)
    assert not abweichend, ('Basisdateien veraendert - Upgrade wuerde abbrechen', abweichend)
    fx.ok('K22-W10-BASIS', f'{len(BASIS)} Basisdateien entsprechen dem Auslieferungsstand (Upgrade von jeder V4.8.0 moeglich)')


SPITAL = """Kantonsspital Beispielstadt
Klinik fuer Innere Medizin
Brauerstrasse 15
8400 Winterthur

Muster Versicherung AG
Leistungsabteilung
Postfach
8022 Zuerich

Beispielstadt, 3. Februar 2025

Austrittsbericht zur Konsultation
Konsultation, 28.01.2025
Patient: Hans Beispiel, geb. 01.05.1970

Sehr geehrte Damen und Herren
Wir berichten ueber die Konsultation und den Befund.

Freundliche Gruesse
Dr. med. A. Arzt
Kantonsspital Beispielstadt
"""

BANK = """Beispielbank AG - Hauptstrasse 1 - 8000 Zuerich

Herr
Alexander Muster
Gartenweg 4
8400 Winterthur

Ihre Zugangsdaten und Anleitung

Guten Tag Herr Muster
So richten Sie Ihren Zugang ein. Bei Fragen hilft Ihnen unser Zugangsteam.

Freundliche Gruesse
Beispielbank Zugangsteam
"""


def rollen_modell(falsch, richtig, art, betreff, route, korrigiert=True):
    """Modellersatz: nennt zuerst den falschen Aussteller; nach dem Einwand den richtigen (falls korrigiert)."""
    aufrufe = []

    def call(model, system, payload, schema):
        data = json.loads(payload)
        src = data.get('source', data) if isinstance(data, dict) else {}
        key = next(iter(src)) if isinstance(src, dict) and src else ''
        props = schema['properties']
        aufrufe.append((model, sorted(props)))
        if 'sender_ref' in props:
            name = richtig if (korrigiert and 'verworfen' in system) or falsch is None else falsch
            return {'absender': name, 'sender_ref': key, 'dokumentart': art, 'betreff': betreff, 'subject_ref': key}
        if 'issuer' in props:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'verdict' in props:
            return {'verdict': 'confirmed'}
        if 'selection' in props:
            opts = data.get('options') or []
            o = next((x for x in opts if x['precision'] == 'day'), None)
            return {'selection': o['id'] if o else '', 'role': 'issue' if o else 'uncertain'}
        if 'route' in props:
            return {'route': route, 'entity': None}
        return {k: '' for k in props}
    call.aufrufe = aufrufe
    return call


def w13_rollen(base, fx):
    """K22-08 (Fall A und B): Aussteller nicht aus Adressfeld/Kontaktstelle; Ereignisdatum ist nicht Ausstellungsdatum."""
    import ki_scan_v480 as scan
    import ki_scan_names_v472 as names
    import ki_scan_base_v480 as kbase
    import ki_scan_rollen_v480 as rollen
    assert rollen.aussteller_konflikt([SPITAL], 'Muster Versicherung AG')['grund'] == 'NUR_EMPFAENGER'
    assert rollen.aussteller_konflikt([SPITAL], 'Kantonsspital Beispielstadt') is None
    assert rollen.aussteller_konflikt([BANK], 'Beispielbank Zugangsteam')['grund'] == 'KONTAKTSTELLE'
    assert rollen.aussteller_konflikt([BANK], 'Alexander Muster')['grund'] == 'NUR_EMPFAENGER'
    assert rollen.aussteller_konflikt([BANK], 'Beispielbank AG') is None

    def lauf(tmp, text, modell):
        root = neue_wurzel(tmp)
        config = scan.runtime_config(root, kbase.load_settings(root))
        settings = kbase.load_settings(root)
        registry = names.Registry.load(root / 'Programm' / scan.NAMES_FILE)
        item = {'n': 1, 'pages': [text], 'report': [{'status': 'OK'}], 'sha256': 'a' * 64, 'ocr_conflicts': [], 'best': ''}
        scan.analyse_items([item], config, modell, registry, settings, lambda it: (lambda **k: None))
        return root, config, settings, item['row']

    # Fall A: Modell nennt zuerst die Versicherung (Empfaenger), nach dem Einwand das Spital
    with tempfile.TemporaryDirectory() as tmp:
        m = rollen_modell('Muster Versicherung AG', 'Kantonsspital Beispielstadt', 'Arztbericht', 'Arztbericht Konsultation',
                          'gesund_bericht')
        root, config, settings, row = lauf(tmp, SPITAL, m)
        idx = row['index']
        assert row['status'] == 'IDENTITY_VALID', (row['status'], row.get('reason'))
        assert idx['absender'].startswith('Kantonsspital') and idx['datum'] == '2025-02-03', (idx['absender'], idx['datum'])
        folder, stem, _ = scan.destination(root, row, config, settings)
        assert row.get('classified', {}).get('route') == 'gesund_bericht', (row.get('classified'), row.get('freigabe'), row.get('kategorie_entscheidungen'))
        rel = folder.relative_to(root / '01_Fertig').as_posix()
        assert rel.startswith('Gesundheit/Berichte/Kantonsspital'), rel
        assert stem.startswith('2025-02-03_'), stem
    # Fall A, Modell bleibt beim Empfaenger: keine automatische Ablage, konkrete Fundstellen
    with tempfile.TemporaryDirectory() as tmp:
        m = rollen_modell('Muster Versicherung AG', 'Kantonsspital Beispielstadt', 'Arztbericht', 'Arztbericht Konsultation',
                          'gesund_bericht', korrigiert=False)
        _, _, _, row = lauf(tmp, SPITAL, m)
        assert row['status'] == 'REVIEW_ROLLE', (row['status'], row.get('reason'))
        assert 'Adressfeld' in row['reason'] and 'Kantonsspital' in row['reason'] and row['rollen_konflikt']['belege'], row['reason']
        assert {a[0] for a in m.aufrufe} == {scan.SMALL, scan.LARGE}, 'auch das 27b prueft erneut'
    # Fall B: undatiertes Bankschreiben, Team ist Kontaktstelle
    with tempfile.TemporaryDirectory() as tmp:
        m = rollen_modell('Beispielbank Zugangsteam', 'Beispielbank AG', 'Zugangsdaten und Anleitung',
                          'Zugangsdaten und Anleitung', 'arbeit_sonst')
        root, config, settings, row = lauf(tmp, BANK, m)
        idx = row['index']
        assert row['status'] == 'IDENTITY_VALID_DATE_PENDING' and idx['datum'] == '0000-00-00', (row['status'], idx['datum'])
        assert idx['absender'].startswith('Beispielbank') and 'team' not in idx['absender'].lower(), idx['absender']
        folder, stem, _ = scan.destination(root, row, config, settings)
        rel = folder.relative_to(root / '01_Fertig').as_posix()
        assert rel.startswith('Arbeit/Beispielbank') and rel.endswith('/Sonstiges'), rel
    fx.ok('K22-W13-ROLLEN', 'Spital- und Bankschreiben: Empfaenger/Kontaktstelle nicht als Aussteller (ein zweiter Versuch, sonst '
                            'Pruefung mit Fundstellen); Konsultation/Geburt nicht als Ausstellungsdatum; undatiert bleibt offen')


def w14_kategorien(base, fx):
    """K22-09: mindestens 61 Kategorien, Synonyme, neue Unterkategorie, Zusammenfuehren, drei Dokumentarten eines
    Ausstellers, Regel mit Widerruf, Sonderfall C; Vorsorge-Positiv- und Gegenproben; Suchtreffer mit Grund."""
    import ki_scan_categories_v480 as cats
    import ki_scan_learning_v480 as learning
    import ki_scan_base_v480 as kbase
    import ki_scan_archive_v480 as arc
    with tempfile.TemporaryDirectory() as tmp:
        root = neue_wurzel(tmp)
        cfg = cats.load_config(root)
        haupt = sorted(cats.main_categories(cfg))
        neu = []
        i = 0
        while len(cats.load_config(root)['routes']) < 66:
            rid, _ = cats.create(root, haupt[i % len(haupt)], f'Testbereich {i:02d} {chr(65 + i % 26) * 6}', aehnliche_bestaetigt=True)
            neu.append(rid)
            i += 1
        cfg = cats.load_config(root)
        assert len(cfg['routes']) >= 61 and len(cats.active_routes(cfg)) >= 61, len(cfg['routes'])
        cats.set_synonyms(root, neu[0], ['Sonderablage Alpha'])
        same = [r for r in neu[1:] if cats.load_config(root)['_meta'][r]['haupt'] == cats.load_config(root)['_meta'][neu[0]]['haupt']]
        ziel, quelle = neu[0], same[0]
        with kbase.CorrectionJournal(root).transaction('test', 'Regel auf Quelle') as tx:
            r_q = learning.create_rule(tx, root, learning.SPECIFIC, 'Gamma AG', 'Police', quelle)
        cats.merge(root, quelle, ziel, rules_module=learning)
        cfg = cats.load_config(root)
        assert cats.resolve(cfg, quelle) == ziel and learning.load(root)['regeln'][r_q]['route'] == ziel
        # drei Dokumentarten eines Ausstellers: A automatisch falsch (zweimal), B bestaetigt, C gueltige Ausnahme
        a, b, c = neu[2], neu[3], neu[4]
        for doc in ('d1', 'd2'):
            learning.observe(root, doc, 'Delta AG', 'Abrechnung', a, None, 'automatisch')
        data = learning.load(root)
        assert learning.hint(data, cats.load_config(root), 'Delta AG', 'Abrechnung') is None, 'Automatik darf nichts lernen'
        learning.observe(root, 'd3', 'Delta AG', 'Abrechnung', b, None, 'manuell')
        learning.observe(root, 'd3', 'Delta AG', 'Abrechnung', b, None, 'manuell')      # Neustart/Wiederholung zaehlt nicht doppelt
        obs = learning.load(root)['beobachtungen'][learning.key('Delta AG', 'Abrechnung')]
        assert len(obs) == 3, len(obs)
        cfg = cats.load_config(root)
        assert learning.rule_for(learning.load(root), cfg, 'Delta AG', 'Abrechnung')[0] is None, 'ohne Freigabe keine Regel'
        with kbase.CorrectionJournal(root).transaction('test', 'Freigabe B') as tx:
            r_b = learning.create_rule(tx, root, learning.SPECIFIC, 'Delta AG', 'Abrechnung', b)
        with kbase.CorrectionJournal(root).transaction('test', 'Ausnahme C') as tx:
            r_c = learning.create_rule(tx, root, learning.SPECIFIC, 'Delta AG', 'Zertifikat', c)
        data, cfg = learning.load(root), cats.load_config(root)
        assert learning.rule_for(data, cfg, 'Delta AG', 'Abrechnung')[2] == b
        assert learning.rule_for(data, cfg, 'Delta AG', 'Zertifikat')[2] == c
        assert learning.rule_for(data, cfg, 'Delta AG', 'Mitteilung')[0] is None, 'dritte Dokumentart ohne Regel'
        learning.revoke_rule(root, r_b)
        data = learning.load(root)
        assert learning.rule_for(data, cfg, 'Delta AG', 'Abrechnung')[0] is None
        assert learning.rule_for(data, cfg, 'Delta AG', 'Zertifikat')[0] == r_c, 'Widerruf beruehrt nur die eine Regel'
        assert len(data['beobachtungen'][learning.key('Delta AG', 'Abrechnung')]) == 3
    positiv = ('Vorsorgeausweis', 'Eintrittsabrechnung', 'Austrittsabrechnung', 'Einkaufsbestaetigung', 'Vorsorgereglement',
               'Rentenabrechnung')
    for art in positiv:
        assert cats.pension_evidence({'dokumentart': art}, '')[0], art
    for art, kopf in (('Lohnabrechnung', 'Lohnabrechnung'), ('Steuerbescheinigung', 'Vorsorgeausweis'),
                      ('Rechnung', ''), ('Begleitschreiben', 'Begleitschreiben')):
        assert not cats.pension_evidence({'dokumentart': art}, kopf)[0], (art, kopf)
    entry = {'rel': 'Finanzen/Bank/Delta-AG/2026-01-01_Delta_Brief.pdf',
             'xmp': {'provider': 'Delta AG', 'documentType': 'Brief', 'subject': 'Information'}, 'text': 'Muster Person'}
    grund = arc.hit_reason(entry, None, 'muster brief', 'Delta AG')
    assert grund.startswith('Aussteller') and 'nur Volltext: muster' in grund and 'Dokumentart: brief' in grund, grund
    fx.ok('K22-W14', f'>=61 Kategorien ({len(cfg["routes"])}), Synonym, Zusammenfuehren mit Regelumleitung, Regel nur nach Freigabe, '
                     'Ausnahme C bleibt, Widerruf gezielt, Zaehlung je Dokument; Vorsorge-Positiv-/Gegenproben; Treffergrund')


def w24_abgleich(base, fx):
    """K22 (W24/W25): nach jeder Aenderung Datei, Index, XMP, ID, Name, Suche pruefen; gezielt verfaelschte Indexzeile und
    falscher XMP-Pfad werden erkannt; fehlende optionale Schluessel und leere Werte sind gleich (F28); Fehleruebersicht."""
    import ki_scan_betrieb_v480 as betrieb
    import ki_scan_archive_v480 as arc
    import ki_scan_categories_v480 as cats
    import ki_scan_db_v480 as kdb
    import ki_scan_base_v480 as kbase
    with tempfile.TemporaryDirectory() as tmp:
        root, rels = bestand_mit_index(tmp)
        settings = kbase.load_settings(root)
        cfg = cats.load_config(root, settings)
        alle = sorted(kdb.documents(root, with_text=False))
        ids = {r: kdb.documents(root, with_text=False)[r]['id'] for r in alle}
        for r in alle:
            assert not [c for c in betrieb.dokument_pruefen(root, r) if c != 'ID_FEHLT'], (r, betrieb.dokument_pruefen(root, r))
        rel = next(r for r in alle if ids[r])
        plan = arc.plan(root, [rel], {'betreff': 'Geaenderter Betreff Abgleich', 'dokumentart': 'Schreiben'}, cfg, settings)
        with ablage_portabel():
            res, _ = arc.apply(root, plan, 'test', 'W24 Korrektur')
        neu = arc.rel_of(root, res[0]['pfad'])
        assert betrieb.dokument_pruefen(root, neu, ids[rel]) == [], betrieb.dokument_pruefen(root, neu, ids[rel])
        # verfaelschte Indexzeile
        with kdb.connect(root) as con:
            con.execute('UPDATE dokumente SET sha=? WHERE rel=?', ('0' * 64, neu))
        assert 'INDEX_SHA_ABWEICHEND' in betrieb.dokument_pruefen(root, neu)
        arc.ArchiveIndex(root).refresh(full=True)
        assert betrieb.dokument_pruefen(root, neu) == []
        # falscher XMP-Pfad (ausserhalb des Programms geschrieben) und Index nachgefuehrt
        p = arc.fertig(root) / neu
        import pymupdf
        with pymupdf.open(p) as d:
            d.set_xml_metadata(arc.xmp_with_updates(d.get_xml_metadata(), {'archivePath': 'Falsch/Ordner'}))
            d.saveIncr()
        arc.ArchiveIndex(root).refresh(full=True)
        codes = betrieb.dokument_pruefen(root, neu)
        assert 'XMP_PFAD_ABWEICHEND' in codes and 'INDEX_SHA_ABWEICHEND' not in codes, codes
        # F28: fehlender Schluessel == leerer Wert
        assert betrieb._leer(None) == betrieb._leer('') == betrieb._leer('  ')
        # W25: Uebersicht nennt Pruefdokument, ausstehenden Indexabgleich und erledigte (zurueckgestellte) Korrektur
        (root / '02_Pruefen' / 'offen.pdf').write_bytes(p.read_bytes())
        kbase.atomic_json((root / '02_Pruefen' / 'offen.pdf').with_suffix(kbase.REVIEW_SUFFIX), {'grund': 'Aussteller pruefen'})
        with contextlib.suppress(RuntimeError):
            with kbase.CorrectionJournal(root).transaction('test', 'absichtlich') as tx:
                raise RuntimeError('x')
        liste = betrieb.fehleruebersicht(root)
        gruppen = {(e['gruppe'], e['status']) for e in liste}
        assert ('Pflichtpruefung', 'offen') in gruppen and ('Korrektur', 'erledigt') in gruppen, gruppen
        pe = next(e for e in liste if e['gruppe'] == 'Pflichtpruefung')
        assert pe['ursache'] == 'Aussteller pruefen' and pe['loesung'] and pe['aktion'] and pe['datei'] == '02_Pruefen/offen.pdf', pe
        assert [e['status'] for e in liste] == sorted([e['status'] for e in liste], key=['blockiert', 'offen', 'erledigt'].index)
    fx.ok('K22-W24/W25', 'Nach Korrektur konsistent (Datei, Index, XMP, ID, Name, Suche); verfaelschter Index und falscher '
                         'XMP-Pfad erkannt; leer = fehlend; zentrale Fehleruebersicht mit Ursache, letzter Aktion, Loesung')


GROESSEN = ('1366x700', '1280x640', '1920x1010')


def w19_oberflaeche(base, fx):
    """K22-10 (W18/W19): Hauptfenster mit allen Reitern; Testinstallation im Titel; Fehleruebersicht; Ergebnisliste mit
    Abschlusssummen und Historie; leere Auswahl leert Formular; alle Schaltflaechen innerhalb des Fensters bei 1366x700
    (1366x768 mit Taskleiste), 1280x640 (1920x1080 bei 150 %) und 1920x1010."""
    import subprocess
    if os.environ.get('KI_SCAN_INSTALLTEST'):
        fx.ok('K22-W19', 'NICHT GEPRUEFT waehrend der Installation (oeffnet ein sichtbares Fenster, abhaengig von '
                         'Bildschirmgroesse); wird vom Windows-Pruefskript ausgefuehrt')
        return
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, gruppe, ids, cfg = w05_aufbau(tmp)
        ziel = Path(tmp) / 'KI-Scan-Test'
        shutil.move(str(root), str(ziel))
        for p in (ziel / 'Programm' / 'Wiederholungen').glob('*.json'):
            text = p.read_text(encoding='utf-8').replace(json.dumps(str(root))[1:-1], json.dumps(str(ziel))[1:-1])
            p.write_text(text, encoding='utf-8')
        env = dict(os.environ, KI_SCAN_ROOT=str(ziel), PYTHONUTF8='1')
        for groesse in GROESSEN:
            r = subprocess.run([sys.executable, '-B', str(HIER / 'Selbsttest_K22_V480.py'), '--oberflaeche', str(ziel), gruppe,
                                groesse], capture_output=True, text=True, encoding='utf-8', errors='replace', env=env,
                               timeout=600)
            if r.returncode or 'OBERFLAECHE OK' not in r.stdout:   # K23: vollstaendig ins Protokoll (synthetische Daten)
                print('--- Oberflaeche', groesse, '---', r.stdout[-3000:], r.stderr[-8000:], sep='\n', file=sys.stderr)
            assert r.returncode == 0 and 'OBERFLAECHE OK' in r.stdout, (groesse, r.stdout[-3000:], r.stderr[-3000:])
            bericht = json.loads(r.stdout.split('OBERFLAECHE OK', 1)[1].strip().splitlines()[0])
    fx.ok('K22-W19', f"Alle {bericht['reiter']} Reiter geoeffnet, Testinstallation im Titel, Fehleruebersicht und Historie "
                     f"bedienbar; bei {', '.join(GROESSEN)} liegen alle {bericht['knoepfe']} Schaltflaechen im Fenster "
                     'oder in einem scrollbaren Bereich (Windows-Skalierung selbst nur unter echtem Windows pruefbar)')


def _oberflaeche_kind(root, gruppe, groesse):
    """Eigener Prozess (KI_SCAN_ROOT gesetzt): echtes Hauptfenster bedienen."""
    from tkinter import ttk, messagebox
    import ki_scan_gui_v480 as gui
    fehler = []
    messagebox.showinfo = lambda *a, **k: None
    messagebox.askyesno = lambda *a, **k: False
    messagebox.showerror = lambda *a, **k: fehler.append(a)
    app = gui.App() if hasattr(gui, 'App') else gui.MainWindow()
    app.error = fehler.append
    app.report_callback_exception = lambda *a: fehler.append(repr(a[1]))
    app.geometry(groesse + '+0+0')
    nb = next(w for w in app.winfo_children() if isinstance(w, ttk.Notebook))
    for i in range(len(nb.tabs())):
        nb.select(i)
        app.update()
        app.refresh_tab(nb.tab(i, 'text'))
        app.update()
    assert 'TESTINSTALLATION' in app.title() and str(root) in app.title(), app.title()
    app.err_load()
    app.update()
    app.load_bestand()
    app.bst_load_groups()
    app.bst_groups.selection_set(gruppe)
    app.bst_load_results()
    app.update()
    assert 'ausgewaehlt' in app.bst_summary.cget('text'), app.bst_summary.cget('text')
    offen = len(app.bst_results.get_children())
    app.bst_history.set(True)
    app.bst_load_results()
    assert len(app.bst_results.get_children()) >= offen
    app.bst_auto_refresh()
    app.bst_update_wait()
    # F24/F25 (W18): Statuswechsel erscheint ohne Reiterwechsel; alte Auswahlzaehlung wird entwertet
    import ki_scan_actions_v480 as actions
    import ki_scan_bestand_v480 as best
    stand = app.bst_groups.item(gruppe, 'values')[1]
    app.bst_sel_info.configure(text='3 Dokument(e) ausgewaehlt')
    rec = best.records(root, gruppe)[0]
    vorher = rec['status']
    actions._save_request(root, dict(rec, status='abgelehnt' if vorher != 'abgelehnt' else 'ergebnis_bereit'))
    app.bst_auto_refresh()
    app.update()
    assert app.bst_groups.item(gruppe, 'values')[1] != stand, ('Gruppenstand nicht aktualisiert', stand)
    assert 'erneut ausfuehren' in app.bst_sel_info.cget('text'), app.bst_sel_info.cget('text')
    actions._save_request(root, dict(rec, status=vorher))
    # F30: Konfliktgrund mit Feld und Seite, ohne Angaben ausdruecklich "nicht verfuegbar"
    cfg = app.config_data
    offen_rec = next(r for r in best.records(root, gruppe) if best.state(r, cfg) == 'ergebnis_bereit')
    konflikt = dict(offen_rec, neu=dict(offen_rec['neu'], status='REVIEW_OCR_CONFLICT', konflikte=[{'feld': 'datum', 'seite': 2}]))
    assert 'datum (Seite 2)' in best.result_reason(konflikt, cfg), best.result_reason(konflikt, cfg)
    ohne = dict(konflikt, neu=dict(konflikt['neu'], konflikte=[]))
    assert 'Grund nicht verfuegbar' in best.result_reason(ohne, cfg), best.result_reason(ohne, cfg)
    # F20: Dokumentvorschau blaettert und bleibt an den Raendern stehen
    import pymupdf
    zwei = root / '05_Temp' / 'vorschau-zwei-seiten.pdf'
    zwei.parent.mkdir(exist_ok=True)
    with pymupdf.open() as doc:
        for n in (1, 2):
            doc.new_page().insert_text((72, 72), f'Seite {n}')
        doc.save(zwei)
    schau = app.bst_preview_pages
    for aktion, soll in ((lambda: schau.show(zwei), 1), (lambda: schau.turn(1), 2), (lambda: schau.turn(1), 2),
                         (lambda: schau.turn(-1), 1), (lambda: schau.turn(-1), 1)):
        aktion()
        app.update()
        assert schau.label.cget('text') == f'Seite {soll} von 2', (schau.label.cget('text'), soll)
    schau.show(None)
    zwei.unlink()
    app.arc_load()
    app.update()
    if app.arc_tree.get_children():
        app.arc_tree.selection_set(app.arc_tree.get_children()[0])
        app.update()
        app.arc_edit['betreff'].set('Ungespeicherter Entwurf')
        app.arc_search()
        app.update()
        assert app.arc_edit['betreff'].get() == 'Ungespeicherter Entwurf', 'Entwurf ging beim Neuladen verloren'
        app.arc_tree.selection_set(())
        app.arc_select()
        assert not app.arc_edit['betreff'].get(), 'Formular ohne Auswahl nicht geleert'
    app.poll_status()
    app.update()

    def scrollbar_vorfahr(w):
        while w is not None:
            if w.winfo_class() in ('Canvas',):
                return True
            w = w.master
        return False
    knoepfe, draussen = 0, []
    for i in range(len(nb.tabs())):
        nb.select(i)
        app.update()
        stapel = [app.nametowidget(nb.tabs()[i])]
        while stapel:
            w = stapel.pop()
            stapel.extend(w.winfo_children())
            if w.winfo_class() in ('TButton', 'Button') and w.winfo_manager():
                if not w.winfo_ismapped():
                    continue
                knoepfe += 1
                x = w.winfo_rootx() - app.winfo_rootx() + w.winfo_width()
                y = w.winfo_rooty() - app.winfo_rooty() + w.winfo_height()
                beschnitten, eltern = False, w.master
                while eltern is not None and eltern is not app:
                    if (w.winfo_rootx() + w.winfo_width() > eltern.winfo_rootx() + eltern.winfo_width() + 2
                            and eltern.winfo_class() != 'Canvas'):
                        beschnitten = True
                    eltern = eltern.master
                if (beschnitten or x > app.winfo_width() + 2 or y > app.winfo_height() + 2 or w.winfo_height() < 10
                        or w.winfo_width() < 10) and not scrollbar_vorfahr(w):
                    draussen.append((nb.tab(i, 'text'), str(w.cget('text')), x, y, w.winfo_width(), w.winfo_height()))
    assert not fehler, fehler[:5]
    assert not draussen, ('Schaltflaechen ausserhalb', groesse, draussen[:20])
    print('OBERFLAECHE OK', json.dumps({'reiter': len(nb.tabs()), 'knoepfe': knoepfe}))
    app.destroy()


def w15_nur_datum(base, fx):
    """K22-11 (F21/F22): Datumsfrage ruft nur Datumsanfragen auf; uebrige Felder bleiben; Schaetzung mit Grundlage."""
    import ki_scan_v480 as scan
    import ki_scan_archive_v480 as arc
    import ki_scan_bestand_v480 as best
    import ki_scan_categories_v480 as cats
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        rel = 'Finanzen/0000-00-00_Muster-AG_Schreiben.pdf'
        lines = ['Muster AG', 'Bahnhofstrasse 1, 8000 Zuerich', '', 'Schreiben', 'Zuerich, 14. Maerz 2025', '',
                 'Sehr geehrte Damen und Herren', 'wir bestaetigen Ihnen den Eingang Ihrer Unterlagen und danken dafuer.',
                 'Freundliche Gruesse', 'Muster AG']
        pdf_mit_xmp(root, rel, ['\n'.join(lines)], {'subject': 'Schreiben', 'fileNameProvider': 'Muster-AG',
                                                    'fileNameSubject': 'Schreiben', 'documentType': 'Schreiben',
                                                    'provider': 'Muster AG'})
        sha = base.sha256(arc.fertig(root) / rel)
        assert best.estimate(root, 2, ['datum'])[1].startswith('Erfahrungswert')
        best.request(root, [rel], felder=['datum'])
        assert best.request(root, [rel], felder=['datum'])[1] == [], 'zweite Anforderung (Doppelklick) darf nichts anlegen'
        aufrufe = []

        def call(model, system, payload, schema):
            props = sorted(schema['properties'])
            aufrufe.append((model, props))
            data = json.loads(payload)
            if 'selection' in props:
                o = next(x for x in data['options'] if x['precision'] == 'day')
                return {'selection': o['id'], 'role': 'issue'}
            if 'verdict' in props:
                return {'verdict': 'confirmed'}
            raise AssertionError(('nicht angeforderte Pruefung', props))
        assert scan.reanalyse_pending(root, call) == 1
        rec = best.records(root)[0]
        assert rec['status'] == 'ergebnis_bereit' and rec['felder'] == ['datum'], (rec['status'], rec.get('fehler'))
        assert rec['neu']['datum'] == '2025-03-14' and not rec['neu']['absender'], rec['neu']
        assert rec['schaetzung_s'] == 360 and rec['dauer_s'] >= 0, (rec.get('schaetzung_s'), rec.get('dauer_s'))   # F21
        assert aufrufe and all(set(p) <= {'selection', 'role', 'verdict'} for _m, p in aufrufe), aufrufe
        assert {m for m, _p in aufrufe} == {aufrufe[0][0]}, ('nur 9b erwartet', aufrufe)
        cfg = cats.load_config(root, base.load_settings(root))
        rows = {r['feld']: r for r in best.compare(rec, cfg)}
        assert [f for f, r in rows.items() if r['vorschlag']] == ['datum'], rows
        assert rows['absender']['nicht_geprueft'] and not rows['datum']['nicht_geprueft']
        assert base.sha256(arc.fertig(root) / rel) == sha, 'Analyse hat das Dokument veraendert'
        secs, basis, per = best.estimate(root, 2, ['datum'])
        assert basis.startswith('gemessen') and 'grobe' in basis, basis
        assert best.estimate(root, 2)[1].startswith('Erfahrungswert'), 'Umfaenge duerfen nicht vermischt werden'
    fx.ok('K22-W15-DATUM', f'Datumsfrage: {len(aufrufe)} Modellaufruf(e), ausschliesslich zum Datum; uebrige Felder als nicht '
                           'neu beurteilt; Schaetzung getrennt nach Umfang mit Grundlage')


def w18_modellkennung(base, fx):
    """K22 (F23): Statusanzeige, Warteanzeige und Aufrufprotokoll nennen das tatsaechlich aufgerufene Modell."""
    import ki_scan_v480 as scan
    import ki_scan_model_v480 as model
    import ki_scan_progress_v473 as prog
    import ki_scan_quality_v46_r24 as q

    class Log:
        zeilen = []

        def info(self, fmt_, *a):
            self.zeilen.append(fmt_ % a)

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        status = Path(tmp) / 'status.json'
        reporter = scan.Reporter(Log(), status)
        protokoll = []
        m = model.Model(reporter=reporter, on_call=protokoll.append)
        gesehen = []

        def api(path, body=None):
            gesehen.append(body['model'])
            reporter.waiting(65, body['model'])
            gesehen.append(json.loads(status.read_text(encoding='utf-8'))['modell'])
            return {'done_reason': 'stop', 'response': '{"a": "x"}'}
        m.api = api
        m.switch = lambda name: setattr(m, 'active', name)
        schema = {'type': 'object', 'properties': {'a': {'type': 'string'}}, 'required': ['a']}
        reporter.start_stage('Phase A (9b)', 1)
        reporter.start_doc(1, 'a.pdf')
        m(q.SMALL, 's', '{}', schema)
        reporter.event(model=q.SMALL, phase='date_search')
        reporter.start_stage('Phase B (27b)', 1)
        reporter.start_doc(1, 'a.pdf')
        assert reporter.model == '', 'Modell des vorherigen Dokuments blieb stehen'
        m(q.LARGE, 's2', '{}', schema)
        kurz = prog.MODEL_DE.get(q.LARGE, q.LARGE)
        assert gesehen[2] == q.LARGE and gesehen[3] == kurz and protokoll[-1]['modell'] == kurz, (gesehen, protokoll[-1])
        assert f'({kurz}, ' in Log.zeilen[-1] or any(f'({kurz}, ' in z for z in Log.zeilen), Log.zeilen
    fx.ok('K22-W18-MODELL', 'Statusdatei, Warteanzeige und Aufrufprotokoll nennen je Aufruf dasselbe, tatsaechlich '
                            'aufgerufene Modell (simulierter Modelldienst)')


def w19_zeichen(base, fx):
    """K22 (F32): Umlaute in Tagesprotokoll, Diagnose-Einlesen und Startdateien (auch bei Umlaut im Installationspfad)."""
    assert base.installation_art(Path('x') / 'KI-Scan') == 'produktion'                  # F29
    assert base.installation_art(Path('x') / 'KI-Scan-Test') == 'testinstallation'
    import logging
    import types
    import Install_KI_Scan_V480 as inst
    if 'msvcrt' not in sys.modules and os.name != 'nt':
        sys.modules['msvcrt'] = types.ModuleType('msvcrt')     # nur Import; unter Windows das echte Modul
        import ki_scan_control_v480 as control
        del sys.modules['msvcrt']
    else:
        import ki_scan_control_v480 as control
    probe = 'Pruefung Pr\u00fcfung \u00b7 Z\u00fcrich \u2013 61\u2019900 \u20ac'
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = Path(tmp) / 'Ablage M\u00fcller & Z\u00fcrich'
        (root / '04_Protokolle').mkdir(parents=True)
        (root / 'Programm').mkdir()
        alt_handlers = logging.getLogger().handlers[:]
        alt_level = logging.getLogger().level
        try:
            control.setup_logging(root)
            for h in logging.getLogger().handlers[:]:
                if type(h) is logging.StreamHandler:
                    logging.getLogger().removeHandler(h)
            logging.getLogger('ki_scan').info(probe)
            logging.getLogger('ki_scan').info(probe)
        finally:
            logging.getLogger().handlers[:] = alt_handlers
            logging.getLogger().setLevel(alt_level)
        log = next((root / '04_Protokolle').glob('*.log'))
        raw = log.read_bytes()
        assert raw.startswith(b'\xef\xbb\xbf') and raw.count(b'\xef\xbb\xbf') == 1, raw[:20]
        assert log.read_text(encoding='utf-8-sig').count(probe) == 2
        inst.write_cmds(root)
        cmd = (root / 'Programm' / 'KI-Scan-V480-starten.cmd').read_bytes()
        assert cmd.startswith(b'@echo off\r\nchcp 65001 >nul\r\nset PYTHONUTF8=1\r\n'), cmd[:60]
        assert str(root / 'Programm') in cmd.decode('utf-8')
    fx.ok('K22-W19-ZEICHEN', 'Tagesprotokoll mit BOM und unveraenderten Umlauten/Sonderzeichen; Startdateien bei Umlaut '
                             'im Pfad schreibbar und mit UTF-8-Konsole (Konsolendarstellung selbst: nur unter Windows pruefbar)')


def w16_stapel(base, fx):
    """K22-12: Referenzstapel (25 Seiten, 16 Trennseiten auf 8 beidseitigen Blaettern, 9 Inhaltsseiten) ergibt 9 Teile;
    Duplex mit leeren Rueckseiten, Seiten mit und ohne Textebene, gemischte Sprache; offline."""
    import io
    import pymupdf
    import qrcode
    import ki_scan_v480 as scan
    import ki_scan_v45 as legacy

    def qr_png():
        buf = io.BytesIO()
        qrcode.make(legacy.MARK).save(buf, format='PNG')
        return buf.getvalue()
    qr = qr_png()
    texte = ['Rechnung Nummer 4711 ueber Dienstleistungen im Januar', 'Facture pour les prestations de fevrier',
             'Fattura per i servizi di marzo', 'Statement of account for April', 'Police Hausrat gueltig ab Mai',
             'Lohnabrechnung Juni mit Beilage', 'Versicherungsausweis Juli', 'Arztbericht August', 'Steuerrechnung September']

    def inhalt(doc, i, raster):
        page = doc.new_page()
        page.insert_text((60, 100), texte[i], fontsize=14)
        page.insert_text((60, 130), 'Weitere Angaben zu diesem Schreiben ' * 2, fontsize=10)
        if raster:                                   # wie ein Scan ohne Textebene
            pix = page.get_pixmap(dpi=120)
            doc.delete_page(-1)
            page = doc.new_page()
            page.insert_image(page.rect, pixmap=pix)

    def stapel(tmp, leere_rueckseiten):
        path = Path(tmp) / f'stapel-{int(leere_rueckseiten)}.pdf'
        with pymupdf.open() as doc:
            for i in range(9):
                inhalt(doc, i, raster=i % 2 == 1)
                if leere_rueckseiten:
                    doc.new_page()
                if i < 8:
                    for _seite in range(2):          # Trennblatt beidseitig bedruckt
                        page = doc.new_page()
                        page.insert_image(pymupdf.Rect(150, 200, 450, 500), stream=qr)
            doc.save(path)
        return path

    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        ergebnis = {}
        for leer, weg in ((False, False), (True, True), (True, False)):
            work = Path(tmp) / f'w{int(leer)}{int(weg)}'
            work.mkdir()
            src = stapel(work, leer)
            vorher = base.sha256(src)
            with pymupdf.open(src) as d:
                seiten = len(d)
            parts = scan.split(src, work, 'test', vorher, weg)
            laengen = []
            for dest, _pid, _bereich in parts:
                with pymupdf.open(dest) as d:
                    laengen.append(len(d))
            assert base.sha256(src) == vorher and src.is_file(), 'Original veraendert'
            assert len({p[1] for p in parts}) == len(parts), 'Teilkennungen nicht eindeutig'
            ergebnis[(leer, weg)] = (seiten, len(parts), laengen)
    assert ergebnis[(False, False)] == (25, 9, [1] * 9), ergebnis[(False, False)]
    assert ergebnis[(True, True)][1:] == (9, [1] * 9), ergebnis[(True, True)]
    assert ergebnis[(True, False)][1:] == (9, [2] * 9), ergebnis[(True, False)]
    fx.ok('K22-W16-STAPEL', 'Referenzstapel 25 Seiten/16 Trennseiten/9 Inhaltsseiten ergibt 9 Teile; mit leeren '
                            'Rueckseiten ebenfalls 9 Teile (Rueckseiten nur bei eingeschalteter Einstellung entfernt); '
                            'gescannte und digitale Seiten, mehrere Sprachen; synthetisch, keine echten Scannerdateien')


def w16_diagnose(base, fx):
    """K22-12: lokaler Detailbericht vollstaendig; anonymer Export ohne vertrauliche Testmarker."""
    import ki_scan_betrieb_v480 as betrieb
    import ki_scan_bestand_v480 as best
    import ki_scan_diagnose_v480 as diag
    import datetime as dt
    marker = ['GEHEIMNAME Muster-Patient', 'DIAGNOSEMARKER Schulterfraktur', 'PFADMARKER', 'BETRAGMARKER 61\u2019900']
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root = neue_wurzel(tmp)
        rel = f'Gesundheit/2026-01-01_{marker[2]}_{marker[0]}.pdf'
        pdf_mit_xmp(root, rel, [marker[1] + ' ' + marker[3]], {'subject': marker[1], 'provider': marker[0],
                                                           'fileNameProvider': 'X', 'fileNameSubject': 'Y'})
        gruppe, ids = best.request(root, [rel])
        rec = best.records(root)[0]
        rec.update(status='ergebnis_bereit', dauer_s=816.3,
                   neu={'status': 'REVIEW_OCR_CONFLICT', 'absender': marker[0], 'betreff': marker[1], 'grund': marker[3],
                        'konflikte': [{'feld': 'datum', 'seite': 2}, {'feld': marker[0], 'seite': 1}]})
        import ki_scan_actions_v480 as actions
        with base.write_lock(root, base.LOCK_TIMEOUT_UI):
            actions._save_request(root, rec)
        (root / '02_Pruefen').mkdir(exist_ok=True)
        pruef = root / '02_Pruefen' / f'{marker[0]}.pdf'
        pruef.write_bytes((root / '01_Fertig' / rel).read_bytes())
        base.atomic_json(pruef.with_suffix(base.REVIEW_SUFFIX), {'grund': marker[1], 'grund_code': marker[0],
                                                               'status': marker[3], 'index': {'absender': marker[0]}})
        (root / '04_Protokolle').mkdir(exist_ok=True)
        (root / '04_Protokolle' / f'{dt.date.today()}.log').write_text(
            f'{dt.date.today()} 10:00:00,000 INFO steuerung Fehler {{"grund": "{marker[1]}", "datei": "{marker[0]}"}}\n',
            encoding='utf-8-sig')
        text = betrieb.detailbericht(root).read_text(encoding='utf-8-sig')
        for teil in (base.BUILD, 'Arbeitsmodus: ' + base.installation_art(root), '816.3 s', 'datum (Seite 2)', 'Ausstehende Abgleiche',
                     'NUR LOKAL'):
            assert teil in text, teil
        data = diag.build(root, 3)
        out = diag.render(data) + json.dumps(data, ensure_ascii=False, default=str).replace(
            json.dumps(data.get('_kategorie_zuordnung', ''), ensure_ascii=False), '""')
        for m in [*marker, *marker[0].split(), 'Schulterfraktur', '61\u2019900', str(root)]:
            assert m not in out, ('vertraulicher Testmarker im Export', m, out[max(0, out.find(m) - 120):out.find(m) + 60])
        stand = data['verarbeitungsstand']
        assert stand['neuanalyse_konfliktfelder'] == {'datum': 1, 'anderes': 1}, stand['neuanalyse_konfliktfelder']
        assert stand['neuanalyse_laufzeit']['summe_s'] == 816, stand['neuanalyse_laufzeit']
    fx.ok('K22-W16-DIAGNOSE', 'Lokaler Detailbericht mit Build, Modus, Laufzeit, Konfliktfeldern und Indexstatus; anonymer '
                              'Export enthaelt keinen der vertraulichen Testmarker und keinen Pfad')


def w17_stoerungen(base, fx):
    """K22 (W17): Parallelzugriff, volle Platte, abgebrochener Sicherungslauf, Kollision, nachtraegliche Fremdaenderung -
    keine Ueberschreibung, Wiederanlauf moeglich."""
    import errno
    import subprocess
    import ki_scan_archive_v480 as arc
    import ki_scan_betrieb_v480 as betrieb
    import ki_scan_categories_v480 as cats
    import ki_scan_v480 as scan

    def planen(root, rel, betreff='Neuer Betreff'):
        settings = base.load_settings(root)
        return arc.plan(root, [rel], {'betreff': betreff}, cats.load_config(root, settings), settings)

    def voll(*a, **k):
        raise OSError(errno.ENOSPC, 'No space left on device')

    def muss_scheitern(fn):
        try:
            fn()
        except BaseException as exc:
            return exc
        raise AssertionError('Fehler erwartet')

    ergebnisse = []
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rel = w06_aufbau(tmp)
        vorher = bestand_abbild(root)
        # 1) Paralleler Zugriff: ein zweiter Prozess haelt die Schreibsperre
        bereit = Path(tmp) / 'bereit'
        halter = subprocess.Popen([sys.executable, '-B', '-c',
                                   f'import sys, time, pathlib; sys.path.insert(0, {str(HIER)!r}); import ki_scan_base_v480 as b\n'
                                   f'with b.write_lock({str(root)!r}, 10):\n'
                                   f'    pathlib.Path({str(bereit)!r}).write_text("x"); time.sleep(6)'])
        try:
            for _ in range(200):
                if bereit.exists():
                    break
                time.sleep(0.05)
            assert bereit.exists(), 'Sperrprozess nicht gestartet'
            plan = planen(root, rel)
            with ablage_portabel():
                exc = muss_scheitern(lambda: arc.apply(root, plan, 'aenderung', 'parallel', timeout=1))
            assert bestand_abbild(root) == vorher, ('Aenderung trotz Sperre', type(exc).__name__)
        finally:
            halter.wait(20)
        ergebnisse.append(f'Parallelzugriff abgewiesen ({type(exc).__name__})')
        # 2) Volle Platte beim Ablegen
        plan = planen(root, rel)
        with patch.object(scan, 'publish', voll):
            muss_scheitern(lambda: arc.apply(root, plan, 'aenderung', 'volle Platte'))
        assert bestand_abbild(root) == vorher, ('volle Platte', bestand_abbild(root), vorher)
        assert not base.CorrectionJournal(root).incomplete(), 'Vorgang blieb offen'
        ergebnisse.append('volle Platte: vollstaendig zurueckgestellt')
        # 3) Abgebrochener Sicherungslauf
        ziel = Path(tmp) / 'sicherung'
        echtes_copy, n = shutil.copy2, [0]

        def abbruch(src, dst, **k):
            n[0] += 1
            if n[0] == 2:
                raise OSError(errno.ENOSPC, 'voll')
            return echtes_copy(src, dst, **k)
        with patch.object(betrieb.shutil, 'copy2', abbruch):
            muss_scheitern(lambda: betrieb.vollsicherung(root, ziel))
        teil = next(ziel.iterdir())
        probe = lambda s_: betrieb.rueckstellprobe(s_, Path(tempfile.mkdtemp(dir=tmp)) / 'probe')
        try:
            assert not probe(teil)['ok'], 'abgebrochene Sicherung als gueltig anerkannt'
        except betrieb.BetriebError:
            pass
        assert bestand_abbild(root) == vorher
        gut = betrieb.vollsicherung(root, ziel)
        assert gut != teil and probe(gut)['ok'], probe(gut)
        ergebnisse.append('abgebrochene Sicherung als ungueltig erkannt, neuer Lauf gueltig')
        # 4) Kollision: Zielname inzwischen von fremder Datei belegt
        plan = planen(root, rel, 'Kollision')
        belegt = arc.fertig(root) / plan[0]['ziel_rel'] / (plan[0]['ziel_stem'] + '.pdf')
        belegt.parent.mkdir(parents=True, exist_ok=True)
        assert not belegt.exists(), belegt
        belegt.write_bytes(b'%PDF-1.4 fremd')
        fremd_sha = base.sha256(belegt)
        with ablage_portabel():
            try:
                arc.apply(root, plan, 'aenderung', 'Kollision')
            except Exception as exc:
                pass
        assert base.sha256(belegt) == fremd_sha, 'fremde Zieldatei ueberschrieben'
        eigene = [p for p in (arc.fertig(root)).rglob('*.pdf') if p != belegt]
        assert len(eigene) == 1, ('eigenes Dokument verloren oder verdoppelt', [p.name for p in eigene])
        ergebnisse.append('Kollision: fremde Datei unveraendert')
    with tempfile.TemporaryDirectory(prefix='KI-Scan-K22-') as tmp:
        root, rel = w06_aufbau(tmp)
        # 5) Fremdaenderung zwischen Vorschau und Ausfuehrung
        plan = planen(root, rel)
        pdf = arc.fertig(root) / rel
        pdf.write_bytes(pdf.read_bytes() + b'\n% fremd geaendert\n')
        fremd = base.sha256(pdf)
        with ablage_portabel():
            exc = muss_scheitern(lambda: arc.apply(root, plan, 'aenderung', 'Fremdaenderung'))
        assert base.sha256(pdf) == fremd and type(exc).__name__ == 'PlanOutdated', type(exc).__name__
        ergebnisse.append('Fremdaenderung: nicht ueberschrieben, Vorschau verworfen')
    fx.ok('K22-W17', '; '.join(ergebnisse))


def anzeige_vorhanden():
    try:
        import tkinter
        tkinter.Tk().destroy()
        return True
    except Exception:
        return False


def run(base, fx):
    basisdateien(base, fx)
    w13_rollen(base, fx)
    w14_kategorien(base, fx)
    w15_nur_datum(base, fx)
    w18_modellkennung(base, fx)
    w19_zeichen(base, fx)
    w16_stapel(base, fx)
    w16_diagnose(base, fx)
    w17_stoerungen(base, fx)
    w24_abgleich(base, fx)
    if anzeige_vorhanden():
        w01_bis_w04(base, fx)
        w19_oberflaeche(base, fx)
        w05_oberflaeche(base, fx)
    else:
        fx.ok('K22-W01-W03', 'NICHT GEPRUEFT - ohne Anzeige bzw. tkinter; mit Anzeige erneut ausfuehren')
        fx.ok('K22-W05-GUI', 'NICHT GEPRUEFT - ohne Anzeige bzw. tkinter; mit Anzeige erneut ausfuehren')
    for test in (w04_ocr, w05, w06, w06_pfade, w07, w08, w09, w11, w12, w20, w21, w22, w23):
        test(base, fx)


if __name__ == '__main__' and len(sys.argv) == 5 and sys.argv[1] == '--oberflaeche':
    sys.path.insert(0, str(HIER))
    _oberflaeche_kind(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
