"""Installiert den Diagnose-Export (V4.7.3.1) als Ergaenzung zu V4.7.3.
Schreibt nur ki_scan_diagnose_v4731.py und KI-Scan-V473-Diagnose.cmd. Aendert keine bestehende Programmdatei,
keine Einstellungen, kein Register und keine Dokumente. Kann waehrend der Verarbeitung installiert werden.
"""
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(r'H:\KI-Scan\Programm')
HERE = Path(__file__).resolve().parent
MODULE = 'ki_scan_diagnose_v4731.py'
PY = r'"H:\KI-Scan\Programm\.venv\Scripts\python.exe" -B "H:\KI-Scan\Programm\ki_scan_diagnose_v4731.py"'
CMD = ('@echo off\r\ncd /d H:\\KI-Scan\\Programm\r\nset T=7\r\nset /p T=Zeitraum in Tagen (Enter = 7): \r\n'
       + PY + ' --tage %T%\r\npause\r\n').encode('ascii')


def write(target, data):
    if target.exists():
        if target.read_bytes() == data:
            return 'unveraendert'
        backup = target.with_name(target.name + '.vor-V4731')
        shutil.copyfile(target, backup)
    tmp = target.with_name('.v4731-' + target.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, target)
    if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(data).digest():
        raise RuntimeError('Schreibpruefung fehlgeschlagen: ' + target.name)
    return 'geschrieben'


def main():
    if os.name != 'nt':
        raise RuntimeError('Windows required')
    if Path(sys.executable).resolve() != (ROOT / '.venv' / 'Scripts' / 'python.exe').resolve():
        raise RuntimeError('Use existing KI-Scan venv')
    data = (HERE / MODULE).read_bytes()
    compile(data, MODULE, 'exec')
    subprocess.run([sys.executable, '-B', str(HERE / MODULE), '--selbsttest'], check=True, cwd=HERE)
    print(MODULE + ':', write(ROOT / MODULE, data))
    print('KI-Scan-V473-Diagnose.cmd:', write(ROOT / 'KI-Scan-V473-Diagnose.cmd', CMD))
    print('Diagnose-Export installiert. Start: H:\\KI-Scan\\Programm\\KI-Scan-V473-Diagnose.cmd')


if __name__ == '__main__':
    main()
