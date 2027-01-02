"""KI-Scan V4.8.0 K16 - lokale Datenbank (SQLite, Python-Standardbibliothek sqlite3).

- Datei Programm\\ki_scan_v480.sqlite je Installation (Test und Produktion getrennt, Pfad immer aus der Wurzel).
- WAL-Modus: Oberflaeche und Diagnose lesen, waehrend KI-Scan schreibt. synchronous=FULL, busy_timeout.
- FTS5 fuer die Volltextsuche, sofern verfuegbar; sonst Suche ueber eine gefaltete Textspalte (LIKE).
- Keine PDF-Dateien und keine Binaerdaten in der Datenbank: nur Pfade, Hashes, XMP-Felder, gekuerzter Text.
- Benutzerentscheidungen (Regeln, Beobachtungen, Altbestand, 'geprueft') in der Tabelle kv. Aenderungen daran laufen
  ueber das Korrekturjournal (Schritt 'db' mit vorher/nachher) und sind damit gezielt ruecknehmbar.
- Abgeleitete Tabellen (Dokumente, Volltext, Befunde) sind Zwischenspeicher und jederzeit aus dem Archiv neu aufbaubar.
- Sicherung ueber die SQLite-Backup-API: taeglich (beim Start), vor Schema-Migrationen und vor Updates; jede Sicherung
  wird nach dem Schreiben mit integrity_check geprueft.
- Integritaetspruefung (quick_check beim Start, integrity_check vollstaendig auf Wunsch) und Wiederherstellung:
  defekte Datei beiseite, juengste gepruefte Sicherung zurueck, danach die seither abgeschlossenen Datenbank-
  Schritte aus dem Korrekturjournal nachspielen; ohne Sicherung Neuaufbau aus den JSON-Registern und dem Journal.
- Bestehende JSON-Register (K15) werden kontrolliert und verlustfrei uebernommen (Pruefung durch Rueckvergleich);
  die JSON-Dateien bleiben unveraendert liegen.
Alles lokal, ohne zusaetzlichen Dienst."""
import contextlib
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from pathlib import Path

import ki_scan_base as base

DB_FILE = 'ki_scan_v480.sqlite'
SCHEMA_VERSION = 1
BACKUP_DIR = ('Sicherungen', 'Datenbank')
KEEP = {'taeglich': 14, 'vor-migration': 10, 'vor-update': 10, 'manuell': 20, 'vor-wiederherstellung': 10}
SEP = '\x1f'                       # Trenner zusammengesetzter Schluessel (kommt in Namen nicht vor)
TEXT_LIMIT = 20000
JSON_SOURCES = {'ablageregeln_v480.json': 'lernen', 'abgleich_offen_v480.json': 'abgleich',
                'archivbestand_v480.json': 'bestand', 'archivindex_v480.json': 'index'}
LEARN_AREAS = ('regeln', 'beobachtungen', 'altbestand')
MISSING = base.MISSING


class DbError(RuntimeError):
    pass


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def path(root):
    return Path(root) / 'Programm' / DB_FILE


def _file(target):
    """Wurzel oder Datenbankdatei -> Datenbankdatei."""
    p = Path(target)
    return p if p.suffix == '.sqlite' else path(p)


def _root_of(dbfile):
    return Path(dbfile).parent.parent


def backup_dir(root):
    return Path(root).joinpath(*BACKUP_DIR)


# ---------------------------------------------------------------- Verbindung und Schema
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta(schluessel TEXT PRIMARY KEY, wert TEXT NOT NULL)",
    # Benutzerentscheidungen (journalisiert): bereich = regeln | beobachtungen | altbestand | geprueft | ...
    "CREATE TABLE IF NOT EXISTS kv(bereich TEXT NOT NULL, schluessel TEXT NOT NULL, wert TEXT NOT NULL, geaendert TEXT,"
    " PRIMARY KEY(bereich, schluessel)) WITHOUT ROWID",
    # Archivindex (Zwischenspeicher, aus dem Archiv neu aufbaubar). Keine PDF-Inhalte ausser gekuerztem Suchtext.
    "CREATE TABLE IF NOT EXISTS dokumente(rel TEXT PRIMARY KEY, doc_id TEXT, sha TEXT, groesse INTEGER, mtime INTEGER,"
    " seiten INTEGER, textzeichen INTEGER, xmp TEXT NOT NULL, text TEXT, suchtext TEXT, fehler TEXT, indexiert TEXT)",
    "CREATE INDEX IF NOT EXISTS dokumente_id ON dokumente(doc_id)",
    # Bestand fuer den Explorer-Abgleich und Pruefliste
    "CREATE TABLE IF NOT EXISTS bestand(rel TEXT PRIMARY KEY, info TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS abgleich(schluessel TEXT PRIMARY KEY, info TEXT NOT NULL)",
    # Ergebnisse der Konsistenzpruefung (Zwischenspeicher)
    "CREATE TABLE IF NOT EXISTS befunde(rel TEXT NOT NULL, code TEXT NOT NULL, stufe TEXT NOT NULL, detail TEXT,"
    " PRIMARY KEY(rel, code))",
]


def _pragmas(con):
    con.execute('PRAGMA busy_timeout=15000')
    mode = con.execute('PRAGMA journal_mode=WAL').fetchone()[0]
    if str(mode).lower() != 'wal':
        raise DbError('WAL-Modus nicht verfuegbar: ' + str(mode))
    con.execute('PRAGMA synchronous=FULL')
    con.execute('PRAGMA foreign_keys=ON')


def _meta_get(con, key, default=None):
    row = con.execute('SELECT wert FROM meta WHERE schluessel=?', (key,)).fetchone()
    return row[0] if row else default


def _meta_set(con, key, value):
    con.execute('INSERT INTO meta(schluessel, wert) VALUES(?, ?) ON CONFLICT(schluessel) DO UPDATE SET wert=excluded.wert',
                (key, str(value)))


def fts_available(con):
    try:
        con.execute('CREATE VIRTUAL TABLE IF NOT EXISTS temp._fts_probe USING fts5(x)')
        con.execute('DROP TABLE IF EXISTS temp._fts_probe')
        return True
    except sqlite3.OperationalError:
        return False


def _create(con, root):
    for stmt in SCHEMA:
        con.execute(stmt)
    fts = fts_available(con)
    if fts:
        con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS dokumente_fts USING fts5(rel UNINDEXED, suchtext,"
                    " tokenize='unicode61 remove_diacritics 2')")
    _meta_set(con, 'fts5', '1' if fts else '0')
    _meta_set(con, 'erstellt', now())
    _meta_set(con, 'wurzel', str(Path(root).resolve()))
    _meta_set(con, 'installation_id', uuid.uuid4().hex)
    con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')


MIGRATIONS = {}   # {neue_version: funktion(con)} - kuenftige Schemaaenderungen (vorher immer Sicherung)


@contextlib.contextmanager
def connect(target, readonly=False):
    """Verbindung (autocommit; Schreibabschnitte mit write()). Legt die Datenbank bei Bedarf an (nie im Lesemodus)."""
    f = _file(target)
    root = _root_of(f)
    if readonly:
        if not f.exists():
            raise DbError('Datenbank nicht vorhanden')
        con = sqlite3.connect(f'file:{f.as_posix()}?mode=ro', uri=True, timeout=15, isolation_level=None)
        con.execute('PRAGMA busy_timeout=15000')
    else:
        f.parent.mkdir(parents=True, exist_ok=True)
        new = not f.exists()
        con = sqlite3.connect(str(f), timeout=15, isolation_level=None)
        try:
            _pragmas(con)
            version = con.execute('PRAGMA user_version').fetchone()[0]
            if new or version == 0:
                with write(con):
                    _create(con, root)
                if new:
                    _after_create(root)
            elif version < SCHEMA_VERSION:
                con.close()
                backup(root, 'vor-migration')            # Sicherung vor jeder Schema-Migration
                con = sqlite3.connect(str(f), timeout=15, isolation_level=None)
                _pragmas(con)
                with write(con):
                    for v in range(version + 1, SCHEMA_VERSION + 1):
                        MIGRATIONS[v](con)
                    con.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            elif version > SCHEMA_VERSION:
                raise DbError(f'Datenbank stammt aus einer neueren Version (Schema {version})')
            _check_root(con, root)
        except Exception:
            con.close()
            raise
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


_creating = set()


def _after_create(root):
    """Neue Datenbank: vorhandene JSON-Register uebernehmen (verlustfrei, kontrolliert)."""
    key = str(Path(root).resolve())
    if key in _creating:
        return
    _creating.add(key)
    try:
        migrate_json(root)
    finally:
        _creating.discard(key)


def _check_root(con, root):
    """Getrennte Datenbank je Installation: wurde die Installation kopiert (z.B. Produktion -> Test), gilt die Kopie ab
    jetzt als eigene Datenbank (neue Installations-ID); die Quelle wird nie beruehrt."""
    cur = str(Path(root).resolve())
    old = _meta_get(con, 'wurzel')
    if old != cur:
        with write(con):
            _meta_set(con, 'wurzel', cur)
            _meta_set(con, 'kopiert_von', old or '')
            _meta_set(con, 'kopiert_am', now())
            _meta_set(con, 'installation_id', uuid.uuid4().hex)


@contextlib.contextmanager
def write(con):
    """Schreibabschnitt: BEGIN IMMEDIATE ... COMMIT, bei Fehler ROLLBACK."""
    con.execute('BEGIN IMMEDIATE')
    try:
        yield con
    except BaseException:
        con.execute('ROLLBACK')
        raise
    con.execute('COMMIT')


def meta(target):
    with connect(target) as con:
        return {r['schluessel']: r['wert'] for r in con.execute('SELECT schluessel, wert FROM meta')}


def set_meta(target, key, value):
    with connect(target) as con, write(con):
        _meta_set(con, key, value)


# ---------------------------------------------------------------- kv (Benutzerentscheidungen)
def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def kv_get(target, bereich, schluessel):
    with connect(target) as con:
        row = con.execute('SELECT wert FROM kv WHERE bereich=? AND schluessel=?', (bereich, schluessel)).fetchone()
    return json.loads(row[0]) if row else MISSING


def kv_set(target, bereich, schluessel, value, con=None):
    """MISSING = Eintrag entfernen. Sonst JSON-Wert (auch null) speichern."""
    def run(c):
        if value == MISSING:
            c.execute('DELETE FROM kv WHERE bereich=? AND schluessel=?', (bereich, schluessel))
        else:
            c.execute('INSERT INTO kv(bereich, schluessel, wert, geaendert) VALUES(?,?,?,?) ON CONFLICT(bereich, schluessel)'
                      ' DO UPDATE SET wert=excluded.wert, geaendert=excluded.geaendert', (bereich, schluessel, _dump(value), now()))
    if con is not None:
        run(con)
        return
    with connect(target) as c, write(c):
        run(c)


def kv_all(target, bereich):
    with connect(target) as con:
        return {r['schluessel']: json.loads(r['wert'])
                for r in con.execute('SELECT schluessel, wert FROM kv WHERE bereich=?', (bereich,))}


def kv_dump(target):
    """Logischer Inhalt aller Benutzerentscheidungen (fuer Tests und Vergleiche)."""
    with connect(target) as con:
        return {(r['bereich'], r['schluessel']): json.loads(r['wert'])
                for r in con.execute('SELECT bereich, schluessel, wert FROM kv ORDER BY bereich, schluessel')}


# ---------------------------------------------------------------- Lernregister <-> kv
def learning_rows(data):
    """Lernregister (Struktur K15) -> kv-Zeilen; verlustfrei (auch null-Werte zurueckgenommener Beobachtungen)."""
    rows = []
    for rid, r in (data.get('regeln') or {}).items():
        rows.append(('regeln', rid, r))
    for k, obs in (data.get('beobachtungen') or {}).items():
        if isinstance(obs, dict):
            for doc, v in obs.items():
                rows.append(('beobachtungen', k + SEP + doc, v))
        else:
            rows.append(('beobachtungen', k, obs))
    for k, v in (data.get('altbestand') or {}).items():
        rows.append(('altbestand', k, v))
    return rows


def learning_data(target):
    out = {'version': 1, 'regeln': {}, 'beobachtungen': {}, 'altbestand': {}}
    with connect(target) as con:
        for r in con.execute("SELECT bereich, schluessel, wert FROM kv WHERE bereich IN ('regeln','beobachtungen','altbestand')"):
            v = json.loads(r['wert'])
            if r['bereich'] == 'beobachtungen' and SEP in r['schluessel']:
                k, doc = r['schluessel'].split(SEP, 1)
                out['beobachtungen'].setdefault(k, {})[doc] = v
            else:
                out[r['bereich']][r['schluessel']] = v
    return out


# ---------------------------------------------------------------- Migration der JSON-Register (K15 -> K16)
def _sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def migrate_json(root):
    """Uebernimmt Lernregister, Pruefliste, Bestand und Index aus den JSON-Dateien. Kontrolliert und verlustfrei:
    - Lernregister: jede Zeile einzeln; danach Rueckvergleich (aus der Datenbank gelesen == JSON-Inhalt).
    - Wiederholbar: bereits uebernommene, unveraenderte Dateien werden uebersprungen. Hat sich eine Datei seither
      geaendert (z.B. Rueckstellung auf K15 und Weiterarbeit), werden nur NEUE Eintraege ergaenzt; abweichende
      vorhandene Eintraege bleiben in der Datenbank und werden als Konflikt gemeldet (nichts geht verloren).
    - Die JSON-Dateien bleiben unveraendert liegen.
    Rueckgabe: Bericht je Datei."""
    root = Path(root)
    prog = root / 'Programm'
    report = {}
    with connect(root) as con:
        done = json.loads(_meta_get(con, 'json_migration', '{}'))
    for name, kind in JSON_SOURCES.items():
        p = prog / name
        if not p.is_file():
            continue
        sha = _sha_file(p)
        if done.get(name, {}).get('sha') == sha:
            report[name] = {'status': 'unveraendert_uebersprungen'}
            continue
        data = base.read_json(p, None)
        if not isinstance(data, dict):
            report[name] = {'status': 'unlesbar', 'hinweis': 'Datei nicht uebernommen, unveraendert belassen'}
            continue
        r = {'status': 'uebernommen', 'neu': 0, 'vorhanden_gleich': 0, 'konflikte': []}
        with connect(root) as con, write(con):
            if kind == 'lernen':
                for bereich, key, value in learning_rows(data):
                    row = con.execute('SELECT wert FROM kv WHERE bereich=? AND schluessel=?', (bereich, key)).fetchone()
                    if row is None:
                        kv_set(None, bereich, key, value, con=con)
                        r['neu'] += 1
                    elif json.loads(row[0]) == value:
                        r['vorhanden_gleich'] += 1
                    else:
                        r['konflikte'].append(f'{bereich}/{key.replace(SEP, "/")}')
            elif kind == 'abgleich':
                for key, v in (data.get('eintraege') or {}).items():
                    row = con.execute('SELECT info FROM abgleich WHERE schluessel=?', (key,)).fetchone()
                    if row is None:
                        con.execute('INSERT INTO abgleich(schluessel, info) VALUES(?,?)', (key, _dump(v)))
                        r['neu'] += 1
                    elif json.loads(row[0]) == v:
                        r['vorhanden_gleich'] += 1
                    else:
                        r['konflikte'].append(key)
            elif kind == 'bestand':
                if _meta_get(con, 'bestand_vorhanden') != '1':
                    con.execute('DELETE FROM bestand')
                    for rel, v in (data.get('dateien') or {}).items():
                        con.execute('INSERT INTO bestand(rel, info) VALUES(?,?)', (rel, _dump(v)))
                        r['neu'] += 1
                    _meta_set(con, 'bestand_vorhanden', '1')
                else:
                    r['status'] = 'datenbank_aktueller'
            elif kind == 'index':
                for rel, e in (data.get('eintraege') or {}).items():
                    if con.execute('SELECT 1 FROM dokumente WHERE rel=?', (rel,)).fetchone() is None:
                        _put_document(con, e)
                        r['neu'] += 1
            done[name] = {'sha': sha, 'zeit': now(), 'eintraege': r['neu']}
            _meta_set(con, 'json_migration', _dump(done))
        if kind == 'lernen':      # Rueckvergleich: jeder JSON-Eintrag steht unveraendert in der Datenbank
            back = learning_data(root)
            missing = [f'{b}/{k}' for b, k, v in learning_rows(data)
                       if (back.get(b, {}).get(k.split(SEP)[0], {}).get(k.split(SEP)[1]) if SEP in k else back.get(b, {}).get(k, MISSING))
                       != v and f'{b}/{k.replace(SEP, "/")}' not in r['konflikte']]
            if missing:
                raise DbError('Migration der Lernregister nicht verlustfrei: ' + ', '.join(missing[:5]))
            r['geprueft'] = True
        report[name] = r
    return report


# ---------------------------------------------------------------- Dokumente (Index) und Volltext
def fold_text(text):
    """Suchtext: klein, Umlaute ausgeschrieben (ae, oe, ue), nur Woerter aus Buchstaben und Ziffern, durch Leerzeichen getrennt."""
    import re
    import ki_scan_naming as naming
    return ' '.join(re.findall(r'[0-9a-z]+', naming.fold(text or '')))


def _put_document(con, e):
    x = e.get('xmp') or {}
    text = (e.get('text') or '')[:TEXT_LIMIT]
    such = fold_text(' '.join([e['rel'], *[str(v) for v in x.values() if v], text]))
    con.execute('INSERT INTO dokumente(rel, doc_id, sha, groesse, mtime, seiten, textzeichen, xmp, text, suchtext, fehler, indexiert)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(rel) DO UPDATE SET doc_id=excluded.doc_id, sha=excluded.sha,'
                ' groesse=excluded.groesse, mtime=excluded.mtime, seiten=excluded.seiten, textzeichen=excluded.textzeichen,'
                ' xmp=excluded.xmp, text=excluded.text, suchtext=excluded.suchtext, fehler=excluded.fehler, indexiert=excluded.indexiert',
                (e['rel'], e.get('id', ''), e.get('sha', ''), e.get('groesse'), e.get('mtime'), e.get('seiten'),
                 e.get('textzeichen'), _dump(x), text, such, e.get('fehler', ''), now()))
    if _meta_get(con, 'fts5') == '1':
        con.execute('DELETE FROM dokumente_fts WHERE rel=?', (e['rel'],))
        con.execute('INSERT INTO dokumente_fts(rel, suchtext) VALUES(?,?)', (e['rel'], such))


def put_documents(target, entries, remove=()):
    with connect(target) as con, write(con):
        for rel in remove:
            con.execute('DELETE FROM dokumente WHERE rel=?', (rel,))
            if _meta_get(con, 'fts5') == '1':
                con.execute('DELETE FROM dokumente_fts WHERE rel=?', (rel,))
        for e in entries:
            _put_document(con, e)


def documents(target, with_text=True):
    cols = 'rel, doc_id, sha, groesse, mtime, seiten, textzeichen, xmp, fehler' + (', text' if with_text else '')
    out = {}
    with connect(target) as con:
        for r in con.execute(f'SELECT {cols} FROM dokumente'):  # noqa: S608 - only fixed names, values are parameters
            e = {'rel': r['rel'], 'id': r['doc_id'] or '', 'sha': r['sha'], 'groesse': r['groesse'], 'mtime': r['mtime'],
                 'seiten': r['seiten'], 'textzeichen': r['textzeichen'], 'xmp': json.loads(r['xmp'])}
            if r['fehler']:
                e['fehler'] = r['fehler']
            if with_text:
                e['text'] = r['text'] or ''
            out[r['rel']] = e
    return out


def confirmed_vehicles(target):
    """The vehicles of the filed documents whose category the user or a rule has confirmed, not only the model."""
    with connect(target) as con:
        return [r['entity'] for r in con.execute(
            "SELECT DISTINCT json_extract(xmp, '$.entity') AS entity FROM dokumente WHERE entity <> '' "
            "AND json_extract(xmp, '$.categoryStatus') = 'confirmed' "
            "AND (json_extract(xmp, '$.categorySource') IN ('manuell', 'regel', 'regel_geprueft') "
            "OR ',' || json_extract(xmp, '$.manualFields') || ',' LIKE '%,kategorie,%') ORDER BY entity")]


def document_stamps(target):
    with connect(target) as con:
        return {r['rel']: (r['groesse'], r['mtime']) for r in con.execute('SELECT rel, groesse, mtime FROM dokumente')}


def fulltext(target, query):
    """Treffer (rel) fuer alle Woerter der Anfrage (Wortanfang). FTS5, sonst LIKE auf dem gefalteten Suchtext."""
    words = [w for w in fold_text(query).split() if w]
    if not words:
        return None
    with connect(target) as con:
        if _meta_get(con, 'fts5') == '1':
            q = ' AND '.join('"' + w.replace('"', '') + '"*' for w in words)
            try:
                return {r[0] for r in con.execute('SELECT rel FROM dokumente_fts WHERE dokumente_fts MATCH ?', (q,))}
            except sqlite3.OperationalError:
                pass
        sql = 'SELECT rel FROM dokumente WHERE ' + ' AND '.join(["(' ' || suchtext) LIKE ?"] * len(words))  # noqa: S608 - only fixed names, values are parameters
        return {r[0] for r in con.execute(sql, ['% ' + w + '%' for w in words])}


# ---------------------------------------------------------------- Bestand, Pruefliste, Befunde
def load_bestand(target):
    with connect(target) as con:
        if _meta_get(con, 'bestand_vorhanden') != '1':
            return None
        return {r['rel']: json.loads(r['info']) for r in con.execute('SELECT rel, info FROM bestand')}


def save_bestand(target, files):
    with connect(target) as con, write(con):
        con.execute('DELETE FROM bestand')
        con.executemany('INSERT INTO bestand(rel, info) VALUES(?,?)', [(r, _dump(v)) for r, v in files.items()])
        _meta_set(con, 'bestand_vorhanden', '1')
        _meta_set(con, 'bestand_zeit', now())


def load_abgleich(target):
    with connect(target) as con:
        return {r['schluessel']: json.loads(r['info']) for r in con.execute('SELECT schluessel, info FROM abgleich')}


def save_abgleich(target, queue):
    with connect(target) as con, write(con):
        con.execute('DELETE FROM abgleich')
        con.executemany('INSERT INTO abgleich(schluessel, info) VALUES(?,?)', [(k, _dump(v)) for k, v in queue.items()])


def save_befunde(target, rows, rels=None):
    """rows: [(rel, code, stufe, detail)]. rels: nur diese Dokumente ersetzen (sonst alle)."""
    with connect(target) as con, write(con):
        if rels is None:
            con.execute('DELETE FROM befunde')
        else:
            con.executemany('DELETE FROM befunde WHERE rel=?', [(r,) for r in rels])
        con.executemany('INSERT OR REPLACE INTO befunde(rel, code, stufe, detail) VALUES(?,?,?,?)', rows)
        _meta_set(con, 'konsistenz_zeit', now())


def befunde(target):
    with connect(target) as con:
        return [dict(r) for r in con.execute('SELECT rel, code, stufe, detail FROM befunde ORDER BY rel, code')]


# ---------------------------------------------------------------- Sicherung (Backup-API)
def _verify(file):
    con = sqlite3.connect(f'file:{Path(file).as_posix()}?mode=ro', uri=True)
    try:
        res = [r[0] for r in con.execute('PRAGMA integrity_check')]
        return res == ['ok']
    except sqlite3.DatabaseError:
        return False
    finally:
        con.close()


def backup(root, reason='manuell', dest=None, record=True):
    """Online-Sicherung ueber die SQLite-Backup-API (konsistent auch waehrend des Schreibens anderer Prozesse).
    Danach integrity_check der Kopie; nur gepruefte Sicherungen zaehlen. Rueckgabe: Pfad oder None (keine Datenbank)."""
    src = path(root)
    if not src.exists():
        return None
    folder = Path(dest) if dest else backup_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    target = folder / f'ki_scan_v480-{reason}-{stamp}.sqlite'
    tmp = target.with_name(target.name + '.tmp')
    # unter der gemeinsamen Schreibsperre: keine Korrektur ist mitten im Ablauf (Journal und Sicherung passen zusammen)
    with base.write_lock(root, 120, check_install=False):
        s = sqlite3.connect(str(src), timeout=15)
        d = sqlite3.connect(str(tmp))
        try:
            s.execute('PRAGMA busy_timeout=15000')
            s.backup(d)
        finally:
            d.close()
            s.close()
    if not _verify(tmp):
        tmp.unlink(missing_ok=True)
        _hilfsdateien_entfernen(folder)
        raise DbError('Sicherung fehlerhaft (integrity_check)')
    os.replace(tmp, target)
    _hilfsdateien_entfernen(folder)
    if dest is None:
        if record:   # record=False: Datenbank selbst unveraendert lassen (Installer vor dem Update)
            with connect(root) as con, write(con):
                _meta_set(con, 'letzte_sicherung', now())
                _meta_set(con, 'letzte_sicherung_datei', target.name)
        _prune(folder, reason)
    return target


def _prune(folder, reason):
    keep = KEEP.get(reason, 10)
    files = sorted(folder.glob(f'ki_scan_v480-{reason}-*.sqlite'))
    for f in files[:-keep] if len(files) > keep else []:
        f.unlink(missing_ok=True)


def _hilfsdateien_entfernen(folder):
    """K21: Die Pruefung der Kopie laesst SQLite-Hilfsdateien (.tmp-shm, leere .tmp-wal) zurueck. Nur solche ohne
    zugehoerige .tmp-Datei entfernen (also nicht die einer gerade laufenden Sicherung); Sicherungen bleiben unberuehrt."""
    for f in [*Path(folder).glob('ki_scan_v480-*.sqlite.tmp-shm'), *Path(folder).glob('ki_scan_v480-*.sqlite.tmp-wal')]:
        try:
            if not f.with_name(f.name[:-4]).exists() and (f.name.endswith('-shm') or f.stat().st_size == 0):
                f.unlink()
        except OSError:
            pass


def backups(root):
    """Vorhandene Sicherungen, juengste zuerst: (Datei, Zeitpunkt aus dem Namen)."""
    out = []
    for f in backup_dir(root).glob('ki_scan_v480-*.sqlite') if backup_dir(root).is_dir() else []:
        stamp = f.stem.rsplit('-', 3)[-3:]
        try:
            t = dt.datetime.strptime('-'.join(stamp), '%Y%m%d-%H%M%S-%f').astimezone()
        except ValueError:
            continue
        out.append((f, t))
    return sorted(out, key=lambda x: x[1], reverse=True)


def daily(root, max_age_h=24):
    """Taegliche Sicherung beim Start (Oberflaeche, KI-Scan), wenn die letzte aelter als max_age_h ist."""
    if not path(root).exists():
        return None
    last = meta(root).get('letzte_sicherung')
    if last:
        try:
            if dt.datetime.now().astimezone() - dt.datetime.fromisoformat(last) < dt.timedelta(hours=max_age_h):
                return None
        except ValueError:
            pass
    return backup(root, 'taeglich')


# ---------------------------------------------------------------- Integritaet und Wiederherstellung
def check(root, full=False):
    """Integritaetspruefung. Rueckgabe: Liste der Befunde (leer = in Ordnung). Aendert nichts."""
    f = path(root)
    if not f.exists():
        return []
    problems = []
    try:
        con = sqlite3.connect(f'file:{f.as_posix()}?mode=ro', uri=True, timeout=15)
        try:
            con.execute('PRAGMA busy_timeout=15000')
            res = [r[0] for r in con.execute('PRAGMA integrity_check' if full else 'PRAGMA quick_check')]
            if res != ['ok']:
                problems += ['sqlite: ' + x for x in res[:10]]
            if not problems:
                for t in ('meta', 'kv', 'dokumente', 'bestand', 'abgleich', 'befunde'):
                    con.execute(f'SELECT count(*) FROM {t}').fetchone()  # noqa: S608 - only fixed names, values are parameters
                for r in con.execute('SELECT bereich, schluessel, wert FROM kv'):
                    try:
                        json.loads(r[2])
                    except ValueError:
                        problems.append(f'kv {r[0]}/{r[1]}: Wert unlesbar')
                fts = con.execute("SELECT wert FROM meta WHERE schluessel='fts5'").fetchone()
                if full and fts and fts[0] == '1':
                    n_doc = con.execute('SELECT count(*) FROM dokumente').fetchone()[0]
                    n_fts = con.execute('SELECT count(*) FROM dokumente_fts').fetchone()[0]
                    if n_doc != n_fts:
                        problems.append(f'Volltext unvollstaendig ({n_fts}/{n_doc}) - Index neu aufbauen')
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        problems.append('sqlite: ' + str(exc))
    return problems


def startup(root):
    """Beim Start von Oberflaeche und KI-Scan: Datenbank anlegen/oeffnen, kurze Integritaetspruefung, taegliche
    Sicherung. Rueckgabe: {'probleme': [...], 'sicherung': Pfad|None, 'kopiert': bool}."""
    out = {'probleme': [], 'sicherung': None, 'kopiert': False}
    if path(root).exists():
        out['probleme'] = check(root)
        if out['probleme']:
            return out
    try:
        m = meta(root)
        out['kopiert'] = bool(m.get('kopiert_am')) and m.get('kopiert_am', '')[:10] == now()[:10]
        out['sicherung'] = daily(root)
        # JSON-Register, die seit der Uebernahme von einer aelteren Version geaendert wurden: neue Eintraege ergaenzen
        prog = Path(root) / 'Programm'
        done = json.loads(m.get('json_migration') or '{}')
        if any((prog / n).is_file() and done.get(n, {}).get('sha') != _sha_file(prog / n) for n in JSON_SOURCES):
            if out['sicherung'] is None:
                out['sicherung'] = backup(root, 'vor-migration')
            out['json'] = {k: v.get('status') for k, v in migrate_json(root).items()}
    except (sqlite3.DatabaseError, DbError, OSError) as exc:
        out['probleme'].append(f'{type(exc).__name__}: {exc}')
    return out


def _stamp_of_iso(value, end=False):
    try:
        return dt.datetime.fromisoformat(value).strftime('%Y%m%d-%H%M%S-') + ('999999' if end else '000000')
    except (TypeError, ValueError):
        return ''


def _journal_db_ops(root, since=None):
    """Datenbank-Schritte aus dem Korrekturjournal nach `since` (Zeitstempel JJJJMMTT-HHMMSS-ffffff wie im Namen der
    Sicherung; None = alle), zeitlich geordnet: Ausfuehrung (abgeschlossen oder spaeter rueckgaengig) -> 'nachher';
    Ruecknahme -> 'vorher' (umgekehrte Reihenfolge). Zurueckgesetzte oder unvollstaendige Vorgaenge bleiben unberuehrt.
    Ausfuehrungszeit = Korrektur-ID (Mikrosekunden); Sicherungen und Korrekturen sind ueber die Schreibsperre getrennt."""
    events = []
    for e in base.CorrectionJournal(root).entries():
        ops = [o for o in e.get('schritte', []) if o.get('art') == 'db' and o.get('erledigt')]
        if not ops or e.get('status') not in ('abgeschlossen', 'rueckgaengig'):
            continue
        t_exec = e['id'][:22]
        if since is None or t_exec > since:
            events.append((t_exec, 0, [(o['bereich'], o['schluessel'], o['nachher']) for o in ops]))
        if e.get('status') == 'rueckgaengig':
            t_undo = e.get('rueckgaengig_us') or _stamp_of_iso(e.get('rueckgaengig'), end=True)
            if since is None or t_undo > since:
                events.append((t_undo, 1, [(o['bereich'], o['schluessel'], o['vorher']) for o in reversed(ops)]))
    return [x for _t, _k, ops in sorted(events, key=lambda ev: (ev[0], ev[1])) for x in ops]


def recover(root, use_backup=None):
    """Wiederherstellung einer defekten (oder fehlenden) Datenbank. Schritte:
    1. defekte Datei samt -wal/-shm nach Sicherungen\\Datenbank\\defekt-<Zeit> verschieben (nie loeschen),
    2. juengste gepruefte Sicherung zurueckspielen (Backup-API), sonst neue Datenbank mit JSON-Uebernahme,
    3. seither abgeschlossene Datenbank-Schritte aus dem Korrekturjournal nachspielen,
    4. Zwischenspeicher (Index, Volltext, Befunde) werden beim naechsten Indexieren neu aufgebaut.
    Rueckgabe: Bericht."""
    root = Path(root)
    f = path(root)
    report = {'defekt_nach': '', 'sicherung': '', 'journal_schritte': 0, 'neu_aufgebaut': False}
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):
        stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
        if f.exists() or f.with_name(f.name + '-wal').exists():
            bad = backup_dir(root) / f'defekt-{stamp}'
            bad.mkdir(parents=True, exist_ok=True)
            for suffix in ('', '-wal', '-shm'):
                p = f.with_name(f.name + suffix)
                if p.exists():
                    shutil.move(str(p), str(bad / p.name))
            report['defekt_nach'] = str(bad)
        chosen, since = None, None
        for b, _t in ([(Path(use_backup), None)] if use_backup else backups(root)):
            if _verify(b):
                chosen, since = b, '-'.join(b.stem.rsplit('-', 3)[-3:])
                break
        if chosen is not None:
            s = sqlite3.connect(f'file:{chosen.as_posix()}?mode=ro', uri=True)
            d = sqlite3.connect(str(f))
            try:
                s.backup(d)
            finally:
                d.close()
                s.close()
            report['sicherung'] = chosen.name
        else:
            report['neu_aufgebaut'] = True
            report['json'] = {k: v.get('status') for k, v in migrate_json_fresh(root).items()}
        ops = _journal_db_ops(root, since)
        with connect(root) as con, write(con):
            for bereich, key, value in ops:
                kv_set(None, bereich, key, value, con=con)
            _meta_set(con, 'wiederhergestellt', now())
        import history
        history.rebuild(root)
        report['journal_schritte'] = len(ops)
        problems = check(root, full=True)
        if problems and not any('Volltext' in p for p in problems):
            raise DbError('Wiederherstellung fehlgeschlagen: ' + '; '.join(problems))
    return report


def migrate_json_fresh(root):
    """Neue, leere Datenbank (Wiederherstellung ohne Sicherung): JSON-Register erneut uebernehmen."""
    with connect(root) as con, write(con):
        _meta_set(con, 'json_migration', '{}')
    return migrate_json(root)


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        (root / 'Programm').mkdir()
        kv_set(root, 'regeln', 'r1', {'a': 1})
        assert kv_get(root, 'regeln', 'r1') == {'a': 1} and kv_get(root, 'regeln', 'x') == MISSING
        with connect(root) as con:
            assert con.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        b = backup(root, 'manuell')
        assert b and _verify(b) and not check(root, full=True)
    print('V4.8.0 Datenbank Selbsttest OK.')


if __name__ == '__main__':
    selftest()
