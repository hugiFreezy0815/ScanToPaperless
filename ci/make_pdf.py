"""Create a synthetic archived PDF with XMP metadata, as the pipeline would have written it."""
from pathlib import Path
from typing import NamedTuple

import pymupdf

import ki_scan_archive_v480 as archive

FOREIGN_NAMESPACE = 'http://ns.example.com/fremd/1.0/'


class Document(NamedTuple):
    """Metadata of one synthetic archived document."""

    relative_path: str
    sender: str
    kind: str
    subject: str
    date: str
    route: str
    entity: str
    part_id: str


def make_pdf(root: Path, document: Document) -> Path:
    """Write one document below 01_Fertig, including a foreign XMP block that upgrades must preserve."""
    path = root / '01_Fertig' / document.relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    folders = Path(document.relative_path).parent.parts
    stem_parts = Path(document.relative_path).stem.split('_', 2)
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((60, 80), '\n'.join((document.sender, document.kind, document.subject, 'Inhalt')), fontsize=11)
        metadata = archive.xmp_with_updates(None, {
            'provider': document.sender, 'providerAsFound': f'{document.sender} (OCR)', 'documentType': document.kind,
            'documentTypeAsFound': document.kind, 'subject': document.subject, 'subjectFull': document.subject,
            'documentdate': document.date, 'documentDatePrecision': 'day', 'archiveRoute': document.route,
            'entity': document.entity, 'archivePath': '/'.join(folders), 'category': folders[0],
            'subcategory': folders[1] if len(folders) > 1 else '', 'sourcePartId': document.part_id,
            'originalSHA256': 'a' * 64, 'ocrSources': '1:tesseract', 'fileNameProvider': stem_parts[1],
            'fileNameSubject': stem_parts[2]})
        foreign = (f'<rdf:Description xmlns:f="{FOREIGN_NAMESPACE}" rdf:about="">'
                   '<f:Feld>fremd</f:Feld></rdf:Description></rdf:RDF>')
        pdf.set_xml_metadata(metadata.replace('</rdf:RDF>', foreign))
        pdf.save(path)
    return path
