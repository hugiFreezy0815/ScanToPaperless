"""K23: synthetische Testdaten fuer die fachliche Abnahme (drei Stichproben) und Vergleichsliste.

Aufruf:  python -B Testdaten.py --ausgabe ORDNER [--ins-archiv TESTINSTALLATION]

ORDNER muss neu oder leer sein. --ins-archiv legt zusaetzlich EINE Scan-PDF ohne Textebene in
ARCHIVORDNER\\Testdaten-K23 ab (fuer die nachtraegliche OCR). Ziele in einem Ordner "KI-Scan"
(Produktion) werden abgelehnt; vorhandene Dateien werden nie ueberschrieben. Alle Namen und Werte sind erfunden.
"""
import argparse
import sys
from pathlib import Path

HIER = Path(__file__).resolve().parent
sys.path.insert(0, str(HIER))

import Selbsttest_K22 as k22                                                      # noqa: E402
import Selbsttest_K23 as k23                                                      # noqa: E402

PROFILNAME = 'Alpenblick-Treuhand', 'Seewald-Logistik'
MONATSNAMEN = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November')


def abbruchserie(ordner, anzahl=4):
    """Vier weitere Abrechnungen (Jahr 2025), damit sie nicht als Duplikate der Monatsserie gelten."""
    import pymupdf
    for i, monat in enumerate(k23.MONATE[:anzahl]):
        with pymupdf.open() as d:
            page = d.new_page()
            zeilen = (k23.ARBEITGEBER_A, 'Seestrasse 7, 6300 Zug', f'Zug, {21 + i}. {monat} 2025',
                      f'Lohnabrechnung {monat} 2025', 'Mitarbeiterin Erika Beispiel', f'Personalnummer 09{i:02d}',
                      f'Monatslohn CHF 6{i}00.00', 'AHV/IV/EO-Beitrag CHF -330.00', 'Auszahlung Ende Monat auf Ihr Konto')
            for n, zeile in enumerate(zeilen):
                page.insert_text((60, 90 + n * 30), zeile, fontsize=14)
            d.save(ordner / f'Abbruch_{i + 1}_{monat}.pdf')


def scan(pfad):
    """Drei Seiten ohne Textebene: deutscher Text, leere Rueckseite, verschmutzte Seite ohne Text."""
    import pymupdf
    with pymupdf.open() as d:
        for daten in (k23._scanbild(k23.SEITE_DE), k23._scanbild([]), k23._scanbild([], flecken=4000)):
            page = d.new_page()
            page.insert_image(page.rect, stream=daten)
        d.save(pfad)


def vergleichsliste():
    z = ['KI-Scan K23 - Vergleichsliste fuer die fachliche Abnahme (alle Daten erfunden)', '',
         'Voraussetzung: K23 in der Testinstallation; im Reiter "Dateinamen" den Haken "Einheitliche Namen fuer',
         'Lohnabrechnungen" setzen. Die Produktion laeuft waehrenddessen nicht.', '',
         'STICHPROBE 1 - OCR mit anschliessender Suche (Datei Testdaten-K23/Scan_ohne_Textebene.pdf im Archiv)',
         '  1. Reiter "Archiv": "Jetzt abgleichen", Datei markieren, "Nachtraegliche OCR ..."',
         '  2. Erwartet: Seite 1 uebernehmbar; Seite 2 als leer, Seite 3 als ohne gueltigen Text ausgewiesen und',
         '     unveraendert. Zuerst "Abbrechen": nichts aendert sich. Dann erneut und "Uebernehmen".',
         '  3. Suche im Archiv findet: ' + ', '.join(k23.SUCHWOERTER),
         '  4. Reiter "Korrekturen": diese OCR-Korrektur zuruecknehmen - die Suche findet die Woerter nicht mehr.', '',
         'STICHPROBE 2 - Monatsserie mit Arbeitgeberwechsel (Ordner 1_Monatsserie, alle 11 in 00_Eingang)',
         '  Erwartet: 11 Ergebnisse, kein Ueberschreiben, keine Dublette, November beim zweiten Arbeitgeber.',
         '  Nr  Datum       Periode          Aussteller             Dokumentart      Dateiname']
    for i, monat in enumerate(MONATSNAMEN):
        nr = i + 1
        datum = f'2026-{nr:02d}-{24 + nr % 4}'
        firma = k23.ARBEITGEBER_B if monat == 'November' else k23.ARBEITGEBER_A
        kurz = PROFILNAME[1] if monat == 'November' else PROFILNAME[0]
        z.append(f'  {nr:02d}  {datum}  {monat + " 2026":<15}  {firma:<21}  Lohnabrechnung   '
                 f'{datum}_{kurz}_Lohnabrechnung-{monat.replace("ä", "ae")}-2026.pdf')
    z += ['  Betreff je Datei: "Lohnabrechnung <Monat> 2026" (ohne Empfaengernamen; im Dateinamen steht "Maerz").',
          '  Zielordner: je Aussteller einer; Januar bis Oktober derselbe, November ein anderer.',
          '  Beim ersten Dokument eines neuen Ausstellers fragt KI-Scan nach ("02_Pruefen"): dort bestaetigen.',
          '  Eine andere Datei in "02_Pruefen" ist zulaessig, wenn dort ein nachvollziehbarer Grund steht (bitte notieren);',
          '  eine falsche Zuordnung im Archivordner ist nicht zulaessig.', '',
          'STICHPROBE 3 - Abbruch, Wiederanlauf, Ruecknahme (Ordner 3_Abbruch, 4 Dateien in 00_Eingang)',
          '  1. Waehrend die zweite oder dritte Datei verarbeitet wird, im Task-Manager alle "Python"-Prozesse beenden.',
          '  2. KI-Scan neu starten: Reiter "Status" meldet den unterbrochenen Stapel; "Fortsetzen".',
          '  3. Erwartet: am Ende genau 4 Ergebnisse (Archivordner oder 02_Pruefen), keine Datei doppelt, keine fehlt,',
          '     00_Eingang leer, die Originale in 03_Originale vorhanden.',
          '  4. Bei einem Ergebnis im Reiter "Archiv" den Betreff aendern ("Vorschau und Ausfuehren"), dann im Reiter',
          '     "Korrekturen" diese Korrektur',
          '     zuruecknehmen: vorab erscheint die Liste der betroffenen Dateien; "Abbrechen" aendert nichts;',
          '     nach "OK" steht der vorherige Betreff wieder da.', '']
    return '\n'.join(z) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ausgabe', type=Path, required=True)
    ap.add_argument('--ins-archiv', type=Path)
    a = ap.parse_args(argv)
    ziel = a.ausgabe.resolve()
    if ziel.exists() and any(ziel.iterdir()):
        print('Ausgabeordner ist nicht leer:', ziel)
        return 2
    scan_im_archiv = None
    if a.ins_archiv:
        root = a.ins_archiv.resolve()
        if any(teil.lower() == 'ki-scan' for teil in root.parts):
            print('Abgelehnt: "' + str(root) + '" liegt in einem Ordner "KI-Scan" (Produktion).')
            return 2
        if not (root / 'Programm').is_dir():
            print('Keine Installation:', root)
            return 2
        scan_im_archiv = k22.ablage(root) / 'Testdaten-K23' / 'Scan_ohne_Textebene.pdf'
        if scan_im_archiv.exists():
            print('Bereits vorhanden, nichts wurde geschrieben:', scan_im_archiv)
            return 2
    serie = ziel / '1_Monatsserie' / '00_Eingang'
    serie.mkdir(parents=True, exist_ok=True)
    for p in k23.serie(ziel / '1_Monatsserie', 11):
        p.replace(ziel / '1_Monatsserie' / p.name)
    serie.rmdir()
    for name in ('2_Scan_OCR', '3_Abbruch'):
        (ziel / name).mkdir()
    scan(ziel / '2_Scan_OCR' / 'Scan_ohne_Textebene.pdf')
    abbruchserie(ziel / '3_Abbruch')
    (ziel / 'Vergleichsliste_K23.txt').write_text(vergleichsliste(), encoding='utf-8-sig')
    print('Testdaten:', ziel)
    if scan_im_archiv:
        k23._scan_archiv(a.ins_archiv.resolve(), 'Testdaten-K23/Scan_ohne_Textebene.pdf',
                         [k23._scanbild(k23.SEITE_DE), k23._scanbild([]), k23._scanbild([], flecken=4000)])
        print('Scan fuer die nachtraegliche OCR abgelegt:', scan_im_archiv)
    print('Vergleichsliste:', ziel / 'Vergleichsliste_K23.txt')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
