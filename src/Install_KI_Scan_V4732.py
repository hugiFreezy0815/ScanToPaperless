"""Installiert den korrigierten Diagnose-Export V4.7.3.2 (Positivliste) als Ergaenzung zu V4.7.3.

- F43: prueft zuerst, ob die installierte V4.7.3 genau der ausgelieferten Version entspricht.
- F43: vorhandene Diagnosedateien werden mit Zeitstempel nach Programm\\Sicherung\\V4732-Installation-<Zeit> gesichert.
  Der alte Export ki_scan_diagnose_v4731.py wird dorthin VERSCHOBEN, damit er nicht versehentlich weiter benutzt wird.
- F42: die neue Startdatei uebergibt keinen Zeitraum mehr; die Abfrage und Pruefung erfolgt in Python.
Aendert keine Verarbeitungsdatei, keine Einstellungen, kein Register und keine Dokumente.
"""
import datetime as dt
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(r'H:\KI-Scan\Programm')
HERE = Path(__file__).resolve().parent
MODULE = 'ki_scan_diagnose_v4732.py'
TEST = 'Selbsttest_Diagnose_V4732.py'
CMD_NAME = 'KI-Scan-V473-Diagnose.cmd'
OLD = ['ki_scan_diagnose_v4731.py', CMD_NAME, 'KI-Scan-V473-Diagnose.cmd.vor-V4731']
BASE = {'ki_scan_v473.py': '8e6cf5f7f44ce1a2aa2fed40bc2dd7fc96090f106ac14824ca6b5fba5e38d733'}
CMD = ('@echo off\r\ncd /d H:\\KI-Scan\\Programm\r\n'
       '"H:\\KI-Scan\\Programm\\.venv\\Scripts\\python.exe" -B "H:\\KI-Scan\\Programm\\ki_scan_diagnose_v4732.py"\r\n'
       'pause\r\n').encode('ascii')


def normalized_hash(path):
    text = path.read_bytes().decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def check_base():
    for name, expected in BASE.items():
        p = ROOT / name
        if not p.is_file():
            raise RuntimeError(f'{name} fehlt. Zuerst V4.7.3 installieren.')
        if normalized_hash(p) != expected:
            raise RuntimeError(f'{name} entspricht nicht der ausgelieferten V4.7.3 (veraendert oder andere Version). '
                               'Installation abgebrochen, nichts wurde geaendert.')


def write(target, data):
    tmp = target.with_name('.v4732-' + target.name + '.tmp')
    tmp.write_bytes(data)
    os.replace(tmp, target)
    if target.read_bytes() != data:
        raise RuntimeError('Schreibpruefung fehlgeschlagen: ' + target.name)


def main():
    if os.name != 'nt':
        raise RuntimeError('Windows erforderlich')
    if Path(sys.executable).resolve() != (ROOT / '.venv' / 'Scripts' / 'python.exe').resolve():
        raise RuntimeError('Bitte mit der bestehenden KI-Scan-venv starten')
    check_base()
    module, test = (HERE / MODULE).read_bytes(), (HERE / TEST).read_bytes()
    compile(module, MODULE, 'exec')
    compile(test, TEST, 'exec')
    subprocess.run([sys.executable, '-B', str(HERE / TEST)], check=True, cwd=HERE)   # Datenschutztests vor jeder Aenderung
    backup = ROOT / 'Sicherung' / f"V4732-Installation-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=False)
    for name in OLD + [MODULE, TEST]:
        p = ROOT / name
        if p.exists():
            shutil.copy2(p, backup / name)
            if (backup / name).read_bytes() != p.read_bytes():
                raise RuntimeError('Sicherung fehlerhaft: ' + name)
            print('gesichert:', name)
    write(ROOT / MODULE, module)
    write(ROOT / TEST, test)
    write(ROOT / CMD_NAME, CMD)
    for name in ('ki_scan_diagnose_v4731.py', 'KI-Scan-V473-Diagnose.cmd.vor-V4731'):
        p = ROOT / name
        if p.exists():
            p.unlink()   # gesicherte Kopie liegt im Sicherungsordner
            print('alte Diagnose in Sicherung verschoben:', name)
    print('Sicherung:', backup)
    print('Diagnose-Export V4.7.3.2 installiert. Start:', ROOT / CMD_NAME)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('FEHLER:', exc)
        sys.exit(1)
