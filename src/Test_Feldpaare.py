"""Run from the patched K9 source folder. Synthetic data only."""
import json
from pathlib import Path
import ki_scan_core_v480 as c
import ki_scan_rules_v480 as r
cfg = json.loads((Path(__file__).resolve().parent / 'Selbsttest_Kategorien_V480.json').read_text(encoding='utf-8-sig'))
def date(s):
    return c.rule_date([s], c.calendar_options([s]))
for sep in ['/', ' / ']:
    row = 'Muster   Rechnung / Datum:   AB123' + sep + '30.11.2026'
    assert date(row)['datum'] == '2026-11-30'
    assert not date(row + '\nRechnungsdatum: 01.12.2026')
    assert not date(row.replace('30.11', '31.11'))
    assert not date(row.replace('Rechnung', 'Auftrag'))
    assert not date(row.replace('Rechnung', 'Lieferung'))
    assert not date(row.replace('Rechnung / Datum:', ''))
    assert 'rechnung / datum' in date('Lieferung: 30.11.2026\n' + 'x'*200 + '\n' + row)['date_context']
model = 'Korvi 4KT'
full = model + ' Privilege Launch Edition AWD'
s = 'Fahrzeug:   Korvi\nModell:   ' + full.split(' ', 1)[1]
for entity in (model, full):
    v = r.vehicle_check(entity, s, cfg)
    assert v['code'] == 'FAHRZEUG_UNBEKANNT' and v['kanonisch'] == 'Korvi-4KT', v
    assert r.vehicle_check(entity, s.replace('\n','\n\n'), cfg)['code'] == 'FAHRZEUG_NICHT_IM_TEXT'
    assert r.vehicle_check(entity, s + '\nModell: 7X', cfg)['code'] == 'FAHRZEUG_MEHRDEUTIG'
    assert r.vehicle_check(entity, s, cfg, alt_text='Korvi 7X')['code'] == 'FAHRZEUG_OCR_WIDERSPRUCH'
cfg['shared_auto_aliases'][full] = 'Korvi-4KT'
assert r.vehicle_check(full, s, cfg)['code'] == 'OK'
print('Feldpaare OK')
