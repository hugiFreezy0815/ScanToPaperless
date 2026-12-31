"""K20: Pruefung des vorhandenen Bestands (Schema, Integritaet) und Nachweis, dass eine Migration nichts verliert.

Alles hier liest nur. Meldungen enthalten ausschliesslich Dateinamen der Register, Codes und Anzahlen - nie Inhalte.

FEHLER (Installation wird vor jeder Aenderung abgebrochen): Was das Programm als leer lesen und spaeter ueberschreiben
wuerde (unlesbar, kein UTF-8/JSON, falsche Grundstruktur) oder was es heute schon ablehnt.
HINWEIS (Installation laeuft weiter): einzelne auffaellige Eintraege, die unveraendert erhalten bleiben.
"""
import json
import sqlite3
from pathlib import Path

# Register -> {Schluessel: erwarteter Typ}; fehlende Schluessel sind zulaessig
REGISTER = {
    'kategorien_benutzer_v480.json': {'routen': dict, 'anpassungen': dict},
    'kategorie_lernen_v480.json': {'eintraege': dict},
    'kurznamen_v480.json': {'eintraege': dict},
    'document_types.json': {'types': list},
    'sender_folders.json': {'year_folder': bool, 'folders': dict},
    'archive_location.json': {'installation': str, 'archive': str},
    'ergaenzungen_v480.json': {'eintraege': dict, 'bewusst_unbekannt': dict},
    'abkuerzungen_v480.json': {'eintraege': dict, 'freigegeben': dict},
    'ablageregeln_v480.json': {'regeln': dict, 'beobachtungen': dict, 'altbestand': dict},
    'archivbestand_v480.json': {'dateien': dict},
    'abgleich_offen_v480.json': {'eintraege': dict},
    'namen_v472.json': {},
    'migrationen.json': {'ausgefuehrt': dict},
    'ki_scan_v473_einstellungen.json': {},
    'ki_scan_v480_einstellungen.json': {},
}
CACHE = ('archivindex_v480.json',)          # wird neu aufgebaut; nie ein Abbruchgrund
DATENBANK = 'ki_scan_v480.sqlite'
# dokumentierte Umstellungen bestehender Einstellwerte (R16, nur vom alten Standard)
ERLAUBTE_UMSTELLUNG = {('erste_seite_zuerst', True, False), ('datum_27b_versuche', 1, 'unbegrenzt')}


def _lesen(path):
    """(Wert, Code). Code '' = lesbar, 'leer' = Datei ohne Inhalt, sonst Fehlercode."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None, 'nicht_lesbar'
    if not raw.strip():
        return None, 'leer'
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        return None, 'kein_utf8'
    try:
        return json.loads(text), ''
    except ValueError:
        return None, 'kein_json'


def pruefen(root):
    """Schema und Integritaet aller vorhandenen Benutzerdaten. Rueckgabe: {'fehler': [...], 'hinweise': [...], 'anzahl': {...}}"""
    prog = Path(root) / 'Programm'
    fehler, hinweise, anzahl = [], [], {}
    daten = {}
    for name, felder in REGISTER.items():
        path = prog / name
        if not path.exists():
            continue
        data, code = _lesen(path)
        if code == 'leer':
            hinweise.append(f'{name}: Datei ist leer')
            continue
        if code:
            fehler.append(f'{name}: {code}')
            continue
        if not isinstance(data, dict):
            fehler.append(f'{name}: Grundstruktur ist kein Objekt')
            continue
        falsch = [k for k, typ in felder.items() if k in data and not isinstance(data[k], typ)]
        if falsch:
            fehler.append(f'{name}: falscher Typ in {", ".join(falsch)}')
            continue
        daten[name] = data
        anzahl[name] = sum(len(data[k]) for k in felder if isinstance(data.get(k), dict))

    _kategorien(root, prog, daten, fehler, hinweise, anzahl)
    _namen_und_einstellungen(prog, daten, fehler, hinweise, anzahl)
    _lernregister(daten, hinweise)
    _datenbank(root, prog, fehler, hinweise, anzahl)
    _journale(prog, hinweise, anzahl)
    return {'fehler': fehler, 'hinweise': hinweise, 'anzahl': anzahl}


def _kategorien(root, prog, daten, fehler, hinweise, anzahl):
    path = prog / 'kategorien.json'
    if not path.exists():
        return
    import archive_routing
    import ki_scan_categories as cats
    try:
        cfg = archive_routing.load(path)
    except Exception as exc:
        fehler.append(f'kategorien.json: ungueltig ({type(exc).__name__})')
        return
    try:
        eff = cats.effective_config(Path(root), cfg)
    except Exception as exc:
        fehler.append(f'kategorien_benutzer_v480.json: nicht anwendbar ({type(exc).__name__})')
        return
    anzahl['routen'] = len(eff['routes'])
    eigene = (daten.get('kategorien_benutzer_v480.json') or {}).get('routen') or {}
    uebergangen = [r for r in eigene if r not in eff['routes']]
    if uebergangen:
        hinweise.append(f'kategorien_benutzer_v480.json: {len(uebergangen)} eigene Unterkategorie(n) werden nicht angewendet '
                        '(bleiben gespeichert)')


def _namen_und_einstellungen(prog, daten, fehler, hinweise, anzahl):
    import ki_scan_base as base
    import ki_scan_names as names
    if 'namen_v472.json' in daten:
        try:
            registry = names.Registry.load(prog / 'namen_v472.json')
            registry.validate()
            anzahl['namen_v472.json'] = len(registry.data.get('absender', {}))
        except Exception as exc:
            fehler.append(f'namen_v472.json: ungueltig ({type(exc).__name__})')
    # massgebend ist die Datei, die das Programm liest (V4.8.0, sonst V4.7.3)
    name = next((n for n in ('ki_scan_v480_einstellungen.json', 'ki_scan_v473_einstellungen.json') if n in daten), None)
    if name:
        try:
            base.validate_settings(daten[name])
        except Exception as exc:
            fehler.append(f'{name}: {type(exc).__name__}: {exc}'[:160])


def _lernregister(daten, hinweise):
    eintraege = (daten.get('kategorie_lernen_v480.json') or {}).get('eintraege') or {}
    kaputt = sum(1 for e in eintraege.values() if not isinstance(e, dict) or not isinstance(e.get('routen', {}), dict))
    if kaputt:
        hinweise.append(f'kategorie_lernen_v480.json: {kaputt} Eintrag/Eintraege unvollstaendig (bleiben gespeichert)')


def _datenbank(root, prog, fehler, hinweise, anzahl):
    if not (prog / DATENBANK).exists():
        return
    import ki_scan_db as kdb
    try:
        probleme = kdb.check(root, full=True)
    except Exception as exc:
        probleme = [f'nicht pruefbar ({type(exc).__name__})']
    for p in probleme:
        (hinweise if p.startswith('Volltext unvollstaendig') else fehler).append(f'{DATENBANK}: {p}'[:200])
    if not probleme:
        anzahl.update({f'db_{k}': v for k, v in _db_inhalt(prog / DATENBANK)['anzahl'].items()})


def _journale(prog, hinweise, anzahl):
    for ordner in ('Korrekturen', 'Stapel'):
        files = sorted((prog / ordner).glob('*.json')) if (prog / ordner).is_dir() else []
        kaputt = sum(1 for f in files if _lesen(f)[1] not in ('', 'leer'))
        anzahl[ordner] = len(files)
        if kaputt:
            hinweise.append(f'{ordner}: {kaputt} Journal(e) unlesbar (bleiben unveraendert)')


# ---------------------------------------------------------------- Nachweis: nichts Gelerntes geht verloren
def _db_inhalt(db):
    con = sqlite3.connect(f'file:{Path(db).resolve().as_posix()}?mode=ro', uri=True, timeout=15)
    try:
        kv = {(b, k): json.loads(v) for b, k, v in con.execute('SELECT bereich, schluessel, wert FROM kv')}
        anzahl = {t: con.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
                  for t in ('kv', 'dokumente', 'bestand', 'abgleich', 'befunde')}
    finally:
        con.close()
    return {'kv': kv, 'anzahl': anzahl}


def schnappschuss(root):
    """Stand der gelernten und eingestellten Daten (nur im Speicher)."""
    prog = Path(root) / 'Programm'
    out = {'register': {}, 'kategorien': None, 'db': None}
    for name in REGISTER:
        if name == 'migrationen.json' or not (prog / name).exists():
            continue
        data, code = _lesen(prog / name)
        if not code:
            out['register'][name] = data
    if (prog / 'kategorien.json').exists():
        out['kategorien'] = (prog / 'kategorien.json').read_bytes()
    if (prog / DATENBANK).exists():
        out['db'] = _db_inhalt(prog / DATENBANK)
    return out


def _fehlend(vorher, nachher):
    """Anzahl Werte aus vorher, die in nachher fehlen oder geaendert sind. Ergaenzungen sind zulaessig."""
    if isinstance(vorher, dict):
        if not isinstance(nachher, dict):
            return max(1, len(vorher))
        return sum(_fehlend(v, nachher[k]) if k in nachher else 1 for k, v in vorher.items())
    if isinstance(vorher, list):
        if not isinstance(nachher, list):
            return max(1, len(vorher))
        if vorher == nachher[:len(vorher)]:
            return 0
        return sum(1 for x in vorher if x not in nachher)
    return 0 if (type(vorher) is type(nachher) and vorher == nachher) else 1


def verluste(vorher, root):
    """Vergleicht den jetzigen Stand mit dem Schnappschuss. Rueckgabe: Liste 'Datei: n Wert(e) ...' (leer = verlustfrei)."""
    prog = Path(root) / 'Programm'
    out = []
    for name, alt in vorher['register'].items():
        neu, code = _lesen(prog / name) if (prog / name).exists() else (None, 'fehlt')
        if code:
            out.append(f'{name}: {code}')
            continue
        if name.endswith('einstellungen.json'):
            n = sum(1 for k, v in alt.items() if k not in neu or (neu[k] != v and not any(
                k == key and v == a and type(v) is type(a) and neu[k] == b for key, a, b in ERLAUBTE_UMSTELLUNG)))
        else:
            n = _fehlend(alt, neu)
        if n:
            out.append(f'{name}: {n} Wert(e) fehlen oder geaendert')
    if vorher['kategorien'] is not None:
        path = prog / 'kategorien.json'
        if not path.exists() or path.read_bytes() != vorher['kategorien']:
            out.append('kategorien.json: veraendert')
    if vorher['db'] is not None:
        if not (prog / DATENBANK).exists():
            out.append(f'{DATENBANK}: fehlt')
        else:
            jetzt = _db_inhalt(prog / DATENBANK)
            n = sum(1 for k, v in vorher['db']['kv'].items() if k not in jetzt['kv'] or jetzt['kv'][k] != v)
            if n:
                out.append(f'{DATENBANK}: {n} gelernte(r) Eintrag/Eintraege fehlen oder geaendert')
            for t, alt in vorher['db']['anzahl'].items():
                if t != 'befunde' and jetzt['anzahl'][t] < alt:
                    out.append(f'{DATENBANK}: Tabelle {t} hat weniger Zeilen ({jetzt["anzahl"][t]} statt {alt})')
    return out
