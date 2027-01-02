"""Recognise a document that was probably processed before, from another scan or download (#4).

The bytes differ, so only the content can tell. A match is never merged or dropped: the document goes to review.
"""

import re
from collections import Counter

import pymupdf

import ki_scan_naming as naming

# Measured with simulated scans of one page (rotation, blur, noise): the same letter again has 0.99 or more of the words
# and all numbers in common; another invoice of the same sender and day at most 0.93 of the numbers.
SAME_WORDS = 0.9
SAME_NUMBERS = 0.95


def find(pdf, stem, files, date='', date_of=None):
    """The first of `files` with the same date and sender in its name and nearly the same text as `pdf`, or None.

    A signed scan, for example, has no text to compare. Then a file that would get the same name counts as a match.
    A name can start with the period instead of the document date. So `date`, the document date of `pdf`, counts too,
    and `date_of(file)` returns the one of a file whose name starts with a month.
    `files` are pairs of a path and the name to compare, because some files in review do not have such a name yet.
    """
    sender = stem.split('_', 2)[1]
    text = None
    dates = {naming.name_date(stem), naming.name_date(f'{date}_')} - {''}
    for other, name in files:
        if name.split('_', 2)[1:2] != [sender]:
            continue
        named = naming.name_date(name)
        if named not in dates and date_of and named.endswith('-00'):
            named = naming.name_date(f'{date_of(other)}_')
        if named not in dates:
            continue
        text = text or _text(pdf)
        try:
            other_text = _text(other)
        except (OSError, RuntimeError):     # deleted or damaged since: nothing to compare with
            continue
        if is_same(text, other_text) or (_same_name(stem, name) and not (_words(text) and _words(other_text))):
            return other
    return None


def _same_name(stem, other):
    """True if `other` is this name, also with the number of a further copy (_002)."""
    name, wanted = other.split('_', 1)[1], stem.split('_', 1)[1]
    return re.fullmatch(re.escape(wanted) + r'(_\d{3})?', name) is not None


def is_same(text, other):
    words, others = _words(text), _words(other)
    return (_overlap(words, others) >= SAME_WORDS
            and _overlap(_numbers(words), _numbers(others), if_empty=1) >= SAME_NUMBERS)


def _text(pdf):
    with pymupdf.open(pdf) as doc:
        return '\n'.join(page.get_text() for page in doc)


def _words(text):
    return Counter(re.findall(r'\w+', text.casefold()))


def _numbers(words):
    return Counter({word: count for word, count in words.items() if any(c.isdigit() for c in word)})


def _overlap(a, b, if_empty=0):
    """Share of the entries that both have, from 0 to 1."""
    total = a.total() + b.total()
    return 2 * (a & b).total() / total if total else if_empty
