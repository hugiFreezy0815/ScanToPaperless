"""K23: Regressionstest zum Leistungsvergleich (Messlauf_K23.py).

Gegenversuch aus der Abnahme: vertauschte Arbeitgeberzuordnungen fuer Oktober und November muessen als Abweichung
mit Exitcode ungleich 0 erscheinen - auch dann, wenn beide Pakete denselben Fehler haben. Ausgangspunkt ist ein
wirklicher Einzellauf mit simulierter KI; veraendert wird danach nur dessen Messergebnis.

Aufruf:  python -B Test_K23_Messvergleich.py      Exitcode 0 = bestanden. Arbeitet nur in neuen Temp-Ordnern.
"""
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import Messlauf_K23 as mess                                                            # noqa: E402

OKT, NOV = '10_Oktober.pdf', '11_November.pdf'
ARBEITGEBER_FELDER = ('aussteller', 'ordner')


def einzellauf(tmp):
    """Echter Lauf: elf synthetische Abrechnungen durch dieses Paket, Ergebnisse ueber die Journale zugeordnet."""
    ziel = tmp / 'lauf.json'
    env = {k: v for k, v in os.environ.items() if k not in ('KI_SCAN_ROOT', 'KI_SCAN_FEHLERTEST')}
    env['PYTHONUTF8'] = '1'
    r = subprocess.run([sys.executable, '-B', str(HIER / 'Messlauf_K23.py'), '--einzeln', str(HIER), 'ohne', str(ziel),
                        '--simulation'], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace',
                       timeout=900)
    assert r.returncode == 0 and ziel.is_file(), ('Einzellauf', r.returncode, r.stdout[-1500:], r.stderr[-1500:])
    return json.loads(ziel.read_text(encoding='utf-8'))


def vertauscht(bericht):
    """Oktober erhaelt den Arbeitgeber des Novembers und umgekehrt (Aussteller, Ordner, Name im Dateinamen)."""
    b = copy.deepcopy(bericht)
    okt, nov = b['dokumente'][OKT][0], b['dokumente'][NOV][0]
    a, z = okt['aussteller'], nov['aussteller']
    for feld in ARBEITGEBER_FELDER:
        okt[feld], nov[feld] = nov[feld], okt[feld]
    kurz = lambda firma: firma.replace(' AG', '').replace(' ', '-')
    okt['datei'] = okt['datei'].replace(kurz(a), kurz(z))
    nov['datei'] = nov['datei'].replace(kurz(z), kurz(a))
    return b


def gesamtlauf(tmp, name, laeufe):
    """Messlauf_K23.main() mit den vorgegebenen Einzelergebnissen: liefert Exitcode und Bericht."""
    ausgabe = tmp / name
    folge = [copy.deepcopy(x) for x in laeufe]

    def einzeln(args, **kw):
        i = args.index('--einzeln')
        b = folge.pop(0)
        b['regel'] = args[i + 2] == 'regel'
        Path(args[i + 3]).write_text(json.dumps(b), encoding='utf-8')
        return subprocess.CompletedProcess(args, 0, '', '')
    argv = ['Messlauf_K23.py', '--paket', str(tmp / 'alt'), '--paket', str(tmp / 'neu'), '--ausgabe', str(ausgabe),
            '--simulation']
    with patch.object(mess.subprocess, 'run', einzeln), patch.object(sys, 'argv', argv), \
            contextlib.redirect_stdout(io.StringIO()):
        code = mess.main()
    return code, (ausgabe / 'Messbericht_K23.txt').read_text(encoding='utf-8-sig')


def main():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    with tempfile.TemporaryDirectory(prefix='KI-Scan-Messvergleich-', ignore_cleanup_errors=True) as tmp:
        tmp = Path(tmp)
        echt = einzellauf(tmp)
        alt, neu = dict(echt, paket='ALT'), dict(echt, paket='NEU')
        anzahl = {n: len(v) for n, v in echt['dokumente'].items()}
        assert len(anzahl) == 11 and set(anzahl.values()) == {1} and not echt['nicht_zugeordnet'], anzahl

        code, text = gesamtlauf(tmp, 'gleich', [alt, alt, neu, neu])
        assert code == 0 and 'ERGEBNIS: keine Abweichung.' in text and text.count('11 von 11') == 2, (code, text[-2000:])
        print('  [K23-MESS-1] Unveraendert: 11 von 11 je Variante wie Referenz und gleich, Exitcode 0')

        code, text = gesamtlauf(tmp, 'tausch_neu', [alt, alt, vertauscht(neu), vertauscht(neu)])
        assert code == 1 and '9 von 11' in text and 'NICHT bestaetigt' in text, (code, text[-3000:])
        for name in (OKT, NOV):
            assert f'{name}: Aussteller: ' in text, (name, text[-3000:])
        assert '01_Januar.pdf: ' not in text, text[-3000:]
        print('  [K23-MESS-2] Oktober/November im neuen Paket vertauscht: genau diese zwei Dokumente gemeldet, Exitcode 1')

        code, text = gesamtlauf(tmp, 'tausch_beide', [vertauscht(x) for x in (alt, alt, neu, neu)])
        assert code == 1 and text.count('11 von 11') == 2 and f'{OKT}: Aussteller: Soll ' in text, (code, text[-3000:])
        print('  [K23-MESS-3] Derselbe Tausch in beiden Paketen: Paketvergleich gleich, Referenz meldet ihn, Exitcode 1')

        falsch = copy.deepcopy(neu)                          # Ergebnisdateien selbst den falschen Eingaben zugeordnet
        falsch['dokumente'][OKT], falsch['dokumente'][NOV] = falsch['dokumente'][NOV], falsch['dokumente'][OKT]
        fehler = mess.pruefe_lauf(falsch)
        assert all(any(t.startswith('Seiteninhalt') for t in fehler[n]) for n in (OKT, NOV)), fehler
        print('  [K23-MESS-4] Vertauschte Ergebnisdateien: am Seiteninhalt erkannt')

        for feld, wert, wort in (('datum', '2026-10-01', 'Datum'), ('periode', 'september 2026', 'Periode'),
                                 ('dokumentart', 'Rechnung', 'Dokumentart'), ('betreff', 'Lohnabrechnung', 'Betreff'),
                                 ('ordner', '02_Pruefen', 'Ablageart'), ('datei', 'x.pdf', 'Dateiname')):
            b = copy.deepcopy(neu)
            b['dokumente'][OKT][0][feld] = wert
            fehler = mess.pruefe_lauf(b)
            assert any(t.startswith(wort) for t in fehler.get(OKT, [])), (feld, fehler)
            assert mess.pruefe_paare(alt, b).keys() == {OKT}, (feld, mess.pruefe_paare(alt, b))
        fehlt, doppelt = copy.deepcopy(neu), copy.deepcopy(neu)
        fehlt['dokumente'][OKT] = []
        doppelt['dokumente'][OKT] = copy.deepcopy(doppelt['dokumente'][NOV])
        assert mess.pruefe_lauf(fehlt)[OKT] == ['0 Ergebnisse statt 1'], mess.pruefe_lauf(fehlt)
        assert any('gleicher Zielpfad' in t for v in mess.pruefe_lauf(doppelt).values() for t in v), \
            mess.pruefe_lauf(doppelt)
        assert mess.pruefe_lauf(dict(neu, nicht_zugeordnet=['fremd.pdf']))[''], 'Ergebnis ohne Auftrag nicht gemeldet'
        code, _ = gesamtlauf(tmp, 'unvollstaendig', [alt, alt, dict(neu, ok=False), neu])
        assert code == 1, code
        print('  [K23-MESS-5] Abweichung je Feld, fehlendes, doppeltes und ueberzaehliges Ergebnis: je gemeldet')
    print('K23 Messvergleich: bestanden.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
