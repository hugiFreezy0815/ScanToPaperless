"""Manual Windows launcher for KI-Scan V4.6. No autostart."""
import os, sys, time, json, signal, subprocess, tempfile, datetime
from pathlib import Path
import msvcrt
import ki_scan_watch_v3 as watcher
import ki_scan_v46 as scan
import ki_scan_review_v46 as review
import archive_v4 as archive

ROOT = watcher.ROOT
PROGRAM = ROOT / 'Programm'
STOP = PROGRAM / 'stop.request'
PENDING = PROGRAM / 'processing.pending.json'
LOCK = PROGRAM / 'watcher.lock'


def acquire():
    f = LOCK.open('a+b')
    try:
        f.seek(0, 2)
        if not f.tell():
            f.write(b'0'); f.flush()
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


def watch():
    seen = {}
    scan.LOG.info('Manual V4.6 watcher started; quiet period %s seconds', watcher.QUIET)
    while not STOP.exists():
        files = sorted(p for p in (ROOT/'00_Eingang').iterdir() if p.is_file() and not p.is_symlink() and p.suffix.lower()=='.pdf')
        seen = {p:v for p,v in seen.items() if p in files}
        for path in files:
            if STOP.exists(): return
            try:
                sig = watcher.signature(path)
            except FileNotFoundError:
                continue
            now = time.monotonic()
            old = seen.get(path)
            if old is None or old[0] != sig:
                seen[path] = (sig, now); continue
            if now-old[1] < watcher.QUIET or not sig[0] or not watcher.closed_for_writing(path): continue
            if not watcher.ollama_ready():
                scan.LOG.error('Ollama unavailable; input retained'); return
            if watcher.signature(path) != sig or not watcher.closed_for_writing(path):
                seen.pop(path,None); continue
            if STOP.exists(): return
            # Persistent guard: any interrupted or failed batch requires manual review.
            with PENDING.open('x', encoding='utf-8') as f:
                json.dump({'source':str(path),'started':datetime.datetime.now().astimezone().isoformat()},f)
                f.flush(); os.fsync(f.fileno())
            scan.LOG.info('Manual watcher processing one PDF')
            if not scan.process(path, ROOT):
                scan.LOG.error('Batch incomplete; pending marker retained; manual review required'); return
            PENDING.unlink()
            seen.pop(path,None)
        if not STOP.exists(): time.sleep(watcher.POLL)


def main():
    if sys.argv[1:] == ['--stop']:
        lock = acquire()
        if lock is not None:
            release(lock); print('KI-Scan is not running.'); return 0
        request_stop(); print('Stop requested. Current batch will finish first.'); return 0
    args=sys.argv[1:]
    if args and args not in (['--preview-review'],['--preview-archive']) and not (len(args)>=3 and args[0]=='--apply-review'):
        print('Usage: no arguments | --stop | --preview-review | --preview-archive | --apply-review MANIFEST PDFNAME ...')
        return 2
    lock = acquire()
    if lock is None:
        print('KI-Scan already running or lock unavailable.'); return 1
    proc = None
    try:
        scan.setup_logging(ROOT)
        if PENDING.exists():
            scan.LOG.error('Previous batch needs review: %s. Do not delete marker without checking files and logs.', PENDING)
            return 1
        scan.ensure_dirs(ROOT)
        archive.load(PROGRAM / 'kategorien.json')
        STOP.unlink(missing_ok=True)
        signal.signal(signal.SIGINT, request_stop)
        if hasattr(signal,'SIGBREAK'): signal.signal(signal.SIGBREAK, request_stop)
        if watcher.ollama_ready():
            scan.LOG.error('Ollama already running. Stop external instance before manual launch.'); return 1
        temp = ROOT/'05_Temp'
        os.environ.update(TEMP=str(temp),TMP=str(temp),TMPDIR=str(temp))
        tempfile.tempdir = str(temp)
        os.environ['PATH'] = r'C:\Program Files\Tesseract-OCR;D:\Program Files\gs\gs10.08.0\bin;' + os.environ.get('PATH','')
        ollama_temp = ROOT/'Ollama'/'Temp'; ollama_temp.mkdir(exist_ok=True)
        env = dict(os.environ, OLLAMA_MODELS=str(ROOT/'Ollama'/'Modelle'),OLLAMA_NO_CLOUD='1',OLLAMA_MAX_LOADED_MODELS='1',OLLAMA_NUM_PARALLEL='1',OLLAMA_HOST='127.0.0.1:11434',OLLAMA_DEBUG_LOG_REQUESTS='false',TEMP=str(ollama_temp),TMP=str(ollama_temp),TMPDIR=str(ollama_temp))
        exe = ROOT/'Ollama'/'Programm'/'ollama.exe'
        scan.LOG.info('Manual V4.6 start requested')
        with (ROOT/'04_Protokolle'/('ollama-'+datetime.date.today().isoformat()+'.log')).open('ab') as out:
            proc = subprocess.Popen([str(exe),'serve'],cwd=exe.parent,env=env,stdout=out,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        deadline = time.monotonic()+90
        while not STOP.exists():
            if proc.poll() is not None: raise RuntimeError('Ollama exited during startup')
            if watcher.ollama_ready(): break
            if time.monotonic()>deadline: raise RuntimeError('Ollama startup timeout')
            time.sleep(1)
        if not STOP.exists():
            from ki_scan_quality_v46_r24 import LocalModel, SMALL, LARGE
            available={m.get('name',m.get('model')) for m in LocalModel().api('/api/tags').get('models',[])}
            if not {SMALL,LARGE}.issubset(available): raise RuntimeError('Required local models missing')
            if args==['--preview-review']: review.preview(ROOT,STOP)
            elif args==['--preview-archive']: review.preview(ROOT,STOP,archive_sample=True)
            elif args and args[0]=='--apply-review': review.apply(ROOT,Path(args[1]),args[2:],STOP,PENDING)
            else: watch()
        return 0 if not PENDING.exists() else 1
    except Exception as exc:
        scan.LOG.error('Manual launcher stopped: %s',scan.error_reason(exc)); return 1
    finally:
        try:
            if proc is not None and proc.poll() is None:
                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                    proc.wait(timeout=15)
                except (OSError, subprocess.TimeoutExpired):
                    # Only the server started by this launcher, after scan processing has returned.
                    if proc.poll() is None:
                        subprocess.run([str(Path(os.environ['SystemRoot'])/'System32'/'taskkill.exe'),'/PID',str(proc.pid),'/T','/F'],check=False)
                        try: proc.wait(timeout=10)
                        except subprocess.TimeoutExpired: scan.LOG.error('Own Ollama process did not stop; inspect manually')
            scan.LOG.info('Manual launcher ended')
        finally:
            STOP.unlink(missing_ok=True)
            release(lock)

if __name__=='__main__': sys.exit(main())
