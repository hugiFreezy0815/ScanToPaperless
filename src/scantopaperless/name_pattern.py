"""Patterns for the subject in file names: one sender and one document type always get the same wording (#9).

A pattern such as "Hausrat {Jahr}" is a rule that the user confirmed. It is stored with the rules for categories and can
be undone, revoked and restored like them. If the recognised subject says more than the pattern, if the document names
another product, or if it does not state the month or year, the document goes to review.
"""

import re

import ki_scan_learning as learning
import ki_scan_naming as naming
import pdf_fields

KIND = 'namensmuster'       # kind of the rule
PERIOD, YEAR = '{Zeitraum}', '{Jahr}'
MAX_LENGTH = 60
SHORTEST_START = 5      # shorter words stand only for themselves
# Words that say nothing about the subject.
NEUTRAL = {'fuer', 'vom', 'von', 'per', 'der', 'die', 'das', 'den', 'des', 'und', 'zum', 'zur', 'am', 'im', 'in', 'nr',
           'nummer', 'monat', 'jahr', 'zeitraum', 'periode', *map(naming.fold, naming.MONTH_NUMBERS)}
# Endings that do not change the subject: "Hausrat" also stands for "Hausratversicherung", but "Kredit" not for
# "Kreditkarte". These words also say nothing about the subject when they stand alone.
GENERAL = ('versicherung', 'police', 'vertrag', 'rechnung', 'abrechnung', 'auszug', 'bescheid', 'erklaerung', 'praemie',
           'beitrag', 'gebuehr', 'kosten', 'verbrauch')
# A longer word with one of these endings names a product, unless it only says how to pay or who the customer is.
PRODUCTS = ('versicherung', 'karte', 'konto', 'kredit', 'depot')
NO_PRODUCTS = {'bankkonto', 'postkonto', 'kundenkonto', 'kundenkarte', 'versicherungskarte'}
FREQUENCY = ('monats', 'quartals', 'halbjahres', 'jahres')
_MONTH = r'\b(' + '|'.join(sorted(naming.MONTH_NUMBERS, key=len, reverse=True)) + r')\s+((?:19|20)\d\d)\b'
_YEAR = r'(?<!\d)(?:19|20)\d\d(?!\d)'


def problem(pattern):
    """Why this pattern cannot be used, or ''."""
    fixed = pattern.replace(PERIOD, ' ', 1).replace(YEAR, ' ', 1)
    if pdf_fields.clean(pattern) != ' '.join(pattern.split()):
        return 'Das Muster enthaelt unzulaessige Zeichen.'
    if '{' in fixed or '}' in fixed or (PERIOD in pattern and YEAR in pattern):
        return f'Erlaubt ist einmal {PERIOD} (Monat und Jahr) oder {YEAR}.'
    if re.search(r'\d{4}', fixed) or _plain(fixed) & set(map(naming.fold, naming.MONTH_NUMBERS)):
        return f'Statt eines festen Monats oder Jahres {PERIOD} oder {YEAR} schreiben.'
    if not naming.words(fixed) and (fixed.strip() or fixed == pattern):
        return 'Das Muster ist leer.'
    if len(pattern) > MAX_LENGTH:
        return f'Das Muster darf hoechstens {MAX_LENGTH} Zeichen haben.'
    return ''


def suggest(subject):
    """A pattern made of the subject of one document: month and year become places, other numbers are left out."""
    pattern, found = re.subn(_MONTH, PERIOD, subject, count=1, flags=re.IGNORECASE)
    if not found:
        pattern = re.sub(_YEAR, YEAR, subject, count=1)
    pattern = re.sub(r'\([^()]*\d[^()]*\)', ' ', pattern)
    return ' '.join(w for w in pattern.split() if not re.search(r'\d', w))


def rules(data):
    """The patterns in use, by number of the rule."""
    return {rid: r for rid, r in learning.active_rules(data).items() if r['art'] == KIND}


def create(tx, sender, kind, pattern, replaces=''):
    """Store a confirmed pattern in a correction. One with the same fixed words, or the rule `replaces`, ends."""
    pattern = ' '.join(pattern.split())
    if text := problem(pattern):
        raise ValueError(text)
    return learning.store_rule(tx, {'art': KIND, 'aussteller': sender, 'dokumentart': kind, 'muster': pattern},
                               lambda old: same_words(old['muster'], pattern), replaces)


def same_words(one, other):
    return _fixed(one) == _fixed(other)


def find(patterns, index, pages, scope):
    """What the patterns mean for a document with these values: None, or a dict with `status` "angewendet" or "zweifel".

    "angewendet" comes with the new subject (`betreff`), "zweifel" with the reason for the review (`text`)."""
    sender, kind, subject = index['absender'], index['dokumentart'], index['betreff']
    own = {rid: r for rid, r in patterns.items() if scope.covers(r, sender, kind)}
    if not own:
        return None
    terms = _terms(kind, scope.types)
    named, text = _plain(subject), _plain(' '.join(pages))
    general = {start + word for start in ('', *FREQUENCY) for word in GENERAL}
    other = {w for w in named - NEUTRAL - _plain(sender) - terms - general if not w.isdigit()}
    fits, possible = {}, {}
    for rid, rule in own.items():
        fixed = _fixed(rule['muster'])
        if fixed and _contains(named, fixed) or not other and _contains(text, fixed):
            fits[rid] = fixed
        elif _contains(text, fixed):
            possible[rid] = fixed
    fits = {rid: fixed for rid, fixed in fits.items() if not any(fixed < more for more in fits.values())}
    if len(fits) != 1:
        if not fits and not possible:
            return None
        found = ', '.join(f'"{own[rid]["muster"]}"' for rid in fits or possible)
        reason = f'Mehrere Namensmuster passen: {found}' if fits else \
            f'Betreff "{subject}" weicht vom Namensmuster {found} ab'
        return {'status': 'zweifel', 'text': f'{reason} - bitte Betreff bestaetigen'}
    [(rid, fixed)] = fits.items()
    pattern = own[rid]['muster']
    if more := _more(named, text, other, fixed, _plain(sender) | terms):
        return {'status': 'zweifel', 'text': f'{more} als das Namensmuster "{pattern}" - bitte Betreff bestaetigen'}
    value = _value(pattern, subject, pages, sorted(terms))
    if value is None:
        what = 'keinen eindeutigen Monat' if PERIOD in pattern else 'kein eindeutiges Jahr'
        return {'status': 'zweifel', 'text': f'Das Dokument nennt {what} fuer das Namensmuster "{pattern}" - '
                                             'bitte Betreff bestaetigen'}
    return {'status': 'angewendet', 'regel': rid, 'muster': pattern, 'betreff': fill(pattern, value) or kind}


def _more(named, text, other, fixed, known):
    """What the subject, or a document whose subject does not name the pattern, says beyond the pattern, or ''."""
    if not fixed:
        return ''
    if _contains(named, fixed):
        found, where = other, 'Der Betreff nennt auch'
    else:
        found, where = {w for w in text - known - NO_PRODUCTS if w.endswith(PRODUCTS) and w not in PRODUCTS}, \
            'Das Dokument nennt auch'
    found = sorted(w for w in found if not any(_stands_for(f, w) for f in fixed))
    return f'{where} "{", ".join(found)}", also mehr' if found else ''


def fill(pattern, value):
    return ' '.join(pattern.replace(PERIOD, value).replace(YEAR, value).split())


def _value(pattern, subject, pages, terms):
    """The month or year for the pattern, '' if it needs none, None if the document does not state exactly one."""
    if PERIOD not in pattern and YEAR not in pattern:
        return ''
    text = ' '.join(' '.join(pages).split())
    periods = naming.document_periods(pages, terms)
    if not periods:
        stated = set(_months(text))
        periods = [p for p in dict.fromkeys(_months(subject)) if p in stated] or _in_heading(pattern, pages, terms)
    if PERIOD in pattern:
        return f'{naming.MONTH_NAMES[periods[0][1] - 1]} {periods[0][0]}' if len(periods) == 1 else None
    years = set(re.findall(_YEAR, subject)) & set(re.findall(_YEAR, text)) or {str(p[0]) for p in periods}
    return years.pop() if len(years) == 1 else None


def _in_heading(pattern, pages, terms):
    """Months behind nothing but the type and words of the pattern, as in "Kontoauszug Girokonto Maerz 2026"."""
    known, found = _plain(' '.join(terms)), set()
    for line in (line for page in pages[:2] for line in page.splitlines()):
        for hit in re.finditer(_MONTH, line, re.IGNORECASE):
            before = _plain(line[:hit.start()])
            if before & known and before <= known | _fixed(pattern) | NEUTRAL:
                found.update(_months(hit.group()))
    return sorted(found)


def _months(text):
    found = re.findall(_MONTH, text, re.IGNORECASE)
    return [(int(year), naming.MONTH_NUMBERS[month.lower()]) for month, year in found]


def _plain(text):
    return {naming.fold(word) for word in naming.words(text)}


def _fixed(pattern):
    return _plain(pattern.replace(PERIOD, ' ').replace(YEAR, ' '))


def _contains(words, fixed):
    return all(any(_stands_for(f, w) for w in words) for f in fixed)


def _stands_for(fixed, word):
    """Whether a word of the pattern also means this word of the document."""
    return word == fixed or len(fixed) >= SHORTEST_START and word.startswith(fixed) \
        and word[len(fixed):].removeprefix('s') in GENERAL


def _terms(kind, types):
    """All words for this document type, also with a frequency in front ("Monatsrechnung")."""
    entry = types.match(kind) if types else None
    words = _plain(' '.join([kind, *([entry['name'], *entry['synonyms']] if entry else [])]))
    return words | {start + word for start in FREQUENCY for word in words}


def example(pattern, subject):
    """The subject that this pattern gives for a document like the one with this subject."""
    value = _value(pattern, subject, [subject], [])
    return fill(pattern, ('Januar 2026' if PERIOD in pattern else '2026') if value is None else value)
