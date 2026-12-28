"""KI-Scan V4.8.0 K7 - Reproduktion der Fehlerbilder K6-R01/R03/R04 und KI-Aufrufzahl (ohne Ollama, ohne echte Dokumente).
Synthetische Tesseract-Woerter einer zweispaltigen Rechnung und einer Steuerveranlagung (jede Spalte ein Block, wie
Tesseract --psm 3), dasselbe Mock-Modell fuer jede Version. Der Analysetext entsteht wie in der jeweiligen Version
(K6: Blockfolge words_to_text, K7: raeumlich words_to_layout). Ausgabe nur synthetische Werte.
Aufruf: python Reproduktion_K6_K7.py <Programmordner einer V4.8.0-Version>   (z.B. entpacktes K6- bzw. K7-Paket)"""
import sys, json, re, tempfile
from pathlib import Path
PKG = sys.argv[1]
sys.path.insert(0, PKG)
import ki_scan_core_v480 as core, ki_scan_rules_v480 as rules, ki_scan_base_v480 as base, ki_scan_ocr_v480 as ocr
import ki_scan_names_v472 as names
from ki_scan_quality_v46_r24 import SMALL, LARGE
cfg = json.loads((Path(PKG) / 'Selbsttest_Kategorien_V480.json').read_text(encoding='utf-8-sig'))
W = lambda t, x, y, b, ln: ocr.Word(t, 90.0, x, y, 18 * len(t), 30, b, 1, ln)
def words(rows):
    out, line_no = [], {}
    for y, cols in rows:
        for x, text in cols:
            blk = x if x != 200 else 200 + y // 1000
            line_no[blk] = line_no.get(blk, 0) + 1
            xx = x
            for w in text.split():
                out.append(W(w, xx, y, blk, line_no[blk])); xx += 18 * len(w) + 14
    return sorted(out, key=lambda w: (w.block, w.line, w.left))
inv = words([(80, [(200, 'Autohaus Muster AG')]), (300, [(200, 'Herr'), (1380, 'Rechnungsnummer'), (1870, 'RE-2026-1187')]),
             (350, [(200, 'Alexander Beispiel'), (1380, 'Rechnungsdatum'), (1870, '30.11.2026')]),
             (400, [(200, '8000 Zuerich'), (1380, 'Zahlbar bis'), (1870, '30.12.2026')]),
             (600, [(200, 'Herr'), (1000, 'Neufahrzeugrechnung')]),
             (700, [(200, 'Marke'), (650, 'Modell'), (1100, 'Ausfuehrung')]),
             (750, [(200, 'Korvi'), (650, '4KT'), (1100, 'Privilege Launch Edition AWD')])])
tax = words([(80, [(200, 'Stadt Ruebendorf')]), (130, [(200, 'Steueramt')]),
             (300, [(200, 'Herr und Frau'), (1380, 'Verfuegungsdatum'), (1870, '25.06.2026')]),
             (350, [(200, 'Alexander Beispiel'), (1380, 'Steuerjahr'), (1870, '2025')]),
             (550, [(200, 'Steuerveranlagung Liegenschaften')]), (650, [(200, 'Steuerperiode 01.01.2025 - 31.12.2025')])])
text = (lambda w: ocr.words_to_layout(w)) if hasattr(ocr, 'words_to_layout') else ocr.words_to_text
LABEL = re.compile(r'(rechnungsdatum|verfuegungsdatum)\s+(\d\d\.\d\d\.\d{4})')
calls = []
def model(ans):
    def call(m, system, payload, schema):
        calls.append(m)
        p = schema['properties']; data = json.loads(payload); src = data.get('source', data); key = next(iter(src))
        lab = lambda ctx, v: any(x.group(2) == '.'.join(reversed(v.split('-'))) for x in LABEL.finditer(ctx))
        if 'sender_ref' in p:
            return {'absender': ans['absender'], 'sender_ref': key, 'dokumentart': ans['dokumentart'], 'betreff': ans['betreff'], 'subject_ref': key}
        if 'issuer' in p:
            return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
        if 'subject' in p:   # Typwechsel-Gegenpruefung: zustimmungsfreudiges Modell (Fehlerbild K6-R01)
            return {'subject': 'confirmed', 'subject_beleg': ''}
        if 'selection' in p:
            hit = next((o for o in data['options'] if lab(o['context'], o['value'])), None)
            return {'selection': hit['id'], 'role': 'issue'} if hit else {'selection': '', 'role': 'uncertain'}
        if isinstance(data.get('candidate'), dict) and 'value' in data['candidate'] and 'options' not in data:
            c = data['candidate']; return {'verdict': 'confirmed' if lab(c.get('context', ''), c['value']) else 'uncertain'}
        if 'route' in p:
            return {'route': ans['route'], 'entity': ans.get('entity')}
        if 'auswahl' in p:
            return {'auswahl': ''}
        return {'verdict': 'confirmed'}
    return call
inv2 = [w if w.text != 'Rechnungsnummer' else W('Beleg-Nr.', w.left, w.top, w.block, w.line) for w in inv if w.text not in ('Herr', 'Neufahrzeugrechnung')] \
    + [W('Herr', 200, 600, 200, 9), W('Neufahrzeugrechnung', 1000, 600, 200, 9)]
inv2 = sorted(inv2, key=lambda w: (w.block, w.line, w.left))
docs = [('Fahrzeugrechnung, Titel in Adresszeile', inv2, {'absender': 'Autohaus Muster AG', 'dokumentart': 'Rechnung',
         'betreff': 'Korvi 4KT Privilege Launch Edition AWD', 'route': 'auto_kauf', 'entity': 'Korvi 4KT Privilege Launch Edition AWD'}),
        ('Fahrzeugrechnung', inv, {'absender': 'Autohaus Muster AG', 'dokumentart': 'Rechnung', 'betreff': 'Korvi 4KT Privilege Launch Edition AWD',
                                  'route': 'auto_kauf', 'entity': 'Korvi 4KT Privilege Launch Edition AWD'}),
        ('Steuerveranlagung', tax, {'absender': 'Stadt Ruebendorf', 'dokumentart': 'Steuerveranlagung', 'betreff': 'Liegenschaften 2025', 'route': 'steuer'})]
tot = {SMALL: 0, LARGE: 0}
for name, w, ans in docs:
    calls.clear()
    pages = [text(w)]
    with tempfile.TemporaryDirectory() as t:
        reg = names.Registry.load(Path(t) / 'n.json')
        it = dict(n=1, pages=pages, report=[{'status': 'UNCHANGED'}], sha256='x', hints=rules.preanalysis(pages), alt_pages=list(pages))
        core.stage_small(it, cfg, model(ans), reg, lambda **k: None, dict(base.DEFAULTS))
        if it.get('todo'):
            core.stage_large(it, None, cfg, model(ans), reg, lambda **k: None, dict(base.DEFAULTS))
        row = it['row']; ix = row['index']
        c = {SMALL: calls.count(SMALL), LARGE: calls.count(LARGE)}
        for k in tot: tot[k] += c[k]
        print(f"{name}: Datum={ix['datum']} ({ix.get('date_grund', ix['date_status'])}), Dokumentart={ix['dokumentart']}, "
              f"Freigabe={(row.get('freigabe') or {}).get('code', '-')}, Pfad={row.get('proposed_path') or (row.get('category_proposal') or {}).get('pfad', '-')}, "
              f"Aufrufe 9b={c[SMALL]} 27b={c[LARGE]}")
print('Summe 9b', tot[SMALL], '27b', tot[LARGE])
