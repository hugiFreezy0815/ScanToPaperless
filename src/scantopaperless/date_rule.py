"""Rules for the date of a document: one sender and one document type always take it from behind the same label (#9).

The user confirms a label such as "Abrechnung per". If exactly one date stands behind it, or below it, this is the date
of the document, without asking the AI. Otherwise the date stays open, and what the AI finds is only a proposal.
"""

import datetime as dt
import re

import ki_scan_core as core
import ki_scan_learning as learning
import pdf_fields

KIND = 'datumsregel'        # kind of the rule
MAX_LENGTH, MAX_WORDS = 40, 4


def problem(label):
    """Why this label cannot be used, or ''."""
    words = _words(label)
    if pdf_fields.clean(label) != ' '.join(label.split()):
        return 'Die Beschriftung enthaelt unzulaessige Zeichen.'
    if any(re.search(r'\d', word) for word in words):
        return 'Die Beschriftung darf keine Ziffern enthalten.'
    if not any(len(word) > 1 for word in words):
        return 'Bitte die Woerter eintragen, die direkt vor oder ueber dem Datum stehen.'
    return f'Die Beschriftung darf hoechstens {MAX_LENGTH} Zeichen haben.' if len(label) > MAX_LENGTH else ''


def suggest(pages, date):
    """The words in front of the first place where this date stands, or ''."""
    for found, texts in _dates(pages):
        for text in texts if found['value'] == date else ():
            part = [p for p in re.split(r'[,;|()]', text) if _words(p)][-1:]
            words = re.findall(r'[^\W_]+', part[0]) if part else []
            last_number = max((i for i, word in enumerate(words) if re.search(r'\d', word)), default=-1)
            label = ' '.join(words[last_number + 1:][-MAX_WORDS:])
            if not problem(label):
                return label
    return ''


def rules(data):
    """The date rules in use, by number of the rule."""
    return {rid: r for rid, r in learning.active_rules(data).items() if r['art'] == KIND}


def create(tx, sender, kind, label, replaces=''):
    """Store a confirmed label in a correction. The one before it for this sender and type, or `replaces`, ends."""
    label = ' '.join(label.split())
    if text := problem(label):
        raise ValueError(text)
    return learning.store_rule(tx, {'art': KIND, 'aussteller': sender, 'dokumentart': kind, 'beschriftung': label},
                               replaces=replaces)


def values(label, pages):
    """The dates behind this label on the pages of the main document, as YYYY-MM-DD with 00 for an unknown part."""
    return list(dict.fromkeys(found['value'] for found in _labelled(label, pages)))


def find(stored, scope, index, pages, alt_pages=None):
    """The date that the rules give for a document, in the form of core.date_search; None if there is no rule for it."""
    own = {rid: r for rid, r in stored.items() if scope.covers(r, index['absender'], index['dokumentart'])}
    if not own:
        return None
    found = {hit['value']: (rid, hit) for rid, r in own.items() for hit in _labelled(r['beschriftung'], pages)}
    if len(found) != 1:
        return core.pending('DATUM_REGEL_UNKLAR')
    [(value, (rid, hit))] = found.items()
    other = {v for r in own.values() for v in values(r['beschriftung'], alt_pages or [])}
    if other and other != {value}:
        return core.pending('DATUM_OCR_KONFLIKT')
    year, month, day = map(int, value.split('-'))
    if dt.date(year, month or 1, day or 1) > dt.date.today():
        return core.pending('DATUM_IN_ZUKUNFT')
    return {'datum': value, 'precision': hit['precision'], 'date_role': 'issue', 'date_status': 'DATE_VALID',
            'date_page': hit['page'], 'date_line': hit['zeile'], 'date_context': hit['context'],
            'date_source': 'regel', 'date_rule': rid}


def _labelled(label, pages):
    wanted = _words(label)
    return [found for found, texts in _dates(pages) if any(_words(text)[-len(wanted):] == wanted for text in texts)]


def _dates(pages):
    """Each date of the main document with the texts that may be its label."""
    for found in core.date_candidates(pages):
        page = pages[found['page'] - 1]
        if core.attachment_page(page):
            continue
        plain = core.normalize(page)
        # As printed, unless a letter such as the German sharp s makes the plain line longer.
        lines = [raw if len(raw) == len(line) else line
                 for raw, line in zip(page.split('\n'), plain.split('\n'), strict=True)]
        yield found, _in_front(lines, found['zeile'] - 1, found['_pos'] - plain.rfind('\n', 0, found['_pos']) - 1)


def _in_front(lines, row, column):
    """The text in front of a date in its line, the head of its column, or the line above if the date stands alone."""
    left = lines[row][:column]
    texts = [left] if left.strip() else []
    above = next((line for line in reversed(lines[max(0, row - 1 - core.LABEL_MAX_GAP):row]) if line.strip()), '')
    head, cells = _cells(above), _cells(lines[row])
    if 1 < len(head) == len(cells):
        place = len(_cells(left))
        texts += head[place:place + 1]
    elif not texts and len(head) == len(cells) == 1:
        texts = head
    return texts


def _cells(line):
    return [cell for cell in core.CELL_SPLIT.split(line.strip()) if cell]


def _words(text):
    """Comparable words: "Fälligkeit" and "Faelligkeit" are the same."""
    return [re.sub('([aou])e', r'\1', word) for word in re.findall(r'[^\W_]+', core.normalize(text))]
