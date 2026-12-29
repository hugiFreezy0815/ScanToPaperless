"""Datenschutz-Regressionstests fuer den Diagnose-Export V4.8.0 (F37-F46, AP8).
Vertrauliche Werte werden absichtlich in alle Quellen gestreut und stehen WEDER im Namensregister
NOCH im Archiv - der Schutz muss allein durch die Positivliste wirken.
"""
import datetime as dt
import os
import json
import re
import tempfile
from pathlib import Path
from unittest.mock import patch
import ki_scan_diagnose_v480 as d

SECRETS_LONG = ['hans', 'meier', 'diabetes', 'weber', 'befund', 'ch93', '4711', '0815', 'geheim', 'peter', 'krebs',
                'route_privat', 'code_person', 'dr. med', 'hauptstrasse', '2026-12-01', '01.12.2026', 'kontoauszug',
                'h:\\', '\\\\server', '/home/', 'c:/users', 'stuttgart', 'sparkasse', 'police 99', 'patient', 'anna muster', 'korvi']
SECRETS_SHORT = ['hiv', 'ewb', 'ubs', 'anna', 'llama']   # mit Wortgrenzen pruefen ("archiv" enthaelt "hiv")
RESULTS = []


def ok(code, text):
    RESULTS.append((code, text))


def check_clean(text):
    low = text.casefold()
    for s in SECRETS_LONG:
        assert s not in low, 'Leck: ' + s
    for s in SECRETS_SHORT:
        assert not re.search(r'\b' + re.escape(s) + r'\b', low), 'Leck: ' + s


def write_root(root, today, with_config=True):
    for x in ('01_Fertig', '02_Pruefen', '04_Protokolle', 'Programm'):
        (root / x).mkdir(parents=True)
    if with_config:
        (root / 'Programm/kategorien.json').write_text(json.dumps({'routes': {
            'auto_zulassung': {'path': ['Autos', '{entity}', 'Zulassung'], 'entity': 'text'},
            'wohnen_telekom': {'path': ['Wohnen', 'Telekommunikation', '{entity}'], 'entity': 'provider'},
            'Hans Meier Privat': {'path': ['X'], 'entity': None}}, 'aliases': {'wohnen_telekom': {'EWB Hans': 'EWB'}},
            'shared_auto_aliases': {'Korvi 4KT': 'Korvi-4KT'}}), encoding='utf-8')
        (root / 'Programm/ki_scan_v473_einstellungen.json').write_text(json.dumps({
            'modell_strategie': 'nur_27b', 'cpu_threads': 'auto', 'kategorie_unsicher': 'Hans Meier', 'leere_seiten_entfernen': False}), encoding='utf-8')
    (root / 'Programm/ki_scan_v473.py').write_text('#', encoding='utf-8')
    (root / 'Programm/ki_scan_Hans_Meier.py').write_text('#', encoding='utf-8')  # Programmname mit Grossbuchstaben -> nicht erlaubt
    t1, t2, t3 = 'TOK-HANS-MEIER-1', '20261215-020000-bbbb', '20261215-030000-cccc'
    old = (today - dt.timedelta(days=2)).isoformat()
    lines = [
        f'{old} 01:00:00,000 INFO {t1} Original secured {{"path": "H:\\\\KI-Scan\\\\03_Originale\\\\Hans_Meier.pdf", "version": "KI-Scan V4.7.3 Hans", "strategy": "geheim_strategie"}}',
        f'{old} 01:00:01,000 INFO {t1} Split {{"pages": 5, "separator_pages": [3], "blank_pages_removed": [], "parts": 2, "kommentar": "Patient Hans Meier Diabetes"}}',
        f'{old} 01:00:02,000 INFO {t1} Analysis {{"part": 1, "model": "llama-geheim", "phase": "diagnose_krebs", "window": 1, "total": 1}}',
        f'{old} 01:00:03,000 INFO {t1} Analysis {{"part": 1, "model": "qwen3.5:27b", "phase": "identity_check", "window": 1, "total": 1}}',
        f'{old} 01:03:00,000 INFO {t1} KI-Aufruf {{"modell": "27b", "eingabe_zeichen": 7000, "prompt_token_neu": 2000, "prompt_s": 160.0, "antwort_token": 40, "antwort_s": 8.0, "laden_s": 25.0, "gesamt_s": 193.0, "prompt": "IBAN CH93 0076 2011 6238 5295 7"}}',
        f'{old} 01:06:00,000 INFO {t1} KI-Aufruf {{"modell": "9b", "eingabe_zeichen": 7000, "prompt_token_neu": 1500, "prompt_s": 50.0, "antwort_token": 40, "antwort_s": 2.0, "laden_s": 9.0, "gesamt_s": 61.0}}',
        f'{old} 01:30:00,000 INFO {t1} Part finished {{"part": 1, "path": "\\\\\\\\server\\\\share\\\\Hans_Meier_Befund.pdf", "date_status": "DATE_VALID", "date_source": "modell", "model": "qwen3.5:27b", "hindernis": "Frau Anna Muster"}}',
        f'{old} 01:40:00,000 INFO {t1} Part review {{"part": 2, "path": "/home/anna/dok.pdf", "status": "CUSTOM_Herr_Peter"}}',
        f'{old} 01:40:01,000 WARNING {t1} Names learning skipped {{"part": 1, "reason": "Konflikt Hans Meier Dr. med. Weber"}}',
        f'{old} 01:40:02,000 INFO {t1} Geheimaktion Peter {{"part": 1, "x": "Hauptstrasse 7"}}',
        f'{old} 01:40:03,000 INFO {t1} Analysis {{kaputt Hans Meier',
        f'{old} 01:41:00,000 INFO {t1} Complete {{"seconds": 6060.0}}',
        f'{old} 02:00:00,000 INFO {t2} Original secured {{"path": "C:/Users/anna/x.pdf", "version": "KI-Scan V4.7.3", "strategy": "9b_dann_27b"}}',
        f'{old} 02:00:01,000 INFO {t2} Split {{"pages": 2, "separator_pages": [], "blank_pages_removed": [], "parts": 1}}',
        f'{old} 03:10:00,000 INFO {t3} Part finished {{"part": 1, "path": "H:\\\\x\\\\Stuttgart.pdf", "date_status": "DATE_PENDING", "model": "qwen3.5:9b"}}',
        f'{old} 03:10:01,000 INFO [03:10:01] Phase A (9b) · Dokument 1/1 · 0 fertig · Hans_Meier.pdf']
    (root / f'04_Protokolle/{old}.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (root / f'04_Protokolle/ollama-{old}.log').write_text('forcing full prompt re-processing\nversion=0.40.21 Hans\n', encoding='utf-8')
    sc = {'schema': 'ki-scan-pruefung-v473-1 Hans', 'status': 'REVIEW', 'grund_code': 'CODE_PERSON', 'model': 'qwen3.5:27b', 'category_model': 'Peter-LLM',
          'grund': 'Patient Hans Meier, Befund HIV', 'fehler': 'Datei H:\\Hans\\x.pdf gesperrt', 'ocr_hinweis': 'Sparkasse Stuttgart',
          'felder': {'absender': {'wert': 'EWB', 'status': 'vorschlag', 'original': 'UBS'},
                     'dokumentart': {'wert': 'Befund', 'status': 'Hans Meier', 'abgleich': 'Diabetes'},
                     'betreff': {'wert': 'Police 99 Hauptstrasse 7', 'status': 'vorschlag'},
                     'datum': {'wert': '2026-12-01', 'status': 'offen', 'genauigkeit': 'day', 'rolle': 'Dr. med. Weber', 'quelle': 'modell', 'original': '01.12.2026'},
                     'kategorie': {'route': 'route_privat_hans', 'entity': 'Korvi 4KT', 'pfad': 'Autos/Korvi-4KT', 'status': 'vorschlag'},
                     'geheimfeld': {'wert': 'Anna Muster'}},
          'teilergebnisse': {'normale_ocr': {'absender': '5V Sparkasse', 'notiz': 'Hans'}, 'zweite_ocr': {'absender': 'SV Sparkasse'}},
          'identitaet': {'code': 'UNSICHER', 'codes': ['OCR_VERDACHT', 'Hans Meier'], 'versuche': 2, 'text': 'Beleg Kontoauszug Hans'},
          'absender_konflikt': {'absender': 'EWB', 'aehnlich_wie': ['EWB AG', 'Hans']},
          'freigabe_hindernis': {'code': 'FAHRZEUG_NICHT_ZUGEORDNET', 'text': 'Hans Meier', 'fehler': 'C:/Users/anna',
                                 'details': [{'runde': 'Seiten 1-2', 'hinweis': 'Dr. med. Weber', 'vorschlaege': [
                                     {'abschnitt': 1, 'vorschlag': 'auto_zulassung', 'fahrzeug': 'Korvi 4KT', 'ergebnis': 'FAHRZEUG_NICHT_ZUGEORDNET',
                                      'hinweis': 'Hans Meier', 'pfad': 'Autos/Korvi-4KT'},
                                     {'abschnitt': 2, 'vorschlag': 'Hans Meier Privat', 'ergebnis': 'Diabetes'}],
                                     'gegenpruefung': [{'abschnitt': 1, 'urteil': 'bestaetigt', 'kommentar': 'Dr. med. Weber, Befund HIV'},
                                                       {'abschnitt': 2, 'urteil': 'Patient Peter'}]}]},
          'pruefprotokoll': [{'schritt': 'gegenpruefung', 'modell': 'qwen3.5:27b', 'seiten': 2, 'ocr': 'zweite OCR', 'abschnitt': '1/1',
                              'kandidat': {'absender': 'SV Sparkasse', 'betreff': 'Police 99'}, 'notiz': 'Vertragsnummer 4711-0815',
                              'felder': {'Dokumentart/Betreff': {'urteil': 'unsicher', 'beleg': 'IBAN CH93 0076'},
                                         'Hans Meier': {'urteil': 'Anna'}}},
                             {'schritt': 'Krebs', 'code': 'Patient', 'modell': 'llama', 'ocr': 'Hans', 'abschnitt': '../etc'},
                             {'schritt': 'selbstkorrektur', 'modell': 'qwen3.5:27b', 'ocr': 'normal', 'widerlegt_durch': ['Hans Meier'], 'vorher': {'x': 'Peter'}}]}
    (root / '02_Pruefen/a.v473.json').write_text(json.dumps(sc), encoding='utf-8')
    (root / '02_Pruefen/b.v473.json').write_text('{"felder": {"absender": {"wert": "Hans Meier"', encoding='utf-8')   # teilweise geschrieben
    (root / '02_Pruefen/c.v473.json').write_text(json.dumps({'grund': 'Hans Meier'}), encoding='utf-8')               # ohne Felder
    return old


def run():
    today = dt.date.today()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_root(root, today)
        data = d.build(root, 7)
        text = d.render(data)
        check_clean(text)
        ok('F37/F38', 'Unbekannte Namen, kurze Absender, IBAN/Vertragsnummern, Dokumentdaten, medizinische Angaben, '
                      'Windows-/UNC-/Unix-Pfade, Fehlertexte, verschachtelte Zusatzfelder: nichts exportiert')
        js = json.loads(text.split('DATEN (JSON)\n', 1)[1])
        assert js['schema'] == d.SCHEMA and js == json.loads(json.dumps({k: v for k, v in data.items() if not k.startswith('_')}, ensure_ascii=False))
        ok('F39', 'JSON-Teil nach allen Schutzschritten gueltig und identisch mit den Daten')
        doc = js['pruefdokumente'][0]
        assert doc['grund_code'] == 'UNBEKANNT' and doc['kategorie']['route'] == 'UNBEKANNTE_ROUTE' and doc['kategorie_modell'] == 'anderes'
        assert doc['freigabe_hindernis']['code'] == 'FAHRZEUG_NICHT_ZUGEORDNET'
        v = doc['freigabe_hindernis']['details'][0]
        assert v['vorschlaege'][0]['route'] == 'K02' and v['vorschlaege'][1]['route'] == 'K01'
        assert v['vorschlaege'][1]['ergebnis'] == 'UNBEKANNT' and v['gegenpruefung'] == [{'abschnitt': 1, 'urteil': 'bestaetigt'}, {'abschnitt': 2, 'urteil': 'UNBEKANNT'}]
        assert doc['teilergebnisse'] == {'normale_ocr_felder': ['absender'], 'zweite_ocr_felder': ['absender'], 'abweichende_felder': ['absender']}
        assert doc['identitaet']['codes'] == ['OCR_VERDACHT', 'UNBEKANNT'] and doc['felder_status']['dokumentart'] == 'offen'
        assert doc['pruefprotokoll'][1]['schritt'] == 'UNBEKANNT' and doc['pruefprotokoll'][1]['modell'] == 'anderes'
        assert set(doc['pruefprotokoll'][0]['felder']) == {'Dokumentart/Betreff'}
        ok('F38', 'Unbekannte Modell-, Status-, Code- und Kategoriebezeichnungen als Platzhalter; bekannte Codes/Routen erhalten')
        q = js['quellen']
        assert q['pruefdateien_gelesen'] == 1 and q['pruefdateien_unlesbar'] == 1 and q['pruefdateien_unvollstaendig'] == 1 and q['zeilen_unlesbar'] >= 1
        ok('F41', 'Fehlerhafte/teilweise geschriebene Pruefdateien und unlesbare Zeilen werden gemeldet, nicht als 0 gewertet')
        st = {b['nr']: b for b in js['stapel']}
        assert st[1]['status'] == 'abgeschlossen' and st[2]['status'] == 'unterbrochen_oder_unvollstaendig' and st[3]['status'] == 'unvollstaendig_protokolliert'
        assert js['uebersicht']['historische_pruefungen'] == 1 and js['uebersicht']['aktuelle_pruefdateien'] == 1
        ok('F41', 'Stapel abgeschlossen / unterbrochen / unvollstaendig protokolliert; historische vs. aktuelle Pruefungen getrennt')
        k = st[1]['ki']
        assert k['27b']['aufrufe'] == 1 and k['27b']['prompt_s'] == 160.0 and k['27b']['antwort_s'] == 8.0 and k['27b']['laden_s'] == 25.0
        assert k['27b']['ki_summe_s'] == 193.0 and k['27b']['modell_geladen'] == 1 and st[1]['modellwechsel'] == 1
        assert k['27b']['cache_trefferrate'] == 'nicht direkt messbar' and js['ollama']['volle_neuverarbeitung_meldungen'] == 1
        assert st[1]['strategie'] == '' and st[1]['version'] == ''   # ungueltige Werte nicht uebernommen
        assert 'nicht direkt messbar' in text and 'SCHAETZUNG' not in text
        assert st[1]['ergebnisse'][0]['analysezeit_naeherung_s'] == 1798
        ok('F40', 'Gemessene Zeiten (Prompt, Antwort, Laden, Summe), Modellwechsel, Neuverarbeitungen; keine Cache-Schaetzung')
        assert js['umgebung']['einstellungen']['kategorie_unsicher'] == '' and set(js['umgebung']['kategorien']) == {'K01', 'K02', 'K03'}
        assert js['umgebung']['programmdateien'] == ['ki_scan_v473.py'] and js['umgebung']['weitere_programmdateien'] == 1
        ok('F38/F44', 'Kategorien nur als Kennungen K01...; eigene Kategorie-Schluessel und Programmnamen nie im Export')
        assert 'Hans Meier Privat' in data['_kategorie_zuordnung'] and '_kategorie_zuordnung' not in text
        # Validator direkt: unbekannte Schluessel und Werte in beliebiger Tiefe
        stats = {}
        from collections import Counter
        c = Counter()
        cleaned = d.validate({'stapel': [{'nr': 1, 'geheim': 'Hans', 'ergebnisse': [{'teil': 1, 'status': 'Anna Muster', 'x': {'y': 'z'}}]}]},
                             d.allowed_strings(d.Routes([])), stats=c)
        assert cleaned == {'stapel': [{'nr': 1, 'ergebnisse': [{'teil': 1, 'status': d.REPLACED}]}]} and c['schluessel_entfernt'] == 2
        ok('F38', 'Rekursiver Validator entfernt unbekannte Schluessel und ersetzt unbekannte Werte in jeder Tiefe')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_root(root, today, with_config=False)
        js = d.build(root, 7)
        assert 'kategorien.json' in js['quellen']['fehlende_quellen'] and 'Einstellungen' in js['quellen']['fehlende_quellen']
        check_clean(d.render(js))
        ok('F41', 'Fehlende Quellen werden ausdruecklich gemeldet')
    with patch('builtins.input', side_effect=['0', 'abc', '-3', '400', '5']), patch('builtins.print'):
        assert d.ask_days() == 5
    with patch('builtins.input', side_effect=['']):
        assert d.ask_days() == 7
    ok('F42', 'Zeitraum in Python abgefragt; nur ganze Zahl 1-366')
    v480_tests(today)
    k15_tests(today)
    k16_tests(today)
    print('\n'.join(f'  [{c}] {t}' for c, t in RESULTS))
    print('V4.8.0 Diagnose-Datenschutztests OK.')



def v480_tests(today):
    import json as _j
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old = write_root(root, today)
        tok = '20261216-090000-dddd'
        ev = [
            f'{old} 09:00:00,000 INFO {tok} Original secured {{"version": "KI-Scan V4.8.0", "strategy": "9b_dann_27b"}}',
            f'{old} 09:00:01,000 INFO {tok} OCR-Dokument {{"part": 1, "seiten": 2, "leer": 1, "digital": 0, "neu_erkannt": 1, "verbessert": 1, "unveraendert": 1, "abweichungen": 2, "fehler": 0, "sekunden": 4.5, "sprachen": ["deu", "Hans Meier"], "seiten_sekunden": [4.5, 0], "quellen": ["tesseract", "scanner"], "modell": "fast", "textebene_seiten": [1], "textebene_rueckfall": 2, "textebene_gruende": ["TEXTEBENE_ZEICHEN", "Seite enthaelt Hans Meier"]}}',
            f'{old} 09:00:02,000 INFO {tok} Eskalation {{"part": 1, "codes": ["DOKUMENTART_NICHT_BESTAETIGT", "Hans Meier"], "art": "feld", "uebernommen": ["issuer"]}}',
            f'{old} 09:00:03,000 INFO {tok} KI-Aufruf {{"modell": "9b", "zweck": "erkennung", "teil": 1, "phase": "A", "wiederverwendet": false, "prompt_token_neu": 900, "prompt_s": 20.0, "antwort_token": 50, "antwort_s": 3.0, "laden_s": 0.0, "gesamt_s": 23.0}}',
            f'{old} 09:00:04,000 INFO {tok} KI-Aufruf {{"modell": "27b", "zweck": "Diagnose Krebs", "teil": 1, "phase": "B", "grund": "Hans Meier", "wiederverwendet": true}}',
            f'{old} 09:00:05,000 INFO {tok} KI-Aufruf {{"modell": ["liste"], "zweck": {{"x": 1}}, "prompt_s": "viel"}}',
            f'{old} 09:00:06,000 INFO {tok} Part finished {{"part": 1, "date_status": "DATE_VALID", "model": "qwen3.5:27b", "analyse_s": 812.5, "eskalation": ["DOKUMENTART_NICHT_BESTAETIGT"], "eskalation_art": "feld", "kategorie_quelle": "ki", "herkunft": {{"absender": {{"vorschlag": "qwen3.5:9b", "bestaetigt": "qwen3.5:9b"}}, "Hans": {{"bestaetigt": "x"}}}}, "betreff_laenge": 47, "betreff_voll": 80, "gekuerzt": true, "pfadbedingt": false, "dateiname_laenge": 92, "dokumentart_urteil": "abweichend", "dokumentart_gegenbeleg": "Steuerveranlagung Hans Meier", "feld_geaendert": {{"dokumentart": true, "Hans Meier": true, "absender": "ja"}}, "datum_kandidaten": 4, "datum_abgelehnt": "GEGENPRUEFUNG_UNCERTAIN", "fahrzeug_code": "FAHRZEUG_UNBEKANNT", "fahrzeug_beleg_art": "Korvi 4KT Hans"}}',
            f'{old} 09:00:07,000 INFO {tok} Schrittzeiten {{"ocr": 4.5, "split": 0.3, "Hans Meier": 9, "ki_9b": "x"}}',
            f'{old} 09:00:08,000 INFO steuerung Start {{"modus": "produktion", "strategie": "9b_dann_27b", "version": "KI-Scan V4.8.0"}}',
            f'{old} 09:00:09,000 INFO {tok} Complete {{"seconds": 900}}']
        with (root / f'04_Protokolle/{old}.log').open('a', encoding='utf-8') as f:
            f.write('\n'.join(ev) + '\n')
        # F46: alte Pruefdatei ausserhalb des Zeitraums zaehlt im aktuellen Bestand
        alt = root / '02_Pruefen/alt.v480.json'
        alt.write_text(_j.dumps({'grund_code': 'FAHRZEUG_UNBEKANNT', 'felder': {}}), encoding='utf-8')
        os.utime(alt, (0, 0))
        (root / '02_Pruefen/kaputt.v480.json').write_text(_j.dumps({'felder': {'absender': ['Hans']}, 'model': ['x'],
                                                                   'freigabe_hindernis': {'code': {'a': 1}, 'details': 'Hans'}}))
        (root / 'Programm' / 'Stapel').mkdir()
        (root / 'Programm/Stapel/x.json').write_text(_j.dumps({'token': 'x', 'status': 'laufend', 'original': 'H:/Hans.pdf'}))
        (root / 'Programm/Korrekturen').mkdir()
        (root / 'Programm/Korrekturen/a.json').write_text(_j.dumps({'id': 'a', 'art': 'datum', 'status': 'abgeschlossen', 'beschreibung': 'Hans Meier.pdf'}))
        (root / 'Programm/Korrekturen/b.json').write_text('kaputt')
        (root / 'Programm/ergaenzungen_v480.json').write_text(_j.dumps({'eintraege': {'a': {'status': 'offen', 'pfad': 'H:/Hans.pdf'}},
                                                                       'bewusst_unbekannt': {'b': 'x'}}))
        (root / '00_Eingang').mkdir()
        (root / '00_Eingang/Hans.pdf').write_bytes(b'%PDF')
        data = d.build(root, 7)
        text = d.render(data)
        check_clean(text)
        js = json.loads(text.split('DATEN (JSON)\n', 1)[1])
        b = next(x for x in js['stapel'] if x['version'] == 'KI-Scan V4.8.0')
        assert b['ocr']['seiten'] == 2 and b['ocr']['quellen_ocr'] == {'tesseract': 1, 'scanner': 1} and b['ocr']['sprachen'] == {'deu': 1, 'anderes': 1}
        assert b['ki_zwecke'] == {'9b': {'erkennung': 1}, 'anderes': {'sonstiges': 1}} and b['ki_wiederverwendet'] == 1 and b['ki_zwecke_s']['9b'] == {'erkennung': 23.0}
        kz = b['ki_je_zweck']  # K5-05: je Modell und Zweck, inklusive Wiederverwendung und Prompt-/Antworttokens
        assert kz['9b']['erkennung'] == {'aufrufe': 1, 'wiederverwendet': 0, 'ungueltig': 0, 'sekunden': 23.0, 'prompt_token_neu': 900,
                                         'antwort_token': 50, 'laden_s': 0.0}, kz
        assert kz['27b']['sonstiges']['wiederverwendet'] == 1 and kz['27b']['sonstiges']['aufrufe'] == 0, kz
        assert b['ocr']['textebene_gruende'] == {'TEXTEBENE_ZEICHEN': 1, 'TEXTEBENE_ANDERER': 1}, b['ocr']  # K5-04: Codes, nie Text
        assert b['eskalation'] == {'arten': {'feld': 1}, 'codes': {'DOKUMENTART_NICHT_BESTAETIGT': 1, 'UNBEKANNT': 1}, 'feld_uebernommen': 1}
        assert b['feldherkunft'] == {'absender': {'9b': 1}} and b['schrittzeiten_s'] == {'ocr': 4.5, 'split': 0.3}
        assert b['dateinamen']['betreff_mittel'] == 47 and b['dateinamen']['gekuerzt'] == 1
        assert all(x['version'] != '' or x['nr'] for x in js['stapel']) and js['uebersicht']['steuerungsereignisse'] == 1
        assert b['ergebnisse'][0]['analysezeit_gemessen_s'] == 812.5 and 'analysezeit_naeherung_s' not in b['ergebnisse'][0]
        e0 = b['ergebnisse'][0]  # K7 (K6-R06): nur erlaubte Codes, Wahrheitswerte, Zahlen; Fremdtext wird 'anderes'
        assert e0['dokumentart_urteil'] == 'abweichend' and e0['dokumentart_gegenbeleg'] == 'anderes'
        assert e0['feld_geaendert'] == {'dokumentart': True, 'absender': False} and e0['datum_kandidaten'] == 4
        assert e0['datum_abgelehnt'] == 'GEGENPRUEFUNG_UNCERTAIN' and e0['fahrzeug_code'] == 'FAHRZEUG_UNBEKANNT'
        assert e0['fahrzeug_beleg_art'] == 'anderes' and 'Korvi' not in text and 'Steuerveranlagung' not in text
        ok('K6-R06', 'Diagnose: Dokumentart-Urteil, Gegenbeleg, geaenderte Felder, Datumskandidaten, Ablehnungsgrund, Fahrzeugcode '
                     'nur als erlaubte Codes/Zahlen; eingeschleuster Dokumenttext wird ersetzt')
        ok('AP8.03/AP8.04/AP8.06/AP8.07/F60/F83/F122', 'Schrittzeiten, KI je Zweck, Eskalationsarten, Feldherkunft, OCR- und Dateinamenkennzahlen gemessen')
        st = js['verarbeitungsstand']
        assert st['aktueller_pruefbestand']['anzahl'] == 3 and st['aktueller_pruefbestand']['grundcodes'].get('FAHRZEUG_UNBEKANNT') == 1
        assert st['eingang_wartend'] == 1 and st['stapeljournale'] == {'laufend': 1} and st['korrekturen'] == {'datum': 1, 'status_abgeschlossen': 1}
        assert st['ergaenzungen_offen'] == 1 and st['bewusst_unbekannt'] == 1
        ok('F46/AP8.08', 'Aktueller Pruefbestand, offene Stapel, Korrekturen und Ergaenzungen unabhaengig vom Zeitraum')
        assert js['quellen'].get('datensaetze_ungueltig', 0) >= 1
        ok('F45/AP8.09', 'Ungueltige Datentypen (Listen, Objekte, Text statt Zahl) brechen nicht ab und werden gezaehlt')



def k15_tests(today):
    """K15 (B05/B06, Nachtrag 5): Entscheidungswege, Explorer-Abgleich, Lernregister und Benutzerkategorien nur als
    Codes und Zahlen. Eingeschleuste Namen, Pfade und Texte werden ersetzt oder gezaehlt, nie exportiert."""
    import json as _j
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old = write_root(root, today)
        tok = '20261221-090000-eeee'
        ev = [
            f'{old} 10:00:00,000 INFO {tok} Original secured {{"version": "KI-Scan V4.8.0", "strategy": "9b_dann_27b"}}',
            f'{old} 10:00:01,000 INFO {tok} Analysis {{"part": 1, "model": "qwen3.5:9b", "phase": "category_decision", "weg": "regel", "prioritaet": 1, "regel_id": "r_Hans_Meier", "gegenbeleg": "", "sperre": "", "ki_aufrufe": 0, "sekunden": 0.01, "quelle": "regel", "ergebnis": "route", "schatten": ""}}',
            f'{old} 10:00:02,000 INFO {tok} Analysis {{"part": 2, "model": "qwen3.5:9b", "phase": "category_decision", "weg": "regel", "prioritaet": 2, "regel_id": "r_x", "gegenbeleg": "kein_vorsorgedokument", "sperre": "", "kandidaten": 12, "kandidaten_art": "vorauswahl", "ki_aufrufe": 2, "sekunden": 31.5, "quelle": "ki", "ergebnis": "KATEGORIE_REGEL_GEGENBELEG"}}',
            f'{old} 10:00:03,000 INFO {tok} Analysis {{"part": 3, "model": "qwen3.5:9b", "phase": "category_decision", "weg": "Peter Weber", "sperre": "Diabetes", "gegenbeleg": "Hauptstrasse 7", "kandidaten_art": "H:\\\\Hans", "ki_aufrufe": "viele", "sekunden": 12, "quelle": "Anna Muster", "ergebnis": "Befund HIV", "schatten": "Sparkasse", "prioritaet": "eins"}}',
            f'{old} 10:00:04,000 INFO {tok} Analysis {{"part": 4, "model": "qwen3.5:9b", "phase": "category_decision", "weg": "regel", "prioritaet": 1, "ki_aufrufe": 1, "sekunden": 20.0, "quelle": "regel_geprueft", "ergebnis": "route", "schatten": "bestaetigt"}}',
            f'{old} 10:00:05,000 INFO {tok} OCR-Dokument {{"part": 1, "seiten": 1, "ungueltig": 1, "modell": "fast_statt_best"}}',
            f'{old} 10:00:09,000 INFO {tok} Complete {{"seconds": 60}}']
        with (root / f'04_Protokolle/{old}.log').open('a', encoding='utf-8') as f:
            f.write('\n'.join(ev) + '\n')
        prog = root / 'Programm'
        (prog / 'abgleich_offen_v480.json').write_text(_j.dumps({'version': 1, 'eintraege': {
            'a': {'art': 'kopie', 'status': 'offen', 'pfad': 'Gesundheit/Dr. med. Weber/Befund Hans Meier.pdf'},
            'b': {'art': 'Hans Meier', 'status': 'offen', 'pfad': 'H:/Hans.pdf'},
            'c': {'art': 'unbekannter_ordner', 'status': 'erledigt', 'pfad': 'Patient/Anna Muster.pdf'}}}))
        (prog / 'ablageregeln_v480.json').write_text(_j.dumps({'version': 1, 'regeln': {
            'r1': {'art': 'aussteller_dokumentart', 'aussteller': 'Hans Meier Treuhand', 'dokumentart': 'Befund', 'route': 'route_privat',
                   'aktiv': True},
            'r2': {'art': 'aussteller', 'aussteller': 'Sparkasse Stuttgart', 'route': 'x', 'aktiv': False}},
            'beobachtungen': {'hans meier | befund': {'p1': {'route': 'x', 'quelle': 'manuell', 'aussteller': 'Hans Meier'},
                                                       'p2': {'route': 'x', 'quelle': 'automatisch'}}},
            'altbestand': {'peter | krebs': {'ungeklaert': True}}}))
        (prog / 'kategorien_benutzer_v480.json').write_text(_j.dumps({'routen': {
            'u_1': {'haupt': 'Gesundheit', 'name': 'Dr. med. Weber Diabetes', 'ordner': 'Diabetes-Weber'},
            'u_2': {'haupt': 'Finanzen', 'name': 'Kontoauszug Hans', 'aktiv': False},
            'u_3': {'haupt': 'Finanzen', 'name': 'Patient', 'ersetzt_durch': 'u_1'}}}))
        (prog / 'ki_scan_v473_einstellungen.json').write_text(_j.dumps({
            'modell_strategie': '9b_dann_27b', 'regeln_direkt': True, 'unterkategorien_automatisch': False,
            'freigegebene_hauptkategorien': ['Gesundheit Hans Meier'], 'ki_kandidaten_max': 45, 'abgleich_intervall': 60}))
        data = d.build(root, 7)
        text = d.render(data)
        check_clean(text)
        for leak in ('diabetes-weber', 'treuhand', 'r_hans', 'kontoauszug hans'):
            assert leak not in text.casefold(), leak
        js = json.loads(text.split('DATEN (JSON)\n', 1)[1])
        b = next(x for x in js['stapel'] if x['version'] == 'KI-Scan V4.8.0')
        ke = b['kategorie_entscheidungen']
        assert ke['regel']['anzahl'] == 3 and ke['regel']['ohne_ki'] == 1 and ke['regel']['ki_aufrufe'] == 3, ke
        assert ke['regel']['gegenbelege'] == {'kein_vorsorgedokument': 1} and ke['regel']['schatten'] == {'bestaetigt': 1}, ke
        assert ke['regel']['prioritaet'] == {'p1': 2, 'p2': 1} and ke['regel']['kandidaten_art'] == {'vorauswahl': 1}, ke
        assert ke['anderes']['sperren'] == {'anderes': 1} and ke['anderes']['quelle'] == {'anderes': 1} and ke['anderes']['ki_aufrufe'] == 0, ke
        assert 'regel_id' not in _j.dumps(ke) and b['ocr']['ungueltig'] == 1
        st = js['verarbeitungsstand']
        assert st['explorer_abgleich'] == {'kopie_offen': 1, 'anderes_offen': 1, 'unbekannter_ordner_erledigt': 1}, st['explorer_abgleich']
        assert st['lernen'] == {'regeln_aktiv': 1, 'regeln_inaktiv': 1, 'beobachtungen_manuell': 1, 'beobachtungen_automatisch': 1,
                                'altbestand_ungeklaert': 1}, st['lernen']
        assert st['benutzerkategorien'] == {'aktiv': 1, 'inaktiv': 1, 'zusammengefuehrt': 1}, st['benutzerkategorien']
        es = js['umgebung']['einstellungen']
        assert es['regeln_direkt'] is True and es['freigegebene_hauptkategorien_anzahl'] == 1 and es['ki_kandidaten_max'] == 45, es
        ok('K15-B05/B06', 'Diagnose: Entscheidungsweg je Kategorie (Regel/Hinweis/KI, Prioritaet, Sperre, Gegenbeleg, Kandidaten, '
                          'KI-Aufrufe, Sekunden, Schatten), ungueltige OCR, Abgleichsbefunde, Lernzustand, Benutzerkategorien nur als '
                          'Codes und Zahlen; Regel-IDs, Namen, Ordner und Pfade werden nicht exportiert')



def k16_tests(today):
    """K16: Datenbankzustand und Neuanalyse nur als Zahlen/Codes; Namen, Pfade, Werte aus der Datenbank nie im Export."""
    import json as _j
    import ki_scan_db_v480 as kdb
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_root(root, today)
        prog = root / 'Programm'
        kdb.kv_set(root, 'regeln', 'r_hans', {'art': 'aussteller', 'aussteller': 'Hans Meier Treuhand', 'route': 'route_privat', 'aktiv': True})
        kdb.kv_set(root, 'beobachtungen', 'hans meier | befund\x1fd1', {'route': 'x', 'quelle': 'manuell', 'aussteller': 'Hans Meier'})
        kdb.kv_set(root, 'geprueft', 'd9', {'rel': 'Gesundheit/Dr. med. Weber/Befund Hans Meier.pdf'})
        kdb.save_abgleich(root, {'a': {'art': 'kopie', 'status': 'offen', 'pfad': 'Patient/Anna Muster.pdf'},
                                 'b': {'art': 'Hans Meier', 'status': 'offen', 'pfad': 'H:/Hans.pdf'}})
        kdb.save_befunde(root, [('Gesundheit/Dr. med. Weber/Befund Hans Meier.pdf', 'DATUM_FEHLT', 'fehler', 'Hans Meier 2026-12-01'),
                                ('Privat/Sparkasse Stuttgart.pdf', 'Krebs Patient', 'fehler', 'Hauptstrasse 7'),
                                ('Privat/Hans Meier Arzt.pdf', 'MANUELL_UNKLAR', 'hinweis', 'korrektur_ohne_feldangabe')])
        kdb.put_documents(root, [{'rel': 'Gesundheit/Dr. med. Weber/Befund Hans Meier.pdf', 'xmp': {'provider': 'Dr. med. Weber'},
                                  'text': 'Diagnose Diabetes Hans Meier'}])
        kdb.backup(root, 'taeglich')
        (prog / 'Wiederholungen').mkdir(exist_ok=True)
        for i, st in enumerate(('angefordert', 'ergebnis_bereit', 'Hans Meier')):
            (prog / 'Wiederholungen' / f'{i}.json').write_text(_j.dumps({'id': str(i), 'art': 'neuanalyse', 'status': st,
                                                                         'quelle': 'H:/Hans Meier.pdf', 'neu': {'absender': 'Anna Muster'},
                                                                         'manuell_unklar': ['ohne_herkunftsangabe']}))
        data = d.build(root, 7)
        text = d.render(data)
        check_clean(text)
        for leak in ('treuhand', 'r_hans', 'diabetes', 'weber'):
            assert leak not in text.casefold(), leak
        js = json.loads(text.split('DATEN (JSON)\n', 1)[1])
        st = js['verarbeitungsstand']
        db = st['datenbank']
        assert db['vorhanden'] and db['integritaet_ok'] and db['dokumente_indexiert'] == 1 and db['geprueft_markiert'] == 1, db
        assert db['konsistenz_codes'] == {'DATUM_FEHLT': 1, 'MANUELL_UNKLAR': 1, 'anderes': 1} and db['sicherungen_anzahl'] == 1 and db['sicherung_alter_tage'] == 0, db
        assert st['lernen']['regeln_aktiv'] == 1 and st['lernen']['beobachtungen_manuell'] == 1, st['lernen']
        assert st['explorer_abgleich'] == {'kopie_offen': 1, 'anderes_offen': 1}, st['explorer_abgleich']
        assert st['neuanalyse'] == {'angefordert': 1, 'ergebnis_bereit': 1, 'anderes': 1, 'moeglich_manuell_offen': 1}, st['neuanalyse']
        assert 'ohne_herkunftsangabe' not in text and 'korrektur_ohne_feldangabe' not in text   # K17: nur Anzahl
        ok('K16-DB/P0', 'Diagnose: Datenbankzustand (Integritaet, FTS5, Sicherungen, Alter, indexierte und als geprueft markierte '
                        'Dokumente, Befundcodes) und Neuanalyse-Stand nur als Zahlen/Codes; Werte, Namen und Pfade aus der '
                        'Datenbank werden nicht exportiert; Datenbank nur lesend geoeffnet; K17: Befund MANUELL_UNKLAR und Anzahl '
                        'offener Vorschlaege mit moeglicherweise manuellen Werten nur als Code/Zahl')


def _start():
    run()
    return 0


if __name__ == '__main__':
    import Selbsttest_Pruefbericht_V480 as pruefbericht
    pruefbericht.starten('Selbsttest_Diagnose_V480')
