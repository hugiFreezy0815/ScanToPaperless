"""Windows folder watcher for ki_scan_v3.py; run in a normal console."""
import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
import sys
import tempfile
import time
import urllib.request
import json
import msvcrt
import ki_scan_v3 as scan

ROOT = Path(r'H:\KI-Scan')
POLL = 2
QUIET = 30


def signature(path):
    s = path.stat()
    return s.st_size, s.st_mtime_ns, s.st_ctime_ns


def closed_for_writing(path):
    # An exclusive Windows open fails while an incompatible handle is open.
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    create = k.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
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


def watch():
    seen = {}
    failed = set()
    waiting = False
    scan.LOG.info('Watcher started; quiet period %s seconds', QUIET)
    while True:
        files = sorted(p for p in (ROOT / '00_Eingang').iterdir()
                       if p.suffix.lower() == '.pdf' and p.is_file() and not p.is_symlink())
        seen = {p: v for p, v in seen.items() if p in files}
        for path in files:
            if path in failed:
                continue
            try:
                sig = signature(path)
                now = time.monotonic()
                old = seen.get(path)
                if old is None or old[0] != sig:
                    seen[path] = (sig, now)
                    continue
                if now - old[1] < QUIET or not sig[0] or not closed_for_writing(path):
                    continue
                if not ollama_ready():
                    if not waiting:
                        scan.LOG.warning('Ollama unavailable; incoming files retained')
                    waiting = True
                    break
                waiting = False
                if signature(path) != sig or not closed_for_writing(path):
                    seen.pop(path, None)
                    continue
                scan.LOG.info('Watcher processing one PDF')
                if not scan.process(path, ROOT):
                    failed.add(path)
                    scan.LOG.warning('Input retained; manual inspection required before restart')
                seen.pop(path, None)
            except Exception as exc:
                failed.add(path)
                scan.LOG.error('Watcher stopped processing this input (%s); inspect before restart', type(exc).__name__)
        time.sleep(POLL)


def main():
    for name in ('00_Eingang','01_Fertig','02_Pruefen','03_Originale','04_Protokolle','05_Temp'):
        (ROOT / name).mkdir(parents=True, exist_ok=True)
    os.environ.update(TEMP=str(ROOT/'05_Temp'), TMP=str(ROOT/'05_Temp'), TMPDIR=str(ROOT/'05_Temp'))
    tempfile.tempdir = str(ROOT/'05_Temp')
    os.environ['PATH'] = r'C:\Program Files\Tesseract-OCR;D:\Program Files\gs\gs10.08.0\bin;' + os.environ.get('PATH','')
    scan.setup_logging(ROOT)
    with (ROOT/'Programm'/'watcher.lock').open('a+b') as lock:
        lock.seek(0,2)
        if lock.tell() == 0:
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            print('Watcher already running or lock unavailable.'); return 1
        try:
            watch()
        except KeyboardInterrupt:
            scan.LOG.info('Watcher stopped by user')
        finally:
            lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    return 0


if __name__ == '__main__':
    sys.exit(main())
