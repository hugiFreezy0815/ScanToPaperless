"""Decision history: how each value of a document was found, checked and changed (#5).

A run is one analysis, one correction by the user, or the undoing of a correction. It holds one entry per field. An
entry has a value only if it is confirmed; what was merely read or proposed is in `recognised` and `candidates`. The
database enforces this, so an unverified value can never pass for a fact.

The tables are part of the program database but have their own version number. Programs up to K23 refuse to open a
database with a newer schema, which would make a rollback impossible; they ignore additional tables.

Every run is also kept in the journal of its batch or correction, or in the request for the reanalysis. `rebuild`
restores the history from there.
"""

import datetime as dt
import json
import sqlite3
from pathlib import Path

import archive_location
import date_rule
import ki_scan_base as base
import ki_scan_db as kdb
import ki_scan_naming as naming
import name_pattern

VERSION_KEY = 'history_schema'
PENDING = 'history_pending'      # file in Programm: runs could not be stored and are still to be added
FIELDS = ('sender', 'sender_short_name', 'document_type', 'subject', 'date', 'period', 'category')
# One list of statements per version. Never change a published version; add a new one, and take a backup before a step
# that changes existing rows. The types money and number are for the extended profile fields (#10).
MIGRATIONS = [
    [
        """CREATE TABLE history_run(
        id TEXT PRIMARY KEY, document_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('analysis', 'correction', 'undo')),
        action TEXT NOT NULL, created_at TEXT NOT NULL, program TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        status TEXT NOT NULL, reason TEXT NOT NULL, path TEXT NOT NULL)""",
        'CREATE INDEX history_run_document ON history_run(document_id)',
        """CREATE TABLE history_value(
        run_id TEXT NOT NULL REFERENCES history_run(id), field TEXT NOT NULL,
        type TEXT NOT NULL CHECK(type IN ('text', 'date', 'period', 'choice', 'sender', 'money', 'number')),
        status TEXT NOT NULL CHECK(status IN ('confirmed', 'uncertain', 'conflicting', 'missing', 'not_applicable')),
        value TEXT, unit TEXT, precision TEXT CHECK(precision IN ('day', 'month', 'year')),
        recognised TEXT, previous TEXT, candidates TEXT NOT NULL,
        method TEXT CHECK(method IN ('ai', 'rule', 'user')), rule TEXT,
        text_source TEXT, page INTEGER, position TEXT,
        proposed_by TEXT, checked_by TEXT, check_result TEXT CHECK(check_result IN ('passed', 'failed')), reason TEXT,
        scope TEXT CHECK(scope IN ('document', 'rule')),
        PRIMARY KEY(run_id, field),
        CHECK((status = 'confirmed') = (value IS NOT NULL)))""",
    ],
    # Version of the list of document types that an analysis used; empty if the list was off.
    ["ALTER TABLE history_run ADD COLUMN document_types TEXT NOT NULL DEFAULT ''"],
    # The filing decision as JSON: rules, facts and reasons; empty without a separate archive.
    ["ALTER TABLE history_run ADD COLUMN decision TEXT NOT NULL DEFAULT ''"],
    # The configuration that an analysis used. Its content is stored once for each version.
    [
        "ALTER TABLE history_run ADD COLUMN configuration TEXT NOT NULL DEFAULT ''",
        'CREATE TABLE history_configuration(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, content TEXT NOT NULL)',
    ],
]
RUN_COLUMNS = (
    'id',
    'document_id',
    'kind',
    'action',
    'created_at',
    'program',
    'source_sha256',
    'status',
    'reason',
    'path',
    'document_types',
    'decision',
    'configuration',
)
VALUE_COLUMNS = (
    'field',
    'type',
    'status',
    'value',
    'unit',
    'precision',
    'recognised',
    'previous',
    'candidates',
    'method',
    'rule',
    'text_source',
    'page',
    'position',
    'proposed_by',
    'checked_by',
    'check_result',
    'reason',
    'scope',
)
TYPES = {'sender': 'sender', 'document_type': 'choice', 'date': 'date', 'period': 'period', 'category': 'choice'}
# Review reasons that do not question the values that were found.
VALUES_HOLD = (
    'IDENTITY_VALID',
    'IDENTITY_VALID_DATE_PENDING',
    'REVIEW_DUPLICATE',
    'REVIEW_SIGNATURE',
    'REVIEW_TECHNICAL',
    'REVIEW_DOCUMENT_TYPE',
    'REVIEW_DATE',
    'REVIEW_DATE_IMPLAUSIBLE',
    'REVIEW_NAME_PATTERN',
)
CONFLICTING_DATE = ('DATUM_OCR_KONFLIKT', 'DATUM_ROLLE_MEHRDEUTIG', 'DATUM_REGEL_UNKLAR')
# Fields in the XMP metadata of a filed document, and their names in `manualFields`.
XMP = {
    'sender': 'provider',
    'sender_short_name': 'fileNameProvider',
    'document_type': 'documentType',
    'subject': 'subjectFull',
    'date': 'documentdate',
    'category': 'archiveRoute',
}
MANUAL = {
    'absender': 'sender',
    'dokumentart': 'document_type',
    'betreff': 'subject',
    'datum': 'date',
    'kategorie': 'category',
}


def _now():
    return dt.datetime.now().astimezone().isoformat(timespec='microseconds')


def _value(field, status, **known):
    entry = dict.fromkeys(VALUE_COLUMNS)
    entry.update({k: v for k, v in known.items() if v not in ('', None)})
    entry.update(field=field, type=TYPES.get(field, 'text'), status=status, candidates=known.get('candidates') or [])
    if status != 'confirmed':
        entry['recognised'] = entry['recognised'] or entry['value']
        entry['value'] = None
    return entry


def _precision(date):
    return {4: 'year', 7: 'month', 10: 'day'}.get(len(date or ''))


# ---------------------------------------------------------------- analysis
def analysis(run_id, document, row, short_name='', **details):
    """The run of one analysed document. `row` is the result of the pipeline; `details` sets more columns."""
    name = _value(
        'sender_short_name',
        'confirmed' if short_name else 'missing',
        value=short_name,
        method='rule' if short_name else None,
    )
    return {
        **_run(run_id, document, 'analysis'),
        'status': row.get('status', ''),
        'document_types': row.get('document_types', ''),
        'decision': json.dumps(row['decision'], sort_keys=True) if row.get('decision') else '',
        **details,
        'values': [*_identity(row), name, _date(row), _period(row), _category(row)],
    }


def _run(run_id, document, kind):
    return {
        **dict.fromkeys(RUN_COLUMNS, ''),
        'id': run_id,
        'document_id': document,
        'kind': kind,
        'created_at': _now(),
        'program': base.BUILD,
    }


def _in_conflict(row):
    return {MANUAL.get(hit.get('feld')) for hit in row.get('ocr_field_conflicts') or []}


def _identity(row):
    index = row.get('index') or {}
    holds = bool(row.get('identity_verified')) and row.get('status') in VALUES_HOLD
    sources = row.get('ocr_sources') or []
    for field, key, ref in (
        ('sender', 'absender', 'sender_ref'),
        ('document_type', 'dokumentart', 'subject_ref'),
        ('subject', 'betreff', 'subject_ref'),
    ):
        value, origin = index.get(key), (row.get('herkunft') or {}).get(key) or {}
        page = origin.get('belegseite')
        candidates = row.get('sender_question') or [] if field == 'sender' else []
        doubt = row.get('dokumentart_konflikt') if field == 'document_type' else None
        pattern = (row.get('namensmuster') or {}) if field == 'subject' else {}
        if doubt:
            candidates = [doubt['vorschlag']] if doubt.get('vorschlag') else []
        if not value:
            yield _value(field, 'missing', check_result='failed' if row.get('model') else None)
            continue
        unknown = field == 'document_type' and row.get('document_type_unknown')
        new_sender = field == 'sender' and 'ABSENDER_NEU' in (row.get('decision') or {}).get('reasons', ())
        if doubt and doubt.get('gegenbeleg') == 'unbelegt':
            status = 'uncertain'        # the document does not name this type, but does not contradict it either
        elif doubt or candidates or field in _in_conflict(row) or pattern.get('status') == 'zweifel':
            status = 'conflicting'
        else:
            status = 'confirmed' if holds and not unknown and not new_sender else 'uncertain'
        yield _value(
            field,
            status,
            value=value,
            recognised=index.get(key + '_original', value),
            candidates=candidates,
            method='rule' if pattern.get('regel') else 'ai',
            rule=pattern.get('regel') or origin.get('aenderungsgrund'),
            page=page,
            position=index.get(ref),
            text_source=sources[page - 1] if page and page <= len(sources) else '',
            proposed_by=origin.get('vorschlag_modell'),
            checked_by=origin.get('gegengeprueft_von'),
            check_result='passed' if status == 'confirmed' else 'failed',
            reason='DOKUMENTART_NICHT_BELEGT' if doubt else 'DOKUMENTART_UNBEKANNT' if unknown else None,
        )


def _date(row):
    index = row.get('index') or {}
    candidates = [
        {'value': c.get('wert'), 'page': c.get('seite'), 'line': c.get('zeile'), 'reading': c.get('lesart')}
        for c in index.get('datum_kandidaten') or []
    ]
    if index.get('date_status') == 'DATE_VALID':
        implausible = row.get('status') == 'REVIEW_DATE_IMPLAUSIBLE'
        valid = row.get('status') in VALUES_HOLD and 'date' not in _in_conflict(row) and not implausible
        page, sources = index.get('date_page'), row.get('ocr_sources') or []
        by_rule = str(index.get('date_source', '')).startswith('regel')
        return _value(
            'date',
            'confirmed' if valid else 'uncertain',
            value=naming.date_value(index),
            precision=index['precision'],
            recognised=index.get('date_quote'),
            candidates=candidates,
            method='rule' if by_rule else 'ai',
            rule=index.get('date_rule'),
            page=page,
            position=f"line {index['date_line']}" if index.get('date_line') else '',
            text_source=sources[page - 1] if page and page <= len(sources) else '',
            proposed_by=row.get('model'),
            check_result='failed' if implausible else 'passed',
            reason='DATUM_UNPLAUSIBEL' if implausible else index.get('date_role'),
        )
    reason = index.get('date_grund')
    proposal = index.get('datum_vorschlag') or {}
    status = 'conflicting' if reason in CONFLICTING_DATE else 'uncertain' if proposal or candidates else 'missing'
    return _value(
        'date',
        status,
        recognised=proposal.get('wert'),
        page=proposal.get('seite'),
        candidates=candidates,
        method='ai' if proposal else None,
        check_result='failed' if candidates else None,
        reason=reason,
    )


def _period(row):
    """The period that a recurring document names, such as the month of a payslip."""
    profile = row.get('namensprofil')
    if not profile:
        return _value('period', 'not_applicable')
    if profile['status'] == 'angewendet':
        doubt = bool(row.get('dokumentart_konflikt'))       # the period follows from the type being a payslip
        return _value(
            'period',
            'uncertain' if doubt else 'confirmed',
            value=profile['periode'],
            precision=_precision(profile['periode']),
            method='rule',
            rule=profile.get('regel', 'payslip'),
            check_result='failed' if doubt else 'passed',
        )
    periods = profile.get('perioden') or []
    return _value(
        'period',
        'conflicting' if periods else 'missing',
        candidates=periods,
        method='rule',
        rule=profile.get('regel', 'payslip'),
        check_result='failed',
    )


def _category(row):
    chosen, proposal = row.get('classified') or {}, row.get('category_proposal') or {}
    steps = row.get('kategorie_entscheidungen') or [{}]
    route = chosen.get('route') or proposal.get('route')
    if not route:
        return _value('category', 'missing', reason=(row.get('freigabe') or {}).get('code'))
    holds = bool(chosen) and row.get('status') in VALUES_HOLD
    by_ai = row.get('category_source', 'ki') == 'ki'
    return _value(
        'category',
        'confirmed' if holds else 'uncertain',
        value=route,
        recognised=chosen.get('entity'),
        method='ai' if by_ai else 'rule',
        rule=steps[-1].get('regel_id') or ('' if by_ai else row['category_source']),
        proposed_by=row.get('category_model') if by_ai else '',
        check_result='passed' if chosen else 'failed',
        reason=(row.get('freigabe') or {}).get('code'),
    )


# ---------------------------------------------------------------- corrections
def correction(entry, root, read_xmp):
    """The runs of a completed correction: one for each document it changed or moved."""
    if 'set_aside' in entry:        # taken out of review; its PDF may be one that must not be opened
        document, reason = entry['set_aside']['document_id'], entry['set_aside']['reason']
        run = {**_run(f"{entry['id']}:{document[:16]}", document, 'correction'), 'action': entry['art'], 'values': []}
        return [{**run, 'status': 'set_aside', 'reason': reason}] if document else []
    before, runs = {}, []
    for step in entry['schritte']:
        if step['art'] == 'sicherung' and step['pfad'].lower().endswith('.pdf'):
            fields = _readable(read_xmp, step['sicherung'])
            before[document_id(fields)] = fields
    stored = [s['nachher'] for s in entry['schritte'] if s['art'] == 'db' and s['bereich'] == 'regeln']
    kinds = {rule['art'] for rule in stored if isinstance(rule, dict) and rule.get('aktiv')}
    by_rule = {{name_pattern.KIND: 'subject', date_rule.KIND: 'date'}.get(kind, 'category') for kind in kinds}
    for path in dict.fromkeys(
        s['pfad'] for s in entry['schritte'] if s['art'] in ('ablage', 'ersetzen') and s.get('erledigt')
    ):
        after = _readable(read_xmp, path)
        document = document_id(after)
        if document:
            values = [
                v
                for v in (
                    _corrected(field, before.get(document, {}), after, 'rule' if field in by_rule else 'document')
                    for field in XMP
                )
                if v
            ]
            runs.append(
                {
                    **_run(f"{entry['id']}:{document[:16]}", document, 'correction'),
                    'action': entry['art'],
                    'status': after.get('archiveStatus', ''),
                    'path': _relative(root, path),
                    'values': values,
                }
            )
    return runs


def _readable(read_xmp, path):
    try:
        return read_xmp(path)
    except (OSError, RuntimeError, SyntaxError):  # not a PDF that MuPDF or the XML parser can read
        return {}


def _corrected(field, before, after, scope):
    """What the user changed or confirmed. A new short name in the file name follows from a changed sender."""
    old, new = before.get(XMP[field], ''), after.get(XMP[field], '')
    manual = {MANUAL.get(f) for f in after.get('manualFields', '').split(',')}
    already = {MANUAL.get(f) for f in before.get('manualFields', '').split(',')}
    if old == new and (field not in manual or field in already):
        return None
    known = {'previous': old, 'method': 'user', 'scope': scope}
    if field == 'date':
        known.update(precision=_precision(new), reason=after.get('documentDateDecision'))
    return _value(field, 'confirmed' if new else 'missing', value=new, **known)


def undo(entry):
    """The runs that record that a correction was undone. The values before it apply again."""
    return [
        {**_run(run['id'] + ':undo', run['document_id'], 'undo'), 'action': entry['art'], 'values': []}
        for run in entry['history']
    ]


def document_id(fields):
    return fields.get('documentId') or fields.get('sourcePartId') or ''


def _relative(root, path):
    try:
        return archive_location.short_path(root, path)
    except ValueError:
        return Path(path).name


# ---------------------------------------------------------------- database
def _migrate(con):
    version = int(kdb._meta_get(con, VERSION_KEY, 0))
    if version > len(MIGRATIONS):
        raise kdb.DbError(f'Entscheidungsverlauf stammt aus einer neueren Version (Schema {version})')
    if version < len(MIGRATIONS):
        for statements in MIGRATIONS[version:]:
            for statement in statements:
                con.execute(statement)
        kdb._meta_set(con, VERSION_KEY, len(MIGRATIONS))


def record(root, runs):
    """Store runs; one that is already stored stays as it is, so this can be repeated after an interruption."""
    if not runs:
        return
    with kdb.connect(root) as con, kdb.write(con):
        _migrate(con)
        for run in runs:
            new = con.execute(
                f"INSERT OR IGNORE INTO history_run({', '.join(RUN_COLUMNS)})"
                f" VALUES({', '.join('?' * len(RUN_COLUMNS))})",
                [run.get(c, '') for c in RUN_COLUMNS],
            ).rowcount
            for value in run['values'] if new else []:
                cells = [
                    json.dumps(v, ensure_ascii=False) if c == 'candidates' else v
                    for c, v in ((c, value[c]) for c in VALUE_COLUMNS)
                ]
                con.execute(
                    f"INSERT INTO history_value(run_id, {', '.join(VALUE_COLUMNS)})"
                    f" VALUES(?, {', '.join('?' * len(VALUE_COLUMNS))})",
                    [run['id'], *cells],
                )


def note_configuration(root, version):
    """Keep the content of a configuration. A locked or damaged database does not stop the run: the next tries again."""
    try:
        with kdb.connect(root) as con, kdb.write(con):
            _migrate(con)
            con.execute(
                'INSERT OR IGNORE INTO history_configuration VALUES(?, ?, ?)', (version.id, _now(), version.content)
            )
    except (sqlite3.Error, kdb.DbError, OSError):
        return


def store(root, runs):
    """Store runs that are already in a journal. The change they describe is complete, so a database that is locked or
    damaged must not make it look failed: the runs are then added later, by `catch_up`."""
    try:
        record(root, runs)
    except (sqlite3.Error, kdb.DbError, OSError):
        (Path(root) / 'Programm' / PENDING).touch()


def catch_up(root):
    """Add the runs that could not be stored. If that fails again, they stay pending."""
    pending = Path(root) / 'Programm' / PENDING
    if not pending.exists():
        return
    try:
        rebuild(root)
        pending.unlink()
    except (sqlite3.Error, kdb.DbError, OSError):
        return


def of_batch(root, journal):
    """The runs in the journal of a batch, with the path at which each document was filed."""
    return [
        {**part['history'], 'path': _relative(root, part['ziel'])}
        for part in journal.get('teile', {}).values()
        if part.get('history') and part.get('ziel')
    ]


def rebuild(root):
    """Restore the history from the journals, for example after the database had to be replaced."""
    program = Path(root) / 'Programm'
    for file in sorted((program / 'Stapel').glob('*.json')):
        record(root, of_batch(root, base.read_json(file, {}) or {}))
    for entry in base.CorrectionJournal(root).entries():
        record(root, entry.get('history', []))
    for file in sorted((program / 'Wiederholungen').glob('*.json')):
        record(root, (base.read_json(file, {}) or {}).get('history', []))


def trace(root, document):
    """All runs of a document, oldest first, each with its values."""
    if not document or not kdb.path(root).is_file():
        return []
    with kdb.connect(root) as con:
        if not kdb._meta_get(con, VERSION_KEY):
            return []
        runs = [
            dict(r)
            for r in con.execute(
                'SELECT * FROM history_run WHERE document_id=? ORDER BY created_at, rowid', (document,)
            )
        ]
        for run in runs:
            rows = con.execute('SELECT * FROM history_value WHERE run_id=? ORDER BY rowid', (run['id'],))
            run['values'] = [dict(r, candidates=json.loads(r['candidates'])) for r in rows]
    return runs


# ---------------------------------------------------------------- display
FIELD_NAMES = {
    'sender': 'Aussteller',
    'sender_short_name': 'Kurzname',
    'document_type': 'Dokumentart',
    'subject': 'Betreff',
    'date': 'Datum',
    'period': 'Zeitraum',
    'category': 'Kategorie',
}
STATUS_NAMES = {
    'confirmed': 'bestaetigt',
    'uncertain': 'unsicher',
    'conflicting': 'widerspruechlich',
    'missing': 'fehlt',
}
KIND_NAMES = {'analysis': 'Analyse', 'correction': 'Korrektur', 'undo': 'Korrektur rueckgaengig'}


def describe(runs):
    """The history as German text for the detail view."""
    lines = []
    for run in runs:
        where = f" -> {run['path']}" if run['path'] else ''
        kind = 'Zurueckgelegt' if run['status'] == 'set_aside' else KIND_NAMES[run['kind']]
        lines.append(
            f"{run['created_at'][:16].replace('T', ' ')} {kind}{where}"
            + (f" ({run['reason']})" if run['reason'] else '')
        )
        if run['configuration']:
            lines.append(f"  Konfiguration: {run['configuration']}")
        lines += [f'  {_describe_value(v)}' for v in run['values'] if v['status'] != 'not_applicable']
    return '\n'.join(lines)


def _describe_value(v):
    text = f"{FIELD_NAMES[v['field']]}: {v['value'] or v['recognised'] or '-'}"
    if v['method'] == 'user':
        changed = v['previous'] not in (None, v['value'])
        note = f"geaendert, vorher {v['previous']}" if changed else 'bestaetigt'
        return f'{text} - vom Benutzer {note}' + (' (als Regel gemerkt)' if v['scope'] == 'rule' else '')
    notes = [STATUS_NAMES[v['status']]]
    if v['value'] and v['recognised'] not in (None, v['value']):
        notes.append(f"gelesen \"{v['recognised']}\"")
    if v['page']:
        notes.append(
            f"Seite {v['page']}" + (f" Zeile {v['position'][5:]}" if (v['position'] or '').startswith('line ') else '')
        )
    if v['rule']:
        notes.append(f"Regel {v['rule']}")
    if v['proposed_by']:
        notes.append(f"Vorschlag {v['proposed_by']}")
    if v['candidates']:
        notes.append(f"{len(v['candidates'])} Kandidat(en)")
    if v['reason'] and v['status'] != 'confirmed':
        notes.append(v['reason'])
    return f"{text} - {', '.join(notes)}"
