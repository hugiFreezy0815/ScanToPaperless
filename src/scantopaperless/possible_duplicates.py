"""Recognise a document that was probably filed before, from another scan or download (#4).

The bytes differ, so only the content can tell. A match is never merged or dropped: the document goes to review.
"""

import re
from collections import Counter
from pathlib import Path

import pymupdf

# Measured with simulated scans of one page (rotation, blur, noise): the same letter again has 0.99 or more of the words
# and all numbers in common; another invoice of the same sender and day at most 0.93 of the numbers.
SAME_WORDS = 0.9
SAME_NUMBERS = 0.95


def find(pdf, stem, files):
    """The first of `files` with the same date and sender in its name and nearly the same text as `pdf`, or None.

    A signed scan, for example, has no text to compare. Then a file that would get the same name counts as a match.
    """
    date_and_sender = '_'.join(stem.split('_', 2)[:2]) + '_'
    text = None
    for other in files:
        if not Path(other).name.startswith(date_and_sender):
            continue
        text = text or _text(pdf)
        try:
            other_text = _text(other)
        except (OSError, RuntimeError):     # deleted or damaged since: nothing to compare with
            continue
        if is_same(text, other_text) or (_same_name(stem, other) and not (_words(text) and _words(other_text))):
            return other
    return None


def _same_name(stem, other):
    """True if `other` has this name, also with the number of a further copy (_002)."""
    return re.fullmatch(re.escape(stem) + r'(_\d{3})?', Path(other).stem) is not None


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
