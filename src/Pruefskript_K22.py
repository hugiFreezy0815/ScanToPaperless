"""K22: Windows-Pruefskript. Vor der Installation aus dem entpackten Paket starten; veraendert keine Installation.

Alle Pruefungen arbeiten nur mit eigenen, synthetischen Daten in neuen Ordnern. Die KI ist in allen Pruefungen
simuliert. Ergebnis: Ordner mit Pruefbericht_K22.txt und den Einzelprotokollen (nur synthetische Inhalte; der
Benutzerordner wird in den Protokollen durch %USERPROFILE% ersetzt). Diesen Ordner zurueckmelden.

Aufruf:  python -B Pruefskript_K22.py [--ausgabe ORDNER] [--ohne-dauerlauf]
Rueckgabe 0 = alle ausgefuehrten Pruefungen bestanden.
"""
import argparse
import datetime as dt
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HIER = Path(__file__).resolve().parent
PROBE = 'Pr\u00fcfung \u00b7 Z\u00fcrich \u2013 61\u2019900 \u20ac'
NUR_WINDOWS = os.name == 'nt'


def bereinigt(text):
    home = str(Path.home())
    for h in (home, home.replace('\\', '\\\\'), home.replace('\\', '/')):
        if len(h) > 3:
            text = text.replace(h, '%USERPROFILE%')
    return text


def umgebung(zeilen):
    zeilen.append(f'Windows/Plattform: {platform.platform()}')
    zeilen.append(f'Python: {platform.python_version()} ({platform.architecture()[0]})')
    for mod in ('pymupdf', 'PIL', 'zxingcpp', 'jsonschema', 'tkinter', 'sqlite3', 'qrcode'):
        try:
            m = __import__(mod)
            zeilen.append(f"  {mod}: {getattr(m, 'VersionBind', '') or getattr(m, '__version__', 'vorhanden')}")
        except Exception as exc:
            zeilen.append(f'  {mod}: FEHLT ({type(exc).__name__})')
    zeilen.append('Tesseract: ' + ('gefunden' if shutil.which('tesseract') else 'nicht im Suchpfad (KI-Scan sucht auch die '
                                                                             'Standardordner)'))
    if NUR_WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\FileSystem') as k:
                zeilen.append(f"Lange Pfade in Windows aktiviert: {winreg.QueryValueEx(k, 'LongPathsEnabled')[0] == 1}")
        except OSError:
            zeilen.append('Lange Pfade in Windows aktiviert: unbekannt')
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        zeilen.append(f'Bildschirm: {r.winfo_screenwidth()}x{r.winfo_screenheight()}, Skalierung '
                      f'{round(r.winfo_fpixels("1i") / 96 * 100)} %')
        r.destroy()
    except Exception as exc:
        zeilen.append(f'Bildschirm: keine Anzeige ({type(exc).__name__})')


def lauf(name, args, ordner, env, frist):
    start = time.monotonic()
    try:
        r = subprocess.run([sys.executable, '-B', *args], cwd=str(HIER), env=env, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=frist)
        code, out = r.returncode, r.stdout + ('\n--- Fehlerausgabe ---\n' + r.stderr if r.stderr else '')
    except subprocess.TimeoutExpired:
        code, out = -1, f'ABGEBROCHEN: laenger als {frist} s'
    log = ordner / f'{name}.log'
    log.write_text(bereinigt(out), encoding='utf-8-sig')
    return code, round(time.monotonic() - start), log.name, out


def zeichen_pruefen(ordner, env):
    """F32: Konsole (CMD) und Windows PowerShell 5.1 lesen Umlaute und Sonderzeichen unveraendert."""
    datei = ordner / 'zeichenprobe.log'
    datei.write_text(PROBE + '\n', encoding='utf-8-sig')
    ergebnis = []
    powershell = shutil.which('powershell')
    if not powershell:
        return 'nicht ausgefuehrt (kein Windows PowerShell)', []
    befehl = ('[Console]::OutputEncoding = [Text.Encoding]::UTF8; '
              f"Get-Content -LiteralPath '{str(datei).replace(chr(39), chr(39) * 2)}'")
    r = subprocess.run([powershell, '-NoProfile', '-NonInteractive', '-Command', befehl], capture_output=True, timeout=60)
    gelesen = r.stdout.decode('utf-8', 'replace').strip().lstrip('\ufeff')
    ergebnis.append(f'PowerShell liest Protokoll: {"richtig" if gelesen == PROBE else "FALSCH: " + ascii(gelesen)}')
    cmd = ordner / 'zeichenprobe.cmd'
    py = f'"{sys.executable}" -B -c "print(open(r\'{datei}\', encoding=\'utf-8-sig\').read().strip())"'
    cmd.write_bytes(f'@echo off\r\nchcp 65001 >nul\r\nset PYTHONUTF8=1\r\n{py}\r\n'.encode('utf-8'))
    r = subprocess.run(['cmd', '/c', str(cmd)], capture_output=True, timeout=60, env=env)
    gelesen2 = r.stdout.decode('utf-8', 'replace').strip()
    ergebnis.append(f'Startdatei (CMD) gibt aus: {"richtig" if gelesen2 == PROBE else "FALSCH: " + ascii(gelesen2)}')
    cmd.unlink()
    ok = gelesen == PROBE and gelesen2 == PROBE
    return 'bestanden' if ok else 'fehlgeschlagen', ergebnis


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ausgabe', type=Path)
    ap.add_argument('--ohne-dauerlauf', action='store_true')
    a = ap.parse_args()
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    stempel = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    ordner = (a.ausgabe or Path.home() / f'KI-Scan-K22-Pruefung-{stempel}').resolve()
    if ordner.exists() and any(ordner.iterdir()):
        print('Ausgabeordner ist nicht leer:', ordner)
        return 2
    ordner.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(HIER))
    import ki_scan_base_v480 as base
    zeilen = [f'KI-Scan Windows-Pruefung, Build {base.BUILD}',
              f'Zeit: {dt.datetime.now().astimezone().isoformat(timespec="seconds")}',
              'KI in allen Pruefungen SIMULIERT; Daten synthetisch.' + ('' if NUR_WINDOWS else
                                                                         ' ACHTUNG: kein Windows - kein Windows-Nachweis.'), '']
    umgebung(zeilen)
    zeilen.append('')
    modus = '--windows' if NUR_WINDOWS else '--portable'
    schritte = [('1_Regression', ['Selbsttest_KI_Scan_V480.py', modus], 3600),
                ('2_Diagnose', ['Selbsttest_Diagnose_V480.py'], 900),
                ('3_K18-T', ['Test_K18_T_Ordnervorschau.py'], 900)]
    if not a.ohne_dauerlauf:
        schritte.append(('4_Dauerlauf_W26', ['Dauerlauf_W26.py', '--bericht', str(ordner / 'Dauerlauf_W26.json')], 3600))
    ergebnisse = []
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Pruefung-', ignore_cleanup_errors=True) as leer:
        env = dict(os.environ, KI_SCAN_ROOT=leer, PYTHONIOENCODING='utf-8:backslashreplace', PYTHONUTF8='1')
        for k in ('KI_SCAN_FEHLERTEST', 'KI_SCAN_ARCHIV_FEHLERTEST', 'PYTHONOPTIMIZE', 'KI_SCAN_INSTALLTEST'):
            env.pop(k, None)
        for name, args, frist in schritte:
            print(f'Pruefung {name} laeuft (kann einige Minuten dauern; dabei kann kurz ein Fenster erscheinen) ...', flush=True)
            code, dauer, log, out = lauf(name, args, ordner, env, frist)
            status = 'bestanden' if code == 0 else 'fehlgeschlagen'
            nicht = [z.strip() for z in out.splitlines() if 'NICHT GEPRUEFT' in z]
            ergebnisse.append(status)
            zeilen.append(f'{name}: {status} (Exitcode {code}, {dauer} s, Protokoll {log})')
            zeilen += ['    ' + bereinigt(z)[:300] for z in nicht]
            print(f'  {status} ({dauer} s)', flush=True)
        status, einzel = zeichen_pruefen(ordner, env) if NUR_WINDOWS else ('nicht ausgefuehrt (kein Windows)', [])
        ergebnisse.append(status)
        zeilen.append(f'5_Zeichen_PowerShell_CMD: {status}')
        zeilen += ['    ' + e for e in einzel]
    zeilen += ['', 'Nicht durch dieses Skript geprueft: echter Scanner/NAPS2 (W16), echte KI-Laeufe mit 9b/27b,',
               'Systemneustart waehrend der Verarbeitung (W27), Bedienung von Hand (Fenster schliessen, Escape).']
    fehlschlag = any(e == 'fehlgeschlagen' for e in ergebnisse)
    zeilen += ['', 'GESAMT: ' + ('MINDESTENS EINE PRUEFUNG FEHLGESCHLAGEN - nicht installieren, Ordner zurueckmelden'
                                 if fehlschlag else 'alle ausgefuehrten Pruefungen bestanden')]
    bericht = ordner / 'Pruefbericht_K22.txt'
    bericht.write_text(bereinigt('\n'.join(zeilen)) + '\n', encoding='utf-8-sig')
    print('\n' + zeilen[-1])
    print('Bericht:', bericht)
    print('Exitcode:', 1 if fehlschlag else 0)
    return 1 if fehlschlag else 0


if __name__ == '__main__':
    raise SystemExit(main())
