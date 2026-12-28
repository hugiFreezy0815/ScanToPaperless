"""KI-Scan V4.7.3 Nachbewertung (F31) - ohne KI, ohne Ollama, in Sekunden.

Liest einen gespeicherten Bewertungsbericht (V4.7.2 oder V4.7.3) und erwartet.csv und
bewertet jedes Feld mit genau einem von vier Zustaenden:
  korrekt         - stimmt (Gross/Klein, Leerzeichen, Umlaut-Schreibweise egal)
  gleichwertig    - fachlich gleichwertig (von Hand in beurteilung.csv eingetragen)
  falsch          - weicht ab und ist nicht als gleichwertig beurteilt
  nicht beurteilt - kein Sollwert vorhanden (leeres Feld) -> nicht im Nenner
Manuelle Urteile stehen in beurteilung.csv (neben erwartet.csv) und werden bei jeder
weiteren Nachbewertung wiederverwendet, solange Ist- und Sollwert gleich bleiben.
Jede Kennzahl nennt ihren Nenner.
"""
import csv
import datetime as dt
import uuid
from pathlib import Path
import ki_scan_names_v472 as names

FIELDS = ('absender', 'dokumentart', 'betreff', 'datum', 'archivpfad', 'dateiname')
STATES = ('korrekt', 'gleichwertig', 'falsch', 'nicht beurteilt')
MANUAL = ('korrekt', 'gleichwertig', 'falsch')


def same(a, b):
    return names.fold(a.replace('\\', '/').strip('/')) == names.fold(b.replace('\\', '/').strip('/'))


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f, delimiter=';'))


def load_expected(path):
    return {r['datei'].strip(): {k: (r.get(k) or '').strip() for k in ('datum', 'absender', 'dokumentart', 'betreff', 'archivpfad')}
            for r in read_csv(path) if (r.get('datei') or '').strip()}


def load_judgements(path):
    if not Path(path).exists():
        return {}
    out = {}
    for r in read_csv(path):
        u = (r.get('urteil') or '').strip().lower()
        if u in MANUAL:
            out[(r['datei'], r['feld'], names.fold(r.get('ist', '')), names.fold(r.get('soll', '')))] = u
    return out


def expected_filename(e, root):
    if not all(e.get(k) for k in ('datum', 'absender', 'dokumentart', 'betreff')):
        return ''
    import ki_scan_v46 as v46
    d = e['datum']
    precision = 'unknown' if d == '0000-00-00' else 'year' if d.endswith('-00-00') else 'month' if d.endswith('-00') else 'day'
    folder = Path(root) / '01_Fertig' / e['archivpfad'] if e.get('archivpfad') else Path(root) / '01_Fertig'
    try:
        return v46.stem_for(dict(e, precision=precision), folder)
    except (ValueError, KeyError):
        return ''


def judge(report_rows, expected, judgements, root):
    """-> Liste je Dokument mit Urteil je Feld (+ Ist/Soll)."""
    out = []
    for row in report_rows:
        name = row['datei']
        e = expected.get(name)
        item = {'datei': name, 'status': row.get('status', ''), 'automatisch': str(row.get('automatisch', '0')) == '1', 'felder': {}}
        for f in FIELDS:
            ist = (row.get(f) or '').strip()
            if e is None:
                soll = ''
            elif f == 'dateiname':
                soll = (row.get('erwartet_dateiname') or '').strip() or expected_filename(e, root)
            else:
                soll = e.get(f, '')
            if not soll:
                state = 'nicht beurteilt'
            elif ist and same(ist, soll):
                state = 'korrekt'
            else:
                state = judgements.get((name, f, names.fold(ist), names.fold(soll)), 'falsch')
            item['felder'][f] = {'ist': ist, 'soll': soll, 'urteil': state}
        fn = item['felder']['dateiname']
        parts = [item['felder'][k]['urteil'] for k in ('datum', 'absender', 'dokumentart', 'betreff')]
        if fn['urteil'] == 'falsch' and fn['ist'] and all(p in ('korrekt', 'gleichwertig') for p in parts):
            fn['urteil'] = 'gleichwertig'  # Dateiname folgt aus gleichwertigen Einzelfeldern
        out.append(item)
    return out


def summarize(judged):
    def pct(a, b):
        return f'{a}/{b} ({100 * a / b:.0f} %)' if b else '- (Nenner 0)'
    n = len(judged)
    auto = [j for j in judged if j['automatisch']]
    s = {'dokumente_im_bericht': n,
         'automatisch_abgelegt (Nenner: alle Dokumente)': pct(len(auto), n),
         'manuell_zu_pruefen (Nenner: alle Dokumente)': pct(n - len(auto), n)}
    for f in FIELDS:
        c = {st: sum(j['felder'][f]['urteil'] == st for j in judged) for st in STATES}
        rated = c['korrekt'] + c['gleichwertig'] + c['falsch']
        s[f] = (f"korrekt {c['korrekt']}, gleichwertig {c['gleichwertig']}, falsch {c['falsch']}, nicht beurteilt {c['nicht beurteilt']} | "
                f"streng {pct(c['korrekt'], rated)} | fachlich {pct(c['korrekt'] + c['gleichwertig'], rated)} (Nenner: beurteilt)")

    def ok(j, f):
        return j['felder'][f]['urteil'] in ('korrekt', 'gleichwertig')

    def rated(j, *fs):
        return all(j['felder'][f]['urteil'] != 'nicht beurteilt' for f in fs)
    both = [j for j in judged if rated(j, 'absender', 'dokumentart')]
    auto_both = [j for j in auto if rated(j, 'absender', 'dokumentart')]
    s['KERNKENNZAHL automatisch UND Aussteller UND Dokumentart fachlich korrekt (Nenner: Dokumente mit beiden Sollwerten)'] = \
        pct(sum(j['automatisch'] and ok(j, 'absender') and ok(j, 'dokumentart') for j in both), len(both))
    s['FALSCH automatisch freigegeben: Aussteller oder Dokumentart falsch (Nenner: automatisch abgelegte mit Sollwerten)'] = \
        pct(sum(not (ok(j, 'absender') and ok(j, 'dokumentart')) for j in auto_both), len(auto_both))
    auto_fn = [j for j in auto if rated(j, 'dateiname')]
    s['automatisch abgelegt, Dateiname falsch (Nenner: automatisch abgelegte mit Sollwert)'] = \
        pct(sum(j['felder']['dateiname']['urteil'] == 'falsch' for j in auto_fn), len(auto_fn))
    s['ohne Sollwerte (nicht beurteilt)'] = sum(j['datei'] not in [b['datei'] for b in both] for j in judged)
    return s


def write_judgements(path, judged, old):
    """Schreibt beurteilung.csv neu; manuelle Urteile bleiben erhalten. Vorhandene Datei wird vorher gesichert."""
    path = Path(path)
    rows = []
    for j in judged:
        for f, v in j['felder'].items():
            if v['urteil'] == 'nicht beurteilt':
                continue
            rows.append({'datei': j['datei'], 'feld': f, 'ist': v['ist'], 'soll': v['soll'], 'urteil': v['urteil'],
                         'hinweis': '' if v['urteil'] != 'falsch' else 'bei fachlich gleichwertig: urteil auf "gleichwertig" setzen'})
    if path.exists():
        backup = path.with_name(path.stem + '-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:4] + '.bak.csv')
        backup.write_bytes(path.read_bytes())
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, ['datei', 'feld', 'ist', 'soll', 'urteil', 'hinweis'], delimiter=';')
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def rescore(report, expected_csv, root, out=print):
    report, expected_csv = Path(report), Path(expected_csv)
    judgements_file = expected_csv.with_name('beurteilung.csv')
    old = load_judgements(judgements_file)
    judged = judge(read_csv(report), load_expected(expected_csv), old, root)
    write_judgements(judgements_file, judged, old)
    summary = summarize(judged)
    text = '\n'.join(f'{k}: {v}' for k, v in summary.items())
    target = report.with_name(report.stem + '-Nachbewertung-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:4] + '.txt')
    with target.open('x', encoding='utf-8') as f:
        f.write(f'Bericht: {report.name}\nSollwerte: {expected_csv}\nUrteile: {judgements_file}\n\n{text}\n')
    out(text)
    out(f'Urteile (bearbeitbar): {judgements_file}')
    out(f'Nachbewertung: {target}')
    return summary, judged


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'bericht.csv').write_text(
            'datei;status;automatisch;dateiname;erwartet_dateiname;archivpfad;datum;absender;dokumentart;betreff\n'
            'a.pdf;IDENTITY_VALID;1;x;;Finanzen/Bank/Muster-AG;2026-12-01;Muster AG;Kontoauszug;Kontoauszug Dezember\n'
            'b.pdf;IDENTITY_VALID;1;y;;Wohnen/Energie/EW;2026-11-01;EW Wil;Rechnung;Stromrechnung November\n'
            'c.pdf;REVIEW;0;;;;0000-00-00;Versicherung AG;Police;Police\n'
            'd.pdf;IDENTITY_VALID;1;z;;;2026-10-01;Fremd AG;Brief;Brief\n', encoding='utf-8')
        (t / 'erwartet.csv').write_text(
            'datei;datum;absender;dokumentart;betreff;archivpfad\n'
            'a.pdf;2026-12-01;MUSTER AG;Kontoauszug;Kontoauszug Dezember;Finanzen/Bank/Muster-AG\n'
            'b.pdf;2026-11-01;Elektrizitaetswerk Wil;Stromrechnung;Stromrechnung November;\n'
            'c.pdf;;Versicherung AG;Police;;\n', encoding='utf-8')
        lines = []
        s, judged = rescore(t / 'bericht.csv', t / 'erwartet.csv', t, out=lines.append)
        j = {x['datei']: x['felder'] for x in judged}
        assert j['a.pdf']['absender']['urteil'] == 'korrekt' and j['b.pdf']['absender']['urteil'] == 'falsch'
        assert j['b.pdf']['archivpfad']['urteil'] == 'nicht beurteilt' and j['c.pdf']['datum']['urteil'] == 'nicht beurteilt'
        assert j['d.pdf']['absender']['urteil'] == 'nicht beurteilt'  # kein Sollwert
        assert s['FALSCH automatisch freigegeben: Aussteller oder Dokumentart falsch (Nenner: automatisch abgelegte mit Sollwerten)'].startswith('1/2')
        # Manuell: EW Wil ist fachlich gleichwertig, "Rechnung" ebenfalls
        rows = read_csv(t / 'beurteilung.csv')
        for r in rows:
            if r['datei'] == 'b.pdf' and r['feld'] in ('absender', 'dokumentart'):
                r['urteil'] = 'gleichwertig'
        with (t / 'beurteilung.csv').open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, list(rows[0]), delimiter=';')
            w.writeheader()
            w.writerows(rows)
        s2, judged2 = rescore(t / 'bericht.csv', t / 'erwartet.csv', t, out=lines.append)
        j2 = {x['datei']: x['felder'] for x in judged2}
        assert j2['b.pdf']['absender']['urteil'] == 'gleichwertig'
        assert s2['FALSCH automatisch freigegeben: Aussteller oder Dokumentart falsch (Nenner: automatisch abgelegte mit Sollwerten)'].startswith('0/2')
        assert 'fachlich 3/3' in s2['absender'] and 'streng 2/3' in s2['absender'], s2['absender']
        assert list(t.glob('beurteilung-*.bak.csv'))
    print('V4.7.3 Nachbewertung-Selbsttest OK.')


if __name__ == '__main__':
    selftest()
