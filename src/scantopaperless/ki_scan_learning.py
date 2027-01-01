"""KI-Scan V4.8.0 K15/K16 - Lernen und Ablageregeln (A06, Nachtrag 1 und 2, B05).
K16: Speicherung in der lokalen SQLite-Datenbank (Tabelle kv, Bereiche regeln/beobachtungen/altbestand); jede
Aenderung in einer Korrektur ist ein Journal-Schritt 'db' (ruecknehmbar). Die Schnittstelle bleibt unveraendert.

Drei getrennte Zustaende (Nachtrag 1):
  1. automatische Beobachtung  - je Dokument-ID; nie Grundlage einer Regel oder eines Vorschlags,
  2. manuell bestaetigtes Einzeldokument - je Dokument-ID; nur statistischer Hinweis (Prioritaet 3, 9b prueft),
  3. ausdruecklich freigegebene Regel - 'Aussteller + Dokumentart' oder 'Gesamter Aussteller' (Prioritaet 1/2).
Beobachtungen werden ueber die Dokument-ID ersetzt: Wiederholung und Ruecknahme derselben Korrektur veraendern keine
Zaehler. Alte K14-Zaehler ohne Dokument-ID bleiben als 'altbestand'; widerspruechliche werden als ungeklaert markiert.

Entscheidungsreihenfolge (Nachtrag 2):
  1 spezifische Regel mit positivem Beleg im Hauptdokument, ohne Gegenbeleg -> Route ohne Kategorie-KI (nur wenn
    regeln_direkt eingeschaltet (Standard); sonst Schattenbetrieb: bisherige 9b-Gegenpruefung, Entscheidung nur protokolliert)
  2 allgemeine Regel (gesamter Aussteller), keine spezifische Ausnahme, eindeutige Belege -> wie 1
  3 Hinweis aus manuellen Bestaetigungen -> 9b prueft gezielt
  4 sonst regulaere Kategorisierung (27b nur fuer die offene Frage)
  Sperre: unklare Identitaet, strittige Dokumentart, Fahrzeugroute, ungueltiges Ziel -> keine Regelfreigabe.
"""
import datetime as dt
import uuid
from pathlib import Path

import ki_scan_base as base
import ki_scan_categories as cats
import ki_scan_db as kdb
import ki_scan_rules as rules
from rule_scope import Scope

RULES_FILE = 'ablageregeln_v480.json'
SPECIFIC, GENERAL = 'aussteller_dokumentart', 'aussteller'
EVIDENCE_OK = ('belegt', 'register_bestaetigt', 'register_vereinheitlicht', 'abschnitt_register')


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def new_id():
    return 'r_' + dt.datetime.now().strftime('%Y%m%d%H%M%S') + uuid.uuid4().hex[:4]


def path_of(root):
    """K15-Datei (nur noch Quelle der einmaligen Uebernahme in die Datenbank)."""
    return Path(root) / 'Programm' / RULES_FILE


def empty():
    return {'version': 1, 'regeln': {}, 'beobachtungen': {}, 'altbestand': {}}


def load(root):
    """Lernzustand aus der Datenbank. Ist die Datenbank nicht lesbar, gilt ein leerer Zustand (keine Regeln und
    Hinweise - die Kategorie bestimmt dann wie ohne Lernen die KI); der Fehler wird beim Start gemeldet."""
    try:
        return kdb.learning_data(root)
    except Exception:
        return empty()


def key(sender, doc_type=''):
    return ' '.join(rules.tokens(sender)) + ' | ' + ' '.join(rules.tokens(doc_type))


def sender_key(sender):
    return ' '.join(rules.tokens(sender))


def _obs_key(sender, doc_type, doc_id):
    return key(sender, doc_type) + kdb.SEP + doc_id


# ---------------------------------------------------------------- Migration K14 -> K15 (Nachtrag 1)
def migrate_legacy(root):
    """Uebernimmt das K14-Kategorie-Gedaechtnis (Zaehler ohne Dokument-ID) als 'altbestand'. Nie als Regel.
    Widerspruechliche Eintraege (mehrere Routen oder nach Korrektur) werden ungeklaert markiert. Idempotent;
    die K14-Datei bleibt unveraendert (Rueckstellung auf K14 moeglich)."""
    legacy = base.read_json(Path(root) / 'Programm' / base.CATEGORY_MEMORY, {}) or {}
    present = kdb.kv_all(root, 'altbestand')
    n = 0
    with base.write_lock(root, base.LOCK_TIMEOUT_UI, check_install=False):
        for k, e in (legacy.get('eintraege') or {}).items():
            if not isinstance(e, dict) or k in present:
                continue
            routes = e.get('routen') or {}
            kdb.kv_set(root, 'altbestand', k, {'routen': routes, 'aussteller': e.get('aussteller', ''),
                                               'dokumentart': e.get('dokumentart', ''),
                                               'ungeklaert': len(routes) != 1 or bool(e.get('korrigiert'))})
            n += 1
    return n


# ---------------------------------------------------------------- Beobachtungen (Zustaende 1 und 2)
def observe(root, doc_id, sender, doc_type, route, entity, source, tx=None, correction=''):
    """Beobachtung je Dokument-ID setzen (ersetzt eine fruehere desselben Dokuments; nie Zaehler addieren).
    Mit tx als Patch in der Korrektur-Transaktion (Ruecknahme stellt die vorherige Beobachtung wieder her)."""
    if not doc_id or not sender or not route:
        return False
    value = {'route': route, 'entity': entity or '', 'quelle': source, 'zeit': now(), 'korrektur': correction,
             'aussteller': sender, 'dokumentart': doc_type}
    k = _obs_key(sender, doc_type, doc_id)
    if tx is not None:
        tx.db_set('beobachtungen', k, value)
    else:
        with base.write_lock(root, base.LOCK_TIMEOUT_UI):
            kdb.kv_set(root, 'beobachtungen', k, value)
    return True


def withdraw(root, doc_id, sender, doc_type, tx, new_sender=None, new_type=None):
    """Beobachtung eines Dokuments zuruecknehmen (z.B. alter Aussteller/Dokumentart nach Korrektur). Bleibt der
    Schluessel gleich (new_sender/new_type), ersetzt die neue Beobachtung den Eintrag - kein doppelter Patch."""
    if new_sender is not None and key(sender, doc_type) == key(new_sender, new_type or ''):
        return
    k = _obs_key(sender, doc_type, doc_id)
    if kdb.kv_get(root, 'beobachtungen', k) != kdb.MISSING:
        tx.db_set('beobachtungen', k, kdb.MISSING)


def hint(data, cfg, sender, doc_type):
    """Prioritaet 3: Route aus manuell bestaetigten Einzeldokumenten (alle uebereinstimmend). Automatische
    Beobachtungen ergeben nie einen Hinweis. Alte K14-Eintraege nur, wenn eindeutig und manuell bestaetigt."""
    obs = [v for v in (data['beobachtungen'].get(key(sender, doc_type)) or {}).values() if isinstance(v, dict)]
    manual = {(v['route'], v.get('entity', '')) for v in obs if v.get('quelle') == 'manuell'}
    if len(manual) == 1:
        route, entity = next(iter(manual))
        route = cats.resolve(cfg, route)
        if route and cfg['routes'][route].get('entity') != 'text':
            return {'route': route, 'entity': entity or None, 'quelle': 'manuell'}
        return None
    if obs:
        return None
    old = data['altbestand'].get(key(sender, doc_type))
    if isinstance(old, dict) and not old.get('ungeklaert') and isinstance(old.get('routen'), dict) and len(old['routen']) == 1:
        (k, r), = old['routen'].items()
        route, _, entity = str(k).partition('|')
        route = cats.resolve(cfg, route) if route in cfg['routes'] else None
        if route and isinstance(r, dict) and r.get('manuell') and cfg['routes'][route].get('entity') != 'text':
            return {'route': route, 'entity': entity or None, 'quelle': 'altbestand_manuell'}
    return None


# ---------------------------------------------------------------- Regeln (Zustand 3)
def active_rules(data):
    return {rid: r for rid, r in data['regeln'].items() if isinstance(r, dict) and r.get('aktiv')}


def rules_for(data, sender, doc_type, scope):
    """Kategorieregeln fuer ein Dokument, neueste zuletzt: spezifische (Aussteller + Dokumentart) vor allgemeinen."""
    own = [(rid, r) for rid, r in active_rules(data).items() if r['art'] in (SPECIFIC, GENERAL) and
           scope.covers(r, sender, doc_type)]
    found = [x for x in own if x[1]['art'] == SPECIFIC] or own
    return sorted(found, key=lambda x: x[1].get('erstellt', ''))


def rule_for(data, cfg, sender, doc_type, scope=None):
    """Rueckgabe (regel_id, regel, route_aufgeloest) oder (None, None, None)."""
    found = rules_for(data, sender, doc_type, scope or Scope())
    return (*found[-1], cats.resolve(cfg, found[-1][1]['route'])) if found else (None, None, None)


def store_rule(tx, rule, ends=lambda old: True, replaces=''):
    """Store a confirmed rule in a correction. Rules of the same kind and scope for which `ends` is true end with it,
    and so does the rule `replaces`. All others stay as they are. Each rule has a category, if only an empty one: the
    list of rules of an earlier build expects it."""
    data, scope, new = load(tx.journal.root), Scope.load(tx.journal.root), new_id()
    for rid, old in active_rules(data).items():
        same = old['art'] == rule['art'] and bool(old.get('dokumentart')) == bool(rule['dokumentart']) and \
            scope.covers(old, rule['aussteller'], rule['dokumentart']) and ends(old)
        if rid == replaces or same:
            tx.db_set('regeln', rid, {**old, 'aktiv': False, 'ersetzt_durch': new})
    tx.db_set('regeln', new, {'route': '', **rule, 'aktiv': True, 'erstellt': now(), 'korrektur': tx.id, 'ersetzt_durch': None})
    return new


def create_rule(tx, art, sender, doc_type, route, entity=None):
    """Regel freigeben (in einer Korrektur-Transaktion). Eine bestehende Regel GLEICHEN Bereichs wird ausdruecklich
    ersetzt (widerrufen); andere Regeln desselben Ausstellers bleiben unveraendert."""
    if art not in (SPECIFIC, GENERAL):
        raise ValueError('Unbekannte Regelart')
    return store_rule(tx, {'art': art, 'aussteller': sender, 'dokumentart': doc_type if art == SPECIFIC else '',
                           'route': route, 'entity': entity or ''})


def _rule(root, rid):
    r = kdb.kv_get(root, 'regeln', rid)
    if not isinstance(r, dict):
        raise ValueError('Regel nicht gefunden')
    return r


def revoke_rule(root, rid):
    base.assert_writable(root)
    with base.CorrectionJournal(root).transaction('regel_widerrufen', rid) as tx:
        tx.db_set('regeln', rid, {**_rule(root, rid), 'aktiv': False})
        return tx.id


def change_rule(root, rid, route):
    base.assert_writable(root)
    with base.CorrectionJournal(root).transaction('regel_geaendert', f'{rid} -> {route}') as tx:
        tx.db_set('regeln', rid, {**_rule(root, rid), 'route': route})
        return tx.id


def rule_entries(results, art):
    """The rules (sender, type or '', route) that `correction_learner` creates for these corrections."""
    if art not in (SPECIFIC, GENERAL):
        return []
    found = {}
    for r in results:
        if r.get('ausgeschlossen') or not r.get('id') or r['neu'].get('route') == r['alt'].get('route'):
            continue
        sender, kind = r['neu']['absender'], r['neu']['dokumentart'] if art == SPECIFIC else ''
        found.setdefault(key(sender, kind), (sender, kind, r['neu']['route']))
    return list(found.values())


def correction_learner(root, art='keins'):
    """Nachtrag 1 / A06: Lernschritt einer Archivkorrektur (in derselben Transaktion). Bei geaenderter Kategorie wird
    die alte Beobachtung (Dokument-ID) zurueckgezogen und die Korrektur als manuell bestaetigte Einzelbeobachtung
    gebucht - ersetzend, nie zaehlend. Eine Regel entsteht NUR bei ausdruecklicher Freigabe (SPECIFIC/GENERAL)."""
    def learn(tx, results):
        for r in results:
            if r['neu'].get('route') == r['alt'].get('route') or not r.get('id'):
                continue
            old, new = r['alt'], r['neu']
            withdraw(root, r['id'], old.get('absender', ''), old.get('dokumentart', ''), tx, new['absender'], new['dokumentart'])
            observe(root, r['id'], new['absender'], new['dokumentart'], new['route'], new.get('entity') or None, 'manuell',
                    tx=tx, correction=tx.id)
        for sender, kind, route in rule_entries(results, art):
            create_rule(tx, art, sender, kind, route)
    return learn


def redirect_rules(tx, root, source, target):
    """A06: Regeln auf eine zusammengefuehrte Route auf das Ziel umstellen (in der Zusammenfuehrungs-Transaktion)."""
    for rid, r in load(root)['regeln'].items():
        if isinstance(r, dict) and r.get('route') == source:
            tx.db_set('regeln', rid, {**r, 'route': target})


# ---------------------------------------------------------------- Entscheidung (Nachtrag 2)
def decide(item, cfg, data, pension_route=None, scope=None):
    """Lokale Entscheidung vor jeder Kategorie-KI. Rueckgabe dict mit weg, prioritaet, route, regel_id, gegenbeleg,
    sperre, kandidaten. Keine Schreibzugriffe, keine KI."""
    row = item['row']
    idx = row['index']
    out = {'weg': 'ki', 'prioritaet': 4, 'route': None, 'entity': None, 'regel_id': '', 'gegenbeleg': '', 'sperre': ''}
    scope = scope or Scope()
    found = rules_for(data, idx.get('absender', ''), idx.get('dokumentart', ''), scope)
    rid, rule, route = rule_for(data, cfg, idx.get('absender', ''), idx.get('dokumentart', ''), scope)
    if rule:
        out.update(weg='regel', prioritaet=1 if rule['art'] == SPECIFIC else 2, regel_id=rid, route=route,
                   entity=rule.get('entity') or None)
        if row.get('status') not in ('IDENTITY_VALID', 'IDENTITY_VALID_DATE_PENDING') or row.get('sender_question'):
            out['sperre'] = 'identitaet_unklar'
        elif row.get('dokumentart_konflikt') or str(idx.get('dokumentart_abgleich', '')).startswith('abschnitt_'):
            out['sperre'] = 'dokumentart_strittig'
        elif not route:
            out['sperre'] = 'ziel_ungueltig'
        elif len({cats.resolve(cfg, r['route']) for _, r in found}) > 1:    # e.g. after two senders were merged
            out['sperre'] = 'regeln_widersprechen'
        elif cfg['routes'][route].get('entity') == 'text':
            out['sperre'] = 'fahrzeugroute'
        else:
            beleg = (row.get('dokumentart_beleg') or {}).get('urteil')
            if beleg not in EVIDENCE_OK and not rules.heading_has_type(item['pages'][:2], idx.get('dokumentart', '')):
                out['gegenbeleg'] = 'dokumentart_nicht_im_hauptdokument'
            elif (item.get('hints') or {}).get('fahrzeuge') and cfg['routes'][route]['path'][0] != 'Autos':
                out['gegenbeleg'] = 'fahrzeug_im_text'
            elif pension_route and route == pension_route:
                heads = rules.main_type_headings(item['pages'])
                ok, code = cats.pension_evidence(idx, heads[0]['vorschlag'] if heads else '')
                if not ok:
                    out['gegenbeleg'] = code
        return out
    h = hint(data, cfg, idx.get('absender', ''), idx.get('dokumentart', ''))
    if h:
        out.update(weg='hinweis', prioritaet=3, route=h['route'], entity=h['entity'], quelle=h['quelle'])
    return out


class Context:
    """Lernzustand fuer einen Stapel (nur lesend): Regeln, Beobachtungen, Pensionskassen-Route, Schalter regeln_direkt."""

    def __init__(self, root, settings, cfg):
        self.root = Path(root)
        self.data = load(root)
        self.scope = Scope.load(root)
        self.direct = bool((settings or {}).get('regeln_direkt'))
        self.pension_route = cats.pk_equivalent(cfg) if cfg else None
