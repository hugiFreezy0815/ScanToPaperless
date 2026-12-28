"""K23: Windows-Pruefskript. Vor der Installation aus dem entpackten Paket starten; veraendert keine Installation.

Alle Pruefungen arbeiten nur mit eigenen, synthetischen Daten in neuen Ordnern. Die KI ist in allen Pruefungen
simuliert. Ergebnis: Ordner mit Pruefbericht_K23.txt und den Einzelprotokollen (nur synthetische Inhalte; der
Benutzerordner wird in den Protokollen durch %USERPROFILE% ersetzt). Diesen Ordner zurueckmelden.

Aufruf:  python -B Pruefskript_K23.py [--ausgabe ORDNER] [--ohne-dauerlauf]

Jede ausgelassene oder nicht nachgewiesene Pflichtpruefung macht das Ergebnis UNVOLLSTAENDIG und nicht freigabefaehig.
Drei Pflichtpruefungen kann dieses Skript selbst nicht ausfuehren (AUSSERHALB); sie stehen deshalb immer als offen im
Bericht, und dieses Skript allein ist nie ein Freigabenachweis.

Rueckgabe 0 = vollstaendig bestanden, 1 = fehlgeschlagen, 2 = Ausgabeordner nicht leer,
          4 = unvollstaendig, nicht freigabefaehig (nichts fehlgeschlagen, aber Pflichtpruefungen offen).
"""
import argparse
import datetime as dt
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path

HIER = Path(__file__).resolve().parent
PROBE = 'Pr\u00fcfung \u00b7 Z\u00fcrich \u2013 61\u2019900 \u20ac'
NUR_WINDOWS = os.name == 'nt'
FEHLGESCHLAGEN, UNVOLLSTAENDIG = 1, 4
# Diese Kennungen muessen im Regressionsprotokoll als ausgefuehrt erscheinen (K22-P0, K23-P0 und Lieferumfang Abschnitt 5).
# Fehlt eine, gilt die Pruefung als nicht durchgefuehrt - auch wenn kein Fehler gemeldet wurde.
PFLICHT = ('K18-T', 'K22-W01', 'K22-W02', 'K22-W03', 'K22-W04', 'K22-W05', 'K22-W06', 'K22-W07', 'K22-W08', 'K22-W09', 'K22-W11',
           'K22-W12', 'K22-W14', 'K22-W17', 'K22-W20', 'K22-W21', 'K22-W22', 'K22-W23', 'K22-W24/W25', 'K18-GUI',
           'K23-F03-TEXTEBENE', 'K23-F03-OCR', 'K23-F11-ZUSTAND', 'K23-F11-ABBRUCH', 'K23-F11-GUI')
AUSSERHALB = (('K23-F05', 'Windows-Skript unter Windows PowerShell 5.1: zwei Laeufe, erzwungene Sperre, Abbruch, Exitcodes',
               'Windows-Abnahmetest der Entwicklung'),
              ('K22-W10', 'Upgradewege aus aelteren Staenden auf K23, je zweimal', 'Windows-Abnahmetest der Entwicklung'),
              ('K22-W27', 'Neustart des Rechners waehrend der Verarbeitung', 'nur von Hand auf einem Testrechner'))


def nicht_ausgefuehrt(protokoll):
    """Zeilen eines Einzelprotokolls, die eine ausgelassene Pruefung nennen."""
    return [z.strip() for z in protokoll.splitlines()
            if ('NICHT GEPRUEFT' in z or 'nicht ausgefuehrt' in z) and not z.startswith('V4.8.0 Regressionstests')]


def fehlende_pflicht(protokoll):
    """Pflichtkennungen ohne ausgefuehrte Pruefung im Regressionsprotokoll."""
    da = {m.group(1) for z in protokoll.splitlines() if 'NICHT GEPRUEFT' not in z
          for m in [re.match(r'\s*\[([^\]]+)\] ', z)] if m}
    return [k for k in PFLICHT if k not in da]


def gesamt(fehlgeschlagen, offen):
    """(Schlusszeile, Rueckgabecode) aus den fehlgeschlagenen Schritten und den offenen Pflichtpruefungen."""
    if fehlgeschlagen:
        return (f"GESAMT: FEHLGESCHLAGEN ({', '.join(fehlgeschlagen)}) - nicht freigabefaehig, nicht installieren, Ordner "
                'zurueckmelden', FEHLGESCHLAGEN)
    if offen:
        return (f'GESAMT: UNVOLLSTAENDIG - nicht freigabefaehig ({len(offen)} Pflichtpruefung(en) offen, siehe Liste)',
                UNVOLLSTAENDIG)
    return 'GESAMT: vollstaendig bestanden', 0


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
            with warnings.catch_warnings():                       # z.B. jsonschema.__version__: reine Hinweismeldung
                warnings.simplefilter('ignore', DeprecationWarning)
                version = getattr(m, 'VersionBind', '') or getattr(m, '__version__', 'vorhanden')
            zeilen.append(f"  {mod}: {version}")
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
    ordner = (a.ausgabe or Path.home() / f'KI-Scan-K23-Pruefung-{stempel}').resolve()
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
    schritte += [('5_Messvergleich', ['Test_K23_Messvergleich.py'], 1800),
                 ('6_Pruefergebnis', ['Test_K23_Pruefergebnis.py'], 900)]
    fehlgeschlagen, offen = [], []
    if a.ohne_dauerlauf:
        offen.append('K22-W26: Dauerlauf ausgelassen (--ohne-dauerlauf)')
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Pruefung-', ignore_cleanup_errors=True) as leer:
        env = dict(os.environ, KI_SCAN_ROOT=leer, PYTHONIOENCODING='utf-8:backslashreplace', PYTHONUTF8='1')
        for k in ('KI_SCAN_FEHLERTEST', 'KI_SCAN_ARCHIV_FEHLERTEST', 'PYTHONOPTIMIZE', 'KI_SCAN_INSTALLTEST'):
            env.pop(k, None)
        for name, args, frist in schritte:
            print(f'Pruefung {name} laeuft (kann einige Minuten dauern; dabei kann kurz ein Fenster erscheinen) ...', flush=True)
            code, dauer, log, out = lauf(name, args, ordner, env, frist)
            nicht = nicht_ausgefuehrt(out)
            if name == '1_Regression':
                nicht += [f'{k}: keine ausgefuehrte Pruefung im Protokoll' for k in fehlende_pflicht(out)]
            if code not in (0, UNVOLLSTAENDIG):
                status = 'fehlgeschlagen'
                fehlgeschlagen.append(name)
            else:
                if code == UNVOLLSTAENDIG and not nicht:
                    nicht = [f'{name}: als unvollstaendig gemeldet']
                status = 'unvollstaendig' if nicht else 'bestanden'
            offen += nicht
            zeilen.append(f'{name}: {status} (Exitcode {code}, {dauer} s, Protokoll {log})')
            print(f'  {status} ({dauer} s)', flush=True)
        status, einzel = zeichen_pruefen(ordner, env) if NUR_WINDOWS else ('nicht ausgefuehrt (kein Windows)', [])
        if status == 'fehlgeschlagen':
            fehlgeschlagen.append('7_Zeichen')
        elif status != 'bestanden':
            offen.append(f'Zeichentest PowerShell/CMD: {status}')
        zeilen.append(f'7_Zeichen_PowerShell_CMD: {status}')
        zeilen += ['    ' + e for e in einzel]
    offen += [f'{k}: {was} - durch dieses Skript nicht geprueft ({wo})' for k, was, wo in AUSSERHALB]
    schluss, code_gesamt = gesamt(fehlgeschlagen, offen)
    zeilen += ['', 'OFFENE PFLICHTPRUEFUNGEN (nicht ausgefuehrt):']
    zeilen += ['    ' + bereinigt(z)[:300] for z in dict.fromkeys(offen)]
    zeilen += ['', 'Ausserdem nicht Teil der Pruefung: echter Scanner/NAPS2 (W16), echte KI-Laeufe mit 9b/27b (KI ueberall',
               'simuliert), Bedienung von Hand (Fenster schliessen, Escape).', '', schluss]
    bericht = ordner / 'Pruefbericht_K23.txt'
    bericht.write_text(bereinigt('\n'.join(zeilen)) + '\n', encoding='utf-8-sig')
    print('\n' + zeilen[-1])
    print('Bericht:', bericht)
    print('Exitcode:', code_gesamt)
    return code_gesamt


if __name__ == '__main__':
    raise SystemExit(main())
