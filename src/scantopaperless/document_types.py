"""The list of document types that may appear in a file name (#6).

The AI proposes a type in its own words. The application maps the text to exactly one entry of the list, by its name or
a synonym, or sends the document to review. Nothing is guessed from similar words: "Vertragskuendigung" is no "Vertrag".

The list also says what happens with the period of a recurring document, such as a payslip or an account statement,
and whether the file name starts with the period instead of the document date (D-08).
A new installation has it turned on. Elsewhere it is off until the user turns it on, because the rules of an existing
archive still use the free texts of the AI.
"""

import copy
import functools
import hashlib
import json
import re
from pathlib import Path

import jsonschema

import ki_scan_base as base
import ki_scan_names as names
import ki_scan_naming as naming

FILE = 'document_types.json'
# Period of a recurring document: replaces the subject, is added to a subject without a year, or is not looked for.
PERIODS = ('replace_subject', 'add_to_subject', 'none')
SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['version', 'revision', 'enabled', 'types'],
    'properties': {
        'version': {'const': 1}, 'revision': {'type': 'integer', 'minimum': 1}, 'enabled': {'type': 'boolean'},
        'types': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['name', 'synonyms', 'period', 'active'],
            'properties': {
                'name': {'type': 'string', 'minLength': 2, 'maxLength': 40, 'pattern': r'^[^\W_][\w .&-]*$'},
                'synonyms': {'type': 'array', 'items': {'type': 'string', 'minLength': 2, 'maxLength': 80}},
                'period': {'enum': list(PERIODS)}, 'period_in_front': {'type': 'boolean'},
                'active': {'type': 'boolean'}}}}}}
STARTER = {
    'replace_subject': {
        'Lohnabrechnung': ['Gehaltsabrechnung', 'Salärabrechnung', 'Lohnzettel', 'Gehaltszettel', 'Bulletin de salaire',
                           'Fiche de salaire', 'Busta paga', 'Payslip']},
    'add_to_subject': {
        'Kontoauszug': ['Bankauszug', 'Relevé de compte', 'Estratto conto', 'Bank statement', 'Account statement'],
        'Depotauszug': ['Relevé de dépôt'], 'Kreditkartenabrechnung': [], 'Monatsrechnung': []},
    'none': {
        'Rechnung': ['Facture', 'Fattura', 'Invoice'], 'Beitragsrechnung': [], 'Prämienrechnung': [],
        'Steuerrechnung': [], 'Gutschrift': ['Note de crédit', 'Nota di credito', 'Credit note'],
        'Mahnung': ['Zahlungserinnerung', 'Rappel', 'Reminder'], 'Quittung': ['Zahlungsbestätigung', 'Receipt'],
        'Offerte': ['Angebot', 'Devis', 'Offerta', 'Quotation'], 'Abrechnung': ['Décompte'], 'Lohnausweis': [],
        'Police': ['Versicherungspolice', "Police d'assurance", 'Insurance policy'], 'Versicherungsschein': [],
        'Nachtrag': [], 'Vertrag': ['Contrat', 'Contratto', 'Contract', 'Agreement'], 'Arbeitsvertrag': [],
        'Kündigung': [], 'Bestätigung': [], 'Bescheinigung': ['Attestation', 'Certificate'], 'Arbeitszeugnis': [],
        'Steuererklärung': [], 'Steuerveranlagung': ['Veranlagungsverfügung'], 'Steuerbescheid': [],
        'Grundsteuerbescheid': [], 'Bescheid': [], 'Verfügung': [], 'Arztbericht': [],
        'Schreiben': ['Brief', 'Lettre', 'Lettera', 'Letter']}}

REPAIR = (f'Bitte die Datei Programm\\{FILE} aus einer Sicherung zurueckholen. Ohne diese Datei gilt wieder die '
          'mitgelieferte Liste, ausgeschaltet und ohne eigene Eintraege.')


class DocumentTypesError(ValueError):
    """The list, or a change to it, is not valid. The text is for the user."""


class DocumentTypes:
    """A valid list. A change checks the whole list first and leaves it as it was if the result is not valid."""

    def __init__(self, data):
        self.by_term = _check(data)
        self.data = data

    @property
    def entries(self):
        return self.data['types']

    @property
    def names(self):
        """Names of the active types, for a choice."""
        return sorted((e['name'] for e in self.entries if e['active']), key=naming.fold)

    @property
    def reference(self):
        """Revision and checksum: after an undo, two different lists can have the same revision."""
        content = json.dumps(self.entries, sort_keys=True).encode()
        return f"{self.data['revision']}-{hashlib.sha256(content).hexdigest()[:8]}"

    def entry(self, name):
        found = next((e for e in self.entries if names.tnorm(e['name']) == names.tnorm(name)), None)
        if found is None:
            raise DocumentTypesError(f'Dokumentart "{name}" gibt es nicht')
        return found

    def match(self, text):
        """The active entry for a type in the words of the AI, otherwise None. Numbers after it do not matter."""
        found = self.by_term.get(names.tnorm(text))
        if found is None:
            text = re.sub(r'(?:[\s,]+(?:nr\.?|no\.?|nummer|[\d./-]*\d))+\s*$', '', text, flags=re.IGNORECASE)
            found = self.by_term.get(names.tnorm(text))
        return found if found and found['active'] else None

    # ------------------------------------------------------------ changes by the user
    def _change(self, change):
        data = copy.deepcopy(self.data)
        change(DocumentTypes(data))
        self.__init__(data)

    def put(self, name, synonyms=(), period='none', active=True, period_in_front=False):
        """Add a type, or change the one with this name."""
        name, synonyms = name.strip(), list(dict.fromkeys(s.strip() for s in synonyms if s.strip()))
        new = {'name': name, 'synonyms': synonyms, 'period': period, 'active': active,
               'period_in_front': period_in_front}

        def change(types):
            at = next((i for i, e in enumerate(types.entries) if names.tnorm(e['name']) == names.tnorm(name)), None)
            types.entries[len(types.entries) if at is None else at:None if at is None else at + 1] = [new]
        self._change(change)

    def rename(self, name, new):
        """The old name stays as a synonym, so that the AI's word for it is still recognised."""
        def change(types):
            entry, old = types.entry(name), types.entry(name)['name']
            entry['name'] = new.strip()
            entry['synonyms'] = [s for s in entry['synonyms'] if names.tnorm(s) != names.tnorm(new)]
            if names.tnorm(old) != names.tnorm(new):
                entry['synonyms'].append(old)
        self._change(change)

    def merge(self, name, target):
        """Remove a type; its name and synonyms then stand for the target."""
        def change(types):
            source, into = types.entry(name), types.entry(target)
            if source is into:
                raise DocumentTypesError('Eine Dokumentart kann nicht mit sich selbst zusammengefuehrt werden')
            types.entries.remove(source)
            into['synonyms'] += [source['name'], *source['synonyms']]
        self._change(change)

    # ------------------------------------------------------------ period
    def period_profile(self, name, subject, pages):
        """What the period of the document means for its subject; None if the type has none.

        The period only comes from an explicit statement in the document, never from its date.
        """
        entry = self.match(name)
        if entry is None or entry['period'] == 'none':
            return None
        if reversed_range := naming.reversed_period(pages):
            return {'status': 'ungueltig', 'zeitraum': reversed_range, 'regel': entry['name']}
        periods = naming.document_periods(pages, [entry['name'], *entry['synonyms']])
        replaces, in_front = entry['period'] == 'replace_subject', entry.get('period_in_front', False)
        found = [f'{naming.MONTH_NAMES[month - 1]} {year}' for year, month in periods]
        if len(periods) != 1:
            status = 'ohne_periode' if not periods else 'widerspruch' if replaces or in_front else 'mehrdeutig'
            return {'status': status, 'perioden': found, 'regel': entry['name']}
        periode = '{:04d}-{:02d}'.format(*periods[0])
        month = periods[0][1]
        if in_front:
            subject = entry['name'] if replaces else without_month(subject, periode) or entry['name']
        elif replaces:
            subject = f"{entry['name']} {found[0]}"
        elif not re.search(r'(?<!\d)(?:19|20)\d\d(?!\d)', subject):
            known = {naming.fold(w) for w in naming.words(subject)}
            if not known & {naming.fold(m) for m in naming.MONTH_NAMES if m != naming.MONTH_NAMES[month - 1]}:
                subject = ' '.join([subject, *(w for w in found[0].split() if naming.fold(w) not in known)])
        return {'status': 'angewendet', 'periode': periode, 'betreff': subject,
                'regel': entry['name'], 'in_front': in_front}

    def not_needed(self, name, pages):
        """Fields that the file name of this document takes from its period. It is filed without them, and the AI is not
        asked again for them. Date, sender, document type and subject are needed in every other case."""
        profile = self.period_profile(name, '', pages) or {}
        if profile.get('status') != 'angewendet':
            return set()
        replaced = {'betreff'} if self.match(name)['period'] == 'replace_subject' else set()
        return replaced | ({'datum'} if profile['in_front'] else set())

    def date_in_front(self, name, pages):
        """The period (YYYY-MM) that the file name of this document starts with, or '' for the document date."""
        profile = self.period_profile(name, '', pages) or {}
        return profile['periode'] if profile.get('in_front') else ''


def without_month(subject, period):
    """The subject without the month (YYYY-MM) that already stands at the start of the file name.

    The month stays if it belongs to a full date ("25.03.2026", "25. März 2026") or to a number ("Nr. 3/2026").
    """
    year, month = (int(part) for part in period.split('-'))
    names_of_month = '|'.join(word for word, number in naming.MONTH_NUMBERS.items() if number == month)
    pattern = (r'(?:\b(?:für|fuer|per|vom)\s+)?'
               r'(?<!\d[./-])(?<!\d\.\s)(?<!nr\.)(?<!nr\s)(?<!nr\.\s)(?<!no\.\s)(?<!nummer\s)'
               rf'(?:\b(?:{names_of_month})\s+|(?<!\d)0?{month}\s*[./]\s*){year}\b')
    text = re.sub(pattern, ' ', subject, flags=re.IGNORECASE)
    return ' '.join(text.split()).strip(' -–,:')


def _check(data):
    """Raise DocumentTypesError for a list that is not valid; otherwise return its entries by name and synonym."""
    try:
        jsonschema.validate(data, SCHEMA)
    except jsonschema.ValidationError as exc:
        where = '/'.join(str(p) for p in exc.absolute_path)
        raise DocumentTypesError(f'Liste der Dokumentarten ist ungueltig ({where or "Aufbau"}): '
                                 + exc.message[:200]) from exc
    by_term = {}
    for entry in data['types']:
        if entry.get('period_in_front') and entry['period'] == 'none':
            raise DocumentTypesError(f'"{entry["name"]}": Der Zeitraum kann nur vorne stehen, wenn er verwendet wird')
        for term in (entry['name'], *entry['synonyms']):
            key = names.tnorm(term)
            if not key:
                raise DocumentTypesError(f'"{term}" enthaelt keine Buchstaben')
            if key in by_term:
                other = by_term[key]['name']
                raise DocumentTypesError(f'"{term}" kommt mehrfach vor: bei "{other}" und "{entry["name"]}"')
            by_term[key] = entry
    return by_term


def starter():
    types = [{'name': name, 'synonyms': list(synonyms), 'period': period, 'active': True}
             for period, group in STARTER.items() for name, synonyms in group.items()]
    return {'version': 1, 'revision': 1, 'enabled': False,
            'types': sorted(types, key=lambda e: naming.fold(e['name']))}


def read(root):
    """The list of this installation, or the starter list. An unreadable file is an error, never an empty list."""
    path = Path(root) / 'Programm' / FILE
    if not path.is_file():
        return DocumentTypes(starter())
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise DocumentTypesError(f'Liste der Dokumentarten ist nicht lesbar ({type(exc).__name__}). {REPAIR}') from exc
    try:
        return DocumentTypes(data)
    except DocumentTypesError as exc:
        raise DocumentTypesError(f'{exc}. {REPAIR}') from exc


def load(root):
    """The list if it is in use, otherwise None."""
    types = read(root)
    return types if types.data['enabled'] else None


def in_use(root):
    """Like `load`, but only whether the list is in use; quick enough to ask for every file name."""
    path = Path(root) / 'Programm' / FILE
    try:
        state = path.stat()
    except OSError:
        return False
    return _in_use(root, state.st_mtime_ns, state.st_size)


@functools.lru_cache(maxsize=8)
def _in_use(root, _changed, _size):
    return load(root) is not None


def save(root, types, description):
    """Store a changed list with the next revision. It can be undone in the tab for corrections."""
    base.assert_writable(root)
    path = Path(root) / 'Programm' / FILE
    data = {**types.data, 'revision': types.data['revision'] + 1}
    _check(data)
    with base.CorrectionJournal(root).transaction('dokumentarten', description) as tx:
        tx.json_file(path, lambda: base.atomic_json(path, data))
    types.data['revision'] = data['revision']
