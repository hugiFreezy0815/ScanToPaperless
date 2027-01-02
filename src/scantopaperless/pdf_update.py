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


class EncryptedError(RuntimeError):
    """An encrypted PDF stays as it is, also if it opens without a password (ADR-0003)."""

    def __init__(self):
        super().__init__('Verschluesselte PDFs werden nicht geaendert - '
                         'ohne Schutz speichern und neu in den Eingang legen')


def is_encrypted(doc):
    """True also for a PDF that opens without a password but restricts printing or copying."""
    return bool(doc.needs_pass) or doc.xref_get_key(-1, 'Encrypt')[0] != 'null'


def _signature_fields(doc):
    """Object numbers of the filled signature fields. SigFlags does not help: optional, and set for empty fields."""
    for xref in range(1, doc.xref_length()):
        with suppress(*UNUSED_NUMBER):
            if doc.xref_get_key(xref, 'V/ByteRange')[0] != 'null':
                yield xref


def is_signed(doc):
    """True if a signature field is filled in, whether or not the signature is still intact."""
    return any(True for _ in _signature_fields(doc))


def can_append(doc):
    """False if the file had to be repaired. Some faults only show when an object is read, so read all of them first."""
    for xref in range(1, doc.xref_length()):
        with suppress(*UNUSED_NUMBER):
            doc.xref_object(xref)
    return bool(doc.can_save_incrementally())


def allows_updates(doc):
    """False if a signature allows no change (permission 1): by certification or by the lock of its field."""
    rules = [doc.xref_get_key(doc.pdf_catalog(), 'Perms/DocMDP/Reference')[1]]
    for field in _signature_fields(doc):
        rules += [doc.xref_get_key(field, key)[1] for key in ('Lock', 'V/Reference')]
    text = ' '.join(rules)
    for _ in range(3):   # the reference, its entries and their parameters may each be separate objects
        text = re.sub(r'/Data\s+\d+\s+\d+\s+R', '', text)   # points to the whole document
        text = re.sub(r'\b(\d+)\s+\d+\s+R\b', lambda m: doc.xref_object(int(m[1]), compressed=True), text)
    return not re.search(r'/P\s+1\b', text)


def is_locked(path):
    """True if no metadata can be added, because that would break the signature."""
    with pymupdf.open(path) as doc:
        return _locked(doc, can_append(doc))


def _locked(doc, append):
    return is_signed(doc) and not (append and allows_updates(doc))


def signature_status(path):
    """Status for the records: '' (no signature), 'present', 'locked' (allows no change), 'broken' or 'unknown'.

    'unknown' means that the file cannot be read, 'broken' that the signature no longer fits the file, as after
    splitting it. 'present' is no proof that the signature is valid: neither certificate nor checksum is verified.
    """
    try:
        with pymupdf.open(path) as doc:
            if doc.needs_pass:
                return 'unknown'
            ranges = [doc.xref_get_key(field, 'V/ByteRange')[1] for field in _signature_fields(doc)]
            if not ranges:
                return ''
            if not all(_fits(path, [int(n) for n in re.findall(r'\d+', r)]) for r in ranges):
                return 'broken'
            return 'present' if allows_updates(doc) else 'locked'
    except (*UNUSED_NUMBER, ValueError, OSError):
        return 'unknown'


def _fits(path, byte_range):
    """The signed bytes leave out exactly the signature itself, a hexadecimal string."""
    try:
        start, gap, rest, length = byte_range
    except ValueError:
        return False
    with Path(path).open('rb') as f:
        f.seek(gap)
        return start == 0 and rest + length <= Path(path).stat().st_size and \
            re.fullmatch(rb'<[0-9A-Fa-f\s]*>', f.read(max(rest - gap, 0))) is not None


@contextmanager
def changed_copy(src, dest):
    """Yield a copy of src for changes and save it as dest on leaving. After an error there is no dest."""
    src, dest = Path(src), Path(dest)
    shutil.copyfile(src, dest)
    try:
        with pymupdf.open(dest) as doc:
            if is_encrypted(doc):
                raise EncryptedError
            append = can_append(doc)
            if _locked(doc, append):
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
