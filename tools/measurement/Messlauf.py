"""K23: Messlauf Serienverarbeitung (F12, F14, F16).

Verarbeitet dieselben elf synthetischen Monatsabrechnungen (Januar bis Oktober Arbeitgeber A, November Arbeitgeber B)
mit jedem angegebenen Programmpaket, je einmal ohne und einmal mit bestaetigter Regel, jeweils aus gleichem Ausgangsstand
und mit entladenen Modellen. Es wird nur in neuen Temp-Ordnern gearbeitet; keine Installation wird veraendert.

  python -B Messlauf.py --paket ORDNER_K22 --paket ORDNER_K23 --ausgabe ORDNER
      [--ollama ORDNER]          Ollama-Ordner (Programm\\ollama.exe, Modelle); ohne: laufendes Ollama verwenden
      [--installation ORDNER]    Kategorien, Einstellungen und Ollama-Ordner dieser Installation verwenden (nur lesen)
      [--einstellungen DATEI]    ki_scan_v480_einstellungen.json (gleiche OCR- und Modelleinstellungen)
      [--simulation]             KI simuliert, Zeiten aus dem K22-Praxisprotokoll gerechnet (kein Leistungsnachweis)

Jedes der elf Eingabedokumente wird ueber sein Auftragsjournal seinem Ergebnis zugeordnet und mit der Referenz
(Datum, Periode, Aussteller, Dokumentart, Betreff, Pfad, Seiteninhalt) verglichen; bei mehreren Paketen zusaetzlich
Dokument fuer Dokument zwischen den Paketen.

Ergebnis: Messbericht_K23.txt und Messwerte_K23.json im Ausgabeordner.
Exitcode: 0 = alle Laeufe vollstaendig, jedes Dokument entspricht der Referenz und dem Vergleichspaket;
          1 = mindestens eine Abweichung oder ein unvollstaendiger Lauf (Einzelheiten im Bericht).
"""
import argparse
import importlib.abc
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HIER = Path(__file__).resolve().parent
URL = 'http://127.0.0.1:11434'
FELDER = (('art', 'Ablageart'), ('datum', 'Datum'), ('periode', 'Periode'), ('aussteller', 'Aussteller'),
          ('dokumentart', 'Dokumentart'), ('betreff', 'Betreff'), ('ordner', 'Ordner'), ('datei', 'Dateiname'),
          ('inhalt_nr', 'Seiteninhalt'), ('seiten', 'Seiten'))


def norm(text):
    """Vergleichsform: Gross/Klein, Umlaute und Mehrfach-Leerzeichen sind keine Abweichung."""
    t = str(text or '').casefold()
    for a, b in (('\u00e4', 'ae'), ('\u00f6', 'oe'), ('\u00fc', 'ue')):
        t = t.replace(a, b)
    return ' '.join(t.split())


def periode(text):
    m = re.search(r'\b([a-z]+) (20\d\d)\b', norm(text))
    return f'{m.group(1)} {m.group(2)}' if m else ''


def referenz(monate, arbeitgeber_a, arbeitgeber_b):
    """Sollwerte je Eingabedatei, unabhaengig von jeder Programmausgabe (siehe monatsabrechnung im Selbsttest)."""
    soll = {}
    for i, monat in enumerate(monate):
        nr, firma = i + 1, arbeitgeber_b if monat == 'November' else arbeitgeber_a
        soll[f'{nr:02d}_{monat}.pdf'] = {
            'nr': nr, 'datum': f'2026-{nr:02d}-{24 + nr % 4}', 'periode': norm(f'{monat} 2026'), 'aussteller': firma,
            'dokumentart': 'Lohnabrechnung', 'betreff': f'Lohnabrechnung {monat} 2026',
            'andere': arbeitgeber_a if firma == arbeitgeber_b else arbeitgeber_b}
    return soll


def pruefe_lauf(bericht):
    """Abweichungen eines Laufs von der Referenz, je Eingabedatei: {datei: [Texte]}. Leerer Name = Lauf insgesamt."""
    soll, docs = bericht['referenz'], bericht['dokumente']
    fehler = {}

    def melde(name, text):
        fehler.setdefault(name, []).append(text)
    if not bericht.get('ok'):
        melde('', 'Verarbeitung als unvollstaendig gemeldet')
    for name in sorted(set(docs) - set(soll)):
        melde('', f'Auftrag zu unbekannter Eingabe: {name or "(ohne Eingabename)"}')
    if bericht.get('nicht_zugeordnet'):
        melde('', 'Ergebnisdateien ohne Auftrag: ' + ', '.join(bericht['nicht_zugeordnet']))
    ziele = {}
    for name, s in soll.items():
        e = docs.get(name) or []
        if len(e) != 1:
            melde(name, f'{len(e)} Ergebnisse statt 1')
            continue
        e = e[0]
        ziele.setdefault(norm(e['ordner'] + '/' + e['datei']), []).append(name)
        if e['art'] != 'abgelegt' or not e['ordner'].startswith('01_Fertig'):
            melde(name, f"Ablageart: Soll abgelegt in 01_Fertig, Ist {e['art']} in {e['ordner']}")
        if e.get('inhalt_nr') != s['nr']:
            melde(name, f"Seiteninhalt: Soll Dokument {s['nr']}, Ist {e.get('inhalt_nr')}")
        if e.get('seiten') != 1:
            melde(name, f"Seiten: Soll 1, Ist {e.get('seiten')}")
        for feld, titel in (('datum', 'Datum'), ('periode', 'Periode'), ('aussteller', 'Aussteller'),
                            ('dokumentart', 'Dokumentart'), ('betreff', 'Betreff')):
            if norm(e.get(feld)) != norm(s[feld]):
                melde(name, f"{titel}: Soll '{s[feld]}', Ist '{e.get(feld, '')}'")
        datei, monat = norm(e['datei']), s['periode'].split()[0]
        eigen, fremd = norm(s['aussteller']).split()[0], norm(s['andere']).split()[0]
        if not datei.startswith(s['datum'] + '_') or monat not in datei or eigen not in datei or fremd in datei:
            melde(name, f"Dateiname passt nicht zu Datum, Aussteller und Periode: {e['datei']}")
        if fremd in norm(e['ordner']):
            melde(name, f"Ordner gehoert zum anderen Arbeitgeber: {e['ordner']}")
    for namen in ziele.values():
        for name in namen[1:]:
            melde(name, f'gleicher Zielpfad wie {namen[0]}')
    gleiche = [n for n, s in soll.items() if s['aussteller'] == soll[next(iter(soll))]['aussteller']]
    ordner = {docs[n][0]['ordner'] for n in gleiche if len(docs.get(n) or []) == 1}
    if len(ordner) > 1:
        melde('', 'Gleicher Aussteller in verschiedenen Ordnern: ' + ', '.join(sorted(ordner)))
    return fehler


def pruefe_paare(vorher, nachher):
    """Dokument fuer Dokument zwischen zwei Paketen (gleiche Variante): {datei: [Texte]}."""
    fehler = {}
    for name in sorted(set(vorher['dokumente']) | set(nachher['dokumente']) | set(vorher['referenz'])):
        a, b = vorher['dokumente'].get(name) or [], nachher['dokumente'].get(name) or []
        if len(a) != len(b):
            fehler[name] = [f'Anzahl Ergebnisse: {len(a)} gegen {len(b)}']
            continue
        unterschiede = [f"{titel}: '{x.get(feld, '')}' gegen '{y.get(feld, '')}'"
                        for x, y in zip(a, b) for feld, titel in FELDER if norm(x.get(feld)) != norm(y.get(feld))]
        if unterschiede:
            fehler[name] = unterschiede
    return fehler


def auswerten(berichte):
    """Zeilen fuer den Bericht und Anzahl der Abweichungen. 'berichte' in der Reihenfolge der Laeufe."""
    zeilen, anzahl = [], 0

    def abweichungen(fehler):
        return [f'      {name or "Lauf"}: {text}' for name, texte in sorted(fehler.items()) for text in texte]
    for b in berichte:
        fehler = pruefe_lauf(b)
        anzahl += sum(map(len, fehler.values()))
        kopf = f"{b['paket']}, {'mit bestaetigter Regel' if b['regel'] else 'ohne Regel'}"
        zeilen += ['', f'{kopf}: Vergleich je Dokument mit der Referenz',
                   '    Eingabe | Datum | Periode | Aussteller | Dokumentart | Betreff | Pfad | Befund']
        for name in b['referenz']:
            for e in b['dokumente'].get(name) or [{}]:
                zeilen.append(f"    {name} | {e.get('datum', '-')} | {e.get('periode', '-')} | {e.get('aussteller', '-')} | "
                              f"{e.get('dokumentart', '-')} | {e.get('betreff', '-')} | "
                              f"{e.get('ordner', '-')}/{e.get('datei', '-')} | "
                              f"{'ABWEICHUNG' if name in fehler else 'wie Referenz'}")
        zeilen += abweichungen(fehler)
    erstes = {b['regel']: b for b in berichte if b['paket'] == berichte[0]['paket']}
    for b in berichte:
        vorher = erstes[b['regel']]
        if b is vorher:
            continue
        fehler = pruefe_paare(vorher, b)
        anzahl += sum(map(len, fehler.values()))
        gleich = len(vorher['referenz']) - len([n for n in fehler if n in vorher['referenz']])
        zeilen += ['', f"{b['paket']} gegen {vorher['paket']}, {'mit' if b['regel'] else 'ohne'} Regel: "
                       f"{100 * b['dauer_s'] / max(vorher['dauer_s'], 1):.0f} % der Zeit; je Dokument gleich: "
                       f"{gleich} von {len(vorher['referenz'])}" + (' - ABWEICHUNG' if fehler else '')]
        zeilen += abweichungen(fehler)
    zeilen += ['', 'ERGEBNIS: keine Abweichung.' if not anzahl else
               f'ERGEBNIS: {anzahl} Abweichung(en) - Zuordnung NICHT bestaetigt (Exitcode 1).']
    return zeilen, anzahl




def ollama_bereit():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(URL + '/api/tags', timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def ollama_starten(ordner, protokoll):
    """Wie KI-Scan selbst: ein Modell gleichzeitig geladen, nur lokal."""
    exe = Path(ordner) / 'Programm' / 'ollama.exe'
    if not exe.is_file():
        raise SystemExit(f'Ollama nicht gefunden: {exe}')
    env = dict(os.environ, OLLAMA_MODELS=str(Path(ordner) / 'Modelle'), OLLAMA_NO_CLOUD='1', OLLAMA_MAX_LOADED_MODELS='1',
               OLLAMA_NUM_PARALLEL='1', OLLAMA_HOST='127.0.0.1:11434', OLLAMA_DEBUG_LOG_REQUESTS='false')
    proc = subprocess.Popen([str(exe), 'serve'], cwd=exe.parent, env=env, stdout=protokoll, stderr=subprocess.STDOUT)
    ende = time.monotonic() + 90
    while not ollama_bereit():
        if proc.poll() is not None or time.monotonic() > ende:
            proc.kill()
            raise SystemExit('Ollama ist nicht gestartet (siehe ollama.log).')
        time.sleep(1)
    return proc


# ---------------------------------------------------------------- ein Lauf (eigener Prozess je Paket und Variante)
def zuordnen(root, arc, pymupdf):
    """Ergebnisse je Eingabedatei ueber das Auftragsjournal: {Eingabename: [Ergebnis, ...]} und die belegten Pfade."""
    dokumente, belegt = {}, set()
    for journal in sorted((root / 'Programm' / 'Stapel').glob('*.json')):
        daten = json.loads(journal.read_text(encoding='utf-8-sig'))
        liste = dokumente.setdefault(Path(daten.get('eingang') or '').name, [])
        for teil in daten.get('teile', {}).values():
            pdf = Path(teil.get('ziel') or '')
            if not pdf.is_file():
                continue
            belegt.add(pdf.resolve())
            with pymupdf.open(pdf) as d:
                x = arc.xmp_fields(d.get_xml_metadata())
                text = ' '.join(page.get_text() for page in d)
                seiten = len(d)
            nr = re.search(r'Personalnummer\s+00(\d\d)', text)
            ordner = pdf.parent.resolve().relative_to(root.resolve()).as_posix()
            liste.append({'art': teil.get('art', ''), 'ordner': ordner, 'seiten': seiten,
                          'datei': pdf.name.split('_', 1)[-1] if ordner.startswith('02_') else pdf.name,
                          'datum': x.get('documentdate', ''), 'periode': periode(x.get('subject', '')),
                          'aussteller': x.get('provider', ''), 'dokumentart': x.get('documentType', ''),
                          'betreff': x.get('subject', ''), 'inhalt_nr': int(nr.group(1)) if nr else None})
    return dokumente, belegt


class AlteNamen(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Loads the modules of a package up to K23 under their present names.

    Without this, a present name would not be found in the old package but next to this script, and the run would
    silently measure the wrong package.
    """

    def __init__(self, paket):
        import Install_KI_Scan as installer
        self.namen = {Path(neu).stem: Path(alt).stem for alt, neu in installer.RENAMED.items() if (Path(paket) / alt).is_file()}

    def find_spec(self, name, path=None, target=None):
        return importlib.util.spec_from_loader(name, self) if name in self.namen else None

    def create_module(self, spec):
        return importlib.import_module(self.namen[spec.name])

    def exec_module(self, module):
        pass                                                 # already executed under its old name


def einzeln(paket, regel, ziel, simuliert, einstellungen, kategorien=None, tessdata=None):
    sys.path.insert(0, str(Path(paket).resolve()))          # Module des zu messenden Pakets
    sys.path.append(str(HIER))                              # nur fuer die synthetischen Dokumente und die Simulation
    alte = AlteNamen(paket)
    sys.meta_path.insert(0, alte)
    testkategorien = Path(paket) / (alte.namen.get('Selbsttest_Kategorien', 'Selbsttest_Kategorien') + '.json')
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Messlauf-', ignore_cleanup_errors=True) as tmp:
        root = Path(tmp) / 'KI-Scan'
        for name in ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', 'Programm'):
            (root / name).mkdir(parents=True)
        os.environ['KI_SCAN_ROOT'] = str(root)
        shutil.copy(kategorien or testkategorien, root / 'Programm' / 'kategorien.json')
        if tessdata and Path(tessdata).is_dir():           # gleiche OCR-Modelle wie die Installation
            shutil.copytree(tessdata, root / 'Software' / 'tessdata_best')
        if einstellungen:
            shutil.copy(einstellungen, root / 'Programm' / 'ki_scan_v480_einstellungen.json')
        import ki_scan_base as base
        import ki_scan as scan
        import Selbsttest_K23 as k23
        if os.name != 'nt':                                  # nur fuer Simulationslaeufe ausserhalb von Windows
            import Selbsttest_KI_Scan as fx
            scan.publish = fx.portable_publish
        if regel:
            k23.regel_anlegen(base, root)
        pfade = k23.serie(root, 11)
        ereignisse = []

        class Sammler(logging.Handler):
            def emit(self, record):
                if isinstance(record.args, tuple) and len(record.args) == 3:
                    ereignisse.append((record.args[1], json.loads(record.args[2])))
        logging.getLogger().addHandler(Sammler())
        logging.getLogger().setLevel(logging.INFO)
        settings = scan.load_settings(root)
        call = k23.simulation() if simuliert else scan.shared_model(settings)
        aufrufe = []
        echt = call._record

        def merken(rec):
            aufrufe.append(dict(rec))
            echt(rec)
        call._record = merken
        if not simuliert:                                    # definierter Kaltstart
            for m in sorted(scan.required_models(settings)):
                call.api('/api/generate', {'model': m, 'keep_alive': 0})
        start = time.monotonic()
        if hasattr(scan, 'process_group'):
            ok = scan.process_group(pfade, root, call)
        else:                                                # K22: der Waechter verarbeitet eine Datei nach der anderen
            ok = all([scan.process(p, root, call) for p in pfade])
        dauer = time.monotonic() - start
        call.finish()
        import ki_scan_archive as arc
        import pymupdf
        dokumente, belegt = zuordnen(root, arc, pymupdf)
        abgelegt = [p for o in ('01_Fertig', '02_Pruefen') for p in (root / o).rglob('*.pdf')]
        je_modell = {}
        for r in aufrufe:
            if r.get('zweck') == 'stoerung':
                continue
            m = je_modell.setdefault(r['modell'], {'aufrufe': 0, 'ladevorgaenge': 0, 'laden_s': 0.0, 'gesamt_s': 0.0, 'zwecke': {}})
            if not r.get('wiederverwendet'):
                m['aufrufe'] += 1
                m['ladevorgaenge'] += r.get('laden_s', 0) > 1
                m['laden_s'] += r.get('laden_s', 0)
                m['gesamt_s'] += r.get('gesamt_s', 0)
                m['zwecke'][r.get('zweck', '')] = m['zwecke'].get(r.get('zweck', ''), 0) + 1
        fertig = [d for a, d in ereignisse if a in ('Part finished', 'Part indexed review', 'Part review')]
        bericht = {'paket': base.BUILD, 'regel': regel, 'ok': ok, 'simuliert': simuliert,
                   'dauer_s': round(getattr(call, 'sekunden', 0.0) if simuliert else dauer, 1), 'modelle': je_modell,
                   'eskalationen': [d.get('eskalation', []) for d in fertig],
                   'kategorie_quelle': [d.get('kategorie_quelle', '') for d in fertig], 'dokumente': dokumente,
                   'nicht_zugeordnet': sorted(p.name for p in abgelegt if p.resolve() not in belegt),
                   'referenz': referenz(k23.MONATE, k23.ARBEITGEBER_A, k23.ARBEITGEBER_B)}
        Path(ziel).write_text(json.dumps(bericht, ensure_ascii=False, indent=1), encoding='utf-8')
    return 0 if ok else 1


# ---------------------------------------------------------------- Gesamtlauf
def zeile(b):
    modelle = ', '.join(f"{m}: {v['aufrufe']} Aufrufe, {v['ladevorgaenge']}x geladen ({v['laden_s']:.0f} s)"
                        for m, v in sorted(b['modelle'].items()))
    gruende = sorted({g for e in b['eskalationen'] for g in e})
    quellen = {q: b['kategorie_quelle'].count(q) for q in set(b['kategorie_quelle'])}
    return [f"{b['paket']}, {'mit bestaetigter Regel' if b['regel'] else 'ohne Regel'}: {b['dauer_s']:.0f} s "
            f"({sum(map(len, b['dokumente'].values()))} Ergebnisse{'' if b['ok'] else ', UNVOLLSTAENDIG'})",
            '    ' + modelle, '    Eskalationsgruende: ' + (', '.join(gruende) or 'keine'),
            '    Kategorie aus: ' + ', '.join(f'{k or "-"} {v}x' for k, v in sorted(quellen.items()))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--paket', type=Path, action='append', default=[])
    ap.add_argument('--ausgabe', type=Path)
    ap.add_argument('--ollama', type=Path)
    ap.add_argument('--einstellungen', type=Path)
    ap.add_argument('--kategorien', type=Path)
    ap.add_argument('--installation', type=Path)
    ap.add_argument('--tessdata', type=Path)
    ap.add_argument('--simulation', action='store_true')
    ap.add_argument('--einzeln', nargs=3, help=argparse.SUPPRESS)
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    if a.einzeln:
        return einzeln(a.einzeln[0], a.einzeln[1] == 'regel', a.einzeln[2], a.simulation, a.einstellungen, a.kategorien,
                       a.tessdata)
    if a.installation:                                       # nur lesen
        prog = a.installation / 'Programm'
        datei = prog / 'ki_scan_v480_einstellungen.json'
        if not a.einstellungen and datei.is_file():
            a.einstellungen = datei
        if not a.kategorien and (prog / 'kategorien.json').is_file():
            a.kategorien = prog / 'kategorien.json'
        a.tessdata = a.tessdata or a.installation / 'Software' / 'tessdata_best'
        if not a.ollama:
            ordner = json.loads(datei.read_text(encoding='utf-8-sig')).get('ollama_ordner') if datei.is_file() else ''
            a.ollama = Path(ordner) if ordner else a.installation / 'Ollama'
    if not a.paket or not a.ausgabe:
        ap.error('--paket und --ausgabe sind erforderlich')
    a.ausgabe.mkdir(parents=True, exist_ok=True)
    proc = None
    with (a.ausgabe / 'ollama.log').open('ab') as protokoll:
        if not a.simulation:
            if not ollama_bereit():
                if not a.ollama:
                    raise SystemExit('Ollama laeuft nicht. Bitte --ollama ORDNER angeben.')
                proc = ollama_starten(a.ollama, protokoll)
        try:
            berichte = []
            for paket in a.paket:
                for variante in ('ohne', 'regel'):
                    ziel = a.ausgabe / f'lauf-{len(berichte) + 1}.json'
                    args = [sys.executable, '-B', str(Path(__file__).resolve()), '--einzeln', str(paket), variante, str(ziel)]
                    if a.simulation:
                        args.append('--simulation')
                    if a.einstellungen:
                        args += ['--einstellungen', str(a.einstellungen)]
                    if a.kategorien:
                        args += ['--kategorien', str(a.kategorien)]
                    if a.tessdata:
                        args += ['--tessdata', str(a.tessdata)]
                    print(f'Messlauf {paket.name}, {variante} ...', flush=True)
                    env = {k: v for k, v in os.environ.items() if k not in ('KI_SCAN_ROOT', 'KI_SCAN_FEHLERTEST')}
                    env['PYTHONUTF8'] = '1'
                    r = subprocess.run(args, env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
                    (a.ausgabe / f'lauf-{len(berichte) + 1}.log').write_text(r.stdout + r.stderr, encoding='utf-8')
                    if not ziel.is_file():
                        print(r.stdout[-2000:], r.stderr[-2000:])
                        raise SystemExit(f'Messlauf fehlgeschlagen ({paket.name}, {variante}).')
                    berichte.append(json.loads(ziel.read_text(encoding='utf-8')))
        finally:
            if proc is not None:
                proc.terminate()
    zeilen = ['KI-Scan K23 - Messlauf Serienverarbeitung (11 synthetische Monatsabrechnungen)',
              'KI SIMULIERT: Zeiten sind aus dem K22-Praxisprotokoll gerechnet, keine Messung.' if a.simulation
              else 'Echte lokale KI, Modelle vor jedem Lauf entladen.', '']
    for b in berichte:
        zeilen += zeile(b)
    vergleich, abweichungen = auswerten(berichte)
    zeilen += vergleich
    (a.ausgabe / 'Messbericht_K23.txt').write_text('\n'.join(zeilen) + '\n', encoding='utf-8-sig')
    (a.ausgabe / 'Messwerte_K23.json').write_text(json.dumps(berichte, ensure_ascii=False, indent=1), encoding='utf-8')
    print('\n'.join(zeilen))
    return 1 if abweichungen or not all(b['ok'] for b in berichte) else 0


if __name__ == '__main__':
    raise SystemExit(main())
