r"""KI-Scan V4.8.0 Installation und Migration (AP1, F65-F75, R05).

Aufruf aus dem entpackten Paketordner mit der bestehenden KI-Scan-Python-Umgebung:
  python Install_KI_Scan.py --pruefen        Installationsvorpruefung (aendert nichts)
  python Install_KI_Scan.py --vorschau       Dry-Run: zeigt alle geplanten Aenderungen (aendert nichts)
  python Install_KI_Scan.py --installieren   Sicherung, Staging, Tests, Umschaltung, Migration, Pruefung
  python Install_KI_Scan.py --zuruecksetzen  unterbrochene Installation wiederherstellen bzw. auf den Stand vor V4.8.0
                                                   zuruecksetzen (unter V4.8.0 entstandene Daten werden bewahrt, R13)
Optionen: --ziel PFAD (Standard H:\\KI-Scan; fuer die Testinstallation z.B. H:\\KI-Scan-Test)
          --archiv PFAD, --ollama PFAD (nur fuer eine neue Installation, mit --pruefen, --vorschau oder --installieren)

Neue Installation, zum Beispiel:
  python Install_KI_Scan.py --installieren --ziel H:\ScanToPaperless --archiv H:\DigitalDocuments --ollama H:\KI-Scan\Ollama
Der Archivordner steht danach in Programm\archive_location.json.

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
import contextlib
import sqlite3
import traceback
import os
import re
import shutil
import subprocess
import time
import sys
import tempfile
from pathlib import Path

VERSION = 'KI-Scan V4.8.0'
BUILD = 'V480-K24-20261229'
HERE = Path(__file__).resolve().parent
# K5: Der Installer schreibt keine Bytecode-Dateien (__pycache__) in Programm; eine Rueckstellung hinterlaesst
# damit exakt den gesicherten Dateibestand (gefunden im Test 'harter Abbruch waehrend der Migration').
sys.dont_write_bytecode = True
NEW_FILES = ['ki_scan_base.py', 'ki_scan_ocr.py', 'ki_scan_model.py', 'ki_scan_rules.py', 'ki_scan_naming.py',
             'ki_scan_core.py', 'ki_scan.py', 'ki_scan_scoring.py', 'ki_scan_actions.py', 'ki_scan_gui.py',
             'ki_scan_control.py', 'ki_scan_diagnose.py', 'ki_scan_benchmark.py',
             'Selbsttest_KI_Scan.py', 'Selbsttest_Kategorien.json', 'Selbsttest_Diagnose.py', 'ki_scan_ursache.py',
             # K15: Unterkategorien, Lernregeln, Archivverwaltung, Oberflaechenteil
             'ki_scan_categories.py', 'ki_scan_learning.py', 'ki_scan_archive.py', 'ki_scan_gui_archive.py',
             # K16: lokale Datenbank (SQLite), Bestandsmigration und Archiv-Neuanalyse
             'ki_scan_db.py', 'ki_scan_bestand.py', 'ki_scan_gui_reanalysis.py',
             'ki_scan_bestandspruefung.py', 'Selbsttest_Pruefbericht.py',
             # K22: temporaere Auftragsdateien, Dokument-IDs, Betriebssicherheit, Regressionstests
             'ki_scan_temp.py', 'ki_scan_ids.py', 'ki_scan_betrieb.py', 'ki_scan_rollen.py', 'Selbsttest_K22.py',
             'Test_K18_T_Ordnervorschau.py', 'Selbsttest_K23.py',
             # K24: shared basics of the AI analysis; the other two are V4.7 files whose imports changed
             'analysis_basics.py', 'ki_scan_names.py', 'ki_scan_progress.py', 'pdf_check.py', 'pdf_update.py',
             'possible_duplicates.py', 'history.py', 'document_types.py', 'document_types_gui.py',
             'archive_location.py', 'sender_folders.py', 'sender_folder_move.py', 'sender_folders_gui.py',
             'pdf_fields.py', 'name_template.py', 'name_template_gui.py', 'stored_file.py',
             'filing_decision.py', 'hidden_text.py', 'set_aside.py',
             'set_aside_gui.py', 'category_review.py', 'category_review_gui.py']
BASE_FILES = ['archive_routing.py', 'ki_scan_date.py']
# Names of the program files up to K23. The update backs these files up, installs the new names and then removes the old
# ones, so that an installation never holds both sets; a rollback brings them back from the backup.
RENAMED = {
    'archive_v4.py': 'archive_routing.py', 'ki_scan_v480.py': 'ki_scan.py', 'ki_scan_date_v46.py': 'ki_scan_date.py',
    'ki_scan_names_v472.py': 'ki_scan_names.py', 'ki_scan_progress_v473.py': 'ki_scan_progress.py',
    'ki_scan_gui_k15_v480.py': 'ki_scan_gui_archive.py', 'ki_scan_gui_k16_v480.py': 'ki_scan_gui_reanalysis.py',
    'Selbsttest_Kategorien_V480.json': 'Selbsttest_Kategorien.json',
    **{f'ki_scan_{name}_v480.py': f'ki_scan_{name}.py' for name in (
        'actions', 'archive', 'base', 'benchmark', 'bestand', 'bestandspruefung', 'betrieb', 'categories', 'control', 'core',
        'db', 'diagnose', 'gui', 'ids', 'learning', 'model', 'naming', 'ocr', 'rollen', 'rules', 'scoring', 'temp', 'ursache')},
    **{f'Selbsttest_{name}_V480.py': f'Selbsttest_{name}.py' for name in ('Diagnose', 'K22', 'K23', 'KI_Scan', 'Pruefbericht')}}
# Program files of V4.6 to V4.7.3 without a successor. They need modules that no longer exist under their old names.
REMOVED = ['Install_KI_Scan_V473.py', 'Install_KI_Scan_V4732.py', 'Selbsttest_Diagnose_V4732.py', 'Selbsttest_KI_Scan_V473.py',
           'ki_scan_analysis_v46.py', 'ki_scan_category_v46.py', 'ki_scan_control_v473.py', 'ki_scan_core_v473.py',
           'ki_scan_diagnose_v4732.py', 'ki_scan_final_v46.py', 'ki_scan_identity_v46_r26.py', 'ki_scan_ocr_repair_v46.py',
           'ki_scan_ocr_v46.py', 'ki_scan_quality_v46_r24.py', 'ki_scan_retry_v46.py', 'ki_scan_review_v46.py',
           'ki_scan_scoring_v473.py', 'ki_scan_text_v46.py', 'ki_scan_v45.py', 'ki_scan_v46.py', 'ki_scan_v473.py']
OLD_FILES = [*RENAMED, *REMOVED]
V473_CORE_HASH = '8e6cf5f7f44ce1a2aa2fed40bc2dd7fc96090f106ac14824ca6b5fba5e38d733'
DATA_FILES = ['ki_scan_v473_einstellungen.json', 'ki_scan_v480_einstellungen.json', 'namen_v472.json', 'kategorien.json',
              'kategorie_lernen_v480.json', 'ergaenzungen_v480.json', 'abkuerzungen_v480.json', 'migrationen.json', 'korrekturen_v480.jsonl',
              'kurznamen_v480.json', 'namensprofile_v480.json', 'document_types.json', 'archive_location.json', 'sender_folders.json',
              # K15 (Sicherung/Rueckstellung; der Archivindex ist ein Zwischenspeicher und wird neu aufgebaut)
              'kategorien_benutzer_v480.json', 'ablageregeln_v480.json', 'archivbestand_v480.json', 'abgleich_offen_v480.json']
OLD_CMDS = ['KI-Scan-V473-starten.cmd', 'KI-Scan-V473-beenden.cmd', 'KI-Scan-V473-Diagnose.cmd', 'KI-Scan-V473-nur-27b.cmd',
            'KI-Scan-V473-Bewertung.cmd', 'KI-Scan-V473-Nachbewertung.cmd', 'KI-Scan-V473-Namen.cmd', 'KI-Scan-V473-Namen-rueckgaengig.cmd']
MODELS = ('qwen3.5/9b', 'qwen3.5/27b')
MIGRATIONS = ['M480-01-einstellungen', 'M480-02-ordner', 'M480-03-ergaenzungsliste', 'M480-04-lernregister', 'M480-05-abkuerzungen',
              'M480-06-startdateien', 'M480-07-standardwerte-k4', 'M480-08-ocr-modelle', 'M480-09-startdateien-k5',
              'M480-10-startdateien-k10', 'M480-11-dateinamen-k11', 'M480-12-fahrzeug-dateiname-k12', 'M480-13-k15',
              'M480-14-k16-datenbank']
DB_FILE = 'ki_scan_v480.sqlite'
K15_SETTINGS = ('regeln_direkt', 'unterkategorien_automatisch', 'freigegebene_hauptkategorien', 'ki_kandidaten_max', 'abgleich_aktiv',
                'abgleich_intervall')
SETTINGS_FILE = 'ki_scan_v480_einstellungen.json'
STAGING = '.staging-v480'


def sha(path):
    s = os.path.abspath(str(path))
    if os.name == 'nt' and not s.startswith('\\\\'):   # K22 (F11): auch Pfade ueber 260 Zeichen pruefen
        s = '\\\\?\\' + s
    with open(s, 'rb') as f:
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
    # The update removes this file. Next to ki_scan.py it means that an older package went back to V4.7.3.
    if (prog / 'ki_scan_v473.py').exists():
        return 'V4.7.3' if text_hash(prog / 'ki_scan_v473.py') == V473_CORE_HASH else 'V4.7.3-veraendert'
    if (prog / 'ki_scan.py').exists():
        return 'V4.8.0'
    if prog.exists() and any(prog.glob('ki_scan_v4*.py')):
        return 'aelter'
    return 'neu'


def installed_build(root):
    """K15: installierter Build (z.B. V480-K14-20261220), nur gelesen."""
    prog = Path(root) / 'Programm'
    # Both names exist only if an older package was installed over a newer one; then the old name is the running program.
    p = prog / 'ki_scan_base_v480.py'
    if not p.exists():
        if (prog / 'ki_scan_v473.py').exists():     # V4.7.3 is the running program, see detect
            return ''
        p = prog / 'ki_scan_base.py'
    try:
        m = re.search(r"^BUILD = '([^']+)'", p.read_text(encoding='utf-8'), re.M)
        return m.group(1) if m else ''
    except OSError:
        return ''


def location():
    """The module that knows where the filed documents are."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import archive_location
    return archive_location


def archive_list(root):
    """K15 (T01/T06): relative Pfade und SHA-256 aller PDFs in 01_Fertig, 02_Pruefen, 03_Originale. Nur lesen."""
    root = Path(root)
    return {location().short_path(root, p): sha(p) for p in archive_pdfs(root)}


def inventar(root):
    """K23 (F05): alle Dateien einer Installation (ohne .venv, __pycache__ und Sperrdateien) mit SHA-256. Nur lesen."""
    out = {}
    basis = os.path.abspath(str(root))
    if os.name == 'nt' and not basis.startswith('\\\\'):
        basis = '\\\\?\\' + basis
    if not os.path.isdir(basis):
        raise InstallError(f'Ordner nicht gefunden: {root}')

    def fehler(exc):
        raise InstallError(f'Ordner nicht lesbar ({exc.__class__.__name__}); Bestandsvergleich nicht moeglich.')

    for ordner, unter, dateien in os.walk(basis, onerror=fehler):
        unter[:] = sorted(u for u in unter if u.lower() not in ('.venv', '__pycache__'))
        for name in sorted(dateien):
            if name.lower().endswith(('.lock', '.pyc')):
                continue
            voll = os.path.join(ordner, name)
            rel = os.path.relpath(voll, basis).replace(os.sep, '/')
            try:
                out[rel] = sha(voll)
            except OSError as exc:
                out[rel] = 'nicht lesbar: ' + exc.__class__.__name__
    return out


def inventar_summe(dateien):
    return hashlib.sha256(json.dumps(sorted(dateien.items()), ensure_ascii=False).encode('utf-8', 'surrogatepass')).hexdigest()


def bereiche(namen):
    """Nur Anzahlen je oberstem Ordner; keine Dateinamen in Protokollen."""
    out = {}
    for n in namen:
        b = n.split('/', 1)[0] if '/' in n else '(Hauptordner)'
        out[b] = out.get(b, 0) + 1
    return out


def archive_compare(before, after):
    return {'unveraendert': sum(1 for k, v in before.items() if after.get(k) == v),
            'geaendert': sorted(k for k, v in before.items() if k in after and after[k] != v),
            'fehlt': sorted(k for k in before if k not in after), 'neu': sorted(k for k in after if k not in before)}


def archive_pdfs(root):
    out = []
    for folder in (location().folder(root), root / '02_Pruefen', root / '03_Originale'):
        if folder.is_dir():
            out += sorted(p for p in folder.rglob('*.pdf') if p.is_file())
    return out


def preflight(root, require_models=True, archive=None, ollama=None):
    """Gibt (fehler, hinweise, info) zurueck. Fehler verhindern die Installation."""
    prog = root / 'Programm'
    errors, notes, info = [], [], {'ausgangsversion': detect(root)}
    v = info['ausgangsversion']
    if v in ('V4.7.3-veraendert', 'aelter'):
        errors.append(f'Ausgangsversion {v}: nur ein unveraendertes V4.7.3 wird migriert (zuerst V4.7.3 installieren oder Abweichung klaeren)')
    if v != 'neu' and (archive or ollama):
        errors.append('--archiv und --ollama gelten nur fuer eine neue Installation. Diese Installation hat ihre eigenen Einstellungen.')
    if ollama and not ollama.is_absolute():
        errors.append('--ollama braucht einen vollstaendigen Pfad')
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
            import ki_scan_ocr as kocr
            missing_best = kocr.tessdata_problems(best, ('deu', 'eng', 'fra', 'ita'))
        except ImportError:
            missing_best = []  # Module fehlen: wird unten als fehlende Abhaengigkeit gemeldet
        if missing_best:
            notes.append('Software\\tessdata_best unvollstaendig (' + ', '.join(missing_best) + '): Ordner configs und tessconfigs '
                         'aus C:\\Program Files\\Tesseract-OCR\\tessdata kopieren. Bis dahin OCR mit Standardmodellen.')
    info['python'] = sys.version.split()[0]
    try:   # K16: SQLite aus der Standardbibliothek, WAL und FTS5
        import sqlite3
        con = sqlite3.connect(':memory:')
        info['sqlite'] = sqlite3.sqlite_version
        try:
            con.execute('CREATE VIRTUAL TABLE t USING fts5(x)')
            info['sqlite_fts5'] = True
        except sqlite3.OperationalError:
            info['sqlite_fts5'] = False
            notes.append('SQLite ohne FTS5: die Volltextsuche nutzt die Ersatzsuche (langsamer, gleiche Treffer).')
        con.close()
    except ImportError:
        errors.append('Python-Modul sqlite3 fehlt')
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
            import archive_routing
            archive_routing.load(prog / 'kategorien.json')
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
        lib = (ollama or ollama_dir(root)) / 'Modelle' / 'manifests' / 'registry.ollama.ai' / 'library'
        absent = [m for m in MODELS if not (lib / m).exists()]
        if absent:
            errors.append('KI-Modelle fehlen: ' + ', '.join(absent))
    need = sum((prog / f).stat().st_size for f in BASE_FILES + NEW_FILES + OLD_FILES + DATA_FILES if (prog / f).exists())
    need += sum((HERE / f).stat().st_size for f in NEW_FILES + BASE_FILES if (HERE / f).exists()) * 2
    need = int(need * 1.5) + 50 * 1024 * 1024
    free = shutil.disk_usage(root if root.exists() else root.anchor or '.').free
    info['speicher_benoetigt_mb'] = round(need / 1e6, 1)
    info['speicher_frei_mb'] = round(free / 1e6, 1)
    if free < need:
        errors.append(f'Zu wenig Speicher: benoetigt {need / 1e6:.0f} MB, frei {free / 1e6:.0f} MB')
    for f in BASE_FILES:
        for name in (f, *(old for old, new in RENAMED.items() if new == f)):
            src, dst = HERE / f, prog / name
            if dst.exists() and src.exists() and text_hash(src) != text_hash(dst):
                errors.append(f'{name} weicht vom Auslieferungsstand ab (lokal veraendert?)')
    if v == 'neu':
        text = location().problem_for_new(root, archive) if archive else \
            'Eine neue Installation braucht den Ordner fuer die abgelegten Dokumente, zum Beispiel --archiv H:\\DigitalDocuments'
    else:
        text = location().problem(root)
    if text:
        errors.append(text)
    else:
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
        if first and first != '{entity}' and not location().is_separate(root) and not (location().folder(root) / first).exists():
            d = '01_Fertig/' + first
            if d not in dirs:
                dirs.append(d)
    replaced = [f for f in OLD_FILES if (prog / f).exists()]
    backups = [f for f in BASE_FILES + NEW_FILES + DATA_FILES + OLD_CMDS if (prog / f).exists()] + replaced
    backups += startdateien(prog)   # K19: vorhandene Startdateien sichern - eine Rueckstellung stellt sie wieder her
    return {'dateien': files, 'entfernt': replaced, 'migrationen_offen': [m for m in MIGRATIONS if m not in done], 'ordner_neu': dirs,
            'sicherung': backups, 'einstellungen': settings_preview(prog),
            'metadaten': 'Bestehende PDFs, XMP-Daten und Pruefdateien werden nur gelesen (Ergaenzungsliste); nichts wird veraendert.'}


def settings_preview(prog):
    sys.path.insert(0, str(HERE))
    import ki_scan_base as kbase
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
    import ki_scan_base as kbase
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
        import archive_routing
        cfg = archive_routing.load(prog / 'kategorien.json')
        created = kbase.ensure_dirs(root, cfg)
        for d in ('Stapel', 'Korrektur-Sicherungen', 'Pruefabschluss'):
            (prog / d).mkdir(exist_ok=True)
        done('M480-02-ordner', 'neu: ' + (', '.join(created) or 'keine'))
    if 'M480-03-ergaenzungsliste' not in state['ausgefuehrt']:
        import ki_scan_actions as actions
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
        import ki_scan_ocr as kocr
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
    if 'M480-13-k15' not in state['ausgefuehrt']:
        # K15 (A10): neue Schalter nur ergaenzen; eigene Unterkategorien in separater Datei (kategorien.json bleibt
        # unveraendert); Standardroute Pensionskasse nur ohne gleichwertige Route; K14-Kategorie-Gedaechtnis als
        # Altbestand (nie als Regel). KEINE Analyse, Umbenennung oder XMP-Aenderung bestehender PDFs; der
        # Archivbestand fuer den Explorer-Abgleich entsteht erst beim ersten Start (nur Bericht).
        import archive_routing
        import ki_scan_categories as kcats
        import ki_scan_learning as klearn
        target = prog / kbase.SETTINGS_FILE
        data = kbase.read_json(target, {}) or {}
        added = [k for k in K15_SETTINGS if k not in data]
        for k in added:
            data[k] = kbase.DEFAULTS[k]
        kbase.atomic_json(target, {**{k: v for k, v in data.items() if k.startswith('_')}, **kbase.validate_settings(data)})
        user = prog / kcats.USER_FILE
        udata = kcats.load_user(root)
        before_routes = set(udata['routen'])
        pk = kcats.ensure_pension_route(udata, archive_routing.load(prog / 'kategorien.json'), root)
        if not user.exists() or set(udata['routen']) != before_routes:
            kbase.atomic_json(user, udata)
        kcats.load_config(root)   # Gueltigkeit der zusammengefuehrten Kategorien pruefen
        legacy_n = klearn.migrate_legacy(root)
        done('M480-13-k15', f"Schalter ergaenzt: {', '.join(added) or 'keine'}; Pensionskasse: "
                            f"{'neu ' + pk if pk and pk not in before_routes and pk == kcats.PK_ID else ('vorhanden (' + str(pk) + ')' if pk else 'keine Hauptkategorie Finanzen')}; "
                            f"Kategorie-Gedaechtnis K14 als Altbestand: {legacy_n} Eintraege; Archiv-PDFs unveraendert")
    if 'M480-14-k16-datenbank' not in state['ausgefuehrt']:
        # K16: lokale Datenbank Programm\ki_scan_v480.sqlite (WAL, FTS5 sofern verfuegbar). Lernregister, Pruefliste,
        # Bestand und Index aus den JSON-Dateien verlustfrei uebernehmen (Rueckvergleich); JSON-Dateien bleiben liegen.
        # Danach Integritaetspruefung und erste Sicherung. Keine PDF-Aenderung, keine KI-Analyse.
        import ki_scan_db as kdb
        existed = kdb.path(root).exists()
        with kdb.connect(root):
            pass                       # legt Schema an und uebernimmt bei neuer Datenbank die JSON-Register
        report = kdb.migrate_json(root)  # wiederholbar; bereits uebernommene, unveraenderte Dateien werden uebersprungen
        problems = kdb.check(root, full=True)
        if problems:
            raise InstallError('Datenbank nach der Migration fehlerhaft: ' + '; '.join(problems))
        kdb.backup(root, 'vor-migration')
        m = kdb.meta(root)
        summary = ', '.join(f"{k}: {v.get('status')}" + (f" (+{v['neu']})" if v.get('neu') else '')
                            + (f", Konflikte {len(v['konflikte'])}" if v.get('konflikte') else '') for k, v in report.items())
        done('M480-14-k16-datenbank', f"Datenbank {'vorhanden' if existed else 'angelegt'}, FTS5 {'ja' if m.get('fts5') == '1' else 'nein'}; "
                                      f"JSON-Uebernahme: {summary or 'keine JSON-Register'}; Integritaet ok; Sicherung angelegt")
    else:
        # Bei jeder weiteren Installation: seit der letzten Uebernahme geaenderte JSON-Register (z.B. nach Rueckstellung
        # und Weiterarbeit mit K15) ergaenzen - nur neue Eintraege, abweichende werden gemeldet, nichts ueberschrieben.
        import ki_scan_db as kdb
        existed = kdb.path(root).exists()
        report = kdb.migrate_json(root)
        merged = {k: v for k, v in report.items() if v.get('status') == 'uebernommen'}
        if not existed:
            log('Datenbank fehlte und wurde neu angelegt; JSON-Register uebernommen ('
                + (', '.join(sorted(json.loads(kdb.meta(root).get('json_migration') or '{}'))) or 'keine') + ').')
        if merged:
            kdb.backup(root, 'vor-migration')
            log('Datenbank: JSON-Register seit der letzten Uebernahme geaendert, ergaenzt: '
                + ', '.join(f"{k} +{v['neu']}" + (f" (Konflikte {len(v['konflikte'])}: Datenbank behalten)" if v['konflikte'] else '')
                            for k, v in merged.items()))
    return state


def startdateien(prog):
    return sorted(p.name for p in Path(prog).glob('KI-Scan-V480-*.cmd'))


def write_cmds(root):
    prog = root / 'Programm'
    py = Path(sys.executable)  # dieselbe Python-Umgebung, mit der installiert wurde (R05: keine fest hinterlegten Pfade)
    pyw = py.with_name('pythonw.exe') if py.with_name('pythonw.exe').exists() else py

    def cmd(name, line, pause=True):
        # K22 (F32): UTF-8-Konsole, damit Umlaute in Pfaden und Meldungen erhalten bleiben
        body = f'@echo off\r\nchcp 65001 >nul\r\nset PYTHONUTF8=1\r\ncd /d "{prog}"\r\n{line}\r\n' + ('pause\r\n' if pause else '')
        (prog / name).write_bytes(body.encode('utf-8'))
    run = f'"{py}" -B'
    cmd('KI-Scan-V480-Oberflaeche.cmd', f'start "" "{pyw}" -B "{prog / "ki_scan_gui.py"}"', pause=False)
    cmd('KI-Scan-V480-starten.cmd', f'{run} "{prog / "ki_scan_control.py"}"')
    cmd('KI-Scan-V480-beenden.cmd', f'{run} "{prog / "ki_scan_control.py"}" --stop')
    cmd('KI-Scan-V480-Status.cmd', f'{run} "{prog / "ki_scan_control.py"}" --status')
    cmd('KI-Scan-V480-fortsetzen.cmd', f'{run} "{prog / "ki_scan_control.py"}" --fortsetzen')
    cmd('KI-Scan-V480-als-geklaert-markieren.cmd', f'{run} "{prog / "ki_scan_control.py"}" --zuruecksetzen')
    cmd('KI-Scan-V480-Diagnose.cmd', f'{run} "{prog / "ki_scan_diagnose.py"}"')
    cmd('KI-Scan-V480-Vergleichstest.cmd', f'{run} "{prog / "ki_scan_control.py"}" --vergleichstest')
    cmd('KI-Scan-V480-Vergleichstest-vorbereiten.cmd', f'{run} "{prog / "ki_scan_benchmark.py"}" --vorbereiten "{root / "06_Bewertung"}"')
    cmd('KI-Scan-V480-OCR-Benchmark.cmd', f'{run} "{prog / "ki_scan_benchmark.py"}" --ocr "{root / "06_Bewertung" / "OCR-Benchmark"}"')
    cmd('KI-Scan-V480-Textebene-pruefen.cmd', f'{run} "{prog / "ki_scan_benchmark.py"}" --textebene "{root / "06_Bewertung"}"')
    cmd('KI-Scan-V480-Namen.cmd', f'{run} "{prog / "ki_scan_control.py"}" --namen')
    cmd('KI-Scan-V480-Selbsttest.cmd', f'{run} "{prog / "Selbsttest_KI_Scan.py"}" --windows')
    # K10: Ursachenanalyse (lokal, aendert keine Verarbeitung) und Auswertung vorhandener Vergleichstest-Details
    ev = root / '06_Bewertung'
    cmd('KI-Scan-V480-Details-Auswertung.cmd', f'{run} "{prog / "ki_scan_ursache.py"}" --details neueste "{ev}"')
    cmd('KI-Scan-V480-Ursachenanalyse-ohne-KI.cmd', f'{run} "{prog / "ki_scan_ursache.py"}" --ohne-ki "{ev}"')
    cmd('KI-Scan-V480-Ursachenanalyse-mit-KI.cmd', f'{run} "{prog / "ki_scan_ursache.py"}" "{ev}"')


# ---------------------------------------------------------------- Sicherung, Staging, Umschaltung, Rollback
V48_DATA = ['ki_scan_v480_einstellungen.json', 'kategorie_lernen_v480.json', 'ergaenzungen_v480.json', 'abkuerzungen_v480.json',
            'migrationen.json', 'kurznamen_v480.json', 'kategorien_benutzer_v480.json', 'ablageregeln_v480.json',
            'archivbestand_v480.json', 'abgleich_offen_v480.json', 'archivindex_v480.json', 'namensprofile_v480.json',
            'document_types.json', 'archive_location.json', 'sender_folders.json']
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
    """Exklusive OS-Sperre auf Byte 0 (gleiches Verfahren wie ki_scan_base.write_lock und der Watcher)."""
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
        self._share_lock(s)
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

    def _share_lock(self, handle):
        """K16: Die gehaltene Schreibsperre in der prozessinternen Verwaltung von ki_scan_base vermerken, damit
        Schritte innerhalb der Installation (Datenbanksicherung, Uebernahme) wieder eintreten statt zu warten."""
        self._shared = None
        try:
            sys.path.insert(0, str(HERE))
            import ki_scan_base as kb
        except ImportError:
            return
        key = str((self.prog / 'schreiben.lock').resolve())
        if key not in kb._WriteLock._held:
            kb._WriteLock._held[key] = [handle, 1]
            self._shared = (kb, key)

    def _unshare_lock(self):
        shared = getattr(self, '_shared', None)
        if shared:
            kb, key = shared
            kb._WriteLock._held.pop(key, None)
            self._shared = None

    def _release(self):
        self._unshare_lock()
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
    manifest = {'version_vorher': detect(root), 'build_vorher': installed_build(root), 'build_neu': BUILD,
                'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'dateien': {},
                # K15: vorher bestehende Datenordner (Korrekturen, Stapel ...) bleiben bei einer Rueckstellung an Ort
                'ordner_vorher': [d for d in V48_DIRS if (prog / d).is_dir()]}
    for f in items:
        src = prog / f
        shutil.copy2(src, target / f)
        if sha(src) != sha(target / f):
            raise InstallError('Sicherung fehlerhaft: ' + f)
        manifest['dateien'][f] = sha(src)
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    log(f'Sicherung: {target} ({len(items)} Dateien)')
    return target


def backup_db(root, bdir, log):
    """K16: Datenbank vor dem Update sichern, ohne sie zu veraendern:
    1. bytegenaue Kopie der Datenbankdateien (inkl. -wal) unter der exklusiven Installationssperre, bevor irgendein
       Programmteil die Datenbank oeffnet - Grundlage der exakten Rueckstellung bei Fehler oder hartem Abbruch;
    2. zusaetzlich eine geprufte Sicherung ueber die SQLite-Backup-API nach Sicherungen\\Datenbank (vor-update).
    Ohne Datenbank (Update von K14/K15): Vermerk 'keine'."""
    manifest = json.loads((bdir / 'manifest.json').read_text(encoding='utf-8'))
    src = Path(root) / 'Programm' / DB_FILE
    if not src.exists():
        manifest['datenbank'] = None
    else:
        target = bdir / 'Datenbank'
        target.mkdir(exist_ok=True)
        files = {}
        for suffix in ('', '-wal'):
            p = src.with_name(src.name + suffix)
            if p.exists():
                shutil.copy2(p, target / p.name)
                if sha(p) != sha(target / p.name):
                    raise InstallError('Datenbanksicherung fehlerhaft: ' + p.name)
                files[p.name] = sha(p)
        manifest['datenbank'] = {'dateien': files}
        sys.path.insert(0, str(HERE))
        import ki_scan_db as kdb
        api = kdb.backup(root, 'vor-update', record=False)
        manifest['datenbank']['backup_api'] = api.name if api else ''
        log(f'Datenbank gesichert (bytegenau und ueber die Backup-API, geprueft): {api.name if api else "-"}')
    (bdir / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    return manifest['datenbank']


def restore_db(root, bdir, log):
    """Nach Installationsfehler oder hartem Abbruch: Datenbank bytegenau auf den Stand vor dem Update. Bestand vorher
    keine Datenbank, wird eine waehrend des Versuchs angelegte beiseitegelegt (nicht geloescht)."""
    try:
        manifest = json.loads((Path(bdir) / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    if 'datenbank' not in manifest:
        return
    prog = Path(root) / 'Programm'
    cur = prog / DB_FILE
    info = manifest['datenbank']
    if info is None:
        present = [cur.with_name(cur.name + sfx) for sfx in ('', '-wal', '-shm') if cur.with_name(cur.name + sfx).exists()]
        if present:
            aside = Path(bdir) / 'Datenbank-aus-Installationsversuch'
            aside.mkdir(exist_ok=True)
            for p in present:
                shutil.move(str(p), str(aside / p.name))
            log('Waehrend des Installationsversuchs angelegte Datenbank beiseitegelegt.')
        return
    files = info.get('dateien') or {}
    for name, h in files.items():
        if sha(Path(bdir) / 'Datenbank' / name) != h:
            raise InstallError('Datenbanksicherung beschaedigt: ' + name)
    for sfx in ('-wal', '-shm'):
        p = cur.with_name(cur.name + sfx)
        if p.name not in files:
            p.unlink(missing_ok=True)
    for name in files:
        tmp = prog / ('.' + name + '.restore')
        shutil.copy2(Path(bdir) / 'Datenbank' / name, tmp)
        os.replace(tmp, prog / name)
    log('Datenbank bytegenau auf den Stand vor dem Update zurueckgesetzt.')


def restore(root, backup_dir, added, log, keep_changed=False):
    """Programmdateien zurueck. keep_changed (spaeterer Rollback, R13): Daten, die unter V4.8.0 entstanden oder
    seither geaendert wurden, gehen nicht verloren: sie bleiben bzw. werden in einen Rollback-Ordner verschoben."""
    prog = root / 'Programm'
    manifest = json.loads((backup_dir / 'manifest.json').read_text(encoding='utf-8'))
    after = manifest.get('nach_installation', {})
    keep_dir = root / 'Sicherungen' / ('V480-Rollback-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    kept = []
    for f, h in manifest['dateien'].items():
        if keep_changed and f == SETTINGS_FILE and (prog / f).exists() and f in after and sha(prog / f) != after[f]:
            # K15: Werte bekannter Schalter bleiben, neue Schalter (der neueren Version) entfallen - sonst lehnt die
            # aeltere Version die Einstellungsdatei ab. Der aktuelle Stand wird vollstaendig bewahrt.
            keep_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(prog / f, keep_dir / (f + '.nach-Installation'))
            old = json.loads((backup_dir / f).read_text(encoding='utf-8-sig'))
            cur = json.loads((prog / f).read_text(encoding='utf-8-sig'))
            merged = {k: (cur[k] if k in cur else v) for k, v in old.items()}
            tmp = prog / ('.' + f + '.restore')
            tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding='utf-8')
            os.replace(tmp, prog / f)
            kept.append(f + ' (nur bekannte Schalter)')
            continue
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
    # K15: Innerhalb von V4.8.0 (z.B. K15 -> K14) bleiben die Datenordner (Korrekturjournal, Stapel ...) immer an Ort -
    # das Journal ist zwischen den Builds kompatibel, spaetere Korrekturen bleiben damit ruecknehmbar.
    dirs_before = V48_DIRS if manifest.get('version_vorher', '').startswith('V4.8') else manifest.get('ordner_vorher', [])
    for name in DATA_FILES + V48_DIRS:
        p = prog / name
        if name in manifest['dateien'] or name in dirs_before or not p.exists():
            continue
        if keep_changed:
            keep_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(keep_dir / name))
            moved.append(name)
        elif p.is_file():
            p.unlink()
    # K19: gesicherte Startdateien sind oben zurueckgeschrieben. Entfernt werden nur neu entstandene - und nur, wenn die
    # Sicherung Startdateien enthaelt oder der Stand davor kein V4.8.0 war (aeltere Sicherungen enthalten keine).
    gesichert = [f for f in manifest['dateien'] if f.startswith('KI-Scan-V480-') and f.endswith('.cmd')]
    if gesichert or not manifest.get('version_vorher', '').startswith('V4.8'):
        for f in startdateien(prog):
            if f not in manifest['dateien']:
                (prog / f).unlink()
    shutil.rmtree(prog / STAGING, ignore_errors=True)
    if kept or moved:
        log(f'V4.8.0-Daten bewahrt in {keep_dir}: verschoben {moved or "-"}; behalten (unter V4.8.0 geaendert) {kept or "-"}')
    log('Rueckstellung auf den gesicherten Stand abgeschlossen.')
    return {'behalten': kept, 'verschoben': moved, 'ordner': str(keep_dir) if (kept or moved) else ''}


def restore_unlisted(root, backup_dir, log):
    """Bring back V4.7.3 files that the installer of an older backup did not know and left in the program folder.

    A later update removed them, so only its backup contains them. V4.7.3 does not start without them.
    """
    prog = root / 'Programm'
    restored = []
    for later in sorted((root / 'Sicherungen').glob('V480-Installation-*')):
        if later.name <= backup_dir.name or not (later / 'manifest.json').is_file():
            continue
        hashes = json.loads((later / 'manifest.json').read_text(encoding='utf-8'))['dateien']
        for f in REMOVED:
            if f not in hashes or (prog / f).exists():
                continue
            tmp = prog / ('.' + f + '.restore')
            shutil.copy2(later / f, tmp)
            if sha(tmp) != hashes[f]:
                raise InstallError('Sicherung beschaedigt: ' + f)
            os.replace(tmp, prog / f)
            restored.append(f)
    if restored:
        log(f'Aus spaeteren Sicherungen ergaenzt: {restored}')


class Protokoll:
    """K20: Vollstaendiges Protokoll (UTF-8 mit BOM, damit Windows-Editoren und PowerShell Umlaute richtig anzeigen)."""

    def __init__(self, root, art, ausgabe):
        self.ausgabe, self.pfad, self.f = ausgabe, None, None
        if not (Path(root) / 'Programm').is_dir():
            return
        try:
            d = Path(root) / 'Sicherungen' / 'Installationsprotokolle'
            d.mkdir(parents=True, exist_ok=True)
            self.pfad = d / f'{art}-{dt.datetime.now():%Y%m%d-%H%M%S-%f}.log'
            self.f = self.pfad.open('x', encoding='utf-8-sig', errors='backslashreplace')
        except OSError:
            self.pfad = None
        self.datei(f'{art} {VERSION} {BUILD}; Python {sys.version.split()[0]}; {sys.platform}; Ziel {root}')

    def __call__(self, text):
        self.datei(text)
        self.ausgabe(text)

    def datei(self, text):
        if self.f:
            self.f.write(f'{dt.datetime.now():%H:%M:%S} {text}\n')
            self.f.flush()

    def schliessen(self):
        if self.f:
            self.f.close()
            self.f = None


@contextlib.contextmanager
def protokolliert(root, art, ausgabe):
    log = Protokoll(root, art, ausgabe)
    if log.pfad:
        ausgabe(f'Protokoll: {log.pfad}')
    try:
        yield log
        log.datei('ENDE: erfolgreich')
    except BaseException:
        log.datei('ENDE: FEHLGESCHLAGEN\n' + traceback.format_exc())
        if log.pfad:
            ausgabe(f'Vollstaendiges Protokoll: {log.pfad}')
        raise
    finally:
        log.schliessen()


def bestand_pruefen(root, log):
    """K20: Schema und Integritaet des vorhandenen Bestands, getrennt von den Regressionstests; liest nur."""
    sys.path.insert(0, str(HERE))
    import ki_scan_bestandspruefung as bp
    res = bp.pruefen(root)
    log('Bestandspruefung: ' + (', '.join(f'{k}={v}' for k, v in sorted(res['anzahl'].items())) or 'keine Benutzerdaten'))
    for h in res['hinweise']:
        log('Bestandspruefung Hinweis: ' + h)
    if res['fehler']:
        raise InstallError('Bestandspruefung nicht bestanden - es wurde nichts veraendert:\n  - ' + '\n  - '.join(res['fehler']))


def _kind_env(root):
    env = dict(os.environ, KI_SCAN_ROOT=str(root), PYTHONIOENCODING='utf-8:backslashreplace', KI_SCAN_INSTALLTEST='1')
    for k in ('KI_SCAN_FEHLERTEST', 'KI_SCAN_ARCHIV_FEHLERTEST', 'PYTHONOPTIMIZE'):
        env.pop(k, None)
    return env


def _kind(args, cwd, env, log, was, timeout=3600):
    """Kindprozess mit fester Kodierung; die gesamte Ausgabe steht im Protokoll."""
    try:
        r = subprocess.run([sys.executable, '-B', *args], cwd=cwd, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise InstallError(f'{was}: Zeitueberschreitung nach {timeout} s') from exc
    ausgabe = (r.stdout or '') + (r.stderr or '')
    getattr(log, 'datei', log)(f'--- Ausgabe {was} (Exitcode {r.returncode}) ---\n{ausgabe.rstrip()}\n--- Ende {was} ---')
    if r.returncode:
        getattr(log, 'ausgabe', log)(ausgabe[-4000:])
        raise InstallError(f'{was} fehlgeschlagen')
    return r.stdout or ''


PROBE_MARKE = '.probemigration'


def probemigration(root, log):
    """K20: Die offenen Migrationen zuerst auf einer KOPIE der Benutzerdaten ausfuehren und nachweisen, dass nichts
    Gelerntes oder Eingestelltes verloren geht. Der Bestand wird dabei nur gelesen. PDFs werden nicht kopiert."""
    sys.path.insert(0, str(HERE))
    import ki_scan_bestandspruefung as bp
    prog = Path(root) / 'Programm'
    if not (prog / 'kategorien.json').exists():
        return
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Probemigration-', ignore_cleanup_errors=True) as tmp:
        kopie = Path(tmp) / 'KI-Scan'
        ziel = kopie / 'Programm'
        ziel.mkdir(parents=True)
        (kopie / PROBE_MARKE).write_text('nur Probe', encoding='ascii')
        for f in DATA_FILES + V48_DATA:     # the copy must not know the real archive
            if (prog / f).is_file() and f != 'archive_location.json':
                shutil.copy2(prog / f, ziel / f)
        for d in ('Korrekturen', 'Stapel'):
            if (prog / d).is_dir():
                (ziel / d).mkdir()
                for f in (prog / d).glob('*.json'):
                    shutil.copy2(f, ziel / d / f.name)
        db = prog / bp.DATENBANK
        if db.exists():
            src = sqlite3.connect(f'file:{db.resolve().as_posix()}?mode=ro', uri=True, timeout=15)
            dst = sqlite3.connect(ziel / bp.DATENBANK)
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()
        vorher = bp.schnappschuss(kopie)
        _kind([str(HERE / 'Install_KI_Scan.py'), '--probe-intern', str(kopie)], HERE, _kind_env(kopie), log, 'Probemigration')
        lost = bp.verluste(vorher, kopie)
        if lost:
            raise InstallError('Probemigration wuerde Daten veraendern - es wurde nichts veraendert:\n  - ' + '\n  - '.join(lost))
    log('Probemigration auf einer Kopie der Benutzerdaten: verlustfrei.')


def run_tests(stage, root, log):
    """K20: Funktionstests arbeiten ausschliesslich mit eigenen Testdaten und leerer Programmwurzel. Der Zielbestand wird
    getrennt davon geprueft (bestand_pruefen, probemigration)."""
    mode = '--windows' if os.name == 'nt' else '--portable'
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Installationstest-', ignore_cleanup_errors=True) as leer:
        env = _kind_env(leer)
        for script, args in (('Selbsttest_KI_Scan.py', [mode]),          # K20: ohne jede Datei des Bestands
                             ('Selbsttest_Diagnose.py', [])):
            out = _kind([str(stage / script), *args], stage, env, log, f'Regressionstest {script}')
            log(f'{script}: ' + (out.strip().splitlines() or ['ok'])[-1])


def write_json(path, data):
    """Ganz oder gar nicht: eine halbe Datei wuerde jede weitere Neuinstallation verhindern."""
    tmp = path.with_name(path.name + '.new')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def install(root, log=print, require_models=True, fail_after_switch=False, run_selftests=True, archive=None, ollama=None):
    with protokolliert(root, 'Installation', log) as p:
        return _install(Path(root), p, require_models, fail_after_switch, run_selftests, archive, ollama)


def _install(root, log, require_models, fail_after_switch, run_selftests, archive, ollama):
    prog = root / 'Programm'
    errors, notes, info = preflight(root, require_models, archive, ollama)
    for n in notes:
        log('Hinweis: ' + n)
    if errors:
        raise InstallError('Vorpruefung nicht bestanden:\n  - ' + '\n  - '.join(errors))
    if info['ausgangsversion'] == 'neu':
        for d in ('Programm', 'Sicherungen'):
            (root / d).mkdir(parents=True, exist_ok=True)
        if not (prog / 'kategorien.json').exists():
            shutil.copy2(HERE / 'kategorien.json', prog / 'kategorien.json')
        location().write(root, archive)
        import document_types       # found through the path that location() added
        types = document_types.read(root).data
        write_json(prog / document_types.FILE, {**types, 'enabled': True})
        if ollama:
            write_json(prog / SETTINGS_FILE, {'ollama_ordner': str(ollama)})
        log(f'Neuinstallation: Ordnerstruktur und Kategorien angelegt. Abgelegte Dokumente kommen nach {archive}.')
    bestand_pruefen(root, log)              # K20: vor jeder Aenderung
    sys.path.insert(0, str(HERE))
    import ki_scan_bestandspruefung as bp
    p = plan(root)
    (root / 'Sicherungen').mkdir(exist_ok=True)
    added, bdir = [], None
    with Guard(prog, 'Installation V4.8.0') as guard:
        try:
            save_state(prog, phase='sicherung', version=VERSION, build=BUILD, sperren_vorhanden=guard.existed)
            bdir = backup(root, p['sicherung'], log)
            backup_db(root, bdir, log)      # K16: Datenbank vor dem Update (Backup-API, geprueft)
            added = [f for f in NEW_FILES + BASE_FILES if not (prog / f).exists()]
            save_state(prog, phase='staging', sicherung=str(bdir), hinzugefuegt=added)
            before = {str(x): sha(x) for x in archive_pdfs(root)}
            log(f'SHA-256 von {len(before)} Archiv-PDFs erfasst.')
            stage = prog / STAGING
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir()
            for f in NEW_FILES + BASE_FILES + ['kategorien.json', 'Install_KI_Scan.py']:   # Installer nur zum Pruefen
                shutil.copy2(HERE / f, stage / f)
                if sha(HERE / f) != sha(stage / f):
                    raise InstallError('Staging fehlerhaft: ' + f)
            if run_selftests:
                run_tests(stage, root, log)
            probemigration(root, log)          # K20: erst auf einer Kopie, dann am Bestand
            gelernt = bp.schnappschuss(root)
            save_state(prog, phase='umschaltung')
            for i, f in enumerate(NEW_FILES + BASE_FILES):
                tmp = prog / ('.' + f + '.new')
                shutil.copy2(stage / f, tmp)
                os.replace(tmp, prog / f)
                if i == 3:
                    _fault('umschaltung')
            for f in p['entfernt']:             # in the backup made above
                (prog / f).unlink(missing_ok=True)
            _fault('entfernen')
            if fail_after_switch:
                raise InstallError('Simulierter Fehler nach der Umschaltung')
            save_state(prog, phase='migration')
            migrate(root, log)
            _fault('migration')
            for c in OLD_CMDS:
                if (prog / c).exists():
                    (prog / c).unlink()  # gesichert; verhindert versehentlichen Start der alten Version
            write_cmds(root)   # K19: bei jeder Installation passend zu DIESEM Bestand (kopierte Testinstallation!)
            log(f'Startdateien fuer {prog} geschrieben.')
            lost = bp.verluste(gelernt, root)  # K20: auch am echten Bestand nachweisen; sonst Rueckstellung
            if lost:
                raise InstallError('Benutzerdaten veraendert: ' + '; '.join(lost))
            log('Benutzerdaten nach der Migration vollstaendig vorhanden.')
            after = {str(x): sha(x) for x in archive_pdfs(root)}
            changed = [k for k, v in before.items() if after.get(k) != v]
            if changed:
                raise InstallError(f'{len(changed)} Archiv-PDF(s) veraendert oder fehlen')
            sys.path.insert(0, str(prog))
            for m in ('ki_scan_base', 'ki_scan', 'ki_scan_actions', 'ki_scan_diagnose'):
                importlib.import_module(m)
            import ki_scan_base as kbase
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
                restore_db(root, bdir, log)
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
            restore_db(Path(root), Path(state['sicherung']), log)   # K16
        shutil.rmtree(prog / STAGING, ignore_errors=True)
        (prog / STATE).unlink(missing_ok=True)
    (prog / 'installation.lock').unlink(missing_ok=True)
    m = prog / MARKER
    if m.exists() and 'installation' in m.read_text(encoding='utf-8'):
        m.unlink()
    log(f"Unterbrochene Installation (Phase {state.get('phase')}) zurueckgesetzt.")
    return True


def rollback(root, log=print, name=None, latest=False):
    with protokolliert(root, 'Rueckstellung', log) as p:
        return _rollback(root, p, name, latest)


def _rollback(root, log, name, latest):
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
    elif latest:
        # K15: juengste Sicherung mit einem ANDEREN Build als dem installierten (z.B. K15 -> K14); wiederholte
        # Installationen desselben Builds legen eigene Sicherungen an und werden uebersprungen.
        current = installed_build(root)
        backups = [b for b in backups
                   if json.loads((b / 'manifest.json').read_text(encoding='utf-8')).get('build_vorher', '?') != current][-1:]
    else:
        older = [b for b in backups
                 if json.loads((b / 'manifest.json').read_text(encoding='utf-8'))['version_vorher'].startswith(('V4.7', 'aelter'))]
        backups = older or backups
    if not backups:
        raise InstallError('Keine passende V4.8.0-Installationssicherung gefunden')
    bdir = backups[-1]
    if json.loads((bdir / 'manifest.json').read_text(encoding='utf-8'))['version_vorher'] == 'neu':
        raise InstallError('Vor dieser Sicherung gab es hier kein Programm. Ein Zuruecksetzen wuerde es nur entfernen, und wegen der '
                           'abgelegten Dokumente waere keine neue Installation moeglich. Es wurde nichts veraendert.')
    if (prog / 'installation.lock').exists():
        raise InstallError('Installationssperre vorhanden; laufende Installation zuerst beenden')
    if (prog / MARKER).exists() and 'installation' not in (prog / MARKER).read_text(encoding='utf-8'):
        raise InstallError('Offener Verarbeitungsvorgang; zuerst klaeren')
    manifest = json.loads((bdir / 'manifest.json').read_text(encoding='utf-8'))
    added = [f for f in NEW_FILES + BASE_FILES if f not in manifest['dateien']]
    with Guard(prog, 'Rollback V4.8.0') as guard:
        result = restore(root, bdir, added, log, keep_changed=True)
        restore_unlisted(root, bdir, log)
        guard.release_files()
    log(f'Zurueckgesetzt auf {manifest["version_vorher"]} {manifest.get("build_vorher", "")} (Sicherung {bdir.name}). '
        'Dokumente wurden nicht veraendert.')
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    for a in ('--pruefen', '--vorschau', '--installieren', '--zuruecksetzen'):
        g.add_argument(a, action='store_true')
    g.add_argument('--archivliste', type=Path, metavar='DATEI', help='SHA-256 aller Archiv-PDFs in DATEI schreiben (nur lesen)')
    g.add_argument('--archivvergleich', type=Path, metavar='DATEI', help='aktuellen Stand mit einer Archivliste vergleichen')
    g.add_argument('--inventar', type=Path, metavar='DATEI', help='SHA-256 aller Dateien der Installation in DATEI (nur lesen)')
    g.add_argument('--inventarvergleich', type=Path, metavar='DATEI', help='aktuellen Stand mit einem Inventar vergleichen (nur lesen)')
    g.add_argument('--probe-intern', type=Path, metavar='KOPIE', help=argparse.SUPPRESS)
    g.add_argument('--startdateien', action='store_true', help='nur die Startdateien (KI-Scan-V480-*.cmd) dieses Bestands neu schreiben')
    g.add_argument('--vollsicherung', type=Path, metavar='ORDNER', help='vollstaendige gepruefte Sicherung des Bestands in ORDNER')
    g.add_argument('--sicherung-pruefen', type=Path, metavar='SICHERUNG', help='Rueckstellprobe in einen temporaeren Ordner (nur lesen)')
    p.add_argument('--letzte', action='store_true', help='mit --zuruecksetzen: juengste Installation zuruecknehmen (z.B. K15 -> K14)')
    p.add_argument('--ziel', type=Path, default=Path(r'H:\KI-Scan'))
    p.add_argument('--archiv', type=Path, metavar='ORDNER', help='neue Installation: Ordner fuer die abgelegten Dokumente')
    p.add_argument('--ollama', type=Path, metavar='ORDNER', help='neue Installation: vorhandener Ollama-Ordner mit den KI-Modellen')
    p.add_argument('--sicherung', help='Name einer bestimmten Sicherung fuer --zuruecksetzen')
    a = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):     # K20: nicht darstellbare Zeichen brechen die Ausgabe nie ab
        try:
            stream.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    if a.probe_intern:                          # nur auf der von probemigration() angelegten Kopie
        if not (a.probe_intern / PROBE_MARKE).is_file():
            print('Keine Probekopie.')
            return 1
        migrate(a.probe_intern, print)
        return 0
    root = a.ziel
    test_root = root.name.lower() != 'ki-scan'
    if detect(root) == 'neu':
        print(f'Neue Installation in {root}.')
    elif test_root:
        print(f'Testinstallation in {root} (R05): eigene Ordner, eigene Startdateien.')
    try:
        if a.pruefen:
            errors, notes, info = preflight(root, archive=a.archiv, ollama=a.ollama)
            print(json.dumps(info, ensure_ascii=False, indent=1))
            try:                                 # K20: Bestand und Migrationsfaehigkeit, ohne etwas zu aendern
                bestand_pruefen(root, print)
                probemigration(root, print)
            except InstallError as exc:
                errors.append(str(exc))
            for n in notes:
                print('Hinweis:', n)
            print('Vorpruefung bestanden.' if not errors else 'Vorpruefung NICHT bestanden:\n  - ' + '\n  - '.join(errors))
            return 1 if errors else 0
        if a.vorschau:
            errors, notes, info = preflight(root, archive=a.archiv, ollama=a.ollama)
            print(json.dumps({'vorpruefung': {'fehler': errors, 'hinweise': notes, **info}, 'plan': plan(root)},
                             ensure_ascii=False, indent=1, default=str))
            return 0
        if a.installieren:
            install(root, archive=a.archiv, ollama=a.ollama)
            return 0
        if a.startdateien:
            if detect(root) != 'V4.8.0':
                raise InstallError(f'Keine V4.8.0-Installation in {root}')
            write_cmds(root)
            print(f'{len(startdateien(root / "Programm"))} Startdateien in {root / "Programm"} geschrieben. Sonst wurde nichts geaendert.')
            return 0
        if a.vollsicherung or a.sicherung_pruefen:   # K22-07
            sys.path.insert(0, str(HERE))
            import ki_scan_betrieb as betrieb
            if a.vollsicherung:
                if watcher_running(root / 'Programm'):
                    raise InstallError('KI-Scan laeuft. Zuerst beenden.')
                try:
                    ziel = betrieb.vollsicherung(root, a.vollsicherung, lambda n, m: print(f'{n} von {m} Dateien'))
                except (betrieb.BetriebError, OSError, RuntimeError) as exc:
                    raise InstallError(str(exc)) from exc
                print(f'Vollsicherung erstellt und geprueft: {ziel}')
                return 0
            with tempfile.TemporaryDirectory(prefix='KI-Scan-Rueckstellprobe-', ignore_cleanup_errors=True) as tmp:
                res = betrieb.rueckstellprobe(a.sicherung_pruefen, Path(tmp) / 'probe')
            print(json.dumps(res, ensure_ascii=False, indent=1))
            print('Rueckstellprobe bestanden.' if res['ok'] else 'Rueckstellprobe NICHT bestanden.')
            return 0 if res['ok'] else 2
        if a.archivliste:
            data = archive_list(root)
            with a.archivliste.open('x', encoding='utf-8') as f:
                json.dump({'build': installed_build(root), 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
                           'pdfs': data}, f, ensure_ascii=False, indent=1)
            print(f'{len(data)} PDF(s) erfasst: {a.archivliste}')
            return 0
        if a.inventar:
            data = inventar(root)
            with a.inventar.open('x', encoding='utf-8') as f:
                json.dump({'build': installed_build(root), 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
                           'dateien': data}, f, ensure_ascii=False, indent=1)
            print(f'{len(data)} Datei(en) erfasst, Gesamtpruefsumme {inventar_summe(data)}')
            return 0
        if a.inventarvergleich:
            before = json.loads(a.inventarvergleich.read_text(encoding='utf-8'))['dateien']
            after = inventar(root)
            res = archive_compare(before, after)
            print(f"Unveraendert {res['unveraendert']}, geaendert {len(res['geaendert'])}, fehlt {len(res['fehlt'])}, "
                  f"neu {len(res['neu'])}. Gesamtpruefsumme {inventar_summe(after)}")
            for art in ('geaendert', 'fehlt', 'neu'):
                if res[art]:
                    print(f'  {art} je Bereich: {bereiche(res[art])}')
            ok = not (res['geaendert'] or res['fehlt'] or res['neu'])
            print('Bestand unveraendert.' if ok else 'ABWEICHUNG im Bestand.')
            return 0 if ok else 2
        if a.archivvergleich:
            before = json.loads(a.archivvergleich.read_text(encoding='utf-8'))['pdfs']
            res = archive_compare(before, archive_list(root))
            print(json.dumps(res, ensure_ascii=False, indent=1))
            ok = not (res['geaendert'] or res['fehlt'])
            print('Archiv unveraendert (bis auf neue Dateien).' if ok else 'ABWEICHUNG im Archiv.')
            return 0 if ok else 2
        rollback(root, name=a.sicherung, latest=a.letzte)
        return 0
    except InstallError as exc:
        print('ABBRUCH:', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
