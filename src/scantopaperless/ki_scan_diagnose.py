"""KI-Scan V4.8.0 Diagnose-Export (Positivliste), integriert in V4.8.0 (AP8).

V4.8.0 zusaetzlich: F44 Kategorien nur als neutrale Kennungen (K01...; Zuordnung lokal in einer separaten Datei,
die nicht geteilt wird), Programmdateien nur aus der ausgelieferten Liste; F45 Typpruefung vor jedem Nachschlagen,
fehlerhafte Datensaetze werden uebersprungen und gezaehlt; F46 gesamter aktueller Pruefbestand unabhaengig vom
Zeitraum; neue Kennzahlen: Schrittzeiten, KI-Aufrufe je Zweck, Eskalationsarten und -gruende, Feldherkunft,
OCR-Stufe, Dateinamenlaengen, Verarbeitungsstand. Keine Schaetzung der Cache-Nutzung (AP8.05).


Grundsatz (F37/F38): Es wird ausschliesslich exportiert, was ausdruecklich erlaubt ist.
- Jede Exportstruktur wird explizit neu aufgebaut. Quelldaten werden nie uebernommen.
- Erlaubt sind nur: bekannte Feldnamen, definierte Codes/Statuswerte (Aufzaehlungen),
  zugelassene Modellbezeichnungen, Kategorie-Schluessel aus kategorien.json (nur
  Kleinbuchstaben/Ziffern/_), Programmdateinamen ki_scan_*.py, Zahlen und Wahrheitswerte.
- Unbekannte Werte werden durch Platzhalter ersetzt (z.B. "UNBEKANNT"), Freitexte nie exportiert.
- Ein rekursiver Validator prueft das fertige Ergebnis; jeder Verstoss wird ersetzt und gezaehlt.
- Der Namensabgleich gegen Register/Archiv bleibt als ZUSAETZLICHE Absicherung auf
  Datenebene (JSON bleibt gueltig), ist aber kein Nachweis vollstaendiger Anonymisierung (F39).
- Datumsangaben der Verarbeitung nur relativ ("Tag -3"), keine Dokumentdaten.
Liest nur; aendert nichts an Verarbeitung, Archiv, Register oder Pruefdateien.

Aufruf: python ki_scan_diagnose.py [--tage N] [--root PFAD] [--nicht-oeffnen]
Ohne --tage wird der Zeitraum abgefragt und als positive Ganzzahl geprueft (F42).
"""
import argparse
import datetime as dt
import json
import os
import platform
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

VERSION = 'KI-Scan Diagnose V4.8.0'
SCHEMA = 'ki-scan-diagnose-v480-1'
import archive_location
import ki_scan_base as kbase
DEFAULT_ROOT = kbase.ROOT
REPLACED = '[entfernt]'

# ---------------------------------------------------------------- Positivlisten
MODELS = {'qwen3.5:9b': '9b', 'qwen3.5:27b': '27b', '9b': '9b', '27b': '27b'}
STATUS = {'IDENTITY_VALID', 'IDENTITY_VALID_DATE_PENDING', 'REVIEW', 'REVIEW_SENDER', 'REVIEW_OCR', 'REVIEW_VISUAL_OCR', 'REVIEW_TECHNICAL',
          'REVIEW_OCR_CONFLICT', 'REVIEW_ROLLE', 'REVIEW_ENCRYPTED', 'REVIEW_NOT_A_PDF', 'REVIEW_DAMAGED', 'REVIEW_NO_PAGES',
          'REVIEW_SIGNATURE', 'REVIEW_FILE_LIMIT', 'REVIEW_PAGE_LIMIT', 'REVIEW_IMAGE_LIMIT',
          'REVIEW_PDF_TIME', 'REVIEW_PDF_CRASH', 'REVIEW_TIME_LIMIT',
          'REVIEW_DUPLICATE'}      # only in review files of an earlier version
CODES = {'ABSENDER_BESTAETIGEN', 'ABSENDER_NEU', 'TEXT_VERBORGEN', 'ANTWORT_UNGUELTIG', 'BESTANDEN', 'FAHRZEUG_NICHT_ZUGEORDNET', 'IDENTITAET_UNGEKLAERT', 'KANDIDATEN_UNEINIG',
         'KATEGORIE_GEGENPRUEFUNG_ABGELEHNT', 'KATEGORIE_NICHT_BESTAETIGT', 'KATEGORIE_OFFEN', 'KEINE_BESTAETIGUNG', 'KEINE_PASSENDE_KATEGORIE',
         'KEIN_TEXT', 'KEIN_VORSCHLAG', 'NAMENSKONFLIKT_ORDNER', 'OCR_ALTERNATIVE_SICHTPRUEFUNG',
         'OCR_FEHLGESCHLAGEN', 'OCR_VERDACHT', 'PFAD_ZU_LANG', 'DATEINAME_FEHLER', 'TECHNISCHER_FEHLER', 'UNSICHER', 'UNSICHERE_KATEGORIE',
         'WIDERSPRUCH_BELEGT', 'UNBEKANNT', 'OK', 'OCR_WIDERSPRUCH', 'FAHRZEUG_NICHT_ERKANNT', 'FAHRZEUG_NICHT_IM_TEXT',
         'FAHRZEUG_UNBEKANNT', 'FAHRZEUG_OCR_WIDERSPRUCH', 'FAHRZEUG_MEHRDEUTIG', 'DOKUMENTART_NICHT_BELEGT', 'AUSSTELLER_NICHT_BESTAETIGT', 'DOKUMENTART_NICHT_BESTAETIGT', 'BETREFF_WIDERSPRUCH', 'DATUM_OFFEN',
         'GEGENBELEG', 'TECHNISCH', 'STRATEGIE_NUR_27B', 'MANUELL_GETEILT', 'WIEDERAUFNAHME_ERGAENZT', 'DATE_PENDING', 'DATE_VALID',
         'PDF_VERSCHLUESSELT', 'KEIN_PDF', 'PDF_BESCHAEDIGT', 'PDF_OHNE_SEITEN', 'PDF_SIGNATUR_SPERRT',
         'PDF_DATEI_ZU_GROSS', 'PDF_ZU_VIELE_SEITEN', 'PDF_BILD_ZU_GROSS', 'PDF_ZEITLIMIT', 'PDF_ABSTURZ', 'ANALYSE_ZEITLIMIT',
         'MOEGLICHES_DUPLIKAT', 'DOKUMENTART_UNBEKANNT', 'DATUM_OFFEN', 'DATUM_UNPLAUSIBEL',
         'NAMENSMUSTER_PRUEFEN'}
FIELD_STATUS = {'geprueft', 'vorschlag', 'konflikt', 'offen'}
VERDICTS = {'bestaetigt', 'neutral', 'unsicher', 'Widerspruch', 'ungueltige Antwort'}
FIELDS_DE = {'Aussteller', 'Dokumentart/Betreff'}
OCR = {'normal', 'zweite OCR'}
STEPS = {'gegenpruefung', 'ergebnis', 'selbstkorrektur'}
ROUNDS = {'Seiten 1-2', 'alle Seiten'}
PRECISION = {'day', 'month', 'year', 'unknown'}
ROLES = {'issue', 'version', 'revision', 'transmission', 'uncertain'}
DATE_SOURCE = {'regel', 'regel+modell', 'modell', 'modell_belegt', ''}
DATE_STATUS = {'DATE_VALID', 'DATE_PENDING'}
MATCH = {'neu', 'orthografisch', 'modell_inhalt_geprueft', 'aenderung_nicht_bestaetigt', 'unveraendert', 'offen', '',
         'abschnitt_register', 'abschnitt_ueberschrift', 'abschnitt_mehrdeutig', 'abschnitt_offen',
         'abschnitt_widerspruch', 'abschnitt_fliesstext'}  # K13-02, K14 (R23)
STRATEGIES = {'9b_dann_27b', 'nur_27b'}
PHASES = {'category_memory_rejected', 'date_options_prioritized', 'category_valid', 'date_pending', 'date_rule_ambiguous', 'date_rule_candidate', 'date_rule_confirmed', 'identity_attempt',
          'identity_check', 'identity_extract', 'identity_self_correction', 'names_sender_confirmation_required', 'names_type_blocked_by_rule',
          'names_type_change_rejected', 'names_type_change_verified', 'names_type_checked', 'names_type_unavailable',
          'type_change_check_blocked', 'type_change_check_invalid', 'visual_ocr_retry', 'category_decision'}
# K15 (B05/B06, Nachtrag 5): Entscheidungswege der Kategorie - nur Codes und Zahlen
WEGE = {'regel', 'hinweis', 'ki'}
SPERREN = {'identitaet_unklar', 'dokumentart_strittig', 'ziel_ungueltig', 'fahrzeugroute', 'regeln_widersprechen'}
GEGENBELEGE = {'dokumentart_nicht_im_hauptdokument', 'fahrzeug_im_text', 'dokumentart_keine_vorsorge', 'kein_vorsorgedokument',
               'hauptueberschrift'}
KANDIDATEN_ART = {'alle', 'vorauswahl', 'rueckfall_alle'}
SCHATTEN = {'bestaetigt', 'abgelehnt'}
ENTSCHEID_QUELLE = {'regel', 'regel_geprueft', 'hinweis_geprueft', 'ki', 'gedaechtnis_manuell', 'gedaechtnis_automatisch'}
ENTSCHEID_ERGEBNIS = {'route', 'KEINE_PASSENDE_KATEGORIE', 'UNSICHERE_KATEGORIE', 'KATEGORIE_GEGENBELEG', 'KATEGORIE_REGEL_GEGENBELEG',
                      'KATEGORIE_REGELN_UNEINIG', 'FAHRZEUG_NICHT_ZUGEORDNET', 'TECHNISCHER_FEHLER', 'ANTWORT_UNGUELTIG'}
ABGLEICH_ARTEN = {'kopie', 'geloescht', 'unbekannte_datei', 'mehrdeutig', 'anderer_aussteller', 'umbenennung_unklar',
                  'extern_geaendert', 'nachfuehren_fehlgeschlagen', 'bericht_ohne_id', 'bericht_pfad_abweichend', 'bericht_route_fehlt',
                  'bericht_doppelte_id'}
ABGLEICH_STATUS = {'offen', 'erledigt', 'ignoriert'}
ACTIONS = {'Part completed', 'Erneute Analyse', 'OCR-Dokument', 'OCR-Stufe', 'Eskalation', 'Schrittzeiten', 'Part duplicate', 'Wiederaufnahme', 'Analysis', 'Complete', 'KI-Aufruf', 'KI-Messung', 'Names learning skipped', 'Original secured', 'Part finished',
           'Part indexed review', 'Part review', 'Split', 'Split failed', 'Kategorie automatisch angelegt',
           'Kategorie nicht automatisch angelegt'}
RESULTS = {'abgelegt', 'benannt_pruefung', 'pruefung'}
ZWECKE = {'erkennung', 'auswahl', 'gegenpruefung', 'gegenpruefung_dokumentart', 'namensabgleich', 'datum', 'datum_rolle',
          'datum_gegenpruefung', 'kategorie', 'kategorie_gegenpruefung', 'sonstiges'}
ESC_ART = {'identitaet', 'feld', 'nur_datum', 'nur_kategorie', 'datum_und_kategorie', 'ocr', 'technisch', 'ungueltige_antwort', 'strategie', ''}
OCR_SRC = {'scanner', 'tesseract'}
PATHS = {'9b_frei', '9b_pruefung', '9b_27b_frei', '9b_27b_pruefung', '27b_frei', '27b_pruefung'}
LAYER_CODES = {'TEXTEBENE_SEITENZAHL', 'TEXTEBENE_SEITENBILD', 'TEXTEBENE_ANDERE_SEITE', 'TEXTEBENE_DOPPELT', 'TEXTEBENE_KEIN_OCR_TEXT',
               'TEXTEBENE_ABWEICHUNG', 'TEXTEBENE_FEHLENDE_ANGABEN', 'TEXTEBENE_ZEICHEN', 'TEXTEBENE_NICHT_DURCHSUCHBAR', 'TEXTEBENE_GEDREHT',
               'TEXTEBENE_ZWEITER_DURCHGANG', 'TEXTEBENE_SCHREIBFEHLER', 'TEXTEBENE_ANDERER', 'TEXTEBENE_SIGNIERT'}
DATE_CODES = {'DATUM_REGEL_UNKLAR', 'DATUM_KEINE_KANDIDATEN', 'DATUM_ROLLE_UNSICHER', 'DATUM_NUR_ZWEITE_LESART', 'DATUM_OCR_KONFLIKT', 'DATUM_ROLLE_MEHRDEUTIG', 'DATUM_INVENTAR_ZU_GROSS',
              'DATUM_IN_ZUKUNFT', 'DATUM_JAHR_ZWEISTELLIG', 'DATUM_ANDERE_BEDEUTUNG', 'DATUM_ANTWORT_UNGUELTIG', 'DATUM_TECHNISCHER_FEHLER', 'DATUM_KEINE_NEUE_INFORMATION'}
DOC_VERDICTS = {'belegt', 'nur_text', 'unbelegt', 'unbekannt', 'abweichend', 'register_bestaetigt', 'register_vereinheitlicht',
                'abschnitt_register'}
COUNTER_EVIDENCE = {'generisch', 'art_nicht_im_text', 'abschnitt', 'plausibilitaet', 'unbelegt'}
DATE_REJECT = {'KEINE_AUSWAHL', 'IN_ZUKUNFT', 'DATUM_IN_ZUKUNFT', 'DATUM_JAHR_ZWEISTELLIG', 'DATUM_ANDERE_BEDEUTUNG',
               'GEGENPRUEFUNG_UNCERTAIN', 'GEGENPRUEFUNG_CONTRADICTION', 'ROLLE_NICHT_BESTAETIGT',
               'ANTWORT_UNGUELTIG', 'TECHNISCHER_FEHLER'}
VEHICLE_CODES = {'OK', 'NEU', 'FAHRZEUG_NICHT_ERKANNT', 'FAHRZEUG_NICHT_IM_TEXT', 'FAHRZEUG_UNBEKANNT', 'FAHRZEUG_OCR_WIDERSPRUCH', 'FAHRZEUG_MEHRDEUTIG',
                 'FAHRZEUG_NICHT_ZUGEORDNET'}
VEHICLE_ART = {'wortfolge', 'bestandteile', 'feld', 'tabelle'}
KAT_QUELLE = {'ki', 'gedaechtnis_manuell', 'gedaechtnis_automatisch', 'manuell', ''}
STEP_NAMES = set(kbase.STEPS) | {'textebene', 'duplikatpruefung'}
JOURNAL_STATES = {'laufend', 'abgeschlossen', 'abgebrochen', 'manuell_geklaert'}
CORR_TYPES = {'pruefung_abgeschlossen', 'dokument_zurueckgelegt', 'datum', 'datum_bewusst_unbekannt', 'dateiname', 'register', 'manueller_split',
              'einstellungen', 'erneute_analyse_angefordert', 'erneute_analyse_uebernommen',
              # K15
              'archivkorrektur', 'sammelkorrektur', 'ordner_je_aussteller', 'jahresordner', 'explorer_abgleich', 'nachtraegliche_ocr', 'kategorie_neu', 'kategorie_umbenannt',
              'kategorie_aktiv', 'kategorie_zusammengefuehrt', 'kategorie_synonyme', 'regel_widerrufen', 'regel_geaendert', 'regel_ausgeschaltet',
              'regel_eingeschaltet', 'kurzname',
              'kategorievorschlag_offen', 'kategorievorschlag_erledigt',
              'neuanalyse_angefordert', 'neuanalyse_uebernommen', 'neuanalyse_abgelehnt', 'neuanalyse_geprueft',
              'neuanalyse_geprueft_aufgehoben',
              # K22
              'datum_entscheidung_widerrufen', 'dokument_ids', 'wiederherstellung'}
REQ_STATES = {'angefordert', 'ergebnis_bereit', 'uebernommen', 'verworfen', 'quelle_geaendert'}
CORR_STATES = {'vorbereitet', 'laufend', 'abgeschlossen', 'fehlgeschlagen_zurueckgesetzt', 'abgebrochen_zurueckgesetzt', 'rueckgaengig',
               'ruecknahme_laufend', 'ruecknahme_unvollstaendig', 'fehlgeschlagen_rueckstellung_unvollstaendig',
               'abgebrochen_rueckstellung_unvollstaendig'}
LANGS = {'deu', 'eng+deu', 'fra+deu', 'ita+deu', 'deu+eng+fra+ita'}
FIELDS_PROV = {'absender', 'dokumentart', 'betreff'}
PROGRAM_FILES = {'analysis_basics.py', 'archive_routing.py', 'ki_scan.py', 'ki_scan_actions.py', 'ki_scan_archive.py',
                 'ki_scan_base.py', 'ki_scan_benchmark.py', 'ki_scan_bestand.py', 'ki_scan_bestandspruefung.py',
                 'ki_scan_betrieb.py', 'ki_scan_categories.py', 'ki_scan_control.py', 'ki_scan_core.py',
                 'ki_scan_date.py', 'ki_scan_db.py', 'ki_scan_diagnose.py', 'ki_scan_gui.py', 'ki_scan_gui_archive.py',
                 'ki_scan_gui_reanalysis.py', 'ki_scan_ids.py', 'ki_scan_learning.py', 'ki_scan_model.py',
                 'ki_scan_names.py', 'ki_scan_naming.py', 'ki_scan_ocr.py', 'ki_scan_progress.py', 'ki_scan_rollen.py',
                 'ki_scan_rules.py', 'ki_scan_scoring.py', 'ki_scan_temp.py', 'ki_scan_ursache.py'}
NON_BATCH = {'steuerung', 'vergleichstest', 'bewertung'}
NON_BATCH_PREFIX = 'wiederholung-'
BATCH_STATE = {'abgeschlossen', 'abgebrochen', 'moeglicherweise_laufend', 'unterbrochen_oder_unvollstaendig', 'unvollstaendig_protokolliert'}
VERSION_RE = re.compile(r'^KI-Scan V4\.\d+(\.\d+)?$')
ROUTE_RE = re.compile(r'^[a-z][a-z0-9_]{0,40}$')
PROGRAM_RE = re.compile(r'^(ki_scan_[a-z0-9_]{1,40}|archive_v\d+)\.py$')
NUMBER_VERSION_RE = re.compile(r'^\d{1,3}\.\d{1,3}(\.\d{1,4})?$')
PHASE_KEY = re.compile(r'^(9b|27b|anderes|-) (' + '|'.join(sorted(PHASES)) + r'|UNBEKANNT)$')
LINE = re.compile(r'^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2}),\d+ (\w+) (\S+) (.+?) (\{.*\})\s*$')


def enum(value, allowed, fallback='UNBEKANNT'):
    return value if isinstance(value, str) and value in allowed else fallback


def num(value, lo=0, hi=10 ** 9):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if lo <= value <= hi else None


def flag(value):
    return bool(value) if isinstance(value, (bool, int)) else False


def model(value):
    if not value:
        return ''
    return MODELS.get(value, 'anderes') if isinstance(value, str) else 'anderes'


class Routes:
    """F44: Kategorien erscheinen nur als neutrale Kennungen K01, K02 ... (sortiert, stabil)."""

    def __init__(self, keys):
        valid = sorted(k for k in keys if isinstance(k, str))
        self.ids = {k: f'K{i:02d}' for i, k in enumerate(valid, 1)}
        self.keys = set(self.ids.values())

    def __call__(self, value):
        if value in (None, ''):
            return ''
        if not isinstance(value, str):
            return 'UNBEKANNTE_ROUTE'
        return self.ids.get(value, 'UNBEKANNTE_ROUTE')

    def mapping_text(self):
        return '\n'.join(f'{v} = {k}' for k, v in self.ids.items()) + '\n'


# ---------------------------------------------------------------- rekursiver Validator (F38)
def allowed_strings(routes):
    base = (set(MODELS.values()) | {'anderes', 'UNBEKANNTE_ROUTE', REPLACED, 'UNBEKANNT', 'Teil', 'auto'} | STATUS | CODES | FIELD_STATUS
            | VERDICTS | FIELDS_DE | OCR | STEPS | ROUNDS | PRECISION | ROLES | DATE_SOURCE | DATE_STATUS | MATCH | STRATEGIES
            | PHASES | ACTIONS | RESULTS | BATCH_STATE | routes.keys | {SCHEMA, VERSION, 'ANDERES', 'provider', 'text', 'absender', 'dokumentart', 'betreff'}
            | ZWECKE | ESC_ART | OCR_SRC | DATE_CODES | LAYER_CODES | PATHS | DOC_VERDICTS | COUNTER_EVIDENCE | DATE_REJECT
            | VEHICLE_CODES | VEHICLE_ART | KAT_QUELLE | STEP_NAMES | JOURNAL_STATES | CORR_TYPES | LANGS | FIELDS_PROV | PROGRAM_FILES
            | {'status_' + x for x in CORR_STATES} | {'status_UNBEKANNT'} | REQ_STATES
            | {'fast', 'best', 'nicht direkt messbar', 'A', 'B'} | WEGE | SPERREN | GEGENBELEGE | KANDIDATEN_ART | SCHATTEN
            | ENTSCHEID_QUELLE | ENTSCHEID_ERGEBNIS | BEFUND_CODES | {'DatabaseError', 'OperationalError', 'ValueError'}
            | {f'{a}_{b}' for a in ABGLEICH_ARTEN | {'anderes'} for b in ABGLEICH_STATUS | {'anderes'}})
    return base


def validate(obj, allowed, path='', stats=None):
    """Ersetzt jeden nicht erlaubten String; Schluessel muessen bekannt sein (unbekannte werden entfernt)."""
    stats = stats if stats is not None else Counter()
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str) or not (k in ALLOWED_KEYS or k in allowed or PHASE_KEY.match(k)):
                stats['schluessel_entfernt'] += 1
                continue
            out[k] = validate(v, allowed, path + '/' + k, stats)
        return out
    if isinstance(obj, list):
        return [validate(v, allowed, path, stats) for v in obj]
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, float)):
        return obj if abs(obj) < 10 ** 12 else None
    if isinstance(obj, str):
        if (obj in allowed or re.fullmatch(r'Tag -\d+', obj) or VERSION_RE.match(obj) or NUMBER_VERSION_RE.match(obj) or re.fullmatch(r'V480-K\d+-\d{8}', obj)
                or PROGRAM_RE.match(obj) or re.fullmatch(r'Python \d+\.\d+\.\d+', obj) or re.fullmatch(r'(Windows|Linux|Darwin) [\w.-]{1,24}', obj)
                or re.fullmatch(r'\d{1,2}:\d{2}', obj)):
            return obj
        stats['werte_ersetzt'] += 1
        return REPLACED
    stats['werte_ersetzt'] += 1
    return REPLACED


ALLOWED_KEYS = {
    'ocr_strategie', 'ocr_sprachen', 'ocr_modelle', 'prompt_aufbau', 'fahrzeugvarianten', 'feld_eskalation', 'erste_seite_zuerst',
    'kategorie_wiederverwenden', 'abkuerzungen', 'datum_27b_versuche', 'betreff_ziellaenge', 'unbegrenzt',
    'schrittzeiten_s', 'ki_zwecke', 'ki_zwecke_s', 'textebene_rueckfall', 'ki_wiederverwendet', 'ki_ungueltig', 'antwort_token', 'cache_trefferrate', 'eskalation', 'arten',
    'feld_uebernommen', 'feldherkunft', 'ocr', 'leer', 'digital', 'neu_erkannt', 'verbessert', 'unveraendert', 'abweichungen', 'fehler',
    'abweichungen_ocr', 'abweichungen_scanner', 'abweichungen_gleich', 'fast_statt_best', 'datum_grund', 'textebene_gruende',
    'dokumentart_urteil', 'dokumentart_gegenbeleg', 'feld_geaendert', 'datum_kandidaten', 'datum_abgelehnt', 'fahrzeug_code',
    'fahrzeug_beleg_art',
    'ablauf', 'ki_je_zweck', 'aufrufe', 'wiederverwendet', 'ungueltig', 'prompt_token_neu', 'laden_s',
    'sekunden', 'sekunden_pro_seite_mittel', 'sprachen', 'dateinamen', 'betreff_mittel', 'betreff_max', 'dateiname_mittel',
    'ueber_ziel', 'ueber_80', 'ueber_obergrenze', 'woerter_entfernt', 'kurzname', 'rechtsform', 'dateiname_ziellaenge',
    'dateiname_obergrenze', 'rechtsform_entfernen', 'kurznamen_anzahl', 'fahrzeug_im_dateinamen', 'basismodell', 'vollstaendig', 'gekuerzt', 'pfadbedingt', 'duplikate', 'analysezeit_gemessen_s', 'eskalation_art', 'kategorie_quelle',
    'verarbeitungsstand', 'eingang_wartend', 'stapeljournale', 'korrekturen', 'ergaenzungen_offen', 'bewusst_unbekannt',
    'aktueller_pruefbestand', 'weitere_programmdateien', 'datensaetze_ungueltig', 'archivort_gestoert',
    'wiederaufnahmen', 'kennzahlen',
    'dokumente_mit_ki', 'steuerungsereignisse', 'ki_aufrufe_pro_dokument', 'sekunden_pro_dokument', 'quellen_ocr',
    'schema', 'version', 'build', 'erstellt', 'zeitraum_tage', 'hinweis_schutz', 'umgebung', 'python', 'system', 'cpu_logisch', 'programmdateien',
    'einstellungen', 'modell_strategie', 'cpu_threads', 'leere_seiten_entfernen', 'kategorien', 'ebenen', 'entity_art',
    'alias_anzahl', 'quellen', 'tagesprotokolle_gelesen', 'tagesprotokolle_unlesbar', 'zeilen_unlesbar', 'pruefdateien_gelesen',
    'pruefdateien_unlesbar', 'pruefdateien_unvollstaendig', 'einstellungen_gefunden', 'kategorien_gefunden', 'ollama_protokolle_gelesen',
    'fehlende_quellen', 'ollama', 'volle_neuverarbeitung_meldungen', 'checkpoint_erstellt', 'checkpoint_wiederverwendet', 'speicherfehler',
    'versionen', 'uebersicht', 'stapel_anzahl', 'stapel_status', 'dokumente', 'ergebnisse', 'historische_pruefungen', 'aktuelle_pruefdateien',
    'grundcodes', 'identitaet_codes', 'stapel', 'nr', 'tag', 'status', 'strategie', 'seiten', 'teile', 'trennblattseiten', 'leerseiten_entfernt',
    'dauer_s', 'teil', 'ergebnis', 'datum_status', 'datumsquelle', 'modell', 'hindernis', 'analysezeit_naeherung_s', 'ki', 'aufrufe',
    'prompt_token_neu', 'prompt_s', 'antwort_s', 'laden_s', 'ki_summe_s', 'laengster_aufruf_s', 'modell_geladen', 'token_pro_s',
    'schaetzung_anteil_neu_verarbeitet_prozent', 'modellwechsel', 'phasen', 'ereignisse', 'warnungen', 'pruefdokumente', 'dokument',
    'grund_code', 'felder_status', 'absender', 'dokumentart', 'betreff', 'datum', 'kategorie', 'dokumentart_abgleich',
    'absender_original_abweichend', 'genauigkeit', 'rolle', 'quelle', 'route', 'fahrzeug_angegeben', 'kategorie_modell',
    'freigabe_hindernis', 'code', 'details', 'runde', 'vorschlaege', 'abschnitt', 'gegenpruefung', 'urteil', 'widerspruechliche_vorschlaege',
    'identitaet', 'codes', 'versuche', 'teilergebnisse', 'normale_ocr_felder', 'zweite_ocr_felder', 'abweichende_felder',
    'absender_konflikt', 'aehnliche_bekannte', 'ocr_hinweis_vorhanden', 'fehler_vorhanden', 'pruefprotokoll', 'schritt', 'ocr', 'fokussiert',
    'selbstkorrektur', 'beanstandet', 'nicht_bestaetigt', 'felder', 'beleg_vorhanden', 'beleg_nicht_im_text', 'anzahl_gegenbelege',
    'anzahl_aussteller_kandidaten', 'anzahl_dokumentart_kandidaten', 'ungueltige_antwort', 'feld', 'anzahl', 'zusatz_namensabgleich',
    'validator', 'schluessel_entfernt', 'werte_ersetzt', 'Aussteller', 'Dokumentart/Betreff', 'abgelegt', 'benannt_pruefung', 'pruefung',
    'abgeschlossen', 'abgebrochen', 'moeglicherweise_laufend', 'unterbrochen_oder_unvollstaendig', 'unvollstaendig_protokolliert', '9b', '27b',
    'anderes', 'stunde',
    # K15
    'kategorie_entscheidungen', 'regel', 'hinweis', 'ohne_ki', 'schatten', 'sperren', 'gegenbelege', 'kandidaten_art', 'kandidaten_max',
    'prioritaet', 'p1', 'p2', 'p3', 'p4', 'ki_aufrufe', 'neuanalyse_konfliktfelder', 'neuanalyse_laufzeit', 'summe_s', 'max_s',
    'fahrzeug', 'explorer_abgleich', 'lernen', 'regeln_aktiv', 'regeln_inaktiv',
    'beobachtungen_manuell', 'beobachtungen_automatisch', 'altbestand_ungeklaert', 'benutzerkategorien', 'aktiv', 'inaktiv',
    'zusammengefuehrt', 'erneute_analyse', 'installation_unterbrochen', 'regeln_direkt', 'unterkategorien_automatisch',
    'ki_kandidaten_max', 'abgleich_aktiv', 'abgleich_intervall', 'freigegebene_hauptkategorien_anzahl',
    # K16
    'datenbank', 'neuanalyse', 'vorhanden', 'fts5', 'integritaet_ok', 'dokumente_indexiert', 'geprueft_markiert', 'konsistenz_codes', 'moeglich_manuell_offen',
    'sicherung_alter_tage', 'index_alter_tage', 'konsistenz_alter_tage', 'wiederhergestellt', 'sicherungen_anzahl', 'fehler',
    'angefordert', 'pausiert', 'ergebnis_bereit', 'uebernommen', 'verworfen', 'geprueft', 'quelle_geaendert'}


# ---------------------------------------------------------------- Quellen
def day_label(date_str, today):
    try:
        return f'Tag -{(today - dt.date.fromisoformat(date_str)).days}'
    except ValueError:
        return 'Tag -0'


def read_logs(root, since, src):
    events = []
    folder = root / '04_Protokolle'
    if not folder.is_dir():
        src['fehlende_quellen'].append('Tagesprotokolle')
        return events
    for log in sorted(folder.glob('????-??-??.log')):
        try:
            day = dt.date.fromisoformat(log.stem)
        except ValueError:
            continue
        if day < since:
            continue
        try:
            lines = log.read_text(encoding='utf-8-sig', errors='strict').splitlines()
        except (OSError, UnicodeDecodeError):
            src['tagesprotokolle_unlesbar'] += 1
            continue
        src['tagesprotokolle_gelesen'] += 1
        for raw in lines:
            m = LINE.match(raw)
            if not m:
                if raw.strip() and not re.match(r'^\d{4}-\d{2}-\d{2} [\d:,]+ \w+ \[', raw):
                    src['zeilen_unlesbar'] += 1
                continue
            date, hh, mm, ss, level, token, action, payload = m.groups()
            try:
                fields = json.loads(payload)
            except ValueError:
                src['zeilen_unlesbar'] += 1
                continue
            if not isinstance(fields, dict):
                continue
            seconds = (dt.date.fromisoformat(date) - since).days * 86400 + int(hh) * 3600 + int(mm) * 60 + int(ss)
            events.append({'date': date, 't': seconds, 'level': level, 'token': token, 'action': action.strip(), 'f': fields})
    if src['tagesprotokolle_gelesen'] == 0:
        src['fehlende_quellen'].append('Tagesprotokolle im Zeitraum')
    return events


def read_sidecars(root, since, src):
    out = []
    folder = root / '02_Pruefen'
    if not folder.is_dir():
        src['fehlende_quellen'].append('Pruefordner')
        return out
    for p in sorted(list(folder.glob('*.v47*.json')) + list(folder.glob('*.v48*.json'))):
        try:
            if since is not None and dt.date.fromtimestamp(p.stat().st_mtime) < since:
                continue
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeDecodeError):
            src['pruefdateien_unlesbar'] += 1
            continue
        if not isinstance(data, dict) or not isinstance(data.get('felder'), dict):
            src['pruefdateien_unvollstaendig'] += 1
            continue
        src['pruefdateien_gelesen'] += 1
        out.append((p, data))
    return out


def read_config(root, src):
    prog = root / 'Programm'
    settings, routes, aliases = {}, [], 0
    try:
        settings = json.loads((prog / 'ki_scan_v480_einstellungen.json').read_text(encoding='utf-8-sig'))
        src['einstellungen_gefunden'] = True
    except (OSError, ValueError):
        src['fehlende_quellen'].append('Einstellungen')
    try:
        cfg = json.loads((prog / 'kategorien.json').read_text(encoding='utf-8-sig'))
        routes = cfg.get('routes', {})
        aliases = sum(len(m) for m in cfg.get('aliases', {}).values() if isinstance(m, dict)) + len(cfg.get('shared_auto_aliases', {}) or {})
        src['kategorien_gefunden'] = True
    except (OSError, ValueError, AttributeError):
        src['fehlende_quellen'].append('kategorien.json')
    return settings if isinstance(settings, dict) else {}, routes if isinstance(routes, dict) else {}, aliases


# ---------------------------------------------------------------- explizit neu aufbauen
def build_trace(entry):
    t = {'schritt': enum(entry.get('schritt'), STEPS), 'modell': model(entry.get('modell')), 'seiten': num(entry.get('seiten'), 0, 10000),
         'ocr': enum(entry.get('ocr'), OCR), 'fokussiert': flag(entry.get('fokussiert')), 'selbstkorrektur': flag(entry.get('selbstkorrektur'))}
    if isinstance(entry.get('abschnitt'), str) and re.fullmatch(r'\d{1,3}/\d{1,3}', entry['abschnitt']):
        t['abschnitt'] = int(entry['abschnitt'].split('/')[0])
    if 'code' in entry:
        t['code'] = enum(entry.get('code'), CODES)
    if isinstance(entry.get('felder'), dict):
        t['felder'] = {f: {'urteil': enum((v or {}).get('urteil'), VERDICTS), 'beleg_vorhanden': bool((v or {}).get('beleg')),
                           'beleg_nicht_im_text': flag((v or {}).get('beleg_nicht_im_text'))}
                       for f, v in entry['felder'].items() if f in FIELDS_DE and isinstance(v, dict)}
    if 'fehler' in entry:
        t['ungueltige_antwort'] = True
    for k in ('beanstandet', 'nicht_bestaetigt'):
        if isinstance(entry.get(k), list):
            t[k] = len(entry[k])
    for src_key, dst_key in (('widerlegt_durch', 'anzahl_gegenbelege'), ('aussteller', 'anzahl_aussteller_kandidaten'),
                             ('dokumentarten', 'anzahl_dokumentart_kandidaten')):
        if isinstance(entry.get(src_key), list):
            t[dst_key] = len(entry[src_key])
    return t


def build_category_details(details, route):
    out = []
    for rnd in details if isinstance(details, list) else []:
        if not isinstance(rnd, dict):
            continue
        r = {'runde': enum(rnd.get('runde'), ROUNDS), 'vorschlaege': [], 'gegenpruefung': [],
             'widerspruechliche_vorschlaege': rnd.get('hinweis') == 'widerspruechliche Vorschlaege'}
        for v in rnd.get('vorschlaege', []) if isinstance(rnd.get('vorschlaege'), list) else []:
            if isinstance(v, dict):
                r['vorschlaege'].append({'abschnitt': num(v.get('abschnitt'), 0, 1000), 'route': route(v.get('vorschlag')),
                                         'ergebnis': enum(v.get('ergebnis', 'OK'), CODES), 'fahrzeug_angegeben': bool(v.get('fahrzeug'))})
        for g in rnd.get('gegenpruefung', []) if isinstance(rnd.get('gegenpruefung'), list) else []:
            if isinstance(g, dict):
                r['gegenpruefung'].append({'abschnitt': num(g.get('abschnitt'), 0, 1000), 'urteil': enum(g.get('urteil'), VERDICTS)})
        out.append(r)
    return out


def build_review(sc, number, route):
    f = sc.get('felder') or {}

    def fs(name):
        v = f.get(name)
        return enum(v.get('status'), FIELD_STATUS, 'offen') if isinstance(v, dict) else 'offen'
    a, d, k = f.get('absender') or {}, f.get('datum') or {}, f.get('kategorie') or {}
    doc = {'dokument': number, 'status': enum(sc.get('status'), STATUS), 'grund_code': enum(sc.get('grund_code'), CODES),
           'felder_status': {n: fs(n) for n in ('absender', 'dokumentart', 'betreff', 'datum', 'kategorie')},
           'dokumentart_abgleich': enum((f.get('dokumentart') or {}).get('abgleich', '') if isinstance(f.get('dokumentart'), dict) else '', MATCH),
           'absender_original_abweichend': isinstance(a, dict) and a.get('original', '') != a.get('wert', ''),
           'datum': {'genauigkeit': enum(d.get('genauigkeit'), PRECISION) if isinstance(d, dict) else 'UNBEKANNT',
                     'rolle': enum(d.get('rolle', ''), ROLES | {''}) if isinstance(d, dict) else 'UNBEKANNT',
                     'quelle': enum(d.get('quelle', ''), DATE_SOURCE) if isinstance(d, dict) else 'UNBEKANNT'},
           'kategorie': {'route': route(k.get('route')) if isinstance(k, dict) else '', 'fahrzeug_angegeben': isinstance(k, dict) and bool(k.get('entity'))},
           'modell': model(sc.get('model')), 'kategorie_modell': model(sc.get('category_model')),
           'ocr_hinweis_vorhanden': bool(sc.get('ocr_hinweis')), 'fehler_vorhanden': bool(sc.get('fehler'))}
    h = sc.get('freigabe_hindernis')
    if isinstance(h, dict):
        doc['freigabe_hindernis'] = {'code': enum(h.get('code'), CODES), 'details': build_category_details(h.get('details'), route)}
    i = sc.get('identitaet')
    if isinstance(i, dict):
        doc['identitaet'] = {'code': enum(i.get('code'), CODES), 'versuche': num(i.get('versuche'), 0, 1000),
                             'codes': [enum(c, CODES) for c in i.get('codes', [])][:50] if isinstance(i.get('codes'), list) else []}
    t = sc.get('teilergebnisse')
    if isinstance(t, dict):
        n = t.get('normale_ocr') if isinstance(t.get('normale_ocr'), dict) else {}
        z = t.get('zweite_ocr') if isinstance(t.get('zweite_ocr'), dict) else {}
        known = ('absender', 'dokumentart', 'betreff')
        doc['teilergebnisse'] = {'normale_ocr_felder': [x for x in known if x in n], 'zweite_ocr_felder': [x for x in known if x in z],
                                 'abweichende_felder': [x for x in known if x in n and x in z and n[x] != z[x]]}
    c = sc.get('absender_konflikt')
    if isinstance(c, dict):
        doc['absender_konflikt'] = {'aehnliche_bekannte': len(c.get('aehnlich_wie') or [])}
    trace = sc.get('pruefprotokoll')
    doc['pruefprotokoll'] = [build_trace(e) for e in trace if isinstance(e, dict)][:200] if isinstance(trace, list) else []
    return doc


def new_metrics():
    return {'schritt': Counter(), 'zweck': defaultdict(Counter), 'zweck_s': defaultdict(Counter), 'zweck_detail': {}, 'wieder': 0, 'ungueltig': 0, 'antwort_token': Counter(),
            'esc_art': Counter(), 'esc_codes': Counter(), 'uebernommen': 0, 'herkunft': defaultdict(Counter), 'ocr': Counter(),
            'ocr_langs': Counter(), 'ocr_modell': '', 'ocr_seiten_s': [], 'namen': [], 'duplikate': 0, 'wiederaufnahmen': 0,
            'datensaetze_ungueltig': 0, 'entscheid': {}, 'ocr_ungueltig': 0}


def collect_metrics(m, action, f):
    if action == 'Schrittzeiten':
        for k, v in f.items():
            if k in STEP_NAMES and num(v, 0, 10 ** 7) is not None:
                m['schritt'][k] += v
    elif action == 'KI-Aufruf':
        mod = model(f.get('modell'))
        z = enum(f.get('zweck', 'sonstiges'), ZWECKE, 'sonstiges')
        d = m['zweck_detail'].setdefault(mod or '-', {}).setdefault(z, {'aufrufe': 0, 'wiederverwendet': 0, 'ungueltig': 0, 'sekunden': 0.0,
                                                                         'prompt_token_neu': 0, 'antwort_token': 0, 'laden_s': 0.0})
        if f.get('wiederverwendet') is True:
            m['wieder'] += 1
            d['wiederverwendet'] += 1
        else:
            m['zweck'][mod][z] += 1
            m['zweck_s'][mod][z] += num(f.get('gesamt_s'), 0, 10 ** 6) or 0
            m['antwort_token'][mod] += num(f.get('antwort_token'), 0, 10 ** 7) or 0
            d['aufrufe'] += 1  # K5-05: je Modell und Zweck
            d['sekunden'] = round(d['sekunden'] + (num(f.get('gesamt_s'), 0, 10 ** 6) or 0), 2)
            d['prompt_token_neu'] += num(f.get('prompt_token_neu'), 0, 10 ** 8) or 0
            d['antwort_token'] += num(f.get('antwort_token'), 0, 10 ** 7) or 0
            d['laden_s'] = round(d['laden_s'] + (num(f.get('laden_s'), 0, 10 ** 6) or 0), 2)
        m['ungueltig'] += f.get('ungueltig') is True
        d['ungueltig'] += f.get('ungueltig') is True
    elif action == 'Eskalation':
        m['esc_art'][enum(f.get('art'), ESC_ART)] += 1
        for c in f.get('codes') if isinstance(f.get('codes'), list) else []:
            m['esc_codes'][enum(c, CODES)] += 1
        m['uebernommen'] += bool(isinstance(f.get('uebernommen'), list) and f['uebernommen'])
    elif action in ('Part finished', 'Part indexed review'):
        h = f.get('herkunft') if isinstance(f.get('herkunft'), dict) else {}
        for field, v in h.items():
            if field in FIELDS_PROV and isinstance(v, dict):
                m['herkunft'][field][model(v.get('bestaetigt')) or 'anderes'] += 1
        if num(f.get('betreff_laenge'), 1, 1000):
            m['namen'].append((f['betreff_laenge'], num(f.get('dateiname_laenge'), 0, 1000) or 0, f.get('gekuerzt') is True,
                               f.get('pfadbedingt') is True, f.get('ueber_obergrenze') is True,
                               num(f.get('woerter_entfernt'), 0, 100) or 0,
                               enum(f.get('absender_art') or '', {'kurzname', 'rechtsform', 'voll', ''}, '')))
    elif action == 'OCR-Dokument':
        for k in ('seiten', 'leer', 'digital', 'neu_erkannt', 'verbessert', 'unveraendert', 'abweichungen', 'fehler', 'textebene_rueckfall',
                  'abweichungen_ocr', 'abweichungen_scanner', 'abweichungen_gleich'):
            m['ocr'][k] += num(f.get(k), 0, 10 ** 6) or 0
        m['ocr']['sekunden'] += num(f.get('sekunden'), 0, 10 ** 7) or 0
        for lang in f.get('sprachen') if isinstance(f.get('sprachen'), list) else []:
            m['ocr_langs'][enum(lang, LANGS, 'anderes')] += 1
        for src in f.get('quellen') if isinstance(f.get('quellen'), list) else []:
            m['ocr']['quelle_' + enum(src, OCR_SRC, 'anderes')] += 1
        m['ocr_seiten_s'] += [x for x in (f.get('seiten_sekunden') or []) if num(x, 0, 10 ** 5) is not None and x > 0] \
            if isinstance(f.get('seiten_sekunden'), list) else []
        m['ocr_modell'] = enum(f.get('modell'), {'fast', 'best', 'fast_statt_best'}, '')
        m['ocr_ungueltig'] += num(f.get('ungueltig'), 0, 10 ** 5) or 0
        for code in f.get('textebene_gruende') if isinstance(f.get('textebene_gruende'), list) else []:
            m['ocr']['ebene_' + enum(code, LAYER_CODES, 'TEXTEBENE_ANDERER')] += 1  # K5-04: Grundcode je Rueckfall
    elif action == 'Analysis' and f.get('phase') == 'category_decision':
        w = enum(f.get('weg'), WEGE, 'anderes')
        d = m['entscheid'].setdefault(w, {'anzahl': 0, 'ki_aufrufe': 0, 'sekunden': 0.0, 'ohne_ki': 0, 'schatten': Counter(),
                                         'sperren': Counter(), 'gegenbelege': Counter(), 'kandidaten_art': Counter(),
                                         'kandidaten_max': 0, 'ergebnis': Counter(), 'quelle': Counter(), 'prioritaet': Counter()})
        d['anzahl'] += 1
        calls = num(f.get('ki_aufrufe'), 0, 1000) or 0
        d['ki_aufrufe'] += calls
        d['ohne_ki'] += calls == 0
        d['sekunden'] = round(d['sekunden'] + (num(f.get('sekunden'), 0, 10 ** 6) or 0), 2)
        d['kandidaten_max'] = max(d['kandidaten_max'], num(f.get('kandidaten'), 0, 10000) or 0)
        for key, val, allowed in (('schatten', f.get('schatten'), SCHATTEN), ('sperren', f.get('sperre'), SPERREN),
                                  ('gegenbelege', f.get('gegenbeleg'), GEGENBELEGE), ('kandidaten_art', f.get('kandidaten_art'), KANDIDATEN_ART),
                                  ('ergebnis', f.get('ergebnis'), ENTSCHEID_ERGEBNIS), ('quelle', f.get('quelle'), ENTSCHEID_QUELLE)):
            if val:
                d[key][enum(val, allowed, 'anderes')] += 1
        if num(f.get('prioritaet'), 1, 4):
            d['prioritaet']['p' + str(f['prioritaet'])] += 1
    elif action == 'Part duplicate':
        m['duplikate'] += 1
    elif action == 'Wiederaufnahme':
        m['wiederaufnahmen'] += 1


def finish_metrics(m):
    names = m['namen']
    ocr = dict(m['ocr'])
    out = {'schrittzeiten_s': {k: round(v, 1) for k, v in m['schritt'].items()},
           'ki_zwecke': {k: dict(v) for k, v in m['zweck'].items()},
           'ki_zwecke_s': {k: {z: round(x, 1) for z, x in v.items()} for k, v in m['zweck_s'].items()}, 'ki_wiederverwendet': m['wieder'], 'ki_ungueltig': m['ungueltig'],
           'ki_je_zweck': m['zweck_detail'],
           'antwort_token': dict(m['antwort_token']),
           'eskalation': {'arten': dict(m['esc_art']), 'codes': dict(m['esc_codes']), 'feld_uebernommen': m['uebernommen']},
           'feldherkunft': {k: dict(v) for k, v in m['herkunft'].items()},
           'ocr': {**{k: ocr.get(k, 0) for k in ('seiten', 'leer', 'digital', 'neu_erkannt', 'verbessert', 'unveraendert', 'abweichungen', 'fehler',
                                                 'textebene_rueckfall', 'abweichungen_ocr', 'abweichungen_scanner', 'abweichungen_gleich')},
                   'sekunden': round(ocr.get('sekunden', 0), 1),
                   'sekunden_pro_seite_mittel': round(sum(m['ocr_seiten_s']) / len(m['ocr_seiten_s']), 2) if m['ocr_seiten_s'] else None,
                   'quellen_ocr': {k[7:]: v for k, v in ocr.items() if k.startswith('quelle_')},
                   'textebene_gruende': {k[6:]: v for k, v in ocr.items() if k.startswith('ebene_')},
                   'sprachen': dict(m['ocr_langs']), 'modell': m['ocr_modell']},
           'dateinamen': {'anzahl': len(names), 'betreff_mittel': round(sum(n[0] for n in names) / len(names), 1) if names else None,
                          'betreff_max': max((n[0] for n in names), default=None),
                          'dateiname_mittel': round(sum(n[1] for n in names) / len(names), 1) if names else None,
                          # K11: Ziel/Obergrenze gelten fuer den ganzen Dateinamen (Standard 60/80)
                          'ueber_ziel': sum(n[1] > 60 for n in names), 'ueber_80': sum(n[1] > 80 for n in names),
                          'ueber_obergrenze': sum(len(n) > 4 and n[4] for n in names),
                          'woerter_entfernt': sum(n[5] if len(n) > 5 else 0 for n in names),
                          'kurzname': sum(len(n) > 6 and n[6] == 'kurzname' for n in names),
                          'rechtsform': sum(len(n) > 6 and n[6] == 'rechtsform' for n in names),
                          'gekuerzt': sum(n[2] for n in names),
                          'pfadbedingt': sum(n[3] for n in names), 'duplikate': m['duplikate']},
           'wiederaufnahmen': m['wiederaufnahmen'], 'datensaetze_ungueltig': m['datensaetze_ungueltig'],
           'kategorie_entscheidungen': {w: {k: (dict(v) if isinstance(v, Counter) else v) for k, v in d.items()}
                                        for w, d in m['entscheid'].items()}}
    out['ocr']['ungueltig'] = m['ocr_ungueltig']
    return out


def processing_state(root, src):
    """AP8.08/F46: aktueller Arbeitsstand unabhaengig vom gewaehlten Zeitraum."""
    prog = root / 'Programm'
    journals = Counter()
    for p in (prog / 'Stapel').glob('*.json') if (prog / 'Stapel').is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            journals[enum(d.get('status') if isinstance(d, dict) else None, JOURNAL_STATES)] += 1
        except (OSError, ValueError):
            src['datensaetze_ungueltig'] += 1
    corrections = Counter()
    folder = prog / kbase.JOURNAL_FILE
    for p in folder.glob('*.json') if folder.is_dir() else []:
        try:
            e = json.loads(p.read_text(encoding='utf-8'))
            corrections[enum(e.get('art') if isinstance(e, dict) else None, CORR_TYPES)] += 1
            corrections['status_' + enum(e.get('status') if isinstance(e, dict) else None, CORR_STATES)] += 1
        except (OSError, ValueError):
            src['datensaetze_ungueltig'] += 1
    requests = Counter()
    for p in (prog / 'Wiederholungen').glob('*.json') if (prog / 'Wiederholungen').is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            requests[enum(d.get('status') if isinstance(d, dict) else None, REQ_STATES)] += 1
        except (OSError, ValueError):
            src['datensaetze_ungueltig'] += 1
    sup = {}
    try:
        sup = json.loads((prog / kbase.SUPPLEMENT_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    sup = sup if isinstance(sup, dict) else {}
    entries = sup.get('eintraege') if isinstance(sup.get('eintraege'), dict) else {}
    current = Counter()
    for p, sc in read_sidecars(root, None, Counter(fehlende_quellen=[])):
        current[enum(sc.get('grund_code'), CODES)] += 1
    inbox = root / '00_Eingang'
    # K15/K16: Explorer-Abgleich, Lernzustand, Datenbank und Neuanalyse - nur Codes und Zahlen, keine Namen
    queue_items, learn_data, db = _db_state(root)
    queue = Counter()
    for v in queue_items:
        if isinstance(v, dict):
            queue[enum(v.get('art'), ABGLEICH_ARTEN, 'anderes') + ':' + enum(v.get('status'), ABGLEICH_STATUS, 'anderes')] += 1
    learn = {'regeln_aktiv': 0, 'regeln_inaktiv': 0, 'beobachtungen_manuell': 0, 'beobachtungen_automatisch': 0, 'altbestand_ungeklaert': 0}
    lr = learn_data or {}
    for r in (lr.get('regeln') or {}).values():
        if isinstance(r, dict):
            learn['regeln_aktiv' if r.get('aktiv') else 'regeln_inaktiv'] += 1
    for obs in (lr.get('beobachtungen') or {}).values():
        for v in (obs.values() if isinstance(obs, dict) else []):
            if isinstance(v, dict):
                learn['beobachtungen_manuell' if v.get('quelle') == 'manuell' else 'beobachtungen_automatisch'] += 1
    learn['altbestand_ungeklaert'] = sum(1 for v in (lr.get('altbestand') or {}).values() if isinstance(v, dict) and v.get('ungeklaert'))
    neu, konfliktfelder, dauer = Counter(), Counter(), []
    for p in (prog / 'Wiederholungen').glob('*.json') if (prog / 'Wiederholungen').is_dir() else []:
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(d, dict) and d.get('art') == 'neuanalyse':
                neu[enum(d.get('status'), NEU_STATES, 'anderes')] += 1
                if isinstance(d.get('dauer_s'), (int, float)):
                    dauer.append(int(d['dauer_s']))
                for k in (d.get('neu') or {}).get('konflikte') or []:
                    konfliktfelder[enum(k.get('feld') if isinstance(k, dict) else None,
                                        {'absender', 'betreff', 'datum', 'fahrzeug'}, 'anderes')] += 1
                if d.get('status') == 'ergebnis_bereit' and d.get('manuell_unklar'):
                    neu['moeglich_manuell_offen'] += 1      # K17: nur Anzahl, keine Inhalte
        except (OSError, ValueError):
            pass
    user_routes = {'aktiv': 0, 'inaktiv': 0, 'zusammengefuehrt': 0}
    try:
        ur = json.loads((prog / 'kategorien_benutzer_v480.json').read_text(encoding='utf-8'))
        for r in (ur.get('routen') or {}).values():
            if isinstance(r, dict):
                user_routes['zusammengefuehrt' if r.get('ersetzt_durch') else ('inaktiv' if r.get('aktiv') is False else 'aktiv')] += 1
    except (OSError, ValueError, AttributeError):
        pass
    return {'explorer_abgleich': {k.replace(':', '_'): v for k, v in queue.items()}, 'lernen': learn, 'datenbank': db,
            'neuanalyse': dict(neu), 'neuanalyse_konfliktfelder': dict(konfliktfelder),
            'neuanalyse_laufzeit': {'anzahl': len(dauer), 'summe_s': sum(dauer), 'max_s': max(dauer, default=0)},
            'benutzerkategorien': user_routes,'eingang_wartend': sum(1 for p in inbox.glob('*.pdf')) if inbox.is_dir() else 0,
            'stapeljournale': dict(journals), 'korrekturen': dict(corrections), 'erneute_analyse': dict(requests),
            'installation_unterbrochen': (prog / 'installation.state.json').exists(),
            'ergaenzungen_offen': sum(1 for v in entries.values() if isinstance(v, dict) and v.get('status') == 'offen'),
            'bewusst_unbekannt': len(sup.get('bewusst_unbekannt') or {}) if isinstance(sup.get('bewusst_unbekannt'), dict) else 0,
            'aktueller_pruefbestand': {'anzahl': sum(current.values()), 'grundcodes': dict(current)}}


NEU_STATES = {'angefordert', 'pausiert', 'ergebnis_bereit', 'uebernommen', 'verworfen', 'geprueft', 'quelle_geaendert'}
BEFUND_CODES = {'OHNE_ID', 'DOPPELTE_ID', 'NICHT_LESBAR', 'NICHT_ZUORDENBAR', 'PFAD_ABWEICHEND', 'ROUTE_FEHLT', 'ROUTE_INAKTIV',
                'KATEGORIE_UNBESTAETIGT', 'ORDNER_AUSSTELLER_ABWEICHEND',
                'ORDNER_SIGNIERT', 'AUSSTELLER_FEHLT', 'DOKUMENTART_FEHLT', 'BETREFF_FEHLT',
                'DATUM_FEHLT', 'DATUM_NAME_ABWEICHEND', 'NAME_XMP_ABWEICHEND', 'NAME_REGELN_ABWEICHEND', 'ALTE_VERSION',
                'OCR_TEXT_FEHLT', 'MANUELL_UNKLAR'}


def _db_state(root):
    """K16: Datenbank nur lesend oeffnen (nie anlegen). Rueckgabe (Pruefliste, Lernzustand, Zustandszahlen).
    Ohne Datenbank: Rueckfall auf die JSON-Register von K15."""
    import sqlite3
    prog = root / 'Programm'
    f = prog / 'ki_scan_v480.sqlite'
    db = {'vorhanden': f.exists()}
    if not f.exists():
        try:
            q = json.loads((prog / 'abgleich_offen_v480.json').read_text(encoding='utf-8'))
            queue = list((q.get('eintraege') or {}).values())
        except (OSError, ValueError, AttributeError):
            queue = []
        try:
            lr = json.loads((prog / 'ablageregeln_v480.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            lr = {}
        return queue, lr if isinstance(lr, dict) else {}, db
    queue, lr = [], {'regeln': {}, 'beobachtungen': {}, 'altbestand': {}}
    try:
        con = sqlite3.connect(f'file:{f.as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            meta = dict(con.execute('SELECT schluessel, wert FROM meta').fetchall())
            db['schema'] = num(con.execute('PRAGMA user_version').fetchone()[0], 0, 1000)
            db['fts5'] = meta.get('fts5') == '1'
            db['integritaet_ok'] = [r[0] for r in con.execute('PRAGMA quick_check')] == ['ok']
            db['dokumente_indexiert'] = con.execute('SELECT count(*) FROM dokumente').fetchone()[0]
            db['geprueft_markiert'] = con.execute("SELECT count(*) FROM kv WHERE bereich='geprueft'").fetchone()[0]
            db['konsistenz_codes'] = {enum(c, BEFUND_CODES, 'anderes'): n for c, n in
                             con.execute('SELECT code, count(*) FROM befunde GROUP BY code')}
            for key, name in (('letzte_sicherung', 'sicherung_alter_tage'), ('index_zeit', 'index_alter_tage'),
                              ('konsistenz_zeit', 'konsistenz_alter_tage')):
                try:
                    db[name] = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(meta[key])).days
                except (KeyError, ValueError, TypeError):
                    db[name] = None
            db['wiederhergestellt'] = bool(meta.get('wiederhergestellt'))
            queue = [json.loads(r[0]) for r in con.execute('SELECT info FROM abgleich')]
            for b, k, v in con.execute("SELECT bereich, schluessel, wert FROM kv WHERE bereich IN ('regeln','beobachtungen','altbestand')"):
                v = json.loads(v)
                if b == 'beobachtungen' and '\x1f' in k:
                    k, doc = k.split('\x1f', 1)
                    lr['beobachtungen'].setdefault(k, {})[doc] = v
                else:
                    lr[b][k] = v
        finally:
            con.close()
    except (sqlite3.DatabaseError, ValueError) as exc:
        db['fehler'] = enum(type(exc).__name__, {'DatabaseError', 'OperationalError', 'ValueError'}, 'anderes')
    bdir = root / 'Sicherungen' / 'Datenbank'
    db['sicherungen_anzahl'] = len(list(bdir.glob('ki_scan_v480-*.sqlite'))) if bdir.is_dir() else 0
    return queue, lr, db


def build_batches(events, today, since, route):
    groups, order = defaultdict(list), []
    for e in events:
        if e['token'] in NON_BATCH or e['token'].startswith(NON_BATCH_PREFIX):
            continue  # Steuerungs- und Testereignisse sind keine Stapel (F59)
        if e['token'] not in groups:
            order.append(e['token'])
        groups[e['token']].append(e)
    now_s = (today - since).days * 86400 + dt.datetime.now().hour * 3600 + dt.datetime.now().minute * 60
    out = []
    for nr, tok in enumerate(order, 1):
        evs = sorted(groups[tok], key=lambda x: x['t'])
        actions = Counter(e['action'] if e['action'] in ACTIONS else 'ANDERES' for e in evs)
        b = {'nr': nr, 'tag': day_label(evs[0]['date'], today), 'strategie': '', 'version': '', 'seiten': None, 'teile': None,
             'trennblattseiten': None, 'leerseiten_entfernt': None, 'dauer_s': None, 'ergebnisse': [], 'ki': {}, 'phasen': {},
             'warnungen': {}, 'ereignisse': {k: v for k, v in actions.items() if k in ACTIONS}}
        parts, part_time, ki = {}, Counter(), []
        last_t = evs[0]['t']
        current = None
        m = new_metrics()
        for e in evs:
          try:
            f = e['f']
            collect_metrics(m, e['action'], f)
            # Naeherung: Zeit seit dem vorherigen Ereignis gehoert zum zuletzt genannten Teil
            if current is not None:
                part_time[current] += e['t'] - last_t
            if num(f.get('part'), 0, 100000) is not None and e['action'] in ('Analysis', 'Part finished', 'Part indexed review', 'Part review'):
                current = f['part'] if e['action'] == 'Analysis' else None
            if e['action'] == 'Original secured':
                b['strategie'] = enum(f.get('strategy'), STRATEGIES, '')
                b['version'] = f.get('version') if isinstance(f.get('version'), str) and VERSION_RE.match(f['version']) else ''
            elif e['action'] == 'Split':
                b['seiten'], b['teile'] = num(f.get('pages'), 0, 100000), num(f.get('parts'), 0, 100000)
                b['trennblattseiten'] = len(f['separator_pages']) if isinstance(f.get('separator_pages'), list) else None
                b['leerseiten_entfernt'] = len(f['blank_pages_removed']) if isinstance(f.get('blank_pages_removed'), list) else None
            elif e['action'] == 'Analysis':
                key = f"{model(f.get('model')) or '-'} {enum(f.get('phase'), PHASES)}"
                b['phasen'][key] = b['phasen'].get(key, 0) + 1
            elif e['action'] == 'KI-Aufruf':
                ki.append(f)
            elif e['action'] in ('Part finished', 'Part indexed review', 'Part review'):
                p = num(f.get('part'), 0, 100000)
                parts[p] = {'teil': p, 'ergebnis': {'Part finished': 'abgelegt', 'Part indexed review': 'benannt_pruefung', 'Part review': 'pruefung'}[e['action']],
                            'status': enum(f.get('status'), STATUS, '') if 'status' in f else '',
                            'datum_status': enum(f.get('date_status'), DATE_STATUS, '') if 'date_status' in f else '',
                            'datumsquelle': enum(f.get('date_source', ''), DATE_SOURCE, '') if 'date_source' in f else '',
                            'datum_grund': enum(f.get('datum_grund'), DATE_CODES, 'anderes') if f.get('datum_grund') else '',
                            'ablauf': enum(f.get('ablauf'), PATHS, 'anderes') if f.get('ablauf') else '',
                            # K7 (K6-R06): nur Codes, Wahrheitswerte und Zahlen - keine Werte aus dem Dokument
                            'dokumentart_urteil': enum(f.get('dokumentart_urteil'), DOC_VERDICTS, 'anderes') if f.get('dokumentart_urteil') else '',
                            'dokumentart_gegenbeleg': enum(f.get('dokumentart_gegenbeleg'), COUNTER_EVIDENCE, 'anderes') if f.get('dokumentart_gegenbeleg') else '',
                            'feld_geaendert': {k: v is True for k, v in (f.get('feld_geaendert') or {}).items() if k in FIELDS_PROV}
                            if isinstance(f.get('feld_geaendert'), dict) else {},
                            'datum_kandidaten': num(f.get('datum_kandidaten'), 0, 1000),
                            'datum_abgelehnt': enum(f.get('datum_abgelehnt'), DATE_REJECT, 'anderes') if f.get('datum_abgelehnt') else '',
                            'fahrzeug_code': enum(f.get('fahrzeug_code'), VEHICLE_CODES, 'anderes') if f.get('fahrzeug_code') else '',
                            'fahrzeug_beleg_art': enum(f.get('fahrzeug_beleg_art'), VEHICLE_ART, 'anderes') if f.get('fahrzeug_beleg_art') else '',
                            'modell': model(f.get('model')), 'hindernis': enum(f.get('hindernis'), CODES, '') if f.get('hindernis') else '',
                            'analysezeit_gemessen_s': num(f.get('analyse_s'), 0, 10 ** 6),
                            'eskalation_art': enum(f.get('eskalation_art', ''), ESC_ART, '') if 'eskalation_art' in f else '',
                            'kategorie_quelle': enum(f.get('kategorie_quelle', ''), KAT_QUELLE, '') if 'kategorie_quelle' in f else ''}
            elif e['action'] == 'Complete':
                b['dauer_s'] = num(f.get('seconds'), 0, 10 ** 7)
            if e['level'] in ('WARNING', 'ERROR'):
                key = e['action'] if e['action'] in ACTIONS else 'ANDERES'
                b['warnungen'][key] = b['warnungen'].get(key, 0) + 1
            last_t = e['t']
          except (TypeError, AttributeError, KeyError, ValueError):
            m['datensaetze_ungueltig'] += 1  # F45: fehlerhafter Datensatz wird gezaehlt, nicht abgebrochen
        for p, r in parts.items():
            if r.get('analysezeit_gemessen_s') is None:
                r['analysezeit_naeherung_s'] = part_time.get(p)  # nur fuer Protokolle vor V4.8.0, als Naeherung gekennzeichnet
        b.update(finish_metrics(m))
        b['ergebnisse'] = [parts[p] for p in sorted(parts, key=lambda x: (x is None, x or 0))]
        # F40: gemessene Werte; Schaetzung ausdruecklich gekennzeichnet
        seq = [model(k.get('modell')) for k in ki]
        b['modellwechsel'] = sum(1 for x, y in zip(seq, seq[1:]) if x != y)
        for m in sorted(set(seq)):
            part = [k for k in ki if model(k.get('modell')) == m]

            def total(key):
                return round(sum(num(k.get(key), 0, 10 ** 7) or 0 for k in part), 1)
            tokens, psec = total('prompt_token_neu'), total('prompt_s')
            b['ki'][m] = {'aufrufe': len(part), 'prompt_token_neu': int(tokens), 'prompt_s': psec, 'antwort_s': total('antwort_s'),
                          'laden_s': total('laden_s'), 'ki_summe_s': total('gesamt_s'),
                          'laengster_aufruf_s': max((num(k.get('gesamt_s'), 0, 10 ** 7) or 0 for k in part), default=0),
                          'modell_geladen': sum(1 for k in part if (num(k.get('laden_s'), 0, 10 ** 7) or 0) > 1),
                          'token_pro_s': round(tokens / psec, 1) if psec else None,
                          'cache_trefferrate': 'nicht direkt messbar'}
        # F41: Stapelstatus
        last = evs[-1]['t']
        if actions.get('Split failed'):
            state = 'abgebrochen'
        elif actions.get('Complete'):
            state = 'abgeschlossen'
        elif not actions.get('Original secured'):
            state = 'unvollstaendig_protokolliert'
        elif now_s - last < 2 * 3600:
            state = 'moeglicherweise_laufend'
        else:
            state = 'unterbrochen_oder_unvollstaendig'
        b['status'] = state
        out.append(b)
    return out


def ollama_summary(root, since, src):
    c, versions = Counter(), Counter()
    for log in (root / '04_Protokolle').glob('ollama-*.log') if (root / '04_Protokolle').is_dir() else []:
        try:
            if dt.date.fromisoformat(log.stem[7:]) < since:
                continue
            text = log.read_text(encoding='utf-8', errors='replace')
        except (ValueError, OSError):
            continue
        src['ollama_protokolle_gelesen'] += 1
        for raw in text.splitlines():
            low = raw.lower()
            c['volle_neuverarbeitung_meldungen'] += 'forcing full prompt re-processing' in low
            c['checkpoint_erstellt'] += 'created context checkpoint' in low
            c['checkpoint_wiederverwendet'] += 'restored context checkpoint' in low
            c['speicherfehler'] += 'out of memory' in low
            m = re.search(r'version[=: ]+"?(\d{1,3}\.\d{1,3}\.\d{1,4})\b', raw)
            if m:
                versions[m.group(1)] += 1
    return {**{k: int(v) for k, v in c.items()}, 'versionen': sorted(versions)}


def short_count(prog):
    """K11: nur die Anzahl der Kurznamen (keine Namen)."""
    try:
        data = json.loads((Path(prog) / 'kurznamen_v480.json').read_text(encoding='utf-8-sig'))
        return len(data.get('eintraege') or {}) if isinstance(data.get('eintraege'), dict) else 0
    except (OSError, ValueError, AttributeError):
        return 0


def environment(root, settings, routes, aliases, route_ids):
    prog = root / 'Programm'
    st = {'modell_strategie': enum(settings.get('modell_strategie'), STRATEGIES, ''),
          'cpu_threads': settings.get('cpu_threads') if settings.get('cpu_threads') == 'auto' else num(settings.get('cpu_threads'), 1, 256),
          'leere_seiten_entfernen': flag(settings.get('leere_seiten_entfernen'))}
    for k in ('ocr_strategie', 'ocr_sprachen', 'ocr_modelle', 'prompt_aufbau', 'fahrzeugvarianten'):
        st[k] = enum(settings.get(k), set(kbase.CHOICES[k]), '')
    for k in ('feld_eskalation', 'erste_seite_zuerst', 'kategorie_wiederverwenden', 'abkuerzungen'):
        st[k] = flag(settings.get(k))
    st['datum_27b_versuche'] = settings.get('datum_27b_versuche') if settings.get('datum_27b_versuche') in (1, 'unbegrenzt') else None
    st['betreff_ziellaenge'] = num(settings.get('betreff_ziellaenge'), 30, 120)
    st['dateiname_ziellaenge'] = num(settings.get('dateiname_ziellaenge'), 40, 120)   # K11
    st['dateiname_obergrenze'] = num(settings.get('dateiname_obergrenze'), 50, 160)
    st['rechtsform_entfernen'] = flag(settings.get('rechtsform_entfernen'))
    st['fahrzeug_im_dateinamen'] = enum(settings.get('fahrzeug_im_dateinamen'), {'basismodell', 'vollstaendig'}, '')   # K12
    for k in ('regeln_direkt', 'unterkategorien_automatisch', 'abgleich_aktiv'):   # K15
        st[k] = flag(settings.get(k))
    st['ki_kandidaten_max'] = num(settings.get('ki_kandidaten_max'), 20, 200)
    st['abgleich_intervall'] = num(settings.get('abgleich_intervall'), 15, 3600)
    st['freigegebene_hauptkategorien_anzahl'] = len(settings.get('freigegebene_hauptkategorien') or []) \
        if isinstance(settings.get('freigegebene_hauptkategorien'), list) else 0
    return {'python': 'Python ' + platform.python_version(), 'system': f'{platform.system()} {platform.release()}'[:32],
            'cpu_logisch': os.cpu_count(),
            'programmdateien': sorted(p.name for p in prog.glob('*.py') if p.name in PROGRAM_FILES) if prog.is_dir() else [],
            'weitere_programmdateien': sum(1 for p in prog.glob('*.py') if p.name not in PROGRAM_FILES) if prog.is_dir() else 0,
            'einstellungen': st,
            'kategorien': {route_ids(k): {'ebenen': len(r.get('path', [])) if isinstance(r, dict) and isinstance(r.get('path'), list) else None,
                                          'entity_art': enum(r.get('entity') or '', {'provider', 'text', ''}) if isinstance(r, dict) else ''}
                           for k, r in routes.items() if isinstance(k, str)},
            'alias_anzahl': aliases, 'kurznamen_anzahl': short_count(prog)}


# ---------------------------------------------------------------- zusaetzlicher Namensabgleich (F39, nur Absicherung)
def known_names(root, sidecars):
    names = set()

    def add(v):
        if isinstance(v, str):
            for part in {v, *re.split(r'[_/\\]', v)}:
                part = part.strip()
                if len(part) >= 3:
                    names.add(part.casefold())
    prog = root / 'Programm'
    for reg in prog.glob('namen_v47*.json') if prog.is_dir() else []:
        try:
            data = json.loads(reg.read_text(encoding='utf-8-sig'))
            for n, e in (data.get('absender') or {}).items():
                add(n)
                for v in (e.get('varianten') or []):
                    add(v)
        except (OSError, ValueError, AttributeError):
            continue
    try:
        fertig = archive_location.folder(root)
    except archive_location.ArchiveLocationError:       # the report counts it as archivort_gestoert
        fertig = root / archive_location.DEFAULT
    if fertig.is_dir():
        for p in fertig.rglob('*'):
            if p.name == archive_location.OWNER:        # not the name of a document
                continue
            add(p.stem if p.is_file() else p.name)
    for p, sc in sidecars:
        f = sc.get('felder') or {}
        for v in f.values():
            if isinstance(v, dict):
                add(v.get('wert'))
                add(v.get('original'))
    return names


def apply_name_check(obj, names, stats):
    """Ersetzt erlaubte Strings, die einen bekannten Namen enthalten. Struktur und JSON bleiben gueltig."""
    if isinstance(obj, dict):
        return {k: apply_name_check(v, names, stats) for k, v in obj.items()}
    if isinstance(obj, list):
        return [apply_name_check(v, names, stats) for v in obj]
    if isinstance(obj, str) and obj not in (REPLACED,):
        low = obj.casefold()
        if any(n in low for n in names if len(n) >= 4) or low in names:
            stats['zusatz_namensabgleich'] += 1
            return REPLACED
    return obj


# ---------------------------------------------------------------- Bericht
def overall(batches):
    """Gesamtkennzahlen ueber alle Stapel (nur Zahlen)."""
    docs = sum(len(b['ergebnisse']) for b in batches)
    calls = sum(v.get('aufrufe', 0) for b in batches for v in b['ki'].values())
    secs = sum(b['dauer_s'] or 0 for b in batches)
    return {'dokumente_mit_ki': docs, 'ki_aufrufe_pro_dokument': round(calls / docs, 2) if docs else None,
            'sekunden_pro_dokument': round(secs / docs, 1) if docs else None,
            'eskalation': dict(sum((Counter(b['eskalation']['arten']) for b in batches), Counter()))}


def build(root, days):
    today = dt.date.today()
    since = today - dt.timedelta(days=days - 1)
    src = Counter()
    src['fehlende_quellen'] = []
    if archive_location.problem(root):
        src['archivort_gestoert'] = 1
    settings, routes_cfg, aliases = read_config(root, src)
    route = Routes(routes_cfg.keys())
    events = read_logs(root, since, src)
    sidecars = read_sidecars(root, since, src)
    batches = build_batches(events, today, since, route)
    reviews = []
    for i, (_, sc) in enumerate(sidecars, 1):
        try:
            reviews.append(build_review(sc, i, route))
        except (TypeError, AttributeError, KeyError, ValueError):
            src['datensaetze_ungueltig'] += 1  # F45
    all_results = Counter(r['ergebnis'] for b in batches for r in b['ergebnisse'])
    data = {
        'schema': SCHEMA, 'version': VERSION, 'build': kbase.BUILD, 'zeitraum_tage': days,
        'hinweis_schutz': 'Positivliste',
        'umgebung': environment(root, settings, routes_cfg, aliases, route),
        'verarbeitungsstand': processing_state(root, src),
        'ollama': ollama_summary(root, since, src),
        'uebersicht': {'stapel_anzahl': len(batches), 'stapel_status': dict(Counter(b['status'] for b in batches)),
                       'dokumente': sum(all_results.values()), 'ergebnisse': dict(all_results),
                       'historische_pruefungen': all_results.get('pruefung', 0) + all_results.get('benannt_pruefung', 0),
                       'aktuelle_pruefdateien': len(reviews),
                       'kennzahlen': overall(batches),
                       'steuerungsereignisse': sum(1 for e in events if e['token'] == 'steuerung'),  # noqa: S105 - no password
                       'grundcodes': dict(Counter(r['grund_code'] for r in reviews)),
                       'identitaet_codes': dict(Counter(r['identitaet']['code'] for r in reviews if r.get('identitaet')))},
        'stapel': batches, 'pruefdokumente': reviews}
    data['quellen'] = {k: (list(v) if isinstance(v, list) else int(v)) for k, v in src.items()}
    stats = Counter()
    allowed = allowed_strings(route) | {'Tagesprotokolle', 'Tagesprotokolle im Zeitraum', 'Pruefordner', 'Einstellungen', 'kategorien.json',
                                        'Positivliste'}
    clean = validate(data, allowed, stats=stats)
    clean = apply_name_check(clean, known_names(root, sidecars), stats)
    clean['_kategorie_zuordnung'] = route.mapping_text()
    clean['validator'] = {'schluessel_entfernt': stats['schluessel_entfernt'], 'werte_ersetzt': stats['werte_ersetzt'],
                          'zusatz_namensabgleich': stats['zusatz_namensabgleich']}
    return clean


def render(d):
    u = d['uebersicht']
    lines = [f"{VERSION} - Diagnose nach Positivliste (nur Codes, Zahlen, feste Bezeichnungen)",
             f"Zeitraum: letzte {d['zeitraum_tage']} Tage. Validator: {d['validator']['werte_ersetzt']} Werte ersetzt, "
             f"{d['validator']['schluessel_entfernt']} Schluessel entfernt; zusaetzlicher Namensabgleich: {d['validator']['zusatz_namensabgleich']} "
             "(nur Absicherung, keine Garantie).", '',
             'QUELLEN: ' + ', '.join(f'{k}={v}' for k, v in d['quellen'].items()),
             f"UEBERSICHT: {u['stapel_anzahl']} Stapel {u['stapel_status']}, {u['dokumente']} Dokumente {u['ergebnisse']}",
             f"  Pruefungen laut Protokoll (historisch): {u['historische_pruefungen']}  aktuell vorhandene Pruefdateien: {u['aktuelle_pruefdateien']}",
             f"  Grundcodes: {u['grundcodes']}  Identitaet: {u['identitaet_codes']}",
             f"OLLAMA: {d['ollama']}",
             f"VERARBEITUNGSSTAND (unabhaengig vom Zeitraum): {d['verarbeitungsstand']}",
             f"KENNZAHLEN: {u['kennzahlen']}", '']
    for b in d['stapel']:
        lines.append(f"STAPEL {b['nr']} ({b['tag']}, {b['version']}, {b['strategie']}, {b['status']}): {b['seiten']} Seiten, {b['teile']} Teile, "
                     f"Dauer {b['dauer_s']} s, Modellwechsel {b.get('modellwechsel')}")
        for m, k in b['ki'].items():
            lines.append(f"  KI {m}: {k['aufrufe']} Aufrufe | Prompt {k['prompt_s']} s ({k['prompt_token_neu']} Token, {k['token_pro_s']} Token/s) | "
                         f"Antwort {k['antwort_s']} s | Laden {k['laden_s']} s ({k['modell_geladen']}x) | Summe {k['ki_summe_s']} s | "
                         f"laengster {k['laengster_aufruf_s']} s | Cache-Trefferrate: {k['cache_trefferrate']}")
        if b.get('schrittzeiten_s'):
            lines.append('  Schrittzeiten (gemessen, s): ' + ', '.join(f'{k} {v}' for k, v in b['schrittzeiten_s'].items()))
        if b.get('ocr', {}).get('seiten'):
            o = b['ocr']
            lines.append(f"  OCR: {o['seiten']} Seiten, {o['neu_erkannt']} neu erkannt, {o['verbessert']} verbessert, {o['leer']} leer, "
                         f"{o['digital']} digital, {o['abweichungen']} Abweichungen (Lesart belegt: OCR {o['abweichungen_ocr']}, "
                         f"Scanner {o['abweichungen_scanner']}, gleichwertig {o['abweichungen_gleich']}), {o['fehler']} Fehler, {o['sekunden']} s "
                         f"(mittel {o['sekunden_pro_seite_mittel']} s/Seite), Sprachen {o['sprachen']}, Modell {o['modell']}")
            if o.get('textebene_rueckfall'):
                lines.append(f"  Textebene: {o['textebene_rueckfall']} Seite(n) nicht uebernommen, Gruende {o.get('textebene_gruende', {})}")
        if b.get('ki_zwecke'):
            lines.append(f"  KI je Zweck (Aufrufe): {b['ki_zwecke']} | Sekunden je Zweck (gemessen): {b['ki_zwecke_s']}")
            lines.append(f"  KI: wiederverwendet {b['ki_wiederverwendet']} | ungueltig {b['ki_ungueltig']}")
        if b.get('eskalation', {}).get('arten'):
            lines.append(f"  Eskalation: Arten {b['eskalation']['arten']} | Gruende {b['eskalation']['codes']} | "
                         f"Feld uebernommen {b['eskalation']['feld_uebernommen']}")
        if b.get('feldherkunft'):
            lines.append(f"  Feldherkunft (bestaetigt durch): {b['feldherkunft']}")
        if b.get('dateinamen', {}).get('anzahl'):
            n = b['dateinamen']
            lines.append(f"  Dateinamen: Betreff mittel {n['betreff_mittel']} / max {n['betreff_max']} Zeichen, Dateiname mittel "
                         f"{n['dateiname_mittel']}, ueber 60 {n['ueber_ziel']}, ueber 80 {n.get('ueber_80', 0)}, Woerter entfernt {n.get('woerter_entfernt', 0)}, Kurzname {n.get('kurzname', 0)}, Rechtsform {n.get('rechtsform', 0)}, gekuerzt {n['gekuerzt']}, pfadbedingt {n['pfadbedingt']}, "
                         f"Duplikate {n['duplikate']}")
        for r in b['ergebnisse']:
            t = (f"{r['analysezeit_gemessen_s']} s gemessen" if r.get('analysezeit_gemessen_s') is not None
                 else f"ca. {r.get('analysezeit_naeherung_s')} s (Naeherung)")
            lines.append(f"  Teil {r['teil']}: {r['ergebnis']} {r.get('status', '')} {r.get('hindernis', '')} {r.get('eskalation_art', '')} "
                         f"{r.get('kategorie_quelle', '')} Analyse {t}")
        if b['warnungen']:
            lines.append(f"  Warnungen: {b['warnungen']}")
    for r in d['pruefdokumente']:
        lines.append(f"PRUEFDOKUMENT {r['dokument']}: {r['status']} / {r['grund_code']} Felder {r['felder_status']}")
        if r.get('freigabe_hindernis'):
            lines.append(f"  Hindernis {r['freigabe_hindernis']['code']}: " + '; '.join(
                f"{x['runde']}: " + ', '.join(f"{v['route']}->{v['ergebnis']}" for v in x['vorschlaege']) +
                (' | Gegenpruefung ' + ', '.join(g['urteil'] for g in x['gegenpruefung']) if x['gegenpruefung'] else '')
                for x in r['freigabe_hindernis']['details']))
        if r.get('identitaet'):
            lines.append(f"  Identitaet {r['identitaet']['code']} ({r['identitaet']['versuche']} Versuche): {r['identitaet']['codes']}")
        for t in r['pruefprotokoll']:
            if t['schritt'] == 'gegenpruefung':
                lines.append(f"    {t['modell']} S.1-{t['seiten']} {t['ocr']}{' fokussiert' if t['fokussiert'] else ''} Abschnitt {t.get('abschnitt')}: " +
                             ', '.join(f"{f}={v['urteil']}{' (Beleg)' if v['beleg_vorhanden'] else ''}" for f, v in t.get('felder', {}).items()))
            elif t['schritt'] in ('ergebnis', 'selbstkorrektur'):
                lines.append(f"    -> {t['schritt']} {t.get('code', '')} ({t['modell']}, {t['ocr']})")
    data = {k: v for k, v in d.items() if not k.startswith('_')}
    return '\n'.join(lines) + '\n\nDATEN (JSON)\n' + json.dumps(data, ensure_ascii=False, indent=1) + '\n'


def ask_days():
    """F42: Eingabe in Python, nur positive Ganzzahl 1..366."""
    while True:
        raw = input('Zeitraum in Tagen (Enter = 7): ').strip()
        if not raw:
            return 7
        if raw.isdigit() and 1 <= int(raw) <= 366:
            return int(raw)
        print('Bitte eine ganze Zahl zwischen 1 und 366 eingeben.')


def main(argv=None):
    p = argparse.ArgumentParser(description='Diagnose-Export (Positivliste)')
    p.add_argument('--tage', type=int)
    p.add_argument('--root', type=Path, default=DEFAULT_ROOT)
    p.add_argument('--nicht-oeffnen', action='store_true')
    a = p.parse_args(argv)
    days = a.tage if a.tage is not None else ask_days()
    if not 1 <= days <= 366:
        print('Zeitraum muss zwischen 1 und 366 Tagen liegen.')
        return 2
    data = build(a.root, days)
    text = render(data)
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    target = a.root / '04_Protokolle' / f'Diagnose-{stamp}.txt'
    with target.open('x', encoding='utf-8') as f:
        f.write(text)
    # F44: Zuordnung der Kennungen K01... nur lokal, NICHT teilen
    with (a.root / '04_Protokolle' / f'Diagnose-{stamp}-Kategorien-NICHT-TEILEN.txt').open('x', encoding='utf-8') as f:
        f.write('Nur lokal verwenden. Diese Datei nicht weitergeben.\n' + data['_kategorie_zuordnung'])
    print(f'Diagnose erstellt: {target}')
    print('Bitte vor dem Teilen durchlesen.')
    if os.name == 'nt' and not a.nicht_oeffnen:
        os.startfile(target)  # noqa: S606 - opens a file of the program for the user
    return 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--selbsttest']:
        import Selbsttest_Diagnose
        Selbsttest_Diagnose.run()
    else:
        sys.exit(main())
