r"""KI-Scan V4.8.0 Installation und Migration (AP1, F65-F75, R05).

Aufruf aus dem entpackten Paketordner mit der bestehenden KI-Scan-Python-Umgebung:
  python Install_KI_Scan_V480.py --pruefen        Installationsvorpruefung (aendert nichts)
  python Install_KI_Scan_V480.py --vorschau       Dry-Run: zeigt alle geplanten Aenderungen (aendert nichts)
  python Install_KI_Scan_V480.py --installieren   Sicherung, Staging, Tests, Umschaltung, Migration, Pruefung
  python Install_KI_Scan_V480.py --zuruecksetzen  unterbrochene Installation wiederherstellen bzw. auf den Stand vor V4.8.0
                                                   zuruecksetzen (unter V4.8.0 entstandene Daten werden bewahrt, R13)
Optionen: --ziel PFAD (Standard H:\\KI-Scan; fuer die Testinstallation z.B. H:\\KI-Scan-Test)

Ablauf --installieren:
  1. Vorpruefung: Watcher/Verarbeitung, offene Vorgaenge, Sperrdateien, Python, Abhaengigkeiten, Speicher, Konfiguration, Modelle.
  2. Sperren setzen (R13): Watcher-Sperre halten (V4.7.3 und V4.8.0 koennen nicht starten), installation.lock,
     processing.pending.json (V4.7.3 verweigert die Verarbeitung auch nach hartem Abbruch), Zustand in
     Programm\installation.state.json (Phase, Sicherung). Ein Abbruch wird bei --pruefen gemeldet und mit
     --zuruecksetzen behoben.
  3. Sicherung aller betroffenen Programm-, Einstellungs-, Register- und Konfigurationsdateien nach Sicherungen\\V480-<Zeit>.
  4. SHA-256 aller PDFs in 01_Fertig, 02_Pruefen, 03_Originale.
  5. Staging: neue Programmdateien in Programm\\.staging-v480, Regressionstests dort.
  6. Umschaltung als Ganzes; bei jedem Fehler vollstaendige Rueckstellung (kein Mischzustand).
  7. Versionierte, wiederholbare Migrationsschritte (Programm\\migrationen.json).
  8. Nachpruefung: SHA-256 aller PDFs unveraendert, Einstellungen und Module ladbar.
Es werden keine Dokumente veraendert, umbenannt, verschoben, neu erkannt oder neu analysiert (AP1.07).
"""
import argparse
import datetime as dt
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import time
import sys
from pathlib import Path

VERSION = 'KI-Scan V4.8.0'
BUILD = 'V480-K14-20261220'
HERE = Path(__file__).resolve().parent
# K5: Der Installer schreibt keine Bytecode-Dateien (__pycache__) in Programm; eine Rueckstellung hinterlaesst
# damit exakt den gesicherten Dateibestand (gefunden im Test 'harter Abbruch waehrend der Migration').
sys.dont_write_bytecode = True
NEW_FILES = ['ki_scan_base_v480.py', 'ki_scan_ocr_v480.py', 'ki_scan_model_v480.py', 'ki_scan_rules_v480.py', 'ki_scan_naming_v480.py',
             'ki_scan_core_v480.py', 'ki_scan_v480.py', 'ki_scan_scoring_v480.py', 'ki_scan_actions_v480.py', 'ki_scan_gui_v480.py',
             'ki_scan_control_v480.py', 'ki_scan_diagnose_v480.py', 'ki_scan_benchmark_v480.py',
             'Selbsttest_KI_Scan_V480.py', 'Selbsttest_Diagnose_V480.py', 'ki_scan_ursache_v480.py']
BASE_FILES = ['archive_v4.py', 'ki_scan_v45.py', 'ki_scan_v46.py', 'ki_scan_v473.py', 'ki_scan_core_v473.py', 'ki_scan_progress_v473.py',
              'ki_scan_names_v472.py', 'ki_scan_date_v46.py', 'ki_scan_final_v46.py', 'ki_scan_identity_v46_r26.py',
              'ki_scan_ocr_repair_v46.py', 'ki_scan_ocr_v46.py', 'ki_scan_quality_v46_r24.py', 'ki_scan_review_v46.py',
              'ki_scan_text_v46.py', 'ki_scan_scoring_v473.py']
V473_CORE_HASH = '8e6cf5f7f44ce1a2aa2fed40bc2dd7fc96090f106ac14824ca6b5fba5e38d733'
DATA_FILES = ['ki_scan_v473_einstellungen.json', 'ki_scan_v480_einstellungen.json', 'namen_v472.json', 'kategorien.json',
              'kategorie_lernen_v480.json', 'ergaenzungen_v480.json', 'abkuerzungen_v480.json', 'migrationen.json', 'korrekturen_v480.jsonl',
              'kurznamen_v480.json']
OLD_CMDS = ['KI-Scan-V473-starten.cmd', 'KI-Scan-V473-beenden.cmd', 'KI-Scan-V473-Diagnose.cmd', 'KI-Scan-V473-nur-27b.cmd',
            'KI-Scan-V473-Bewertung.cmd', 'KI-Scan-V473-Nachbewertung.cmd', 'KI-Scan-V473-Namen.cmd', 'KI-Scan-V473-Namen-rueckgaengig.cmd']
MODELS = ('qwen3.5/9b', 'qwen3.5/27b')
MIGRATIONS = ['M480-01-einstellungen', 'M480-02-ordner', 'M480-03-ergaenzungsliste', 'M480-04-lernregister', 'M480-05-abkuerzungen',
              'M480-06-startdateien']
STAGING = '.staging-v480'


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def text_hash(path):
    t = Path(path).read_bytes().decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    return hashlib.sha256(t.encode('utf-8')).hexdigest()


class InstallError(RuntimeError):
    pass


# ---------------------------------------------------------------- Vorpruefung (AP1.04)
def watcher_running(prog):
    lock = prog / 'watcher.lock'
    if not lock.exists():
        return False
    f = lock.open('a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                return False
            except OSError:
                return True
        import fcntl
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
            return False
        except OSError:
            return True
    finally:
        f.close()


def ollama_dir(root):
    """Ollama-Ordner: eigener Ordner der Installation oder (Testinstallation) Einstellung ollama_ordner."""
    for name in ('ki_scan_v480_einstellungen.json',):
        try:
            v = json.loads((root / 'Programm' / name).read_text(encoding='utf-8-sig')).get('ollama_ordner')
            if v:
                return Path(v)
        except (OSError, ValueError):
            pass
    return root / 'Ollama'


def detect(root):
    prog = root / 'Programm'
    if (prog / 'ki_scan_v480.py').exists():
        return 'V4.8.0'
    if (prog / 'ki_scan_v473.py').exists():
        return 'V4.7.3' if text_hash(prog / 'ki_scan_v473.py') == V473_CORE_HASH else 'V4.7.3-veraendert'
    if prog.exists() and any(prog.glob('ki_scan_v4*.py')):
        return 'aelter'
    return 'neu'


def archive_pdfs(root):
    out = []
    for name in ('01_Fertig', '02_Pruefen', '03_Originale'):
        folder = root / name
        if folder.is_dir():
            out += sorted(p for p in folder.rglob('*.pdf') if p.is_file())
    return out


def preflight(root, require_models=True):
    """Gibt (fehler, hinweise, info) zurueck. Fehler verhindern die Installation."""
    prog = root / 'Programm'
    errors, notes, info = [], [], {'ausgangsversion': detect(root)}
    v = info['ausgangsversion']
    if v in ('V4.7.3-veraendert', 'aelter'):
        errors.append(f'Ausgangsversion {v}: nur ein unveraendertes V4.7.3 wird migriert (zuerst V4.7.3 installieren oder Abweichung klaeren)')
    if watcher_running(prog):
        errors.append('KI-Scan laeuft (watcher.lock belegt). Zuerst beenden.')
    state = read_state(prog)
    if state:
        errors.append(f"Unterbrochene Installation (Phase {state.get('phase')}). Mit --zuruecksetzen wiederherstellen.")
    elif (prog / 'installation.lock').exists():
        errors.append('Installationssperre vorhanden (vorherige Installation nicht abgeschlossen?). Inhalt pruefen.')
    if (prog / 'processing.pending.json').exists() and not state:
        errors.append('Offener Verarbeitungsvorgang (processing.pending.json). Zuerst pruefen und klaeren.')
    for p in (prog / 'Stapel').glob('*.json') if (prog / 'Stapel').is_dir() else []:
        try:
            if json.loads(p.read_text(encoding='utf-8')).get('status') == 'laufend':
                errors.append(f'Unterbrochener Stapel {p.stem}. Zuerst fortsetzen oder als geklaert markieren.')
        except (OSError, ValueError):
            errors.append(f'Stapeljournal unlesbar: {p.name}')
    if (root / '00_Eingang').is_dir() and any((root / '00_Eingang').glob('*.pdf')):
        notes.append('Im Eingang liegen PDFs; sie werden erst nach der Installation verarbeitet.')
    best = root / 'Software' / 'tessdata_best'
    if best.is_dir():  # R17: optionale best-Modelle brauchen configs und tessconfigs
        sys.path.insert(0, str(HERE))
        try:
            import ki_scan_ocr_v480 as kocr
            missing_best = kocr.tessdata_problems(best, ('deu', 'eng', 'fra', 'ita'))
        except ImportError:
            missing_best = []  # Module fehlen: wird unten als fehlende Abhaengigkeit gemeldet
        if missing_best:
            notes.append('Software\\tessdata_best unvollstaendig (' + ', '.join(missing_best) + '): Ordner configs und tessconfigs '
                         'aus C:\\Program Files\\Tesseract-OCR\\tessdata kopieren. Bis dahin OCR mit Standardmodellen.')
    info['python'] = sys.version.split()[0]
    if sys.version_info < (3, 11):
        errors.append('Python 3.11 oder neuer erforderlich')
    missing = []
    for mod in ('pymupdf', 'zxingcpp', 'PIL', 'jsonschema', 'tkinter'):
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        errors.append('Fehlende Python-Pakete: ' + ', '.join(missing))
    tess = Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe') if os.name == 'nt' else shutil.which('tesseract')
    if not tess or not Path(tess).exists():
        errors.append('Tesseract nicht gefunden')
    else:
        try:
            langs = subprocess.run([str(tess), '--list-langs'], capture_output=True, text=True, timeout=30).stdout.split()
            if 'deu' not in langs:
                errors.append('Tesseract-Sprache Deutsch (deu) fehlt')
            info['tesseract_sprachen'] = [x for x in ('deu', 'eng', 'fra', 'ita') if x in langs]
        except (OSError, subprocess.SubprocessError):
            errors.append('Tesseract nicht ausfuehrbar')
    for name in ('kategorien.json',):
        if v != 'neu' and not (prog / name).exists():
            errors.append(f'{name} fehlt')
    if (prog / 'kategorien.json').exists():
        sys.path.insert(0, str(HERE))
        try:
            import archive_v4
            archive_v4.load(prog / 'kategorien.json')
        except Exception as exc:
            errors.append('kategorien.json ungueltig: ' + type(exc).__name__)
    for name in ('namen_v472.json', 'ki_scan_v473_einstellungen.json', 'ki_scan_v480_einstellungen.json'):
        p = prog / name
        if p.exists():
            try:
                json.loads(p.read_text(encoding='utf-8-sig'))
            except ValueError:
                errors.append(f'{name} unlesbar')
    if require_models:
        lib = ollama_dir(root) / 'Modelle' / 'manifests' / 'registry.ollama.ai' / 'library'
        absent = [m for m in MODELS if not (lib / m).exists()]
        if absent:
            errors.append('KI-Modelle fehlen: ' + ', '.join(absent))
    need = sum((prog / f).stat().st_size for f in BASE_FILES + NEW_FILES + DATA_FILES if (prog / f).exists())
    need += sum((HERE / f).stat().st_size for f in NEW_FILES + BASE_FILES if (HERE / f).exists()) * 2
    need = int(need * 1.5) + 50 * 1024 * 1024
    free = shutil.disk_usage(root if root.exists() else root.anchor).free
    info['speicher_benoetigt_mb'] = round(need / 1e6, 1)
    info['speicher_frei_mb'] = round(free / 1e6, 1)
    if free < need:
        errors.append(f'Zu wenig Speicher: benoetigt {need / 1e6:.0f} MB, frei {free / 1e6:.0f} MB')
    for f in BASE_FILES:
        src, dst = HERE / f, prog / f
        if dst.exists() and src.exists() and text_hash(src) != text_hash(dst):
            errors.append(f'{f} weicht vom Auslieferungsstand ab (lokal veraendert?)')
    info['archiv_pdfs'] = len(archive_pdfs(root))
    return errors, notes, info


# ---------------------------------------------------------------- Plan (AP1.06)
def plan(root):
    prog = root / 'Programm'
    files = []
    for f in NEW_FILES + BASE_FILES:
        dst = prog / f
        if not dst.exists():
            files.append((f, 'neu'))
        elif text_hash(dst) != text_hash(HERE / f):
            files.append((f, 'aktualisiert'))
    done = read_migrations(prog)
    dirs = [d for d in ('Programm/Stapel', 'Programm/Korrektur-Sicherungen', 'Programm/Pruefabschluss', 'Sicherungen')
            if not (root / d).exists()]
    cfg = {}
    try:
        cfg = json.loads((prog / 'kategorien.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        pass
    for r in cfg.get('routes', {}).values():
        first = (r.get('path') or [''])[0]
        if first and first != '{entity}' and not (root / '01_Fertig' / first).exists():
            d = '01_Fertig/' + first
            if d not in dirs:
                dirs.append(d)
    backups = [f for f in BASE_FILES + NEW_FILES + DATA_FILES + OLD_CMDS if (prog / f).exists()]
    return {'dateien': files, 'migrationen_offen': [m for m in MIGRATIONS if m not in done], 'ordner_neu': dirs,
            'sicherung': backups, 'einstellungen': settings_preview(prog),
            'metadaten': 'Bestehende PDFs, XMP-Daten und Pruefdateien werden nur gelesen (Ergaenzungsliste); nichts wird veraendert.'}


def settings_preview(prog):
    sys.path.insert(0, str(HERE))
    import ki_scan_base_v480 as kbase
    old = {}
    for name in ('ki_scan_v480_einstellungen.json', 'ki_scan_v473_einstellungen.json'):
        try:
            old = json.loads((prog / name).read_text(encoding='utf-8-sig'))
            break
        except (OSError, ValueError):
            continue
    merged = kbase.validate_settings({k: v for k, v in old.items()})
    return {'uebernommen': {k: v for k, v in old.items() if not k.startswith('_')},
            'neu_mit_standard': {k: v for k, v in kbase.DEFAULTS.items() if k not in old}, 'ergebnis': merged}


def read_migrations(prog):
    try:
        return set(json.loads((prog / 'migrationen.json').read_text(encoding='utf-8')).get('ausgefuehrt', {}))
    except (OSError, ValueError):
        return set()


# ---------------------------------------------------------------- Migrationen (AP1.03, idempotent)
def migrate(root, log):
    prog = root / 'Programm'
    sys.path.insert(0, str(prog))
    import ki_scan_base_v480 as kbase
    state_path = prog / 'migrationen.json'
    state = kbase.read_json(state_path, {}) or {}
    state.setdefault('ausgefuehrt', {})

    def done(mid, result):
        state['ausgefuehrt'][mid] = {'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'version': VERSION, 'build': BUILD, 'ergebnis': result}
        kbase.atomic_json(state_path, state)
        log(f'{mid}: {result}')
    if 'M480-01-einstellungen' not in state['ausgefuehrt']:
        target = prog / kbase.SETTINGS_FILE
        old = kbase.read_json(prog / 'ki_scan_v473_einstellungen.json', {}) or {}
        present = kbase.read_json(target, {}) or {}   # z.B. Testinstallation mit ollama_ordner (R05): hat Vorrang
        source = {**old, **present}
        merged = {**{k: v for k, v in source.items() if k.startswith('_')}, **kbase.validate_settings(source)}
        kbase.atomic_json(target, merged)
        done('M480-01-einstellungen', f'{len(old)} Werte aus V4.7.3 und {len(present)} vorhandene Werte uebernommen, '
                                      'neue Schalter mit Standardwerten')
    if 'M480-02-ordner' not in state['ausgefuehrt']:
        import archive_v4
        cfg = archive_v4.load(prog / 'kategorien.json')
        created = kbase.ensure_dirs(root, cfg)
        for d in ('Stapel', 'Korrektur-Sicherungen', 'Pruefabschluss'):
            (prog / d).mkdir(exist_ok=True)
        done('M480-02-ordner', 'neu: ' + (', '.join(created) or 'keine'))
    if 'M480-03-ergaenzungsliste' not in state['ausgefuehrt']:
        import ki_scan_actions_v480 as actions
        items = actions.supplement_list(root)   # liest nur
        path = prog / kbase.SUPPLEMENT_FILE
        data = kbase.read_json(path, {}) or {}
        data.setdefault('eintraege', {})
        data.setdefault('bewusst_unbekannt', {})
        for it in items:
            data['eintraege'].setdefault('migration:' + hashlib.sha256(str(it['pdf']).encode()).hexdigest()[:16],
                                         {'pfad': str(it['pdf']), 'grund': it['grund'], 'status': 'offen', 'zeit': 'Migration V4.8.0'})
        kbase.atomic_json(path, data)
        done('M480-03-ergaenzungsliste', f"{sum(i['grund'] == 'DATUM_OFFEN' for i in items)} offene Daten, "
                                         f"{sum(i['grund'] != 'DATUM_OFFEN' for i in items)} Abweichungen Dateiname/XMP (nur gelistet)")
    if 'M480-04-lernregister' not in state['ausgefuehrt']:
        path = prog / kbase.CATEGORY_MEMORY
        if not path.exists():
            kbase.atomic_json(path, {'version': 1, 'eintraege': {}})
        done('M480-04-lernregister', 'Kategorie-Gedaechtnis leer angelegt (kein Lernen aus dem Altbestand, R01)')
    if 'M480-05-abkuerzungen' not in state['ausgefuehrt']:
        path = prog / 'abkuerzungen_v480.json'
        if not path.exists():
            kbase.atomic_json(path, {'hinweis': 'Nur freigegebene Eintraege wirken, und nur mit Einstellung abkuerzungen=true.',
                                     'eintraege': {}, 'freigegeben': {}})
        done('M480-05-abkuerzungen', 'Abkuerzungsregister leer, ausgeschaltet')
    if 'M480-06-startdateien' not in state['ausgefuehrt']:
        write_cmds(root)
        done('M480-06-startdateien', 'Startdateien V4.8.0 geschrieben')
    if 'M480-07-standardwerte-k4' not in state['ausgefuehrt']:
        # R16: Standardwerte wie V4.7.3 fuer Erkennungsumfang und Datumssuche. Nur Werte, die noch auf dem
        # bisherigen Standard (K1-K3) stehen, werden umgestellt; bewusst gewaehlte Werte bleiben.
        target = prog / kbase.SETTINGS_FILE
        data = kbase.read_json(target, {}) or {}
        changed = []
        for key, old_default, new_default in (('erste_seite_zuerst', True, False), ('datum_27b_versuche', 1, 'unbegrenzt')):
            if key not in data or (data[key] == old_default and type(data[key]) is type(old_default)):
                data[key] = new_default
                changed.append(f'{key}={new_default}')
        kbase.atomic_json(target, {**{k: v for k, v in data.items() if k.startswith('_')}, **kbase.validate_settings(data)})
        done('M480-07-standardwerte-k4', 'umgestellt: ' + (', '.join(changed) or 'keine (Werte bewusst gesetzt)'))
    if 'M480-08-ocr-modelle' not in state['ausgefuehrt']:
        import ki_scan_ocr_v480 as kocr
        settings = kbase.read_json(prog / kbase.SETTINGS_FILE, {}) or {}
        best = root / 'Software' / 'tessdata_best'
        missing = kocr.tessdata_problems(best, ('deu', 'eng', 'fra', 'ita')) if best.is_dir() else ['Software/tessdata_best']
        note = ('vollstaendig' if not missing else 'unvollstaendig: ' + ', '.join(missing))
        if settings.get('ocr_modelle') == 'best' and missing:
            log('WARNUNG (R17): ocr_modelle=best, aber ' + note + '. Bis zur Ergaenzung arbeitet die OCR mit den Standardmodellen.')
        done('M480-08-ocr-modelle', 'tessdata_best ' + note)
    if 'M480-09-startdateien-k5' not in state['ausgefuehrt']:
        write_cmds(root)  # K5-04: neue Startdatei Textebene-pruefen; bestehende V4.8.0-Startdateien werden neu geschrieben
        done('M480-09-startdateien-k5', 'Startdateien V4.8.0 (K5) geschrieben')
    if 'M480-10-startdateien-k10' not in state['ausgefuehrt']:
        write_cmds(root)  # K10: Startdateien Details-Auswertung und Ursachenanalyse
        done('M480-10-startdateien-k10', 'Startdateien V4.8.0 (K10) geschrieben')
    if 'M480-11-dateinamen-k11' not in state['ausgefuehrt']:
        # K11: leeres Kurznamensregister; Laengen des ganzen Dateinamens (Ziel 60, Obergrenze 80) und Rechtsform-Entfernung
        # nur ergaenzen, wenn noch nicht gesetzt. Bestehende Archivdateien werden nicht umbenannt.
        path = prog / 'kurznamen_v480.json'
        if not path.exists():
            kbase.atomic_json(path, {'version': 1, 'hinweis': 'Kurznamen gelten nur fuer kuenftige Dateinamen.', 'eintraege': {}})
        target = prog / kbase.SETTINGS_FILE
        data = kbase.read_json(target, {}) or {}
        added = [k for k in ('dateiname_ziellaenge', 'dateiname_obergrenze', 'rechtsform_entfernen') if k not in data]
        for k in added:
            data[k] = kbase.DEFAULTS[k]
        kbase.atomic_json(target, {**{k: v for k, v in data.items() if k.startswith('_')}, **kbase.validate_settings(data)})
        done('M480-11-dateinamen-k11', 'Kurznamensregister leer angelegt; ergaenzt: ' + (', '.join(added) or 'keine'))
    if 'M480-12-fahrzeug-dateiname-k12' not in state['ausgefuehrt']:
        # K12: Fahrzeug im Dateinamen (Standard basismodell), nur ergaenzen, wenn noch nicht gesetzt
        target = prog / kbase.SETTINGS_FILE
        data = kbase.read_json(target, {}) or {}
        added = 'fahrzeug_im_dateinamen' not in data
        data.setdefault('fahrzeug_im_dateinamen', kbase.DEFAULTS['fahrzeug_im_dateinamen'])
        kbase.atomic_json(target, {**{k: v for k, v in data.items() if k.startswith('_')}, **kbase.validate_settings(data)})
        done('M480-12-fahrzeug-dateiname-k12', 'fahrzeug_im_dateinamen ' + ('ergaenzt (basismodell)' if added else 'bereits gesetzt'))
    return state


def write_cmds(root):
    prog = root / 'Programm'
    py = Path(sys.executable)  # dieselbe Python-Umgebung, mit der installiert wurde (R05: keine fest hinterlegten Pfade)
    pyw = py.with_name('pythonw.exe') if py.with_name('pythonw.exe').exists() else py

    def cmd(name, line, pause=True):
        body = f'@echo off\r\ncd /d "{prog}"\r\n{line}\r\n' + ('pause\r\n' if pause else '')
        (prog / name).write_bytes(body.encode('ascii', errors='strict'))
    run = f'"{py}" -B'
    cmd('KI-Scan-V480-Oberflaeche.cmd', f'start "" "{pyw}" -B "{prog / "ki_scan_gui_v480.py"}"', pause=False)
    cmd('KI-Scan-V480-starten.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}"')
    cmd('KI-Scan-V480-beenden.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --stop')
    cmd('KI-Scan-V480-Status.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --status')
    cmd('KI-Scan-V480-fortsetzen.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --fortsetzen')
    cmd('KI-Scan-V480-als-geklaert-markieren.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --zuruecksetzen')
    cmd('KI-Scan-V480-Diagnose.cmd', f'{run} "{prog / "ki_scan_diagnose_v480.py"}"')
    cmd('KI-Scan-V480-Vergleichstest.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --vergleichstest')
    cmd('KI-Scan-V480-Vergleichstest-vorbereiten.cmd', f'{run} "{prog / "ki_scan_benchmark_v480.py"}" --vorbereiten "{root / "06_Bewertung"}"')
    cmd('KI-Scan-V480-OCR-Benchmark.cmd', f'{run} "{prog / "ki_scan_benchmark_v480.py"}" --ocr "{root / "06_Bewertung" / "OCR-Benchmark"}"')
    cmd('KI-Scan-V480-Textebene-pruefen.cmd', f'{run} "{prog / "ki_scan_benchmark_v480.py"}" --textebene "{root / "06_Bewertung"}"')
    cmd('KI-Scan-V480-Namen.cmd', f'{run} "{prog / "ki_scan_control_v480.py"}" --namen')
    cmd('KI-Scan-V480-Selbsttest.cmd', f'{run} "{prog / "Selbsttest_KI_Scan_V480.py"}" --windows "{prog / "kategorien.json"}"')
    # K10: Ursachenanalyse (lokal, aendert keine Verarbeitung) und Auswertung vorhandener Vergleichstest-Details
    ev = root / '06_Bewertung'
    cmd('KI-Scan-V480-Details-Auswertung.cmd', f'{run} "{prog / "ki_scan_ursache_v480.py"}" --details neueste "{ev}"')
    cmd('KI-Scan-V480-Ursachenanalyse-ohne-KI.cmd', f'{run} "{prog / "ki_scan_ursache_v480.py"}" --ohne-ki "{ev}"')
    cmd('KI-Scan-V480-Ursachenanalyse-mit-KI.cmd', f'{run} "{prog / "ki_scan_ursache_v480.py"}" "{ev}" --mit-v473')


# ---------------------------------------------------------------- Sicherung, Staging, Umschaltung, Rollback
V48_DATA = ['ki_scan_v480_einstellungen.json', 'kategorie_lernen_v480.json', 'ergaenzungen_v480.json', 'abkuerzungen_v480.json',
            'migrationen.json', 'kurznamen_v480.json']
V48_DIRS = ['Korrekturen', 'Korrektur-Sicherungen', 'Wiederholungen', 'Stapel', 'Pruefabschluss']
STATE = 'installation.state.json'
MARKER = 'processing.pending.json'
FAULT = os.environ.get('KI_SCAN_INSTALL_FEHLER', '')


def _fault(phase):
    if FAULT and FAULT.split(':')[0] == phase:
        if FAULT.endswith(':exit'):
            os._exit(9)  # harter Abbruch fuer den Test (R13)
        raise InstallError('Fehlertest in Phase ' + phase)


WRITE_WAIT_S = 60  # Wartezeit auf eine laufende Korrektur (R13.1)


def _lock_file(path, wait_s):
    """Exklusive OS-Sperre auf Byte 0 (gleiches Verfahren wie ki_scan_base_v480.write_lock und der Watcher)."""
    existed = path.exists()
    handle = path.open('a+b')
    if not existed:  # bestehende Sperrdateien (z.B. leere watcher.lock von V4.7.3) bleiben unveraendert
        handle.write(b'0')
        handle.flush()
    deadline = time.monotonic() + wait_s
    while True:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except OSError:
            if time.monotonic() >= deadline:
                handle.close()
                return None
            time.sleep(0.2)


def _unlock_file(handle):
    try:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


class Guard:
    """R13/R13.1: Waehrend Installation und Rollback
    - haelt der Installer die Watcher-Sperre (V4.7.3 und V4.8.0 koennen nicht starten),
    - haelt er die gemeinsame Schreibsperre schreiben.lock (keine V4.8.0-Korrektur, kein Rueckgaengig, keine
      Wiederherstellung und keine Ablage laeuft gleichzeitig; eine laufende Korrektur wird abgewartet),
    - liegt installation.lock (V4.8.0-Programme pruefen sie unter der Schreibsperre und schreiben nicht),
    - liegt processing.pending.json mit Installationsvermerk (V4.7.3 verweigert den Start auch nach hartem Abbruch).
    Nach hartem Abbruch bleiben Sperrdatei, Vermerk und Zustandsdatei bestehen, bis --zuruecksetzen laeuft."""
    LOCKS = ('watcher.lock', 'schreiben.lock')

    def __init__(self, prog, purpose, existed=None):
        self.prog, self.purpose, self.handles = prog, purpose, {}
        self.existed = existed if existed is not None else {n: (prog / n).exists() for n in self.LOCKS}

    def __enter__(self):
        w = _lock_file(self.prog / 'watcher.lock', 0)
        if w is None:
            self._cleanup()
            raise InstallError('KI-Scan laeuft (Watcher-Sperre belegt). Zuerst beenden.')
        self.handles['watcher.lock'] = w
        s = _lock_file(self.prog / 'schreiben.lock', WRITE_WAIT_S)
        if s is None:
            self._release()
            raise InstallError('Ein Korrektur- oder Schreibvorgang (Oberflaeche) ist aktiv. Bitte abschliessen und erneut starten.')
        self.handles['schreiben.lock'] = s
        info = {'zweck': self.purpose, 'seit': dt.datetime.now().isoformat(timespec='seconds'), 'pid': os.getpid()}
        (self.prog / 'installation.lock').write_text(json.dumps(info), encoding='utf-8')
        if not (self.prog / MARKER).exists():
            (self.prog / MARKER).write_text(json.dumps({'installation': self.purpose, **info}), encoding='utf-8')
        return self

    def release_files(self):
        (self.prog / 'installation.lock').unlink(missing_ok=True)
        m = self.prog / MARKER
        if m.exists() and 'installation' in m.read_text(encoding='utf-8'):
            m.unlink()

    def _release(self):
        for name in reversed(list(self.handles)):
            _unlock_file(self.handles.pop(name))
        self._cleanup()

    def _cleanup(self):
        for name in self.LOCKS:
            if not self.existed.get(name, True):
                try:
                    (self.prog / name).unlink(missing_ok=True)  # vom Installer angelegt: wieder entfernen
                except OSError:
                    pass  # unter Windows von anderem Prozess geoeffnet: bleibt bestehen (harmlos)

    def __exit__(self, *exc):
        self._release()
        return False


def save_state(prog, **state):
    data = {**read_state(prog), **state, 'zeit': dt.datetime.now().isoformat(timespec='seconds')}
    tmp = prog / (STATE + '.tmp')
    tmp.write_text(json.dumps(data, indent=1), encoding='utf-8')
    os.replace(tmp, prog / STATE)


def read_state(prog):
    try:
        return json.loads((prog / STATE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def backup(root, items, log):
    prog = root / 'Programm'
    target = root / 'Sicherungen' / ('V480-Installation-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    target.mkdir(parents=True, exist_ok=False)
    manifest = {'version_vorher': detect(root), 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'dateien': {}}
    for f in items:
        src = prog / f
        shutil.copy2(src, target / f)
        if sha(src) != sha(target / f):
            raise InstallError('Sicherung fehlerhaft: ' + f)
        manifest['dateien'][f] = sha(src)
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    log(f'Sicherung: {target} ({len(items)} Dateien)')
    return target


def restore(root, backup_dir, added, log, keep_changed=False):
    """Programmdateien zurueck. keep_changed (spaeterer Rollback, R13): Daten, die unter V4.8.0 entstanden oder
    seither geaendert wurden, gehen nicht verloren: sie bleiben bzw. werden in einen Rollback-Ordner verschoben."""
    prog = root / 'Programm'
    manifest = json.loads((backup_dir / 'manifest.json').read_text(encoding='utf-8'))
    after = manifest.get('nach_installation', {})
    keep_dir = root / 'Sicherungen' / ('V480-Rollback-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    kept = []
    for f, h in manifest['dateien'].items():
        if keep_changed and f in DATA_FILES and (prog / f).exists() and f in after and sha(prog / f) != after[f]:
            keep_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup_dir / f, keep_dir / (f + '.vor-V480'))
            kept.append(f)  # unter V4.8.0 geaendert (z.B. gelernte Aliasse): aktueller Stand bleibt
            continue
        tmp = prog / ('.' + f + '.restore')
        shutil.copy2(backup_dir / f, tmp)
        if sha(tmp) != h:
            raise InstallError('Sicherung beschaedigt: ' + f)
        os.replace(tmp, prog / f)
    for f in added:
        if f not in manifest['dateien']:
            (prog / f).unlink(missing_ok=True)
    moved = []
    for name in DATA_FILES + V48_DIRS:
        p = prog / name
        if name in manifest['dateien'] or not p.exists():
            continue
        if keep_changed:
            keep_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(keep_dir / name))
            moved.append(name)
        elif p.is_file():
            p.unlink()
    for f in os.listdir(prog):
        if f.startswith('KI-Scan-V480-') and f.endswith('.cmd'):
            (prog / f).unlink()
    shutil.rmtree(prog / STAGING, ignore_errors=True)
    if kept or moved:
        log(f'V4.8.0-Daten bewahrt in {keep_dir}: verschoben {moved or "-"}; behalten (unter V4.8.0 geaendert) {kept or "-"}')
    log('Rueckstellung auf den gesicherten Stand abgeschlossen.')
    return {'behalten': kept, 'verschoben': moved, 'ordner': str(keep_dir) if (kept or moved) else ''}


def run_tests(stage, root, log):
    mode = '--windows' if os.name == 'nt' else '--portable'
    for script, args in (('Selbsttest_KI_Scan_V480.py', [mode, str(root / 'Programm' / 'kategorien.json')]),
                         ('Selbsttest_Diagnose_V480.py', [])):
        r = subprocess.run([sys.executable, '-B', str(stage / script), *args], cwd=stage, capture_output=True, text=True, timeout=3600,
                           env=dict(os.environ, KI_SCAN_ROOT=str(root)))
        if r.returncode:
            log((r.stdout or '')[-2000:] + (r.stderr or '')[-2000:])
            raise InstallError(f'Regressionstest fehlgeschlagen: {script}')
        log(f'{script}: ' + (r.stdout.strip().splitlines() or ['ok'])[-1])


def install(root, log=print, require_models=True, fail_after_switch=False, run_selftests=True):
    root = Path(root)
    prog = root / 'Programm'
    errors, notes, info = preflight(root, require_models)
    for n in notes:
        log('Hinweis: ' + n)
    if errors:
        raise InstallError('Vorpruefung nicht bestanden:\n  - ' + '\n  - '.join(errors))
    if info['ausgangsversion'] == 'neu':
        for d in ('Programm', 'Sicherungen'):
            (root / d).mkdir(parents=True, exist_ok=True)
        if not (prog / 'kategorien.json').exists():
            shutil.copy2(HERE / 'kategorien.json', prog / 'kategorien.json')
        log('Neuinstallation: Ordnerstruktur und Kategorien angelegt.')
    p = plan(root)
    (root / 'Sicherungen').mkdir(exist_ok=True)
    added, bdir = [], None
    with Guard(prog, 'Installation V4.8.0') as guard:
        try:
            save_state(prog, phase='sicherung', version=VERSION, build=BUILD, sperren_vorhanden=guard.existed)
            bdir = backup(root, p['sicherung'], log)
            added = [f for f in NEW_FILES + BASE_FILES if not (prog / f).exists()]
            save_state(prog, phase='staging', sicherung=str(bdir), hinzugefuegt=added)
            before = {str(x): sha(x) for x in archive_pdfs(root)}
            log(f'SHA-256 von {len(before)} Archiv-PDFs erfasst.')
            stage = prog / STAGING
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir()
            for f in NEW_FILES + BASE_FILES + ['kategorien.json']:
                shutil.copy2(HERE / f, stage / f)
                if sha(HERE / f) != sha(stage / f):
                    raise InstallError('Staging fehlerhaft: ' + f)
            if run_selftests:
                run_tests(stage, root, log)
            save_state(prog, phase='umschaltung')
            for i, f in enumerate(NEW_FILES + BASE_FILES):
                tmp = prog / ('.' + f + '.new')
                shutil.copy2(stage / f, tmp)
                os.replace(tmp, prog / f)
                if i == 3:
                    _fault('umschaltung')
            if fail_after_switch:
                raise InstallError('Simulierter Fehler nach der Umschaltung')
            save_state(prog, phase='migration')
            migrate(root, log)
            _fault('migration')
            for c in OLD_CMDS:
                if (prog / c).exists():
                    (prog / c).unlink()  # gesichert; verhindert versehentlichen Start der alten Version
            after = {str(x): sha(x) for x in archive_pdfs(root)}
            changed = [k for k, v in before.items() if after.get(k) != v]
            if changed:
                raise InstallError(f'{len(changed)} Archiv-PDF(s) veraendert oder fehlen')
            sys.path.insert(0, str(prog))
            for m in ('ki_scan_base_v480', 'ki_scan_v480', 'ki_scan_actions_v480', 'ki_scan_diagnose_v480'):
                importlib.import_module(m)
            import ki_scan_base_v480 as kbase
            kbase.load_settings(root)
            manifest = json.loads((bdir / 'manifest.json').read_text(encoding='utf-8'))
            manifest['nach_installation'] = {f: sha(prog / f) for f in DATA_FILES if (prog / f).is_file()}
            (bdir / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
            shutil.rmtree(stage, ignore_errors=True)
            (prog / STATE).unlink(missing_ok=True)
            guard.release_files()
            log(f'Installation abgeschlossen. Archiv-PDFs unveraendert ({len(after)}). Sicherung: {bdir}')
            return bdir
        except Exception:
            if bdir is not None:
                log('FEHLER - stelle den vorherigen Zustand wieder her ...')
                restore(root, bdir, added, log)
            (prog / STATE).unlink(missing_ok=True)
            guard.release_files()
            raise


def recover_interrupted(root, log=print):
    """R13: Nach hartem Abbruch einer Installation den gesicherten Stand wiederherstellen."""
    prog = Path(root) / 'Programm'
    state = read_state(prog)
    if not state:
        return False
    with Guard(prog, 'Wiederherstellung nach Abbruch', state.get('sperren_vorhanden')):
        if state.get('sicherung') and Path(state['sicherung']).exists():
            restore(Path(root), Path(state['sicherung']), state.get('hinzugefuegt', []), log)
        shutil.rmtree(prog / STAGING, ignore_errors=True)
        (prog / STATE).unlink(missing_ok=True)
    (prog / 'installation.lock').unlink(missing_ok=True)
    m = prog / MARKER
    if m.exists() and 'installation' in m.read_text(encoding='utf-8'):
        m.unlink()
    log(f"Unterbrochene Installation (Phase {state.get('phase')}) zurueckgesetzt.")
    return True


def rollback(root, log=print, name=None):
    """Stellt den Stand vor V4.8.0 wieder her (Standard: juengste Sicherung, die vor V4.8.0 angelegt wurde) oder eine
    bestimmte Sicherung. Unter V4.8.0 entstandene Lern- und Korrekturdaten werden bewahrt (R13).
    Nach einem harten Abbruch einer Installation wird zuerst der Abbruch zurueckgesetzt."""
    root = Path(root)
    prog = root / 'Programm'
    if read_state(prog):
        return recover_interrupted(root, log)
    backups = sorted((root / 'Sicherungen').glob('V480-Installation-*'))
    if name:
        backups = [b for b in backups if b.name == name]
    else:
        older = [b for b in backups if not json.loads((b / 'manifest.json').read_text(encoding='utf-8'))['version_vorher'].startswith('V4.8')]
        backups = older or backups
    if not backups:
        raise InstallError('Keine passende V4.8.0-Installationssicherung gefunden')
    bdir = backups[-1]
    if (prog / 'installation.lock').exists():
        raise InstallError('Installationssperre vorhanden; laufende Installation zuerst beenden')
    if (prog / MARKER).exists() and 'installation' not in (prog / MARKER).read_text(encoding='utf-8'):
        raise InstallError('Offener Verarbeitungsvorgang; zuerst klaeren')
    manifest = json.loads((bdir / 'manifest.json').read_text(encoding='utf-8'))
    added = [f for f in NEW_FILES if f not in manifest['dateien']]
    with Guard(prog, 'Rollback V4.8.0') as guard:
        result = restore(root, bdir, added, log, keep_changed=True)
        guard.release_files()
    log(f'Zurueckgesetzt auf {manifest["version_vorher"]} (Sicherung {bdir.name}). Dokumente wurden nicht veraendert.')
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    for a in ('--pruefen', '--vorschau', '--installieren', '--zuruecksetzen'):
        g.add_argument(a, action='store_true')
    p.add_argument('--ziel', type=Path, default=Path(r'H:\KI-Scan'))
    p.add_argument('--sicherung', help='Name einer bestimmten Sicherung fuer --zuruecksetzen')
    a = p.parse_args(argv)
    root = a.ziel
    test_root = root.name.lower() != 'ki-scan'
    if test_root:
        print(f'Testinstallation in {root} (R05): eigene Ordner, eigene Startdateien.')
    try:
        if a.pruefen:
            errors, notes, info = preflight(root)
            print(json.dumps(info, ensure_ascii=False, indent=1))
            for n in notes:
                print('Hinweis:', n)
            print('Vorpruefung bestanden.' if not errors else 'Vorpruefung NICHT bestanden:\n  - ' + '\n  - '.join(errors))
            return 1 if errors else 0
        if a.vorschau:
            errors, notes, info = preflight(root)
            print(json.dumps({'vorpruefung': {'fehler': errors, 'hinweise': notes, **info}, 'plan': plan(root)},
                             ensure_ascii=False, indent=1, default=str))
            return 0
        if a.installieren:
            install(root)
            return 0
        rollback(root, name=a.sicherung)
        return 0
    except InstallError as exc:
        print('ABBRUCH:', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
