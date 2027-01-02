"""Manueller Windows-Starter fuer KI-Scan V4.8.0. Kein Autostart. Wurzel = Ordner ueber "Programm" (R05).

Aufrufe:
  (ohne)                                           Eingangsordner ueberwachen und verarbeiten
  --stop                                           nach dem aktuellen Stapel beenden
  --status                                         Laufzustand, offene Stapel, Installationssperre
  --fortsetzen                                     unterbrochenen Stapel kontrolliert fortsetzen (F36)
  --zuruecksetzen                                  unterbrochenen Stapel als manuell geklaert markieren (Dateien bleiben)
  --vergleichstest [ORDNER] [--strategie S]        Testkopien auswerten (Standard: 06_Bewertung), S = 9b_dann_27b | nur_27b
  --bewertung [ORDNER] [--strategie S]             wie --vergleichstest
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
import configuration
import ki_scan as scan
import ki_scan_model as model
import ki_scan_base as base
import ki_scan_betrieb as betrieb
import ki_scan_progress as prog
import ki_scan_names as names
import local_environment
import model_versions
from analysis_basics import LocalModel

ROOT = base.ROOT
PROGRAM = ROOT / 'Programm'
STOP = PROGRAM / 'stop.request'
ABBRUCH = PROGRAM / 'ki_abbruch.request'   # K22 (W23): laufende KI-Anfrage abbrechen
PENDING = PROGRAM / 'processing.pending.json'
LOCK = PROGRAM / 'watcher.lock'
POLL = 2
QUIET = 30
OLLAMA_PORT = 11434
SAMMELN = 120          # K23 (F12): so lange hoechstens auf weitere ankommende Dateien warten (ab erster Sichtung)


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


def _daily_emit(handler):
    def emit(record):
        day = datetime.datetime.fromtimestamp(record.created).strftime('%Y-%m-%d')
        with (handler.folder / (day + '.log')).open('a', encoding='utf-8-sig') as f:    # BOM nur am Dateianfang
            f.write(handler.format(record) + '\n')
    return emit


def setup_logging(root=None):
    import logging
    scan.setup_logging(root or ROOT)
    for h in logging.getLogger().handlers:
        if type(h).__name__ == 'DailyLog':       # K22 (F32): neue Tagesdateien mit BOM, damit PowerShell 5.1 sie als UTF-8 liest
            h.emit = _daily_emit(h)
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


class StartProblem(RuntimeError):
    """The processing cannot start. The code is for the log, the text for the user."""

    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def explain(text):
    """Tell the user why the run ends by itself. The console closes with the run, so the window shows the text, too."""
    print(text)
    with (PROGRAM / base.STOP_REASON).open('a', encoding='utf-8') as f:
        f.write(text + '\n')


def request_stop(*args):
    STOP.touch()


def watch(call):
    seen = {}
    scan.event('steuerung', 'Watcher gestartet', ruhezeit_s=QUIET, version=scan.VERSION)
    try:
        # R07/R08.1/R13.1: unterbrochene Korrekturen/Ruecknahmen unter der Schreibsperre zu Ende fuehren; eine in einem
        # anderen Prozess aktive Korrektur haelt die Sperre und wird daher nie zurueckgesetzt
        for cid, st in base.CorrectionJournal(ROOT).recover(timeout=120):
            scan.event('steuerung', 'Korrektur wiederhergestellt', status=st)
        import ki_scan_archive as arc
        offen = arc.index_retry(ROOT)   # K22-03: ausstehende Indexabgleiche nachholen
        if offen:
            scan.event('steuerung', 'Indexabgleich ausstehend', anzahl=len(offen))
    except base.Locked:
        scan.event('steuerung', 'Korrekturpruefung verschoben', grund='Schreibsperre belegt')
    try:   # K16: Datenbank - kurze Integritaetspruefung und taegliche Sicherung (Backup-API)
        import ki_scan_db as kdb
        st = kdb.startup(ROOT)
        if st['probleme']:
            scan.event('steuerung', 'Datenbank fehlerhaft', anzahl=len(st['probleme']), aktion='Wiederherstellung in der Oberflaeche')
        elif st['sicherung']:
            scan.event('steuerung', 'Datenbank gesichert', art='taeglich')
    except Exception as exc:
        scan.event('steuerung', 'Datenbankpruefung fehlgeschlagen', fehler=type(exc).__name__)
    if base.CorrectionJournal(ROOT).incomplete():
        scan.event('steuerung', 'Rueckstellung unvollstaendig', anzahl=len(base.CorrectionJournal(ROOT).incomplete()))
    while not STOP.exists():
        if base.install_locked(ROOT):
            scan.event('steuerung', 'Installationssperre erkannt', aktion='beendet')
            return
        if not STOP.exists() and ollama_ready():
            # R11/K16: nur Ergebnisse, keine Ablage; je Durchgang ein Dokument, neue Scans und Beenden haben Vorrang
            scan.reanalyse_pending(ROOT, call, limit=1, stop=lambda: STOP.exists() or any(
                p.suffix.lower() == '.pdf' for p in (ROOT / '00_Eingang').iterdir() if p.is_file()))
        files = sorted(p for p in (ROOT / '00_Eingang').iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower() == '.pdf')
        seen = {p: v for p, v in seen.items() if p in files}
        bereit, noch_nicht = [], 0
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
                noch_nicht += 1
                continue
            if now - old[1] < QUIET or not sig[0] or not closed_for_writing(path):
                noch_nicht += 1
                continue
            bereit.append((path, sig))
        # K23 (F12): solange weitere Dateien gerade ankommen, kurz warten und dann gemeinsam verarbeiten (hoechstens
        # SAMMELN Sekunden ab der ersten fertigen Datei)
        if bereit and noch_nicht and time.monotonic() - min(seen[p][1] for p, _ in bereit) < SAMMELN:
            bereit = []
        if bereit:
            if not ollama_ready():
                scan.event('steuerung', 'Ollama nicht erreichbar', eingabe='behalten')
                explain('Die lokale KI ist nicht mehr erreichbar. Die Scans bleiben im Eingang. KI-Scan neu starten.')
                return
            fertig = []
            for path, sig in bereit[:scan.GRUPPE_MAX]:
                if signature(path) != sig or not closed_for_writing(path):
                    seen.pop(path, None)
                    continue
                fertig.append(path)
            if STOP.exists():
                return
            if fertig:
                configuration.current(ROOT)     # before the marker: an invalid file leaves no interrupted batch
                with PENDING.open('x', encoding='utf-8') as f:
                    json.dump({'source': str(fertig[0]), 'anzahl': len(fertig), 'started': datetime.datetime.now().astimezone().isoformat(),
                               'version': scan.VERSION}, f)
                    f.flush()
                    os.fsync(f.fileno())
                scan.event('steuerung', 'Stapel gestartet', dateien=len(fertig))
                ok = scan.process(fertig[0], ROOT, call) if len(fertig) == 1 else \
                    scan.process_group(fertig, ROOT, call, stop=STOP.exists)
                if not ok:
                    scan.event('steuerung', 'Stapel unvollstaendig', marker='behalten')
                    explain('Ein Stapel wurde nicht abgeschlossen. Er bleibt erhalten; in der Oberflaeche "Fortsetzen" waehlen.')
                    return
                PENDING.unlink()
                for path in fertig:
                    seen.pop(path, None)
        if not STOP.exists():
            time.sleep(POLL)


NAME_COMMANDS = {'--namen': 0, '--absender-gleich': 2, '--absender-getrennt': 2, '--absender-umbenennen': 2,
                 '--dokumentart-umbenennen': 3, '--dokumentart-zusammenfuehren': 3, '--namen-rueckgaengig': 0}


def names_command(args):
    if args[0] == '--namen':
        return _names_command(args)
    with base.write_lock(ROOT, 120):  # R13.1: Register nur unter der gemeinsamen Schreibsperre lesen und schreiben
        return _names_command(args)


def _names_command(args):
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
        print('Gespeichert. Rueckgaengig: KI-Scan-V480-Namen-rueckgaengig.cmd')
        print(reg.summary())
        return 0
    {'--absender-gleich': reg.confirm_same, '--absender-getrennt': reg.confirm_separate,
     '--absender-umbenennen': reg.rename_sender, '--dokumentart-umbenennen': reg.rename_type,
     '--dokumentart-zusammenfuehren': reg.merge_type}[cmd](*rest)
    reg.save(backup=True)
    print('Gespeichert (Sicherung in Programm\\Namen-Sicherungen). Gilt fuer kuenftige Dokumente.')
    print(reg.summary())
    return 0


def status():
    lock = acquire()
    running = lock is None
    if lock is not None:
        release(lock)
    data = base.read_json(PROGRAM / scan.STATUS_FILE, {}) or {}
    return {'laeuft': running, 'installationssperre': base.install_locked(ROOT), 'marker': PENDING.exists(),
            'offene_stapel': [p.name for p in base.open_batches(ROOT)],
            'stapel_lage': {k: [p.name for p in v] for k, v in base.stapel_lage(ROOT).items()}, 'status': data}


def reset_open_batch():
    """Markiert den unterbrochenen Stapel als manuell geklaert. Veroeffentlichte Teile, Original und Eingabe bleiben."""
    lock = acquire()
    if lock is None:
        explain('KI-Scan laeuft. Zuerst beenden.')
        return 1
    try:
        aktiv = 0
        for p in base.open_batches(ROOT):
            j = base.BatchJournal.load(p)
            try:
                j.claim()                                 # K23 (F11): vor jeder Aktion erneut pruefen
            except base.Locked:
                aktiv += 1
                explain(f"Stapel {j.data['token']} wird gerade verarbeitet und bleibt unveraendert.")
                continue
            try:
                j = base.BatchJournal.load(p)
                if j.data.get('status') != 'laufend':
                    continue
                j.finish('manuell_geklaert')
                print('Stapel', j.data['token'], 'als manuell geklaert markiert;', len(j.data['teile']),
                      'Teil(e) waren veroeffentlicht.')
            finally:
                j.release()
        if aktiv:
            return 1
        PENDING.unlink(missing_ok=True)
        scan.event('steuerung', 'Stapel zurueckgesetzt')
        return 0
    finally:
        release(lock)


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
    if args == ['--status']:
        print(json.dumps(status(), ensure_ascii=False, indent=1))
        return 0
    if args == ['--zuruecksetzen']:
        return reset_open_batch()
    resume = args == ['--fortsetzen']
    if resume:
        args = []
    name_mode = bool(args) and args[0] in NAME_COMMANDS
    eval_mode = bool(args) and args[0] in ('--bewertung', '--vergleichstest')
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
    for _ in range(4):              # K22: kurze Statusabfrage der Oberflaeche abwarten
        if lock is not None:
            break
        time.sleep(0.25)
        lock = acquire()
    if lock is None:
        print('KI-Scan already running or lock unavailable.')
        return 1
    proc = None
    call = None
    try:
        setup_logging()
        (PROGRAM / base.STOP_REASON).unlink(missing_ok=True)
        print(f'KI-Scan {base.BUILD} - {base.installation_art(ROOT).upper()} - {ROOT}', flush=True)
        if name_mode:
            try:
                return names_command(args)
            except names.NamesError as exc:
                print('Fehler:', exc)
                return 1
        if base.install_locked(ROOT):
            explain('Installation oder Migration laeuft. Start nicht moeglich.')
            return 1
        open_journals = base.open_batches(ROOT)
        if (PENDING.exists() or open_journals) and not (resume and open_journals):
            scan.event('steuerung', 'Unterbrochener Stapel', journale=len(open_journals), marker=PENDING.exists())
            explain('Ein Stapel wurde unterbrochen. Bitte in der Oberflaeche pruefen oder --fortsetzen / --zuruecksetzen verwenden.')
            return 1
        # K22 (W20): vor dem Anlegen von Ordnern - ein fehlendes Laufwerk darf nicht als leeres Archiv erscheinen
        pruefung = betrieb.startpruefung(ROOT, abweichungen=False, processing=False)
        for b in pruefung['befunde']:
            if b['code'] == 'RESTE':
                print(b['text'])
                scan.event('steuerung', 'Startpruefung', grund=b['code'], anzahl=b['anzahl'])
        if pruefung['blockiert']:
            for b in pruefung['befunde']:
                if b['stufe'] == 'blockiert':
                    explain(b['text'])
                    scan.event('steuerung', 'Startpruefung', grund=b['code'], anzahl=b['anzahl'])
            return 1
        base.ensure_dirs(ROOT)
        settings = scan.load_settings(ROOT)
        replaced = model_versions.changed(ROOT, settings)
        if replaced:
            scan.event('steuerung', 'Startpruefung', grund='KI_MODELL', anzahl=len(replaced))
            if not eval_mode:
                explain(model_versions.text(replaced))
                return 1
            print(model_versions.text(replaced))        # the comparison helps to decide about the new model
        names.Registry.load(PROGRAM / scan.NAMES_FILE)
        STOP.unlink(missing_ok=True)
        ABBRUCH.unlink(missing_ok=True)
        signal.signal(signal.SIGINT, request_stop)
        if hasattr(signal, 'SIGBREAK'):
            signal.signal(signal.SIGBREAK, request_stop)
        if ollama_ready():
            raise StartProblem('OLLAMA_LAEUFT_BEREITS', 'Ollama laeuft bereits. KI-Scan startet sein eigenes Ollama, das nur auf '
                               'diesem PC erreichbar ist. Bitte das andere beenden (Symbol neben der Uhr) und neu starten.')
        temp = ROOT / '05_Temp'
        os.environ.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
        tempfile.tempdir = str(temp)
        os.environ['PATH'] = r'C:\Program Files\Tesseract-OCR;D:\Program Files\gs\gs10.08.0\bin;' + os.environ.get('PATH', '')
        odir = base.ollama_dir(ROOT, settings)
        ollama_temp = odir / 'Temp'
        ollama_temp.mkdir(exist_ok=True)
        env = dict(os.environ, OLLAMA_MODELS=str(odir / 'Modelle'), OLLAMA_NO_CLOUD='1', OLLAMA_MAX_LOADED_MODELS='1',
                   OLLAMA_NUM_PARALLEL='1', OLLAMA_HOST=f'127.0.0.1:{OLLAMA_PORT}', OLLAMA_DEBUG_LOG_REQUESTS='false',
                   OLLAMA_ORIGINS='',         # a setting of the user could let web pages in
                   TEMP=str(ollama_temp), TMP=str(ollama_temp), TMPDIR=str(ollama_temp))
        exe = odir / 'Programm' / 'ollama.exe'
        if eval_mode and strategy:
            if strategy not in scan.CHOICES['modell_strategie']:
                raise ValueError('Unbekannte Strategie')
            settings = dict(settings, modell_strategie=strategy)
        threads = prog.auto_threads(settings['cpu_threads'])
        # F24: tatsaechlich verwendete Strategie (nach Kommandozeile)
        scan.event('steuerung', 'Start', modus='vergleichstest' if eval_mode else ('fortsetzen' if resume else base.installation_art(ROOT)),
                   installation=base.installation_art(ROOT),
                   strategie=settings['modell_strategie'], cpu_threads=threads, version=scan.VERSION)
        with (ROOT / '04_Protokolle' / ('ollama-' + datetime.date.today().isoformat() + '.log')).open('ab') as out:
            proc = subprocess.Popen([str(exe), 'serve'], cwd=exe.parent, env=env, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        deadline = time.monotonic() + 90
        while not STOP.exists():
            if proc.poll() is not None:
                raise StartProblem('OLLAMA_BEENDET', 'Ollama konnte nicht starten. Der Grund steht in 04_Protokolle, Datei ollama-(Datum).log.')
            if ollama_ready():
                break
            if time.monotonic() > deadline:
                raise StartProblem('OLLAMA_ZEITLIMIT', 'Ollama ist nach 90 Sekunden nicht bereit. Bitte neu starten.')
            time.sleep(1)
        if not STOP.exists():
            if local_environment.reachable_from_network(OLLAMA_PORT):
                raise StartProblem('OLLAMA_IM_NETZ', 'Ollama ist von anderen Computern aus erreichbar. KI-Scan verarbeitet nichts, solange das so ist.')
            available = {m.get('name', m.get('model')) for m in LocalModel().api('/api/tags').get('models', [])}
            if not scan.required_models(settings).issubset(available):
                raise StartProblem('MODELLE_FEHLEN', 'KI-Modelle fehlen: ' + ', '.join(sorted(scan.required_models(settings) - available)))
            if not eval_mode:
                model_versions.remember(ROOT, settings)
            call = scan.shared_model(settings, abbruch=ABBRUCH.exists)
            if eval_mode:
                if not eval_folder.is_dir():
                    explain(f'Testordner fehlt: {eval_folder}')
                    return 1
                scan.evaluate(ROOT, eval_folder, call, STOP, strategy=strategy, label='vergleichstest')
            elif resume:
                alle = True
                for journal in open_journals:             # K23 (F11): jeden unterbrochenen Stapel, aeltester zuerst
                    if STOP.exists():
                        alle = False
                        break
                    if base.batch_state(ROOT, journal) == 'beendet':
                        continue
                    data = base.read_json(journal, {})
                    src = Path(data['eingang']) if data.get('eingang') else None
                    if scan.process(src, ROOT, call, resume_journal=journal):
                        scan.event('steuerung', 'Stapel fortgesetzt und abgeschlossen')
                    else:
                        alle = False
                if alle and not base.open_batches(ROOT):
                    PENDING.unlink(missing_ok=True)
                    watch(call)
            else:
                watch(call)
        return 0 if not PENDING.exists() else 1
    except model.ModelUnavailable as exc:
        scan.event('steuerung', 'Lokale KI angehalten', grund=exc.grund, aktion='Stapel bleibt erhalten und kann fortgesetzt werden')
        explain({'frist': 'Die lokale KI hat innerhalb der Frist nicht geantwortet.', 'abgebrochen': 'KI-Anfrage abgebrochen.'}.get(
            exc.grund, 'Die lokale KI ist nicht erreichbar.') +
            ' Der Stapel bleibt erhalten; in der Oberflaeche "Fortsetzen" waehlen.')
        return 1
    except StartProblem as exc:
        scan.event('steuerung', 'Start nicht moeglich', grund=exc.code)
        explain(str(exc))
        return 1
    except configuration.ConfigurationError as exc:
        explain(str(exc))
        scan.event('steuerung', 'Abbruch', grund='KONFIGURATION')
        return 1
    except Exception as exc:
        scan.event('steuerung', 'Abbruch', grund=type(exc).__name__)
        explain(f'KI-Scan wurde durch einen Fehler beendet ({type(exc).__name__}). Die Scans bleiben erhalten.')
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
                            scan.event('steuerung', 'Ollama nicht beendet', hinweis='manuell pruefen')
            scan.event('steuerung', 'Beendet')
        finally:
            STOP.unlink(missing_ok=True)
            release(lock)


if __name__ == '__main__':
    sys.exit(main())
