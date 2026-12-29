"""KI-Scan V4.8.0 - Negativ- und Positivtests R21/R22 gegen eine beliebige V4.8.0-Version (z.B. entpacktes K7- und
K8-Paket). Ohne Ollama und ohne echte Dokumente; nur synthetische Werte.
Aufruf: python Negativtests_R21_R22.py <Programmordner>
Ausgabe je Fall: Ergebnis der Version und ob es der Anforderung entspricht (OK/FEHLER)."""
import json
import sys
from pathlib import Path
PKG = sys.argv[1]
sys.path.insert(0, PKG)
import ki_scan_rules_v480 as rules          # noqa: E402
import ki_scan_core_v480 as core            # noqa: E402
from ki_scan_quality_v46_r24 import SMALL   # noqa: E402

cfg = json.loads((Path(PKG) / 'Selbsttest_Kategorien_V480.json').read_text(encoding='utf-8-sig'))
cfg = dict(cfg, shared_auto_aliases={**cfg['shared_auto_aliases'], 'Mercedes-Benz GLC': 'Mercedes-GLC'})
FULL = 'Korvi 4KT Privilege Launch Edition AWD'
RELEASE = ('OK', 'NEU')
fails = 0


def report(name, got, good):
    global fails
    fails += not good
    print(f"{'OK    ' if good else 'FEHLER'} {name:58} -> {got}")


print('R21 Fahrzeug (vehicle_check): KI-Vorschlag | Text -> darf nicht freigegeben werden')
NEG = [('BMW GLC', 'BMW X3\nMercedes-Benz GLC'),
       ('Korvi 4KT', 'Korvi 7X\n\n4KT'),
       (FULL, 'Korvi 4KT Basisausstattung\nKorvi 7X Privilege Launch Edition AWD'),
       ('BMW GLC', 'Marke: BMW\nModell: X3\n\nMarke: Mercedes-Benz\nModell: GLC'),
       (FULL, 'Marke   Modell   Ausfuehrung\nKorvi   4KT   Basis\nKorvi   7X   Privilege Launch Edition AWD'),
       (FULL, 'Rechnung Servicearbeiten\nBeilage: Kaufvertrag Korvi 4KT Privilege Launch Edition AWD'),
       ('Korvi 4KT', 'Marke: Korvi\n\n\n\nModell: 4KT')]
for ent, text in NEG:
    r = rules.vehicle_check(ent, text, cfg)
    # Freigabe der vollen Bezeichnung (Variante) waere falsch; Basis allein nur, wenn sie in EINEM Eintrag steht
    combined = r['code'] in RELEASE + ('FAHRZEUG_UNBEKANNT',) and (r.get('bezeichnung') or '').split() == ent.split()
    report(f"{ent} | {text!r}"[:58], f"{r['code']} {r.get('bezeichnung')}", not combined)
print('R21 Kategorie mit bestaetigender Mock-Antwort und Archivpruefung')
for ent, text in NEG[:3]:
    def call(m, system, payload, schema, ent=ent):
        return {'route': 'auto_kauf', 'entity': ent} if 'route' in schema['properties'] else {'verdict': 'confirmed'}
    it = {'pages': [text], 'row': {'index': {'absender': 'Autohaus AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}}}
    accepted = core.run_category(it, cfg, SMALL, call, lambda **k: None)
    report(f"category {ent} | {text!r}"[:58], it['row'].get('proposed_path') if accepted else
           'Pruefung ' + (it['row'].get('freigabe') or {}).get('code', ''), not accepted)
print('R21 Release-Review K8: Mehrdeutigkeit trotz Wortfolgetreffer bzw. nur in der anderen OCR-Lesart -> keine Ablage')
K9 = [('Fall 1 Modellfelder 7X/4KT', 'Korvi 4KT\nMarke: Korvi\nModell: 7X\nModell: 4KT', None),
      ('Fall 2 Variante Basis/Premium', 'Korvi 4KT\nMarke: Korvi\nModell: 4KT\nVariante: Basis\nVariante: Premium', None),
      ('Fall 3 andere Lesart nennt 7X', 'Korvi 4KT', 'Korvi 4KT\nKorvi 7X')]
for name, text, alt in K9:
    r = rules.vehicle_check('Korvi 4KT', text, cfg, alt_text=alt)

    def call(m, system, payload, schema):
        return {'route': 'auto_kauf', 'entity': 'Korvi 4KT'} if 'route' in schema['properties'] else {'verdict': 'confirmed'}
    it = {'pages': [text], 'alt_pages': [alt] if alt else None,
          'row': {'index': {'absender': 'Autohaus AG', 'dokumentart': 'Rechnung', 'betreff': 'Rechnung'}}}
    accepted = core.run_category(it, cfg, SMALL, call, lambda **k: None)
    report(name, f"{r['code']}, " + (it['row'].get('proposed_path') if accepted else
                                     'Pruefung ' + (it['row'].get('freigabe') or {}).get('code', '')),
           r['code'] not in RELEASE and not accepted)
print('R21 Positivfaelle (getrennte Fahrzeugfelder) -> belegt')
POS = [(FULL, 'Marke: Korvi\nModell: 4KT\nAusfuehrung: Privilege Launch Edition AWD'),
       (FULL, 'Marke   Modell   Ausfuehrung\nKorvi   4KT   Privilege Launch Edition AWD'),
       ('Mercedes-Benz GLC 300 4MATIC', 'Marke   Mercedes-Benz\nModell   GLC\nVariante   300 4MATIC')]
for ent, text in POS:
    r = rules.vehicle_check(ent, text, cfg)
    report(f"{ent} | {text!r}"[:58], f"{r['code']} {r.get('bezeichnung')}", r['code'] in ('FAHRZEUG_UNBEKANNT', 'NEU', 'OK'))
print('R22 Datum (rule_date)')
for text, want in (('Rechnungsdatum   30.11.2026', '2026-11-30'),
                   ('Herr   Rechnungsdatum   30.11.2026   Kundennummer   2079525', '2026-11-30'),
                   ('Rechnungsdatum   30.11.2026   Kundennummer   2079525', '2026-11-30'),
                   ('Rechnungsdatum: 30.11.2026   Kundennummer   2079525', '2026-11-30'),
                   ('Rechnungsdatum 30.11.2026 Kundennummer 2079525', '2026-11-30'),
                   ('Rechnungsdatum   30.11.2026   Datum   01.12.2026', None),
                   ('Datum 30.11.2026 bis 31.12.2026', None)):
    r = core.rule_date([text], core.calendar_options([text]))
    got = r['datum'] if r else None
    report(repr(text)[:58], got, got == want)
print(f'Ergebnis: {fails} Abweichung(en) von der Anforderung')
sys.exit(1 if fails else 0)
