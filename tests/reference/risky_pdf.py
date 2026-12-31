"""Risky and damaged PDF variants for the robustness cases of the reference tests (issues #3, #4, #14).

A case describes its document as text pages as usual; its `pdf` key then turns the written PDF into one of these:

| Key | Result |
|---|---|
| `encrypt: "user"` | AES-256, a password is needed to open it |
| `encrypt: "owner"` | AES-256, opens without a password, printing and copying restricted |
| `signed: true` | A real PAdES signature by a throw-away certificate generated for the run (pyHanko) |
| `signed: "no_changes"` | The same as a certification that allows no later change (DocMDP, permission 1) |
| `signed: "field_lock"` | The same as an ordinary signature whose field lock allows no later change (PDF 2.0) |
| `active_content: true` | JavaScript run on opening, a launch action and a submit-form action |
| `embedded_file: NAME` | A file attachment with the given name and a recognisable payload |
| `truncate: FRACTION` | Only the first part of the file, as after an aborted download |
| `not_a_pdf: true` | Bytes that are no PDF at all, under a .pdf name |
| `repeat_pages: N` | The first page repeated until the document has N pages |
| `image_pixels: N` | An N x N pixel greyscale image on the first page (compressed it stays small) |

Nothing here is read from or written to the repository; the certificate and its key live in a temporary folder.
"""

from __future__ import annotations

import datetime
import io
import tempfile
import warnings
import zlib
from pathlib import Path
from typing import Any

import pymupdf
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

with warnings.catch_warnings():
    warnings.simplefilter('ignore')   # pyHanko imports the deprecated DSA module of cryptography
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign import signers
    from pyhanko.sign.fields import FieldMDPAction, FieldMDPSpec, MDPPerm, SigFieldSpec
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

FEATURES = {'encrypt', 'signed', 'active_content', 'embedded_file', 'truncate', 'not_a_pdf', 'repeat_pages',
            'image_pixels'}
USER_PASSWORD = 'reference-user-pw'     # test value of a synthetic document, not a secret
OWNER_PASSWORD = 'reference-owner-pw'
EMBEDDED_PAYLOAD = b'REFERENCE-TEST-EMBEDDED-PAYLOAD\r\n@echo this must never be extracted\r\n'
NOT_A_PDF = b'MZ\x90\x00 reference test: this file only has a .pdf name\n' * 64


def problems(spec: dict[str, Any]) -> list[str]:
    """Unknown or invalid keys in a case's `pdf` description."""
    found = [f'unknown key {key!r} in pdf' for key in sorted(spec.keys() - FEATURES)]
    if spec.get('encrypt') not in (None, 'user', 'owner'):
        found.append(f'encrypt must be "user" or "owner", not {spec["encrypt"]!r}')
    if spec.get('signed') not in (None, False, True, 'no_changes', 'field_lock'):
        found.append(f'signed must be true, "no_changes" or "field_lock", not {spec["signed"]!r}')
    if 'truncate' in spec and not 0 < spec['truncate'] < 1:
        found.append('truncate must be between 0 and 1')
    for key in ('repeat_pages', 'image_pixels'):
        if key in spec and not (isinstance(spec[key], int) and spec[key] > 0):
            found.append(f'{key} must be a positive whole number')
    return found


def _active_content(doc: pymupdf.Document) -> None:
    catalog = doc.pdf_catalog()
    js = doc.get_new_xref()
    doc.update_object(js, "<< /S /JavaScript /JS (app.alert\\('reference test'\\);) >>")
    doc.xref_set_key(catalog, 'OpenAction', f'{js} 0 R')
    page = doc[0]
    submit = '<< /S /SubmitForm /F << /FS /URL /F (https://example.invalid/) >> >>'
    for rect, action in (((40, 700, 200, 720), '<< /S /Launch /F (cmd.exe) >>'), ((220, 700, 380, 720), submit)):
        annot = doc.get_new_xref()
        box = ' '.join(map(str, rect))
        doc.update_object(annot, f'<< /Type /Annot /Subtype /Link /Rect [{box}] /Border [0 0 0] /A {action} >>')
        annots = doc.xref_get_key(page.xref, 'Annots')
        existing = annots[1][1:-1] if annots[0] == 'array' else ''
        doc.xref_set_key(page.xref, 'Annots', f'[{existing} {annot} 0 R]')


def _large_image(doc: pymupdf.Document, pixels: int) -> None:
    """Add an image of pixels x pixels; the stream is compressed in chunks, so it never sits in memory whole."""
    packer = zlib.compressobj(9)
    row = bytes(pixels)
    data = b''.join(packer.compress(row) for _ in range(pixels)) + packer.flush()
    placeholder = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 1, 1), False)
    image = doc[0].insert_image(pymupdf.Rect(400, 600, 500, 700), pixmap=placeholder)
    doc.update_object(image, f'<< /Type /XObject /Subtype /Image /Width {pixels} /Height {pixels} '
                             f'/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode >>')
    doc.update_stream(image, data, compress=False)


def _sign(path: Path, lock: object) -> None:
    """Sign in place with a throw-away self-signed certificate (incremental update, as any signing tool does)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Reference Test Signer (synthetic)')])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.KeyUsage(True, True, False, False, False, False, False, False, False), critical=True)
            .sign(key, hashes.SHA256()))
    with tempfile.TemporaryDirectory(prefix='reference-signer-') as tmp:
        key_file, cert_file = Path(tmp) / 'key.pem', Path(tmp) / 'cert.pem'
        key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        signer = signers.SimpleSigner.load(str(key_file), str(cert_file))
    assert signer is not None, 'test signer could not be loaded'
    metadata = signers.PdfSignatureMetadata(field_name='Signature1')
    field = None
    if lock == 'field_lock':
        field = SigFieldSpec('Signature1', field_mdp_spec=FieldMDPSpec(FieldMDPAction.ALL),
                             doc_mdp_update_value=MDPPerm.NO_CHANGES)
    if lock == 'no_changes':
        metadata = signers.PdfSignatureMetadata(field_name='Signature1', certify=True,
                                                docmdp_permissions=MDPPerm.NO_CHANGES)
    unsigned = path.read_bytes()
    with path.open('wb') as out:
        signers.sign_pdf(IncrementalPdfFileWriter(io.BytesIO(unsigned)),
                         metadata, signer=signer, new_field_spec=field, output=out)


def apply(path: Path, spec: dict[str, Any]) -> None:
    """Turn the text PDF at path into the variant the spec describes."""
    if spec.get('not_a_pdf'):
        path.write_bytes(NOT_A_PDF)
        return
    if {'repeat_pages', 'image_pixels', 'active_content', 'embedded_file', 'encrypt'} & spec.keys():
        with pymupdf.open(path) as doc:
            while len(doc) < spec.get('repeat_pages', 0):
                doc.fullcopy_page(0)
            if 'image_pixels' in spec:
                _large_image(doc, spec['image_pixels'])
            if spec.get('active_content'):
                _active_content(doc)
            if 'embedded_file' in spec:
                doc.embfile_add(spec['embedded_file'], EMBEDDED_PAYLOAD, filename=spec['embedded_file'])
            options: dict[str, Any] = {'garbage': 0}
            if spec.get('encrypt'):
                options.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=OWNER_PASSWORD,
                               permissions=pymupdf.PDF_PERM_ACCESSIBILITY,
                               user_pw=USER_PASSWORD if spec['encrypt'] == 'user' else '')
            data = doc.tobytes(**options)
        path.write_bytes(data)
    if spec.get('signed'):
        _sign(path, spec['signed'])
    if 'truncate' in spec:
        data = path.read_bytes()
        path.write_bytes(data[:int(len(data) * spec['truncate'])])


def signature_status(path: Path) -> dict[str, Any] | None:
    """Status of the first signature in a PDF, or None if it has none or cannot be read.

    intact: the signed bytes are unchanged. valid: the cryptographic check passes. The throw-away certificate in the
    signature is trusted for this check, because the question is whether the signed revision survived, not who signed.
    modification: what changed after signing, as pyHanko classifies it.
    """
    try:
        with path.open('rb') as handle:
            reader = PdfFileReader(handle, strict=False)
            if not reader.embedded_signatures:
                return None
            signature = reader.embedded_signatures[0]
            context = ValidationContext(trust_roots=[signature.signer_cert], allow_fetching=False)
            status = validate_pdf_signature(signature, signer_validation_context=context)
            level = getattr(status, 'modification_level', None)
            return {'intact': bool(status.intact), 'valid': bool(status.valid),
                    'modification': getattr(level, 'name', str(level)) if level is not None else None}
    except Exception as exc:  # noqa: BLE001 - an unreadable signature is a result, not a harness failure
        return {'intact': False, 'valid': False, 'modification': None, 'error': f'{type(exc).__name__}: {exc}'}
