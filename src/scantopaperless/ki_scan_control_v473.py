"""Manueller Windows-Starter fuer KI-Scan V4.7.3. Kein Autostart.

Aufrufe:
  (ohne)                                           Eingangsordner ueberwachen und verarbeiten
  --stop                                           nach dem aktuellen Stapel beenden
  --bewertung [ORDNER] [--strategie S]             Testsammlung auswerten (Standard: H:\\KI-Scan\\06_Bewertung)
                                                   S = 9b_dann_27b | nur_27b
  --nachbewertung BERICHT.csv [ERWARTET.csv]       Bericht ohne KI neu bewerten (Standard: 06_Bewertung\\erwartet.csv)
  --namen                                          Namensregister mit Vertrauensstufen und offenen Fragen
  --absender-gleich NAME BEKANNT [--erzwingen]     bestaetigen: NAME ist derselbe Absender wie BEKANNT
                                                   (--erzwingen hebt eine bestaetigte Trennung nach Rueckfrage auf)
  --absender-getrennt NAME BEKANNT                 bestaetigen: NAME ist ein anderer Absender als BEKANNT
  --absender-umbenennen BEKANNT NEU                einheitlichen Namen eines Absenders aendern
  --dokumentart-umbenennen ABSENDER ART NEU        Bezeichnung einer Dokumentart aendern
  --dokumentart-zusammenfuehren ABSENDER ART ZIEL  zwei Arten sind dieselbe (Hinweis, Inhalt wird weiter geprueft)
  --namen-rueckgaengig                             letzte Registeraenderung rueckgaengig machen
BEKANNT/ZIEL muessen exakt einem Registereintrag entsprechen (siehe --namen).
"""
import ctypes
import datetime
import json
import msvcrt
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path
import archive_v4 as archive
import ki_scan_v473 as scan
import ki_scan_progress_v473 as prog
import ki_scan_scoring_v473 as scoring
import ki_scan_names_v472 as names
from ki_scan_quality_v46_r24 import LocalModel

ROOT = scan.ROOT
PROGRAM = ROOT / 'Programm'
STOP = PROGRAM / 'stop.request'
PENDING = PROGRAM / 'processing.pending.json'
LOCK = PROGRAM / 'watcher.lock'
POLL = 2
QUIET = 30


def signature(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns, s.st_ctime_ns


def closed_for_writing(path):
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    create = k.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = k.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    handle = create(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        return False
    close(handle)
    return True


def ollama_ready():
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://127.0.0.1:11434/api/version', timeout=3) as r:
            return bool(json.load(r).get('version'))
    except (OSError, ValueError):
        return False


class _ConsoleFilter:
    """F26: Konsole zeigt die lesbaren Statuszeilen; technische Detailereignisse nur im Tagesprotokoll."""
    HIDDEN = ('Analysis', 'KI-Aufruf')

    def filter(self, record):
        args = record.args if isinstance(record.args, tuple) else ()
        if len(args) >= 2 and args[1] in self.HIDDEN:
            return False
        return not str(record.msg).startswith('KI-Aufruf')


def setup_logging():
    import logging
    scan.legacy.setup_logging(ROOT)
    for h in logging.getLogger().handlers:
        if type(h) is logging.StreamHandler:
            h.addFilter(_ConsoleFilter())


def acquire():
    f = LOCK.open('a+b')
    try:
        f.seek(0, 2)
        if not f.tell():
            f.write(b'0')
            f.flush()
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def release(f):
    f.seek(0)
    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    f.close()


def request_stop(*args):
    STOP.touch()


def watch(call):
    seen = {}
    scan.LOG.info('Manual V4.7.3 watcher started; quiet period %s seconds', QUIET)
    while not STOP.exists():
        files = sorted(p for p in (ROOT / '00_Eingang').iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == '.pdf')
        seen = {p: v for p, v in seen.items() if p in files}
        for path in files:
            if STOP.exists():
                return
            try:
                sig = signature(path)
            except FileNotFoundError:
                continue
            now = time.monotonic()
            old = seen.get(path)
            if old is None or old[0] != sig:
                seen[path] = (sig, now)
                continue
            if now - old[1] < QUIET or not sig[0] or not closed_for_writing(path):
                continue
            if not ollama_ready():
                scan.LOG.error('Ollama unavailable; input retained')
                return
            if signature(path) != sig or not closed_for_writing(path):
                seen.pop(path, None)
                continue
            if STOP.exists():
                return
            with PENDING.open('x', encoding='utf-8') as f:
                json.dump({'source': str(path), 'started': datetime.datetime.now().astimezone().isoformat(), 'version': scan.VERSION}, f)
                f.flush()
                os.fsync(f.fileno())
            scan.LOG.info('Manual watcher processing one PDF')
            if not scan.process(path, ROOT, call):
                scan.LOG.error('Batch incomplete; pending marker retained; manual review required')
                return
            PENDING.unlink()
            seen.pop(path, None)
        if not STOP.exists():
            time.sleep(POLL)


NAME_COMMANDS = {'--namen': 0, '--absender-gleich': 2, '--absender-getrennt': 2, '--absender-umbenennen': 2,
                 '--dokumentart-umbenennen': 3, '--dokumentart-zusammenfuehren': 3, '--namen-rueckgaengig': 0}


def names_command(args):
    reg = names.Registry.load(PROGRAM / scan.NAMES_FILE)
    cmd, rest = args[0], args[1:]
    force = cmd == '--absender-gleich' and rest[-1:] == ['--erzwingen']
    if force:
        rest = rest[:-1]
    if NAME_COMMANDS.get(cmd) != len(rest):
        print(__doc__)
        return 2
    if cmd == '--namen':
        print(reg.summary())
        return 0
    if cmd == '--namen-rueckgaengig':
        print('Wiederhergestellt: Stand vor', reg.undo())
        print(reg.summary())
        return 0
    if force:
        dst = reg.entry_of(rest[1])
        conflicts = reg.separation_conflicts(rest[0], dst) if dst else []
        if conflicts:
            print('ACHTUNG: Diese bestaetigten Trennungen werden aufgehoben:')
            for a, b in conflicts:
                print(f'    "{a}" != "{b}"')
            if input('Wirklich zusammenfuehren? Zum Bestaetigen "AUFHEBEN" eingeben: ').strip() != 'AUFHEBEN':
                print('Abgebrochen. Register unveraendert.')
                return 1
        reg.confirm_same(rest[0], rest[1], override=True)
        reg.save(backup=True)
        print('Gespeichert. Rueckgaengig: KI-Scan-V473-Namen-rueckgaengig.cmd')
        print(reg.summary())
        return 0
    {'--absender-gleich': reg.confirm_same, '--absender-getrennt': reg.confirm_separate,
     '--absender-umbenennen': reg.rename_sender, '--dokumentart-umbenennen': reg.rename_type,
     '--dokumentart-zusammenfuehren': reg.merge_type}[cmd](*rest)
    reg.save(backup=True)
    print('Gespeichert (Sicherung in Programm\\Namen-Sicherungen). Gilt fuer kuenftige Dokumente.')
    print(reg.summary())
    return 0


def main():
    args = sys.argv[1:]
    if args == ['--stop']:
        lock = acquire()
        if lock is not None:
            release(lock)
            print('KI-Scan is not running.')
            return 0
        request_stop()
        print('Stop requested. Current batch will finish first.')
        return 0
    if args and args[0] == '--nachbewertung':
        if not 2 <= len(args) <= 3:
            print(__doc__)
            return 2
        setup_logging()
        expected = Path(args[2]) if len(args) == 3 else ROOT / '06_Bewertung' / 'erwartet.csv'
        if not Path(args[1]).is_file() or not expected.is_file():
            print('Bericht oder erwartet.csv nicht gefunden:', args[1], expected)
            return 1
        scoring.rescore(Path(args[1]), expected, ROOT)
        return 0
    name_mode = bool(args) and args[0] in NAME_COMMANDS
    eval_mode = bool(args) and args[0] == '--bewertung'
    strategy = None
    if eval_mode:
        rest = args[1:]
        if '--strategie' in rest:
            k = rest.index('--strategie')
            if k + 1 >= len(rest):
                print(__doc__)
                return 2
            strategy = rest[k + 1]
            del rest[k:k + 2]
        if len(rest) > 1:
            print(__doc__)
            return 2
        eval_folder = Path(rest[0]) if rest else ROOT / '06_Bewertung'
    if args and not (name_mode or eval_mode):
        print(__doc__)
        return 2
    lock = acquire()
    if lock is None:
        print('KI-Scan already running or lock unavailable.')
        return 1
    proc = None
    call = None
    try:
        setup_logging()
        if name_mode:
            try:
                return names_command(args)
            except names.NamesError as exc:
                print('Fehler:', exc)
                return 1
        if PENDING.exists():
            scan.LOG.error('Previous batch needs review: %s. Do not delete marker without checking files and logs.', PENDING)
            return 1
        scan.v46.ensure_dirs(ROOT)
        archive.load(PROGRAM / 'kategorien.json')
        settings = scan.load_settings(ROOT)
        names.Registry.load(PROGRAM / scan.NAMES_FILE)
        STOP.unlink(missing_ok=True)
        signal.signal(signal.SIGINT, request_stop)
        if hasattr(signal, 'SIGBREAK'):
            signal.signal(signal.SIGBREAK, request_stop)
        if ollama_ready():
            scan.LOG.error('Ollama already running. Stop external instance before manual launch.')
            return 1
        temp = ROOT / '05_Temp'
        os.environ.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
        tempfile.tempdir = str(temp)
        os.environ['PATH'] = r'C:\Program Files\Tesseract-OCR;D:\Program Files\gs\gs10.08.0\bin;' + os.environ.get('PATH', '')
        ollama_temp = ROOT / 'Ollama' / 'Temp'
        ollama_temp.mkdir(exist_ok=True)
        env = dict(os.environ, OLLAMA_MODELS=str(ROOT / 'Ollama' / 'Modelle'), OLLAMA_NO_CLOUD='1', OLLAMA_MAX_LOADED_MODELS='1',
                   OLLAMA_NUM_PARALLEL='1', OLLAMA_HOST='127.0.0.1:11434', OLLAMA_DEBUG_LOG_REQUESTS='false',
                   TEMP=str(ollama_temp), TMP=str(ollama_temp), TMPDIR=str(ollama_temp))
        exe = ROOT / 'Ollama' / 'Programm' / 'ollama.exe'
        if eval_mode and strategy:
            if strategy not in scan.CHOICES['modell_strategie']:
                raise ValueError('Unbekannte Strategie')
            settings = dict(settings, modell_strategie=strategy)
        threads = prog.auto_threads(settings['cpu_threads'])
        # F24: tatsaechlich verwendete Strategie (nach Kommandozeile)
        scan.LOG.info('Manual V4.7.3 start requested; mode %s; effective strategy %s; cpu_threads %s',
                      'bewertung' if eval_mode else 'produktion', settings['modell_strategie'], threads)
        with (ROOT / '04_Protokolle' / ('ollama-' + datetime.date.today().isoformat() + '.log')).open('ab') as out:
            proc = subprocess.Popen([str(exe), 'serve'], cwd=exe.parent, env=env, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        deadline = time.monotonic() + 90
        while not STOP.exists():
            if proc.poll() is not None:
                raise RuntimeError('Ollama exited during startup')
            if ollama_ready():
                break
            if time.monotonic() > deadline:
                raise RuntimeError('Ollama startup timeout')
            time.sleep(1)
        if not STOP.exists():
            available = {m.get('name', m.get('model')) for m in LocalModel().api('/api/tags').get('models', [])}
            if not scan.required_models(settings).issubset(available):
                raise RuntimeError('Required local models missing')
            call = scan.SharedModel(threads)
            if eval_mode:
                if not eval_folder.is_dir():
                    print('Bewertungsordner fehlt:', eval_folder)
                    return 1
                scan.evaluate(ROOT, eval_folder, call, STOP, strategy=strategy)
            else:
                watch(call)
        return 0 if not PENDING.exists() else 1
    except Exception as exc:
        scan.LOG.error('Manual launcher stopped: %s', scan.error_reason(exc))
        return 1
    finally:
        try:
            if call is not None:
                try:
                    call.finish()
                except Exception:
                    pass
            if proc is not None and proc.poll() is None:
                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                    proc.wait(timeout=15)
                except (OSError, subprocess.TimeoutExpired):
                    if proc.poll() is None:
                        subprocess.run([str(Path(os.environ['SystemRoot']) / 'System32' / 'taskkill.exe'), '/PID', str(proc.pid), '/T', '/F'], check=False)
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            scan.LOG.error('Own Ollama process did not stop; inspect manually')
            scan.LOG.info('Manual launcher ended')
        finally:
            STOP.unlink(missing_ok=True)
            release(lock)


if __name__ == '__main__':
    sys.exit(main())
