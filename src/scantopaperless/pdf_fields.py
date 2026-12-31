"""Values for the metadata of a filed PDF: cleaned text, and the fields that every PDF reader shows (#8, #14)."""

import re
import unicodedata

MAX_LENGTH = 300
SHOWN = ('provider', 'documentType', 'subject', 'subjectFull', 'documentdate', 'category', 'subcategory')
PATH_PARTS = re.compile(r'\b[A-Za-z]:[\\/]|\.{2,}[\\/]+|[\\/]+\.{2,}|\\')     # C:\  ../  /..  \


def printable(text):
    """The text without characters that are invisible or not allowed in XML."""
    return ''.join(' ' if c in '\t\n\r\v\f' else c for c in text
                   if c in '\t\n\r\v\f' or unicodedata.category(c)[0] != 'C')


def clean(value):
    """A recognised or typed value on one line, without parts of a path that could mislead a later reader.

    A plain slash stays, because it is common in numbers ("Nr. 4/2026").
    """
    text = ' '.join(PATH_PARTS.sub(' ', unicodedata.normalize('NFC', printable(value))).split())
    return text if len(text) <= MAX_LENGTH else text[:MAX_LENGTH + 1].rpartition(' ')[0] or text[:MAX_LENGTH]


def clean_tags(value):
    """Tags separated by commas. Each one is cleaned on its own, so that a long list loses none."""
    return ','.join(tag for tag in map(clean, value.split(',')) if tag)


def clean_identity(index):
    """Clean the values that name a document, in place. A subject that was only a path becomes the document type."""
    for field in ('absender', 'dokumentart', 'betreff'):
        index[field] = clean(index[field]) or (index['dokumentart'] if field == 'betreff' else index[field])


def standard(fields):
    """Title, author, subject and keywords of a PDF from its metadata fields."""
    keywords = (fields.get(k) for k in ('category', 'subcategory', 'documentType', 'provider'))
    return {'title': fields.get('subjectFull') or fields.get('subject', ''), 'author': fields.get('provider', ''),
            'subject': fields.get('documentType', ''),
            'keywords': '; '.join(k for k in (*keywords, fields.get('documentdate', '')[:4]) if k)}
