"""Change a PDF without touching its original bytes (ADR-0003).

The copy starts as a byte copy and the changes are appended (incremental save). A digital signature covers the bytes it
was made for, so it stays intact. Changing page content would still show up as a change after signing; callers must
leave the pages of a signed file alone.
"""

import re
import shutil
from contextlib import contextmanager, suppress
from pathlib import Path

import pymupdf

CHUNK = 1 << 20
UNUSED_NUMBER = (RuntimeError, pymupdf.mupdf.FzErrorBase)    # reading an object number the file does not use


class SignatureLockedError(RuntimeError):
    """The signature allows no change at all, not even added metadata."""

    def __init__(self):
        super().__init__('Die Signatur dieses PDFs erlaubt keine Aenderung, auch keine Metadaten')


def is_signed(doc):
    """True if a signature field is filled in. The flag for it (SigFlags) is optional and also set for empty fields."""
    for xref in range(1, doc.xref_length()):
        with suppress(*UNUSED_NUMBER):
            if doc.xref_get_key(xref, 'V/ByteRange')[0] != 'null':
                return True
    return False


def can_append(doc):
    """False if the file had to be repaired. Some faults only show when an object is read, so read all of them first."""
    for xref in range(1, doc.xref_length()):
        with suppress(*UNUSED_NUMBER):
            doc.xref_object(xref)
    return bool(doc.can_save_incrementally())


def allows_updates(doc):
    """False if the author certified the document with 'no changes allowed' (DocMDP, permission 1)."""
    if doc.xref_get_key(doc.pdf_catalog(), 'Perms/DocMDP')[0] == 'null':
        return True
    kind, value = doc.xref_get_key(doc.pdf_catalog(), 'Perms/DocMDP')
    text = value if kind != 'xref' else doc.xref_get_key(int(value.split()[0]), 'Reference')[1]
    for _ in range(3):   # the reference, its entries and their parameters may each be separate objects
        text = re.sub(r'/Data\s+\d+\s+\d+\s+R', '', text)   # points to the whole document
        text = re.sub(r'\b(\d+)\s+\d+\s+R\b', lambda m: doc.xref_object(int(m[1]), compressed=True), text)
    return not re.search(r'/P\s+1\b', text)


@contextmanager
def changed_copy(src, dest):
    """Yield a copy of src for changes and save it as dest on leaving. After an error there is no dest."""
    src, dest = Path(src), Path(dest)
    shutil.copyfile(src, dest)
    try:
        with pymupdf.open(dest) as doc:
            append = can_append(doc)
            if is_signed(doc) and not (append and allows_updates(doc)):
                raise SignatureLockedError
            if append:
                yield doc
                doc.save(str(dest), incremental=True, encryption=pymupdf.PDF_ENCRYPT_KEEP, deflate=True)
        if append:
            if not _starts_with(dest, src):
                raise RuntimeError('Original bytes changed while saving')
        else:   # a file that had to be repaired on opening has no intact bytes to append to
            with pymupdf.open(src) as doc:
                yield doc
                doc.save(dest, garbage=3, deflate=True)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def _starts_with(path, start):
    with path.open('rb') as whole, start.open('rb') as first:
        while block := first.read(CHUNK):
            if whole.read(len(block)) != block:
                return False
    return True
