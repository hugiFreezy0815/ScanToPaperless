"""K23: Uebersprungene Pflichtpruefungen muessen zu "unvollstaendig, nicht freigabefaehig" fuehren.

Geprueft werden die Bewertung des Pruefskripts (mit vorgegebenen Einzelprotokollen, ueber dessen main) und der
Schluss des Regressionstests.

Aufruf:  python -B Test_K23_Pruefergebnis.py      Exitcode 0 = bestanden. Arbeitet nur in neuen Temp-Ordnern.
"""
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import Pruefskript_K23 as pruef                                                        # noqa: E402
import Selbsttest_KI_Scan_V480 as fx                                                   # noqa: E402

VOLL = ''.join(f'  [{k}] bestanden\n' for k in pruef.PFLICHT)


def lauf_mit(tmp, name, regression=VOLL, code=0, zeichen='bestanden', ausserhalb=None, extra=()):
    """Pruefskript_K23.main() mit vorgegebenen Einzelergebnissen: Exitcode und Bericht."""
    def lauf(schritt, args, ordner, env, frist):
        if schritt == '1_Regression':
            return code, 1, schritt + '.log', regression
        return 0, 1, schritt + '.log', 'ok\n'
    ziel = tmp / name
    patches = [patch.object(pruef, 'lauf', lauf), patch.object(pruef, 'zeichen_pruefen', lambda o, e: (zeichen, [])),
               patch.object(pruef, 'NUR_WINDOWS', True), patch.object(pruef, 'umgebung', lambda z: None),
               patch.object(sys, 'argv', ['Pruefskript_K23.py', '--ausgabe', str(ziel), *extra])]
    if ausserhalb is not None:
        patches.append(patch.object(pruef, 'AUSSERHALB', ausserhalb))
    with contextlib.ExitStack() as stapel, contextlib.redirect_stdout(io.StringIO()):
        for p in patches:
            stapel.enter_context(p)
        ergebnis = pruef.main()
    return ergebnis, (ziel / 'Pruefbericht_K23.txt').read_text(encoding='utf-8-sig')


def schluss(text):
    return text.strip().splitlines()[-1]


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Pruefergebnis-', ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        code, text = lauf_mit(tmp, 'alles', ausserhalb=())
        assert code == 0 and schluss(text) == 'GESAMT: vollstaendig bestanden', (code, text[-1500:])
        code, text = lauf_mit(tmp, 'ausserhalb')
        assert code == 4 and 'UNVOLLSTAENDIG - nicht freigabefaehig (3 ' in schluss(text), (code, text[-1500:])
        assert all(k in text for k in ('K23-F05', 'K22-W10', 'K22-W27')), text[-1500:]
        print('  [K23-PRUEF-1] Vollstaendig nur ohne offene Punkte; F05, W10, W27 stehen sonst als offen (Exitcode 4)')

        ohne_ocr = VOLL.replace('[K23-F03-OCR] bestanden', '[K23-F03-OCR] NICHT GEPRUEFT - Tesseract nicht gefunden')
        for name, kw in (('ocr_null', dict(regression=ohne_ocr)), ('ocr_vier', dict(regression=ohne_ocr, code=4))):
            code, text = lauf_mit(tmp, name, ausserhalb=(), **kw)
            assert code == 4 and 'nicht freigabefaehig' in schluss(text) and 'alle ausgefuehrten' not in text, \
                (name, code, text[-1500:])
            assert '[K23-F03-OCR] NICHT GEPRUEFT' in text and '1_Regression: unvollstaendig' in text, text[-1500:]
        print('  [K23-PRUEF-2] Uebersprungene P0-Pruefung: unvollstaendig, nicht freigabefaehig, Exitcode 4')

        for k in ('K22-W03', 'K23-F11-ABBRUCH', 'K23-F03-TEXTEBENE'):      # still weggefallen, ohne jede Meldung
            code, text = lauf_mit(tmp, 'fehlt_' + k, regression=VOLL.replace(f'  [{k}] bestanden\n', ''), ausserhalb=())
            assert code == 4 and f'{k}: keine ausgefuehrte Pruefung im Protokoll' in text, (k, code, text[-1500:])
        code, text = lauf_mit(tmp, 'teilfall', ausserhalb=(),
                              regression=VOLL + '  [K22-W03] NICHT GEPRUEFT - Fall symlink nicht herstellbar\n')
        assert code == 4 and 'Fall symlink' in text, (code, text[-1500:])
        code, text = lauf_mit(tmp, 'zeichen', zeichen='nicht ausgefuehrt (kein Windows PowerShell)', ausserhalb=())
        assert code == 4 and 'Zeichentest' in text, (code, text[-1500:])
        code, text = lauf_mit(tmp, 'dauerlauf', extra=['--ohne-dauerlauf'], ausserhalb=())
        assert code == 4 and 'K22-W26' in text, (code, text[-1500:])
        print('  [K23-PRUEF-3] Fehlende, teilweise, abgewaehlte oder nicht moegliche Pruefung: Exitcode 4')

        for name, kw in (('rot', dict(code=1)), ('rot_zeichen', dict(zeichen='fehlgeschlagen'))):
            code, text = lauf_mit(tmp, name, regression=ohne_ocr, ausserhalb=(), **{k: v for k, v in kw.items()})
            assert code == 1 and 'FEHLGESCHLAGEN' in schluss(text), (name, code, text[-1500:])
        print('  [K23-PRUEF-4] Fehlschlag geht vor: Exitcode 1')

    with patch.object(fx, 'RESULTS', [('A', 'x')]), patch.object(fx, 'NICHT_GEPRUEFT', []):
        assert fx.abschluss('Test', False) == ('V4.8.0 Regressionstests OK: 1 Pruefungen (Test).', 0)
        with contextlib.redirect_stdout(io.StringIO()):
            fx.ok('K23-F03-OCR', 'NICHT GEPRUEFT - Tesseract nicht gefunden')
        zeile, code = fx.abschluss('Test', False)
        assert code == 4 and 'UNVOLLSTAENDIG - nicht freigabefaehig' in zeile and 'K23-F03-OCR' in zeile, (code, zeile)
        assert len(fx.RESULTS) == 1, fx.RESULTS
        installation, code = fx.abschluss('Test', True)
        assert code == 0 and installation.startswith(zeile), 'Installation darf nicht an ausgesetzten Fensterpruefungen scheitern'
    print('  [K23-PRUEF-5] Regressionstest: ausgelassene Pruefungen zaehlen nicht als bestanden; Schluss "UNVOLLSTAENDIG"')
    print('K23 Pruefergebnis: bestanden.')
    return 0


if __name__ == '__main__':
    os.environ.pop('KI_SCAN_INSTALLTEST', None)
    raise SystemExit(main())
