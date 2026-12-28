"""KI-Scan V4.8.0 Vergleich mit Referenzwerten (AP8.10, F31-F34, R06). Ohne KI.

- Referenz ist erwartet.csv mit Werten, die der Auftraggeber am Dokument visuell bestaetigt hat
  (Spalte visuell_bestaetigt = ja). Nicht bestaetigte Zeilen werden nicht beurteilt. V4.7.3 ist keine Ground Truth.
- Optionale zweite Spalte: Ergebnis von V4.7.3 (v473_ergebnis.csv, aus Dateiname und XMP der Testkopien).
- Manuelle Urteile in beurteilung.csv (datei;feld;urteil) haben Vorrang vor dem automatischen Vergleich (F33):
  korrekt | falsch | gleichwertig | ausgeschlossen. Die Datei wird nur gelesen.
- Jeder Lauf schreibt eine eigene Vergleichsdatei; nichts wird ueberschrieben (F34).
- Archivierungsquote und Erkennungsqualitaet werden getrennt ausgewiesen.
- K5-03: exakte und fachliche Bewertung getrennt. 'exakt' ist der reine Vergleich (ohne Urteile). 'fachlich' beruecksichtigt
  manuelle Urteile und - nur beim Betreff - eine nachvollziehbare Regel (betreff_gleichwertig): alle tragenden Woerter
  der Referenz kommen vor, hoechstens zwei zusaetzliche tragende Woerter; Dokumentart- und Ausstellerwoerter zaehlen
  nicht. Datum, Aussteller, Dokumentart und Archivpfad werden fachlich nie aufgeweicht.
"""
import csv
from pathlib import Path
import ki_scan_names_v472 as names

FIELDS = ('datum', 'absender', 'dokumentart', 'betreff', 'archivpfad')
JUDGEMENTS = ('korrekt', 'falsch', 'gleichwertig', 'ausgeschlossen')


def read_csv(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))


def same(a, b):
    return names.fold((a or '').replace('\\', '/').strip('/')) == names.fold((b or '').replace('\\', '/').strip('/'))


STOP = {'der', 'die', 'das', 'und', 'fuer', 'fur', 'von', 'vom', 'zum', 'zur', 'mit', 'des', 'den', 'dem', 'ihre', 'ihr', 'betreff',
        'nr', 'nummer', 'per', 'auf', 'aus', 'bei', 'als', 'an', 'im', 'in'}


def _sig(text, drop):
    return [t for t in names.fold(text or '').replace('-', ' ').split() if len(t) >= 3 and t not in STOP and t not in drop]


def betreff_gleichwertig(got, want, context):
    """Regel fuer fachlich gleichwertige Betreffe (nachvollziehbar, ohne KI): jedes tragende Wort der Referenz steht im
    Ergebnis (auch als Teil eines zusammengesetzten Wortes ab 5 Zeichen), hoechstens zwei zusaetzliche tragende Woerter.
    Woerter der Dokumentart und des Ausstellers der Referenz zaehlen nicht (sie stehen schon im Dateinamen)."""
    drop = set(_sig(context.get('dokumentart', ''), set())) | set(_sig(context.get('absender', ''), set()))
    w, g = _sig(want, drop), _sig(got, drop)
    if not w:
        return False
    hit = lambda a, pool: any(a == b or (len(a) >= 5 and len(b) >= 5 and (a in b or b in a)) for b in pool)
    return all(hit(a, g) for a in w) and sum(not hit(b, w) for b in g) <= 2


def judge_value(got, want, manual, field='', context=None):
    """Fachliches Urteil: manuell > exakt > (nur Betreff) Regel 'gleichwertig_regel'."""
    if manual in JUDGEMENTS:
        return manual
    if want is None:
        return 'nicht beurteilt'
    if same(got, want):
        return 'korrekt'
    if field == 'betreff' and betreff_gleichwertig(got, want, context or {}):
        return 'gleichwertig_regel'
    return 'falsch'


def judge_exact(got, want):
    if want is None:
        return 'nicht beurteilt'
    return 'korrekt' if same(got, want) else 'falsch'


def compare(report, expected_csv, v473_csv, root=None, out=print):
    rows = {r['datei']: r for r in read_csv(report)}
    expected = {r['datei'].strip(): r for r in read_csv(expected_csv)}
    previous = {r['datei'].strip(): r for r in read_csv(v473_csv)}
    manual = {(r.get('datei', '').strip(), r.get('feld', '').strip()): (r.get('urteil') or '').strip().lower()
              for r in read_csv(Path(expected_csv).with_name('beurteilung.csv'))}
    out_rows, counts, exact = [], {'v480': {}, 'v473': {}}, {'v480': {}, 'v473': {}}
    for name, r in sorted(rows.items()):
        e = expected.get(name)
        confirmed = e is not None and (e.get('visuell_bestaetigt') or '').strip().lower() in ('ja', 'yes', 'x', '1')
        line = {'datei': name, 'automatisch': r.get('automatisch', ''), 'visuell_bestaetigt': 'ja' if confirmed else 'nein'}
        for f in FIELDS:
            want = (e.get(f) or '').strip() if confirmed else None
            if f == 'archivpfad' and confirmed and not want:
                want = None
            m = manual.get((name, f), '')
            ctx = e or {}
            v8 = judge_value(r.get(f, ''), want, m, f, ctx)
            line['v480_' + f] = v8
            line['v480_' + f + '_exakt'] = judge_exact(r.get(f, ''), want)
            counts['v480'].setdefault(f, {}).setdefault(v8, 0)
            counts['v480'][f][v8] += 1
            exact['v480'].setdefault(f, {}).setdefault(line['v480_' + f + '_exakt'], 0)
            exact['v480'][f][line['v480_' + f + '_exakt']] += 1
            if name in previous:
                v7 = judge_value(previous[name].get(f, ''), want, '', f, ctx)
                line['v473_' + f] = v7
                line['v473_' + f + '_exakt'] = judge_exact(previous[name].get(f, ''), want)
                counts['v473'].setdefault(f, {}).setdefault(v7, 0)
                counts['v473'][f][v7] += 1
                exact['v473'].setdefault(f, {}).setdefault(line['v473_' + f + '_exakt'], 0)
                exact['v473'][f][line['v473_' + f + '_exakt']] += 1
        out_rows.append(line)
    target = Path(report).with_name(Path(report).stem + '-Vergleich.csv')
    cols = ['datei', 'automatisch', 'visuell_bestaetigt'] + [p + f + x for p in ('v480_', 'v473_') for f in FIELDS for x in ('', '_exakt')]
    with target.open('x', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, cols, delimiter=';', extrasaction='ignore')
        w.writeheader()
        w.writerows(out_rows)
    n = len(rows)
    summary = {'dokumente': n, 'automatisch_abgelegt': sum(r.get('automatisch') == '1' for r in rows.values()),
               'visuell_bestaetigte_referenzen': sum(1 for x in out_rows if x['visuell_bestaetigt'] == 'ja'),
               'erkennung_v480': counts['v480'], 'erkennung_v473': counts['v473'],
               'exakt_v480': exact['v480'], 'exakt_v473': exact['v473'], 'datei': str(target)}
    for ver in ('v480', 'v473'):
        for f, c in counts[ver].items():
            judged = sum(c.get(k, 0) for k in ('korrekt', 'gleichwertig', 'gleichwertig_regel', 'falsch'))
            if judged:
                ex = exact[ver].get(f, {})
                out(f"{ver} {f}: exakt {ex.get('korrekt', 0)}/{ex.get('korrekt', 0) + ex.get('falsch', 0)} | fachlich "
                    f"{c.get('korrekt', 0) + c.get('gleichwertig', 0) + c.get('gleichwertig_regel', 0)}/{judged} "
                    f"(davon manuell gleichwertig {c.get('gleichwertig', 0)}, nach Regel {c.get('gleichwertig_regel', 0)})")
    return summary


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'bericht.csv').write_text('datei;automatisch;datum;absender;dokumentart;betreff;archivpfad\n'
                                       'a.pdf;1;2026-01-01;Muster AG;Rechnung;Rechnung Januar;Wohnen/Telekom/Muster-AG\n'
                                       'b.pdf;0;0000-00-00;Beispiel AG;Police;Police Hausrat;\n', encoding='utf-8-sig')
        (t / 'erwartet.csv').write_text('datei;datum;absender;dokumentart;betreff;archivpfad;visuell_bestaetigt\n'
                                        'a.pdf;2026-01-01;Muster AG;Rechnung;Rechnung Januar 2026;Wohnen/Telekom/Muster-AG;ja\n'
                                        'b.pdf;2026-02-03;Beispiel AG;Police;Police Hausrat;;nein\n', encoding='utf-8-sig')
        (t / 'v473_ergebnis.csv').write_text('datei;datum;absender;dokumentart;betreff;archivpfad\n'
                                             'a.pdf;2026-01-01;Muster;Rechnung;Rechnung Januar 2026;Wohnen/Telekom/Muster\n', encoding='utf-8-sig')
        (t / 'beurteilung.csv').write_text('datei;feld;urteil\na.pdf;betreff;gleichwertig\n', encoding='utf-8-sig')
        lines = []
        s = compare(t / 'bericht.csv', t / 'erwartet.csv', t / 'v473_ergebnis.csv', out=lines.append)
        assert s['erkennung_v480']['betreff'] == {'gleichwertig': 1, 'nicht beurteilt': 1}       # F33 manuell vor automatisch
        assert s['exakt_v480']['betreff'] == {'falsch': 1, 'nicht beurteilt': 1}                # K5-03: exakt getrennt
        # K5-03: Regel fuer gleichwertige Betreffe; Dokumentart/Datum nie aufgeweicht
        ctx = {'dokumentart': 'Steuerveranlagung', 'absender': 'Stadt Ruebendorf'}
        assert betreff_gleichwertig('Steuerveranlagung Liegenschaften 2025', 'Steuerveranlagung Liegenschaften', ctx)
        assert betreff_gleichwertig('Liegenschaftensteuer Veranlagung 2025', 'Liegenschaften 2025', ctx)
        assert not betreff_gleichwertig('Steuerveranlagung Einkommen 2025', 'Steuerveranlagung Liegenschaften 2025', ctx)
        assert not betreff_gleichwertig('Liegenschaften 2025 Zahlungsplan Raten Mahngebuehr Zins', 'Liegenschaften 2025', ctx)
        assert judge_value('Steuermitteilung', 'Steuerveranlagung', '', 'dokumentart', ctx) == 'falsch'
        assert judge_value('2026-06-24', '2026-06-25', '', 'datum', ctx) == 'falsch'
        assert any('exakt' in x and 'fachlich' in x for x in lines), lines
        assert s['erkennung_v480']['datum'] == {'korrekt': 1, 'nicht beurteilt': 1}            # b nicht visuell bestaetigt
        assert s['erkennung_v473']['absender'] == {'falsch': 1}                               # V4.7.3 keine Ground Truth
        assert (t / 'beurteilung.csv').read_text(encoding='utf-8-sig').count('\n') == 2          # nur gelesen
        try:
            compare(t / 'bericht.csv', t / 'erwartet.csv', t / 'v473_ergebnis.csv', out=lines.append)
            raise AssertionError('ueberschrieben')
        except FileExistsError:
            pass  # F34: ein Lauf ueberschreibt nie einen frueheren Vergleich
    print('V4.8.0 Vergleich/Bewertung Selbsttest OK.')


if __name__ == '__main__':
    selftest()
