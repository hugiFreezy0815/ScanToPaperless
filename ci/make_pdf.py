"""Create a synthetic archived PDF with XMP metadata, as the pipeline would have written it."""
from pathlib import Path

import pymupdf

import ki_scan_archive_v480 as archive

FOREIGN_NAMESPACE = 'http://ns.example.com/fremd/1.0/'


def make_pdf(root, relative_path, sender, kind, subject, date, route, entity, part_id, text='Inhalt'):
    """Write one document below 01_Fertig, including a foreign XMP block that upgrades must preserve."""
    path = root / '01_Fertig' / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    folders = Path(relative_path).parent.parts
    stem_parts = Path(relative_path).stem.split('_', 2)
    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((60, 80), '\n'.join((sender, kind, subject, text)), fontsize=11)
        metadata = archive.xmp_with_updates(None, {
            'provider': sender, 'providerAsFound': f'{sender} (OCR)', 'documentType': kind,
            'documentTypeAsFound': kind, 'subject': subject, 'subjectFull': subject, 'documentdate': date,
            'documentDatePrecision': 'day', 'archiveRoute': route, 'entity': entity,
            'archivePath': '/'.join(folders), 'category': folders[0],
            'subcategory': folders[1] if len(folders) > 1 else '', 'sourcePartId': part_id,
            'originalSHA256': 'a' * 64, 'ocrSources': '1:tesseract', 'fileNameProvider': stem_parts[1],
            'fileNameSubject': stem_parts[2]})
        foreign = (f'<rdf:Description xmlns:f="{FOREIGN_NAMESPACE}" rdf:about="">'
                   '<f:Feld>fremd</f:Feld></rdf:Description></rdf:RDF>')
        document.set_xml_metadata(metadata.replace('</rdf:RDF>', foreign))
        document.save(path)
    return path
