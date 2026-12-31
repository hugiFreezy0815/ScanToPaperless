"""KI-Scan V4.8.0 Grundlagen: Wurzelpfad, Einstellungen, Sperren, Zeitmessung, Journale.

- R05: Der Wurzelpfad wird aus dem Programmordner abgeleitet (Programm\\.. = Wurzel) oder per
  Umgebungsvariable KI_SCAN_ROOT gesetzt. Eine Testinstallation unter H:\\KI-Scan-Test arbeitet damit
  automatisch nur in ihren eigenen Ordnern.
- Installationssperre: Waehrend Installation/Migration liegt Programm\\installation.lock. Watcher,
  Oberflaeche und alle schreibenden Funktionen pruefen die Sperre vor jedem Schreiben.
- Einstellungen V4.8.0 mit schaltbaren Neuerungen; fehlende Werte werden mit Standardwerten ergaenzt.
- Korrekturjournal mit Sicherung und Rueckgaengig (AP6.08), Stapeljournal fuer Wiederaufnahme (F36).
"""
import base64
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
import uuid
from pathlib import Path

import archive_location
import stored_file

VERSION = 'KI-Scan V4.8.0'
BUILD = 'V480-K24-20261229'  # eindeutige Build-Kennung (Auftrag K5 §8.4); VERSION bleibt fuer XMP/Kompatibilitaet
SETTINGS_FILE = 'ki_scan_v480_einstellungen.json'
OLD_SETTINGS = ('ki_scan_v473_einstellungen.json', 'ki_scan_v472_einstellungen.json', 'ki_scan_v471_einstellungen.json',
                'ki_scan_v47_einstellungen.json')
NAMES_FILE = 'namen_v472.json'
REVIEW_SCHEMA = 'ki-scan-pruefung-v480-1'
NS = 'urn:ki-scan:index:1'  # XMP namespace of every document already filed; never change it
REVIEW_SUFFIX = '.v480.json'
STATUS_FILE = 'status_v480.json'
INSTALL_LOCK = 'installation.lock'
WRITE_LOCK = 'schreiben.lock'  # R13.1: gemeinsame prozessuebergreifende Schreibsperre (auch vom Installer gehalten)
JOURNAL_FILE = 'Korrekturen'
SUPPLEMENT_FILE = 'ergaenzungen_v480.json'
CATEGORY_MEMORY = 'kategorie_lernen_v480.json'
BLANK_CONSENT = 'ja, Seitenverlust ist akzeptiert'
MAIN_DIRS = ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', '06_Bewertung')


def ollama_dir(root, settings):
    """R05: Ollama der Installation; eine Testinstallation darf ueber ollama_ordner die Modelle der Produktion nutzen."""
    return Path(settings['ollama_ordner']) if settings.get('ollama_ordner') else Path(root) / 'Ollama'


def program_root():
    env = os.environ.get('KI_SCAN_ROOT')
    return Path(env) if env else Path(__file__).resolve().parent.parent


ROOT = program_root()

DEFAULTS = {
    'modell_strategie': '9b_dann_27b', 'leere_seiten_entfernen': False, 'kategorie_unsicher': 'pruefen', 'cpu_threads': 'auto',
    # V4.8.0 - schaltbare Neuerungen (Umsetzungsplan, Abschnitt "Schaltbare Neuerungen")
    'ocr_strategie': 'immer_neu', 'ocr_sprachen': 'deu_gezielt', 'ocr_modelle': 'fast', 'ocr_parallel': 4,
    'prompt_aufbau': 'cache', 'feld_eskalation': True, 'erste_seite_zuerst': False, 'kategorie_wiederverwenden': True,
    'datum_27b_versuche': 'unbegrenzt', 'betreff_ziellaenge': 60, 'abkuerzungen': False, 'fahrzeugvarianten': 'pruefen',
    'ollama_ordner': '',
    # K22 (W23): Frist je KI-Anfrage in Sekunden und begrenzte Wiederholungen
    'ki_frist_s': 1800, 'ki_wiederholungen': 1,
    # K11: Laenge des GANZEN Dateinamens inkl. '.pdf' (betreff_ziellaenge bleibt nur zur Kompatibilitaet, ohne Wirkung)
    'dateiname_ziellaenge': 60, 'dateiname_obergrenze': 80, 'rechtsform_entfernen': True,
    # K12: Fahrzeug im Dateinamen nur als Marke + Basismodell (Variante nur im XMP) oder vollstaendig
    'fahrzeug_im_dateinamen': 'basismodell',
    # K15: Regeln (Schattenbetrieb bis zur Freigabe), Unterkategorien, KI-Kandidaten, Explorer-Abgleich
    'regeln_direkt': False, 'unterkategorien_automatisch': False, 'freigegebene_hauptkategorien': [],
    'ki_kandidaten_max': 45, 'abgleich_aktiv': True, 'abgleich_intervall': 60,
}
CHOICES = {
    'modell_strategie': ('9b_dann_27b', 'nur_27b'), 'leere_seiten_entfernen': (True, False),
    'kategorie_unsicher': ('pruefen', 'absender_ordner'), 'ocr_strategie': ('immer_neu', 'nur_bei_schlechter_qualitaet'),
    'ocr_sprachen': ('deu_gezielt', 'alle'), 'ocr_modelle': ('fast', 'best'), 'prompt_aufbau': ('cache', 'v473'),
    'feld_eskalation': (True, False), 'erste_seite_zuerst': (True, False), 'kategorie_wiederverwenden': (True, False),
    'datum_27b_versuche': (1, 'unbegrenzt'), 'abkuerzungen': (True, False), 'fahrzeugvarianten': ('pruefen', 'automatisch'),
    'rechtsform_entfernen': (True, False), 'fahrzeug_im_dateinamen': ('basismodell', 'vollstaendig'),
    'regeln_direkt': (True, False), 'unterkategorien_automatisch': (True, False), 'abgleich_aktiv': (True, False),
}
RANGES = {'cpu_threads': (1, 64), 'ocr_parallel': (1, 8), 'betreff_ziellaenge': (30, 120), 'dateiname_ziellaenge': (40, 120),
          'dateiname_obergrenze': (50, 160), 'ki_kandidaten_max': (20, 200), 'abgleich_intervall': (15, 3600),
          'ki_frist_s': (60, 14400), 'ki_wiederholungen': (0, 3)}


class SettingsError(ValueError):
    pass


def validate_settings(loaded):
    data = dict(DEFAULTS)
    for k, v in loaded.items():
        if k.startswith('_'):
            continue
        if k == 'freigegebene_hauptkategorien':
            if not isinstance(v, list) or len(v) > 20 or any(not isinstance(x, str) or not 1 <= len(x) <= 40 for x in v):
                raise SettingsError('Ungueltige Einstellung: freigegebene_hauptkategorien')
            data[k] = list(v)
            continue
        if k == 'ollama_ordner':
            if not isinstance(v, str) or len(v) > 260:
                raise SettingsError('Ungueltige Einstellung: ollama_ordner')
            data[k] = v
            continue
        if k in RANGES:
            lo, hi = RANGES[k]
            if k == 'cpu_threads' and v == 'auto':
                data[k] = v
                continue
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise SettingsError(f'Ungueltige Einstellung: {k} ({lo}-{hi})')
            data[k] = v
            continue
        if k not in CHOICES or v not in CHOICES[k]:
            raise SettingsError('Ungueltige Einstellung: ' + k)
        data[k] = v
    if data['dateiname_obergrenze'] < data['dateiname_ziellaenge']:
        raise SettingsError('Ungueltige Einstellung: dateiname_obergrenze muss mindestens dateiname_ziellaenge sein')
    if data['leere_seiten_entfernen'] and loaded.get('_leere_seiten_freigabe') != BLANK_CONSENT:
        data['leere_seiten_entfernen'] = False  # F19: nur mit ausdruecklicher Freigabe
    return data


def installation_art(root):
    """K22 (F29): 'produktion' nur fuer den Ordner KI-Scan, sonst 'testinstallation' (wie im Installer)."""
    return 'produktion' if Path(root).name.lower() == 'ki-scan' else 'testinstallation'


def watcher_running(root):
    """K22: Laeuft KI-Scan fuer diesen Bestand? Prueft die Watcher-Sperre (nur kurz belegt)."""
    path = Path(root) / 'Programm' / 'watcher.lock'
    if not path.exists():
        return False
    try:
        with path.open('r+b') as f:
            f.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(f, fcntl.LOCK_UN)
            except OSError:
                return True
    except OSError:
        return None
    return False


def load_settings(root):
    prog = Path(root) / 'Programm'
    path = prog / SETTINGS_FILE
    if not path.exists():
        for old in OLD_SETTINGS:  # vor der Migration: alte Werte lesen, nichts schreiben
            if (prog / old).exists():
                path = prog / old
                break
        else:
            return dict(DEFAULTS)
    try:
        loaded = json.loads(path.read_text(encoding='utf-8-sig'))
    except ValueError as exc:
        raise SettingsError('Einstellungsdatei unlesbar') from exc
    if not isinstance(loaded, dict):
        raise SettingsError('Einstellungsdatei unlesbar')
    return validate_settings(loaded)


def unlesbares_bewahren(path, value):
    """K20: Ein beschaedigtes Register wird als leer gelesen. Bevor es ueberschrieben wird, bleibt eine Kopie erhalten."""
    try:
        raw = path.read_bytes()
    except OSError:
        return
    if not raw.strip():
        return
    try:
        alt = json.loads(raw.decode('utf-8-sig'))
        if not isinstance(value, dict) or isinstance(alt, dict):
            return
    except ValueError:
        pass
    ziel = path.with_name(f'{path.name}.unlesbar-{dt.datetime.now():%Y%m%d-%H%M%S-%f}')
    ziel.write_bytes(raw)


LOCKED_WAIT_S = 10


def when_unlocked(operation, path=None, wait_s=None):
    """Run a file operation; wait a moment if a virus scanner or the Windows search holds the file.

    path: a file that `operation` deletes. Windows refuses that for a read-only file, so the mark is removed first.
    wait_s: longest wait, LOCKED_WAIT_S by default.
    """
    end = time.monotonic() + (LOCKED_WAIT_S if wait_s is None else wait_s)
    while True:
        try:
            return operation()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            if path is not None:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            time.sleep(0.2)


def atomic_json(path, value, wait_s=None):
    path = Path(path)
    unlesbares_bewahren(path, value)
    tmp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex[:8] + '.tmp')
    with tmp.open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    try:
        when_unlocked(lambda: os.replace(tmp, path), wait_s=wait_s)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


def lang(path):
    """K22 (F11): unter Windows die Schreibweise fuer ueberlange Pfade (mehr als 260 Zeichen), sonst unveraendert."""
    s = os.path.abspath(str(path))
    if os.name != 'nt' or s.startswith('\\\\?\\'):
        return s
    if s.startswith('\\\\'):
        return '\\\\?\\UNC\\' + s[2:]
    return '\\\\?\\' + s


def sha256(path):
    with open(lang(path), 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


# ---------------------------------------------------------------- Sperren (R05)
class Locked(RuntimeError):
    pass


def install_locked(root):
    return (Path(root) / 'Programm' / INSTALL_LOCK).exists()


def assert_writable(root):
    """Jede schreibende Funktion ruft dies zuerst auf."""
    if install_locked(root):
        raise Locked('Installation oder Migration laeuft; Schreiben gesperrt')


class _WriteLock:
    """R13.1: Prozessuebergreifende Schreibsperre Programm\\schreiben.lock (Windows: msvcrt-Bytesperre, sonst flock).
    Innerhalb eines Prozesses wiedereintrittsfaehig. Gehalten nur fuer kurze Schreibabschnitte (Korrektur-Transaktion,
    Rueckgaengig, Wiederherstellung, Ablage eines Stapelteils mit Registern, Installation) - nie waehrend OCR/KI-Analyse,
    damit Oberflaeche und Verarbeitung parallel bedienbar bleiben."""
    _guard = threading.RLock()
    _held = {}  # Pfad -> [Dateihandle, Tiefe]

    @classmethod
    def acquire(cls, path, timeout):
        cls._guard.acquire()
        key = str(Path(path).resolve())
        try:
            if key in cls._held:
                cls._held[key][1] += 1
                return
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = path.open('a+b')
            handle.seek(0, 2)
            if not handle.tell():
                handle.write(b'0')
                handle.flush()
            deadline = time.monotonic() + max(0.0, timeout)
            while True:
                try:
                    handle.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        handle.close()
                        raise Locked('KI-Scan schreibt gerade (anderer Vorgang aktiv). Bitte in einigen Sekunden erneut versuchen.')
                    time.sleep(0.2)
            cls._held[key] = [handle, 1]
        except BaseException:
            cls._guard.release()
            raise

    @classmethod
    def release(cls, path):
        key = str(Path(path).resolve())
        try:
            entry = cls._held[key]
            entry[1] -= 1
            if entry[1] == 0:
                handle = entry[0]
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
                    del cls._held[key]
        finally:
            cls._guard.release()


@contextlib.contextmanager
def write_lock(root, timeout=60, check_install=True):
    """Exklusive Schreibsperre fuer gemeinsam genutzte Daten. Nach dem Erwerb wird die Installationssperre geprueft
    (R05/R13.1): die Pruefung findet damit unter der Sperre statt, ein Installer haelt dieselbe Sperre."""
    path = Path(root) / 'Programm' / WRITE_LOCK
    _WriteLock.acquire(path, timeout)
    try:
        if check_install and install_locked(root):
            raise Locked('Installation oder Migration laeuft; Schreiben gesperrt')
        yield
    finally:
        _WriteLock.release(path)


def write_lock_held(root):
    return str((Path(root) / 'Programm' / WRITE_LOCK).resolve()) in _WriteLock._held


def write_lock_busy(root):
    """K23 (F11): Schreibt gerade jemand (dieser oder ein anderer Prozess)? Nur Anzeige; sperrt nichts dauerhaft."""
    if write_lock_held(root):
        return True
    datei = Path(root) / 'Programm' / WRITE_LOCK
    try:
        if not datei.exists():
            return False
        handle = _sperre_versuchen(datei)
    except OSError:
        return True
    if handle is None:
        return True
    _sperre_loesen(handle)
    return False


@contextlib.contextmanager
def install_lock(root, purpose='Installation'):
    lock = Path(root) / 'Programm' / INSTALL_LOCK
    with lock.open('x', encoding='utf-8') as f:
        json.dump({'zweck': purpose, 'seit': dt.datetime.now().isoformat(timespec='seconds'), 'pid': os.getpid()}, f)
    try:
        yield lock
    finally:
        lock.unlink(missing_ok=True)


# ---------------------------------------------------------------- Zeitmessung (AP8.03)
STEPS = ('originalsicherung', 'split', 'ocr', 'ocr_vergleich', 'voranalyse', 'ki_9b', 'ki_27b', 'metadaten',
         'dateiname', 'archivierung')


class StepTimer:
    """Gemessene Dauer je Schritt (time.monotonic). Keine Schaetzungen."""

    def __init__(self):
        self.seconds = {}

    @contextlib.contextmanager
    def step(self, name):
        t = time.monotonic()
        try:
            yield
        finally:
            self.add(name, time.monotonic() - t)

    def add(self, name, value):
        self.seconds[name] = round(self.seconds.get(name, 0.0) + value, 3)

    def merge(self, other):
        for k, v in other.seconds.items():
            self.add(k, v)


# ---------------------------------------------------------------- Stapeljournal (F36, AP6.11)
# K21: Kennungen werden zu Dateinamen. Vor jedem Dateisystemzugriff pruefen (Windows-Regeln, auf jedem System gleich).
_KENNUNG = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9_-]|\.(?!\.)){0,126}(?<!\.)')
_GERAETE = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{n}{i}' for n in ('COM', 'LPT') for i in range(1, 10)}


def kennung_pruefen(wert, was='Kennung'):
    """Rueckgabe: wert. Sonst TypeError/ValueError; die Meldung enthaelt den abgewiesenen Wert nicht."""
    if not isinstance(wert, str):
        raise TypeError(f'{was}: Text erwartet, erhalten {type(wert).__name__}')
    if not _KENNUNG.fullmatch(wert) or wert.split('.')[0].upper() in _GERAETE:
        raise ValueError(f'{was} ist ungueltig')
    return wert


class BatchJournal:
    """Haelt pro Stapel fest, welche Teile bereits veroeffentlicht sind. Liegt in Programm\\Stapel."""

    def __init__(self, root, token, original=None, data=None):
        if not isinstance(root, (str, os.PathLike)):
            raise TypeError(f'Stapeljournal: root muss ein Ordnerpfad sein, erhalten {type(root).__name__}')
        kennung_pruefen(token, 'Stapelkennung')
        if original is not None and not isinstance(original, (str, os.PathLike)):
            raise TypeError(f'Stapeljournal: original muss ein Pfad sein, erhalten {type(original).__name__}')
        if data is not None and not isinstance(data, dict):
            raise TypeError(f'Stapeljournal: data muss ein Verzeichnis (dict) sein, erhalten {type(data).__name__}')
        if data is not None and data.get('token', token) != token:
            raise ValueError('Stapeljournal: Kennung in data weicht ab')
        self.path = Path(root) / 'Programm' / 'Stapel' / f'{token}.json'
        self.data = data or {'token': token, 'original': str(original or ''), 'version': VERSION,
                             'gestartet': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
                             'status': 'laufend', 'teile': {}}

    @classmethod
    def load(cls, path):
        data = read_json(path)
        if not isinstance(data, dict) or 'token' not in data:
            raise ValueError('Stapeljournal unlesbar')
        j = cls(Path(path).parents[2], data['token'], data=data)
        j.path = Path(path)
        return j

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_json(self.path, self.data)

    def intent(self, part_id, kind, folder, stem, record=None, history=None):
        """R09: Absicht VOR der Veroeffentlichung speichern (bei Pruefdokumenten mit dem Inhalt der Pruefdatei)."""
        self.data['teile'][part_id] = {'status': 'wird_veroeffentlicht', 'art': kind, 'ordner': str(folder), 'stem': stem,
                                       'pruefdatei': record, 'history': history, 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds')}
        self.save()

    def published(self, part_hash, dest, kind):
        old = self.data['teile'].get(part_hash) or {}
        self.data['teile'][part_hash] = {'status': 'veroeffentlicht', 'ziel': str(dest), 'art': kind, 'sha256': sha256(dest),
                                         'pruefdatei': old.get('pruefdatei'), 'history': old.get('history'),
                                         'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds')}
        self.save()

    def done_hashes(self):
        return {h for h, v in self.data['teile'].items() if v.get('status', 'veroeffentlicht') == 'veroeffentlicht'
                and Path(v['ziel']).exists() and sha256(v['ziel']) == v['sha256']}

    def finish(self, status='abgeschlossen'):
        self.data['status'] = status
        self.data['beendet'] = dt.datetime.now().astimezone().isoformat(timespec='seconds')
        self.save()

    # K23 (F11): Der verarbeitende Prozess haelt fuer die Dauer seiner Arbeit eine Byte-Sperre auf <Kennung>.aktiv. Endet
    # der Prozess (auch hart), gibt das Betriebssystem die Sperre frei - so ist "laeuft noch" von "unterbrochen" unterscheidbar.
    def claim(self, wartezeit=2.0):
        datei = self.path.with_suffix('.aktiv')
        key = os.path.normcase(os.path.abspath(datei))
        if key in _ANSPRUCH:
            raise Locked('Dieser Stapel wird gerade verarbeitet.')
        datei.parent.mkdir(parents=True, exist_ok=True)
        ende = time.monotonic() + wartezeit
        while True:
            handle = _sperre_versuchen(datei, anlegen=True)
            if handle is not None:
                break
            if time.monotonic() >= ende:
                raise Locked('Dieser Stapel wird gerade verarbeitet.')
            time.sleep(0.05)
        _ANSPRUCH[key] = handle
        self.data['besitzer'] = {'pid': os.getpid(), 'seit': dt.datetime.now().astimezone().isoformat(timespec='seconds')}

    def release(self):
        datei = self.path.with_suffix('.aktiv')
        handle = _ANSPRUCH.pop(os.path.normcase(os.path.abspath(datei)), None)
        if handle is None:
            return
        _sperre_loesen(handle)
        if self.data.get('status') != 'laufend':
            try:
                datei.unlink()
            except OSError:
                pass                                      # bleibt liegen; ohne Sperre bedeutungslos


_ANSPRUCH = {}  # Sperrdatei -> offenes Handle dieses Prozesses


def _sperre_versuchen(datei, anlegen=False):
    """Byte-Sperre ohne Warten. Handle bei Erfolg, None wenn belegt; OSError nur, wenn die Datei nicht zu oeffnen ist."""
    handle = open(lang(datei), 'a+b' if anlegen else 'r+b')
    try:
        handle.seek(0, 2)
        if anlegen and not handle.tell():
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def _sperre_loesen(handle):
    try:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        handle.close()


def batch_state(root, path):
    """'beendet' | 'aktiv' (ein Prozess arbeitet daran) | 'verwaist' (unterbrochen) | 'unklar' (keine Aktion anbieten)."""
    path = Path(path)
    data = read_json(path)
    if not isinstance(data, dict):
        return 'unklar'
    if data.get('status') != 'laufend':
        return 'beendet'
    datei = path.with_suffix('.aktiv')
    if os.path.normcase(os.path.abspath(datei)) in _ANSPRUCH:
        return 'aktiv'
    try:
        if datei.exists():
            handle = _sperre_versuchen(datei)
            if handle is None:
                return 'aktiv'
            _sperre_loesen(handle)
            return 'verwaist'
    except OSError:
        return 'unklar'
    # Journal ohne Sperrdatei (aelterer Stand): nur eindeutig, wenn fuer diesen Bestand nichts laeuft
    return 'verwaist' if watcher_running(root) is False else 'unklar'


def stapel_lage(root):
    """Offene Stapeljournale nach Zustand: {'aktiv': [...], 'verwaist': [...], 'unklar': [...]} (Pfade)."""
    lage = {'aktiv': [], 'verwaist': [], 'unklar': []}
    for p in open_batches(root):
        zustand = batch_state(root, p)
        if zustand in lage:
            lage[zustand].append(p)
    return lage


def open_batches(root):
    folder = Path(root) / 'Programm' / 'Stapel'
    out = []
    for p in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        d = read_json(p)
        if isinstance(d, dict) and d.get('status') == 'laufend':
            out.append(p)
    return out


# ---------------------------------------------------------------- Korrekturjournal (AP6.08, R07, R08)
MISSING = {'__fehlt__': True}


def get_path(data, keys):
    cur = data
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return MISSING
        cur = cur[k]
    return cur


def set_path(data, keys, value):
    cur = data
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    if value == MISSING:
        cur.pop(keys[-1], None)
    else:
        cur[keys[-1]] = value


class Conflict(ValueError):
    pass


class FremderPfad(Conflict):
    """K19: Ein gespeicherter Pfad liegt ausserhalb dieser Installation (z.B. kopierter Bestand) - nie schreiben."""


def gehoert_zu(root, path):
    """Liegt path in der Installation root oder in ihrem Archivordner? Lexikalisch oder nach Aufloesung (Kurznamen,
    Gross-/Kleinschreibung)."""
    for folder in (root, archive_location.folder(root)):
        for form in (os.path.abspath, os.path.realpath):
            base_, p = os.path.normcase(form(folder)), os.path.normcase(form(path))
            if p == base_ or p.startswith(os.path.join(base_, '')):
                return True
    return False


def fremde_pfade(root, schritte):
    return [str(o[k]) for o in schritte for k in ('pfad', 'datei', 'ordner') if o.get(k) and not gehoert_zu(root, o[k])]


FREMD_MELDUNG = ('Eintrag gehoert zu einer anderen Installation (z.B. kopierte Testinstallation). Es wurde nichts veraendert; '
                 'ausserhalb des eigenen Ordners wird nie geschrieben.')


# K22-03: Sicherungsnamen auch bei langen Dateinamen innerhalb der Windows-Pfadgrenze
BACKUP_PATH_MAX = 240


def backup_name(folder, step, path):
    target = Path(folder) / f'{step:03d}-{path.name}'
    if len(str(target.resolve())) <= BACKUP_PATH_MAX:
        return target
    kurz = hashlib.sha256(path.name.encode('utf-8', 'surrogatepass')).hexdigest()[:12]
    return Path(folder) / f'{step:03d}-{kurz}{path.suffix[:8]}'


REGISTER_DATEIEN = ('kategorien.json', 'ergaenzungen_v480.json', 'kurznamen_v480.json', 'namensregister_v480.json',
                    'einstellungen_v480.json', 'document_types.json', 'sender_folders.json')


def template_subcategory(template, parts):
    """K22-05: fachliche Unterkategorie = erstes festes Segment der Routenvorlage nach der Hauptkategorie
    (Finanzen/Bank/{entity} -> Bank; Arbeit/{entity}/Vertraege -> Vertraege; Autos/{entity}/Kauf -> Kauf)."""
    for i in range(1, min(len(template), len(parts))):
        if template[i] != '{entity}':
            return parts[i]
    return ''


class SpeicherplatzMangel(RuntimeError):
    pass


class StorageUnavailable(RuntimeError):
    """K22 (W20): Archivordner fehlt, ist nicht lesbar oder unerwartet leer - nie als leeres Archiv uebernehmen."""


def walk_pdfs(folder):
    """Alle PDF unter folder; ein nicht lesbarer Unterordner bricht ab, statt Dateien stillschweigend auszulassen."""
    def fehler(exc):
        raise StorageUnavailable('Ordner nicht lesbar: ' + type(exc).__name__)
    out = []
    if not Path(folder).is_dir():
        return out
    for wurzel, _dirs, namen in os.walk(folder, onerror=fehler):
        out += [Path(wurzel) / n for n in namen if n.lower().endswith('.pdf')]
    return out


def _platz(folder, bytes_noetig, reserve=50 * 1024 * 1024):
    """K22 (W21): genug freier Platz fuer Sicherung und Neuschreiben, sonst gar nicht erst beginnen."""
    probe = Path(folder)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if shutil.disk_usage(probe).free < bytes_noetig + reserve:
        raise SpeicherplatzMangel('Zu wenig freier Speicherplatz fuer die Sicherung; es wurde nichts geaendert.')


def _relativ(basis, path):
    try:
        return Path(path).resolve().relative_to(Path(basis).resolve()).as_posix()
    except ValueError:
        return Path(path).name


class Transaction:
    """Eine Korrektur als Transaktion (R07). Jeder Schritt wird VOR der Ausfuehrung mit allen Angaben im Journal
    gespeichert und danach als erledigt markiert. Rueckgaengig und Wiederherstellung nach Abbruch arbeiten
    schrittweise und gezielt (R08): Registeraenderungen sind Patches einzelner Eintraege; ein spaeter geaenderter
    Eintrag ist ein Konflikt und wird nie ueberschrieben."""

    def __init__(self, journal, entry):
        self.journal, self.entry = journal, entry

    @property
    def id(self):
        return self.entry['id']

    def _plan(self, op):
        if fremde_pfade(self.journal.root, [op]):   # K19: vor jedem Schreibschritt
            raise FremderPfad('Datei liegt ausserhalb dieser Installation (z.B. aus einem kopierten Bestand); '
                              'es wird nichts veraendert.')
        op['erledigt'] = False
        self.entry['schritte'].append(op)
        self.journal.save(self.entry)
        return op

    def _done(self, op, **result):
        op.update(result, erledigt=True)
        self.journal.save(self.entry)

    # -- Dateien
    def keep_file(self, path):
        """Vorher-Kopie einer Datei, die danach geaendert, verschoben oder entfernt wird."""
        path = Path(path)
        aktuell = sha256(path)
        for op in self.entry['schritte']:   # bereits verifiziert gesichert (z.B. durch absichern)
            if op['art'] == 'sicherung' and op.get('erledigt') and op['pfad'] == str(path) and op['sha'] == aktuell:
                return op
        _platz(self.journal.backup_root, path.stat().st_size * 2)
        target = backup_name(self.journal.backup_root / self.id, len(self.entry['schritte']), path)
        target.parent.mkdir(parents=True, exist_ok=True)
        op = self._plan({'art': 'sicherung', 'pfad': str(path), 'sicherung': str(target), 'sha': aktuell})
        shutil.copy2(path, target)
        if sha256(target) != op['sha']:
            raise RuntimeError('Sicherung fehlerhaft')
        self._done(op)
        _fault('tx_nach_sicherung')
        return op

    def absichern(self, paths, register=REGISTER_DATEIEN):
        """K22 (W21): vor Massenaenderungen ALLE betroffenen Dateien, Register und Entscheidungen verifiziert sichern und
        ein Manifest mit Gruppen-ID schreiben. Platzmangel oder abweichender Hash -> Ausnahme, bevor etwas geaendert ist."""
        root = self.journal.root
        paths = [Path(p) for p in dict.fromkeys(str(p) for p in paths) if Path(p).is_file()]
        if not paths:
            return None
        folder = self.journal.backup_root / self.id
        folder.mkdir(parents=True, exist_ok=True)
        regs = [root / 'Programm' / n for n in register if (root / 'Programm' / n).is_file()]
        import ki_scan_db as kdb
        db = kdb.path(root)
        gross = sum(p.stat().st_size for p in paths + regs) + (db.stat().st_size if len(paths) > 1 and db.is_file() else 0)
        _platz(folder, gross * 2)
        manifest = {'gruppe': self.id, 'art': self.entry['art'], 'zeit': self.entry['zeit'], 'dateien': [], 'register': [],
                    'datenbank': ''}
        for p in paths:
            op = self.keep_file(p)
            manifest['dateien'].append({'pfad': archive_location.short_path(root, p), 'sha256': op['sha'], 'groesse': p.stat().st_size,
                                        'sicherung': _relativ(folder, op['sicherung'])})
        for p in regs:
            (folder / 'register').mkdir(exist_ok=True)
            ziel = folder / 'register' / p.name
            sha = sha256(p)
            shutil.copy2(p, ziel)
            if sha256(ziel) != sha:
                raise RuntimeError('Sicherung fehlerhaft')
            manifest['register'].append({'pfad': _relativ(root, p), 'sha256': sha, 'sicherung': _relativ(folder, ziel)})
        if len(paths) > 1 and db.is_file():
            ziel = kdb.backup(root, 'gruppe', dest=folder / 'datenbank')   # K22: Entscheidungen (verifiziert)
            manifest['datenbank'] = _relativ(folder, ziel) if ziel else ''
        atomic_json(folder / 'manifest.json', manifest)
        self.entry['manifest'] = str(folder / 'manifest.json')
        self.journal.save(self.entry)
        return manifest

    def publish(self, fn, folder, stem):
        """fn(folder, stem) legt eine Datei ab und gibt ihren Pfad zurueck. Die Datei traegt die Korrektur-ID im XMP."""
        op = self._plan({'art': 'ablage', 'ordner': str(folder), 'stem': stem})
        dest = fn(folder, stem)
        self._done(op, pfad=str(dest), sha=sha256(dest))
        stored_file.check(dest, folder, stem)      # a difference undoes the whole correction
        return dest

    def remove(self, path):
        path = Path(path)
        op = self._plan({'art': 'entfernen', 'pfad': str(path), 'sha': sha256(path)})
        path.unlink()
        _fault('tx_entfernt_unmarkiert')
        self._done(op)
        _fault('tx_nach_entfernen')

    def replace(self, tmp, path):
        """Ersetzt `path` durch `tmp` (gleicher Name). Vorher keep_file(path) aufrufen."""
        path = Path(path)
        op = self._plan({'art': 'ersetzen', 'pfad': str(path), 'sha_vorher': sha256(path)})
        os.replace(tmp, path)
        self._done(op, sha=sha256(path))
        _fault('tx_nach_ersetzen')

    def created(self, path):
        """Eine durch die Korrektur neu entstandene Datei (z.B. Split-Teil, Pruefdatei)."""
        self._done(self._plan({'art': 'neu', 'pfad': str(path)}), sha=sha256(path))

    # -- JSON
    def json_set(self, path, keys, value):
        """Gezielte Aenderung eines Eintrags in einer gemeinsam genutzten JSON-Datei (Patch mit vorher/nachher)."""
        path = Path(path)
        data = read_json(path, {}) or {}
        before = get_path(data, keys)
        op = self._plan({'art': 'json', 'datei': str(path), 'schluessel': list(keys), 'vorher': before, 'nachher': value})
        set_path(data, keys, value)
        atomic_json(path, data)
        self._done(op)
        _fault('tx_nach_json')

    def json_confirm(self, path, keys, value):
        """Like json_set for a value that several corrections can confirm, for example a confirmed sender. Undo takes it
        back only with the last of them, and leaves it alone if somebody changed the entry later."""
        data = read_json(path, {}) or {}
        before = get_path(data, keys)
        if before == value:
            others = self.journal.confirmations(path, keys, self.id)
            if not others:
                return      # confirmed in another way: not ours to take back
            before = others[0]['vorher']
        op = self._plan({'art': 'json', 'datei': str(path), 'schluessel': list(keys), 'vorher': before, 'nachher': value,
                         'bestaetigung': True})
        set_path(data, keys, value)
        atomic_json(path, data)
        self._done(op)

    # -- Datenbank (K16)
    def db_set(self, bereich, schluessel, value):
        """Gezielte Aenderung eines Eintrags der lokalen Datenbank (Tabelle kv) mit vorher/nachher; value=MISSING
        entfernt den Eintrag. Ruecknahme und Konfliktpruefung wie bei json_set."""
        import ki_scan_db as kdb
        dbfile = kdb.path(self.journal.root)
        before = kdb.kv_get(dbfile, bereich, schluessel)
        op = self._plan({'art': 'db', 'datei': str(dbfile), 'bereich': bereich, 'schluessel': schluessel, 'vorher': before,
                         'nachher': value})
        kdb.kv_set(dbfile, bereich, schluessel, value)
        self._done(op)
        _fault('tx_nach_db')

    def json_file(self, path, write):
        """Ganze Datei (z.B. Namensregister mit eigener Logik, Einstellungen, Pruefdatei): Inhalt vorher/nachher.
        write() fuehrt die Aenderung aus. Ruecknahme nur, wenn die Datei seither unveraendert ist."""
        path = Path(path)
        # R14: Inhalt byte-genau sichern (BOM, CRLF unter Windows); Textmodus wuerde Zeilenenden/BOM veraendern
        raw = path.read_bytes() if path.exists() else None
        op = self._plan({'art': 'datei_json', 'datei': str(path),
                         'vorher_b64': base64.b64encode(raw).decode('ascii') if raw is not None else None,
                         'vorher_sha': hashlib.sha256(raw).hexdigest() if raw is not None else None})
        write()
        self._done(op, nachher_sha=sha256(path) if path.exists() else None)

    def json_remove_file(self, path):
        self.json_file(path, lambda: Path(path).unlink())

    def commit(self):
        _fault('tx_vor_abschluss')
        self.entry['status'] = 'abgeschlossen'
        self.journal.save(self.entry)
        return self.id


_FAULT = os.environ.get('KI_SCAN_FEHLERTEST', '')


def _fault(step):
    """Nur fuer Regressionstests (R08.1): harter Abbruch an einer Stelle der Rueckstellung."""
    if _FAULT and _FAULT.split(':')[0] == step:
        if _FAULT.endswith(':exit'):
            os._exit(9)
        raise RuntimeError('Fehlertest ' + step)


class RollbackIncomplete(RuntimeError):
    """R07.1: Rueckstellung konnte nicht vollstaendig ausgefuehrt werden; Fehlerzustand ist im Journal gespeichert."""


DONE_STATES = {'abgeschlossen', 'rueckgaengig', 'fehlgeschlagen_zurueckgesetzt', 'abgebrochen_zurueckgesetzt'}
OPEN_STATES = {'vorbereitet', 'laufend', 'ruecknahme_laufend'}
INCOMPLETE_STATES = {'fehlgeschlagen_rueckstellung_unvollstaendig', 'abgebrochen_rueckstellung_unvollstaendig',
                     'ruecknahme_unvollstaendig'}
FINAL_OK = {'fehler': 'fehlgeschlagen_zurueckgesetzt', 'abbruch': 'abgebrochen_zurueckgesetzt', 'ruecknahme': 'rueckgaengig'}
FINAL_BAD = {'fehler': 'fehlgeschlagen_rueckstellung_unvollstaendig', 'abbruch': 'abgebrochen_rueckstellung_unvollstaendig',
             'ruecknahme': 'ruecknahme_unvollstaendig'}
LOCK_TIMEOUT_UI = 30


class CorrectionJournal:
    """Je Korrektur eine Datei Programm\\Korrekturen\\<id>.json.
    Status: vorbereitet | laufend | abgeschlossen | ruecknahme_laufend | rueckgaengig | fehlgeschlagen_zurueckgesetzt |
    abgebrochen_zurueckgesetzt | *_rueckstellung_unvollstaendig | ruecknahme_unvollstaendig.
    Jede Rueckstellung (nach Fehler, nach Abbruch, Rueckgaengig) ist selbst dauerhaft protokolliert (R08.1): Art der
    Rueckstellung wird vor Beginn gespeichert, jeder zurueckgenommene Schritt wird einzeln markiert. Eine unterbrochene
    Rueckstellung wird von recover() fortgesetzt; jeder Schritt ist wiederholbar (Zielzustand wird erst geprueft).
    Ein Erfolgsstatus wird nur gesetzt, wenn jeder Schritt nachweislich zurueckgenommen ist (R07.1).
    Alles unter der gemeinsamen Schreibsperre (R13.1)."""

    _active = set()  # in diesem Prozess laufende Transaktionen/Ruecknahmen

    def __init__(self, root):
        self.root = Path(root)
        self.folder = self.root / 'Programm' / 'Korrekturen'
        self.backup_root = self.root / 'Programm' / 'Korrektur-Sicherungen'

    def save(self, entry):
        kennung = kennung_pruefen(entry['id'], 'Korrekturkennung')
        self.folder.mkdir(parents=True, exist_ok=True)
        atomic_json(self.folder / f'{kennung}.json', entry)

    def entries(self):
        out = []
        for p in sorted(self.folder.glob('*.json')) if self.folder.is_dir() else []:
            d = read_json(p)
            if isinstance(d, dict) and 'id' in d:
                out.append(d)
        return sorted(out, key=lambda e: e['zeit'])

    def get(self, entry_id):
        d = read_json(self.folder / f"{kennung_pruefen(entry_id, 'Korrekturkennung')}.json")
        if not isinstance(d, dict):
            raise ValueError('Korrektur nicht gefunden')
        return d

    def set_aside_parts(self, token):
        """Part IDs of the documents of this batch that the user took out of review without filing them (set_aside)."""
        found = [entry['set_aside'] for entry in self.entries() if entry.get('status') == 'abgeschlossen' and 'set_aside' in entry]
        return {part['document_id'] for part in found if part['batch'] == token and part['document_id']}

    def confirmations(self, path, keys, own_id):
        """Steps of other finished corrections that confirmed the same value (Transaction.json_confirm)."""
        return [op for entry in self.entries() if entry['id'] != own_id and entry.get('status') == 'abgeschlossen'
                for op in entry['schritte']
                if op.get('bestaetigung') and op['datei'] == str(path) and op['schluessel'] == list(keys)]

    @staticmethod
    def now():
        return dt.datetime.now().astimezone().isoformat(timespec='seconds')

    @contextlib.contextmanager
    def transaction(self, kind, description, timeout=None, **info):
        with write_lock(self.root, LOCK_TIMEOUT_UI if timeout is None else timeout):
            entry = {'id': dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '-' + uuid.uuid4().hex[:4], 'art': kind,
                     'beschreibung': description, 'zeit': self.now(), 'status': 'vorbereitet', 'schritte': [],
                     'pid': os.getpid(), **info}
            self._active.add(entry['id'])
            try:
                self.save(entry)
                tx = Transaction(self, entry)
                entry['status'] = 'laufend'
                self.save(entry)
                try:
                    yield tx
                    if entry['status'] == 'laufend':
                        tx.commit()
                except BaseException as exc:
                    entry['fehler'] = type(exc).__name__
                    problems = self._run_rollback(entry, 'fehler')
                    if problems:
                        raise RollbackIncomplete('Korrektur fehlgeschlagen und Rueckstellung UNVOLLSTAENDIG ('
                                                 + '; '.join(problems) + '). Bitte im Bereich Korrekturen pruefen.') from exc
                    raise
                else:
                    self._sync_index(entry)   # K22-03: gemeinsam fuer alle Schreiber, noch unter der Sperre
                    self._record_history(entry)
            finally:
                self._active.discard(entry['id'])

    # -- Ruecknahme
    def _check(self, entry):
        """Konflikte einer Ruecknahme ermitteln, ohne etwas zu aendern."""
        conflicts = []
        for op in reversed([o for o in entry['schritte'] if o.get('erledigt')]):
            if op['art'] in ('ablage', 'neu', 'ersetzen'):
                p = Path(op['pfad'])
                if not p.exists():
                    # R08: spaeter verschoben, umbenannt oder geloescht -> keine Wiederherstellung, sonst Duplikat
                    conflicts.append(f'{p.name} wurde spaeter verschoben, umbenannt oder entfernt')
                elif sha256(p) != op['sha']:
                    conflicts.append(f'{p.name} wurde spaeter veraendert')
            elif op['art'] == 'entfernen':
                if Path(op['pfad']).exists():
                    conflicts.append(f"{Path(op['pfad']).name} ist inzwischen wieder belegt")
            elif op['art'] == 'json' and not op.get('bestaetigung'):
                cur = get_path(read_json(op['datei'], {}) or {}, op['schluessel'])
                if cur != op['nachher'] and cur != op['vorher']:
                    conflicts.append(f"{Path(op['datei']).name}: Eintrag {'/'.join(op['schluessel'])} wurde spaeter geaendert")
            elif op['art'] == 'datei_json':
                p = Path(op['datei'])
                now = sha256(p) if p.exists() else None
                if now != op.get('nachher_sha'):
                    conflicts.append(f'{p.name} wurde spaeter geaendert')
            elif op['art'] == 'db':
                import ki_scan_db as kdb
                cur = kdb.kv_get(op['datei'], op['bereich'], op['schluessel'])
                if cur != op['nachher'] and cur != op['vorher']:
                    conflicts.append(f"Datenbank: Eintrag {op['bereich']}/{op['schluessel'].replace(chr(31), '/')} wurde spaeter geaendert")
        import sender_folders
        return conflicts + sender_folders.undo_conflicts(self.root, [o for o in entry['schritte'] if o.get('erledigt')])

    @staticmethod
    def _backups(entry):
        return {o['pfad']: o for o in entry['schritte'] if o['art'] == 'sicherung' and o.get('erledigt')}

    def _verify_backups(self, entry, tolerant):
        """R07.1: Vor der Rueckstellung pruefen, ob jede benoetigte Sicherung vorhanden und unversehrt ist."""
        problems = []
        backups = self._backups(entry)
        for op in entry['schritte']:
            if op['art'] not in ('entfernen', 'ersetzen') or op.get('zurueckgenommen') or not (op.get('erledigt') or tolerant):
                continue
            p = Path(op['pfad'])
            b = backups.get(op['pfad'])
            if b is not None and p.exists() and sha256(p) == b['sha']:
                continue  # Zielzustand bereits erreicht
            if b is None:
                problems.append(f'keine Sicherung fuer {p.name}')
            elif not Path(b['sicherung']).is_file():
                problems.append(f'Sicherung fuer {p.name} fehlt')
            elif sha256(b['sicherung']) != b['sha']:
                problems.append(f'Sicherung fuer {p.name} beschaedigt')
        return problems

    def _revert_op(self, entry, op, tolerant, backups):
        """Einen Schritt zuruecknehmen. Rueckgabe None = Zielzustand erreicht (nachgewiesen), sonst Problemtext.
        Wiederholbar: bereits erreichter Zielzustand gilt als erledigt (Fortsetzung nach Unterbrechung)."""
        art, done = op['art'], op.get('erledigt')
        if art == 'sicherung':
            return None  # nichts zurueckzunehmen; die Sicherung bleibt fuer eine spaetere Wiederholung erhalten
        if art == 'ablage':
            if done:
                p = Path(op['pfad'])
                if p.exists():
                    if sha256(p) != op['sha']:
                        return f'{p.name} veraendert, nicht entfernt'
                    p.unlink()
                return None
            for p in Path(op['ordner']).glob(op['stem'] + '*.pdf') if Path(op['ordner']).is_dir() else []:
                if self._marked(p, entry['id']):
                    p.unlink()
            return None
        if art == 'neu':
            p = Path(op['pfad'])
            if p.exists():
                if done and sha256(p) != op.get('sha'):
                    return f'{p.name} veraendert, nicht entfernt'
                p.unlink()
            return None
        if art in ('entfernen', 'ersetzen'):
            p = Path(op['pfad'])
            b = backups.get(op['pfad'])
            if b is not None and p.exists() and sha256(p) == b['sha']:
                return None
            if art == 'ersetzen' and done and p.exists() and sha256(p) != op.get('sha'):
                return f'{p.name} spaeter geaendert, nicht ueberschrieben'   # K18: nie fremde Aenderungen ueberschreiben
            if b is None:
                return f'keine Sicherung fuer {p.name}'
            if art == 'entfernen' and p.exists():
                return f'{p.name} inzwischen belegt, nicht wiederhergestellt'
            if not Path(b['sicherung']).is_file():
                return f'Sicherung fuer {p.name} fehlt'
            p.parent.mkdir(parents=True, exist_ok=True)  # z.B. nach Ordnerzusammenfuehrung entfernter Quellordner
            tmp = p.with_name('.undo-' + uuid.uuid4().hex[:8] + '.tmp')
            shutil.copy2(b['sicherung'], tmp)
            if sha256(tmp) != b['sha']:
                tmp.unlink(missing_ok=True)
                return f'Sicherung fuer {p.name} beschaedigt'
            os.replace(tmp, p)
            return None if sha256(p) == b['sha'] else f'{p.name} nach Wiederherstellung abweichend'
        if art == 'json':
            data = read_json(op['datei'], {}) or {}
            cur = get_path(data, op['schluessel'])
            if cur == op['vorher']:
                return None
            if op.get('bestaetigung') and (cur != op['nachher'] or
                                           self.confirmations(op['datei'], op['schluessel'], entry['id'])):
                return None     # changed since, or still confirmed by another correction
            if cur != op['nachher']:
                return f"{Path(op['datei']).name}: {'/'.join(op['schluessel'])} spaeter geaendert, belassen"
            set_path(data, op['schluessel'], op['vorher'])
            atomic_json(op['datei'], data)
            return None if get_path(read_json(op['datei'], {}) or {}, op['schluessel']) == op['vorher'] else 'json nicht zurueckgesetzt'
        if art == 'db':
            import ki_scan_db as kdb
            cur = kdb.kv_get(op['datei'], op['bereich'], op['schluessel'])
            if cur == op['vorher']:
                return None
            if cur != op['nachher']:
                return f"Datenbank: {op['bereich']}/{op['schluessel'].replace(chr(31), '/')} spaeter geaendert, belassen"
            kdb.kv_set(op['datei'], op['bereich'], op['schluessel'], op['vorher'])
            return None if kdb.kv_get(op['datei'], op['bereich'], op['schluessel']) == op['vorher'] else 'Datenbank nicht zurueckgesetzt'
        if art == 'datei_json':
            p = Path(op['datei'])
            now = sha256(p) if p.exists() else None
            if 'vorher_b64' in op:  # R14: byte-genau
                raw = base64.b64decode(op['vorher_b64']) if op['vorher_b64'] is not None else None
                if raw is not None and hashlib.sha256(raw).hexdigest() != op['vorher_sha']:
                    return f'{p.name}: gesicherter Inhalt im Journal beschaedigt'
                before_sha = op['vorher_sha']
                same = lambda: (sha256(p) if p.exists() else None) == before_sha
            else:  # Journal aus K1/K2 (Text): Vergleich auf Textebene, unabhaengig von Zeilenenden und BOM
                raw = op['vorher'].encode('utf-8') if op['vorher'] is not None else None
                same = lambda: (p.read_text(encoding='utf-8-sig') if p.exists() else None) == op['vorher']
            if same():
                return None
            if done and now != op.get('nachher_sha'):
                return f'{p.name} spaeter geaendert, belassen'
            if raw is None:
                p.unlink(missing_ok=True)
            else:
                tmp = p.with_name('.' + p.name + '.undo.tmp')
                tmp.write_bytes(raw)
                os.replace(tmp, p)
            return None if same() else f'{p.name} nicht zurueckgesetzt'
        return f'unbekannter Schritt {art}'

    def _run_rollback(self, entry, mode):
        """Rueckstellung mit dauerhaftem Zustand (R08.1). mode: fehler | abbruch | ruecknahme. Schreibsperre muss gehalten
        werden. Rueckgabe: Liste der Probleme (leer = vollstaendig zurueckgesetzt, nachgewiesen)."""
        if fremde_pfade(self.root, entry['schritte']):
            raise FremderPfad(FREMD_MELDUNG)
        tolerant = mode != 'ruecknahme'
        entry['rueckstellung'] = {'art': mode, 'beginn': entry.get('rueckstellung', {}).get('beginn') or self.now(), 'pid': os.getpid()}
        entry['status'] = 'ruecknahme_laufend' if mode == 'ruecknahme' else entry['status']
        self.save(entry)
        backups = self._backups(entry)
        problems = []
        k = 0
        for op in reversed(entry['schritte']):
            if op.get('zurueckgenommen') or (not op.get('erledigt') and not tolerant):
                continue
            k += 1
            try:
                problem = self._revert_op(entry, op, tolerant, backups)
            except (OSError, ValueError, RuntimeError) as exc:
                problem = f"{op['art']}: {type(exc).__name__}"
            _fault(f'{mode}_vor_markierung_{k}')
            if problem:
                problems.append(problem)
                op['problem'] = problem
            else:
                op.pop('problem', None)
                op['zurueckgenommen'] = True
            self.save(entry)  # jeder Schritt einzeln dauerhaft (Fortsetzung nach Unterbrechung)
            _fault(f'{mode}_nach_schritt_{k}')
        entry['rueckstellung_hinweise'] = problems
        self._sync_index(entry)
        entry['rueckstellung']['ende'] = self.now()
        entry['status'] = FINAL_BAD[mode] if problems else FINAL_OK[mode]
        if mode == 'ruecknahme' and not problems:
            entry['rueckgaengig'] = self.now()
            entry['rueckgaengig_us'] = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')   # K16: Reihenfolge fuer DB-Wiederherstellung
        self.save(entry)
        if mode == 'ruecknahme' and not problems and entry.get('history'):
            self._record_history(entry, undone=True)
        return problems

    def _record_history(self, entry, *, undone=False):
        """Add the correction to the decision history. It is in the journal entry first, from where it can be restored."""
        import history
        if undone:
            new = history.undo(entry)
        else:
            import ki_scan as scan
            new = history.correction(entry, self.root, scan.read_xmp)
        if new:
            entry['history'] = entry.get('history', []) + new
            self.save(entry)
            history.store(self.root, new)

    def _sync_index(self, entry):
        """K18: Index in der Datenbank (Zwischenspeicher) nach der Rueckstellung an die Dateien anpassen. Ein Fehler hier
        macht die Rueckstellung der Dateien nicht ungueltig; er wird vermerkt, der naechste Indexlauf gleicht ab."""
        paths = [o['pfad'] for o in entry['schritte'] if o['art'] in ('ablage', 'neu', 'entfernen', 'ersetzen') and o.get('pfad')]
        if not paths:
            return
        try:
            import ki_scan_archive as arc
            if not arc.sync_index(self.root, paths):
                entry['index_hinweis'] = 'ausstehend'
                self.save(entry)
        except Exception as exc:
            entry['index_hinweis'] = type(exc).__name__

    @staticmethod
    def _marked(path, entry_id):
        try:
            import pymupdf
            with pymupdf.open(path) as doc:
                return entry_id in (doc.get_xml_metadata() or '')
        except Exception:
            return False

    def preview_undo(self, entry_id):
        """K23 (F10): Was ein Rueckgaengig bewirken wuerde - nur lesend. {'id', 'beschreibung', 'dateien': [(Pfad, Folge)],
        'eintraege': Anzahl Register-/Einstellungsaenderungen, 'probleme': [...]} (Probleme = es wuerde nichts veraendert)."""
        entry = self.get(entry_id)
        out = {'id': entry_id, 'beschreibung': entry.get('beschreibung', ''), 'dateien': [], 'eintraege': 0, 'probleme': []}
        if entry.get('status') != 'abgeschlossen':
            out['probleme'].append('nur abgeschlossene Korrekturen koennen zurueckgenommen werden')
            return out
        folgen = {'ablage': 'wird wieder entfernt', 'neu': 'wird wieder entfernt', 'entfernen': 'wird wiederhergestellt',
                  'ersetzen': 'erhaelt den vorherigen Stand zurueck'}
        files = {}
        for op in entry['schritte']:
            if not op.get('erledigt'):
                continue
            if op['art'] in folgen:
                p = Path(op['pfad'])
                if p.suffix.lower() == '.pdf' or op['art'] != 'ablage':
                    files[str(p)] = folgen[op['art']]
            elif op['art'] in ('json', 'db', 'datei_json'):
                out['eintraege'] += 1
        for p, folge in files.items():
            rel = Path(p)
            try:
                rel = Path(archive_location.short_path(self.root, p))
            except ValueError:
                pass
            if not rel.name.startswith('.'):
                out['dateien'].append((rel.as_posix(), folge))
        out['probleme'] = self._check(entry) + self._verify_backups(entry, tolerant=False)
        return out

    def undo(self, entry_id, timeout=None):
        """Rueckgaengig. Vorab: Konflikte und Sicherungen pruefen - bei Befund wird nichts veraendert (Conflict).
        Scheitert ein Schritt dennoch, wird 'ruecknahme_unvollstaendig' gespeichert und RollbackIncomplete ausgeloest."""
        with write_lock(self.root, LOCK_TIMEOUT_UI if timeout is None else timeout):
            entry = self.get(entry_id)
            if entry.get('status') != 'abgeschlossen':
                raise ValueError('Nur abgeschlossene Korrekturen koennen rueckgaengig gemacht werden')
            if fremde_pfade(self.root, entry['schritte']):
                raise FremderPfad(FREMD_MELDUNG)
            problems = self._check(entry) + self._verify_backups(entry, tolerant=False)
            if problems:
                raise Conflict('Rueckgaengig nicht moeglich, es wurde nichts veraendert: ' + '; '.join(problems))
            self._active.add(entry_id)
            try:
                problems = self._run_rollback(entry, 'ruecknahme')
            finally:
                self._active.discard(entry_id)
            if problems:
                raise RollbackIncomplete('Rueckgaengig UNVOLLSTAENDIG: ' + '; '.join(problems)
                                         + '. Zustand im Bereich Korrekturen; nach Behebung "Rueckstellung wiederholen".')
            return entry

    def retry(self, entry_id, timeout=None):
        """Unvollstaendige Rueckstellung erneut versuchen (nur noch nicht zurueckgenommene Schritte)."""
        with write_lock(self.root, LOCK_TIMEOUT_UI if timeout is None else timeout):
            entry = self.get(entry_id)
            mode = {'fehlgeschlagen_rueckstellung_unvollstaendig': 'fehler', 'abgebrochen_rueckstellung_unvollstaendig': 'abbruch',
                    'ruecknahme_unvollstaendig': 'ruecknahme'}.get(entry.get('status'))
            if not mode:
                raise ValueError('Keine unvollstaendige Rueckstellung')
            if fremde_pfade(self.root, entry['schritte']):
                raise FremderPfad(FREMD_MELDUNG)
            problems = self._run_rollback(entry, mode)
            if problems:
                raise RollbackIncomplete('Rueckstellung weiterhin unvollstaendig: ' + '; '.join(problems))
            return entry

    def recover(self, timeout=None):
        """Beim Start (Oberflaeche, Watcher): unterbrochene Korrekturen und unterbrochene Rueckgaengig-Vorgaenge
        kontrolliert zu Ende fuehren (R07/R08.1). Laeuft unter der Schreibsperre: eine in einem anderen Prozess aktive
        Korrektur haelt diese Sperre, ist also nie betroffen (R13.1). Rueckgabe: Liste (id, neuer Status)."""
        out = []
        with write_lock(self.root, LOCK_TIMEOUT_UI if timeout is None else timeout):
            for entry in self.entries():
                if entry['id'] in self._active:
                    continue  # in diesem Prozess aktiv
                status = entry.get('status')
                if status in ('vorbereitet', 'laufend'):
                    mode = 'abbruch'
                elif status == 'ruecknahme_laufend':
                    mode = 'ruecknahme'
                else:
                    continue
                if fremde_pfade(self.root, entry['schritte']):
                    continue  # K19: unterbrochener Vorgang einer anderen Installation - nie von hier aus fortsetzen
                self._run_rollback(entry, mode)
                out.append((entry['id'], entry['status']))
            import history
            history.catch_up(self.root)
        return out

    def incomplete(self):
        return [e for e in self.entries() if e.get('status') in INCOMPLETE_STATES]


def ensure_dirs(root, config=None):
    """Hauptordner und (F61-F64) Hauptkategorieordner aus kategorien.json; nie loeschen oder umbenennen."""
    root = Path(root)
    created = []
    archive = archive_location.folder(root)       # a separate archive folder is never created: its drive may be missing
    for name in MAIN_DIRS:
        p = root / name
        if not p.exists() and (name != archive_location.DEFAULT or p == archive):
            p.mkdir()
            created.append(name)
    if config and archive == root / archive_location.DEFAULT:      # a separate archive has sender folders
        for first in main_categories(config):
            p = archive / first
            if not any(x.name.casefold() == first.casefold() for x in archive.iterdir() if x.is_dir()):
                p.mkdir()
                created.append('01_Fertig/' + first)
    return created


def main_categories(config):
    seen = []
    for r in config.get('routes', {}).values():
        path = r.get('path') or []
        if path and path[0] != '{entity}' and path[0] not in seen:
            seen.append(path[0])
    return seen
