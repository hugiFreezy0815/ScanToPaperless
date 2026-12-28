"""Read-only OCR quality triage. No OCR execution or document modifications."""
from dataclasses import dataclass
from pathlib import Path
import argparse
import unicodedata
import pymupdf

@dataclass(frozen=True)
class PageQuality:
    page: int
    chars: int
    alnum: int
    suspicious_chars: int
    ink_ratio: float | None
    status: str


def inspect_page(page):
    text = page.get_text().strip()
    chars = len(text)
    alnum = sum(c.isalnum() for c in text)
    bad = sum(c == '\ufffd' or unicodedata.category(c) in ('Co', 'Cs')
              for c in text)
    ink = None
    # Only render pages with weak text evidence. The pixel threshold is
    # a heuristic, not proof that a page is blank or contains text.
    if alnum < 25:
        pix = page.get_pixmap(dpi=100, colorspace=pymupdf.csGRAY, alpha=False)
        samples = pix.samples
        ink = sum(v < 220 for v in samples) / max(1, len(samples))
        if ink <= 0.0005:
            status = 'NEAR_BLANK'
        elif not chars:
            status = 'NO_TEXT_VISIBLE_CONTENT'
        else:
            status = 'SPARSE_TEXT_VISIBLE_CONTENT'
    elif bad >= 3 and bad / max(1, chars) >= 0.02:
        status = 'SUSPICIOUS_CHARACTERS'
    else:
        status = 'TEXT_PRESENT'
    return PageQuality(page.number + 1, chars, alnum, bad, ink, status)


def inspect_pdf(path):
    with pymupdf.open(path) as doc:
        return [inspect_page(page) for page in doc]


def report(folder):
    if not folder.is_dir():
        raise ValueError('Ordner fehlt')
    totals = {}
    errors = 0
    paths = sorted(folder.rglob('*.pdf'))
    for n, path in enumerate(paths, 1):
        try:
            results = inspect_pdf(path)
        except Exception as exc:
            print(f'Dokument {n}: FEHLER {type(exc).__name__}')
            errors += 1
            continue
        print(f'Dokument {n}: {len(results)} Seiten')
        for q in results:
            totals[q.status] = totals.get(q.status, 0) + 1
            if q.status != 'TEXT_PRESENT':
                ink = '-' if q.ink_ratio is None else f'{100*q.ink_ratio:.3f}%'
                print(f'  Seite {q.page}: {q.status}; Zeichen={q.chars}; '
                      f'Alphanumerisch={q.alnum}; Dunkelpixel={ink}')
    print(f'Dokumente: {len(paths)}; Lesefehler: {errors}')
    for status, count in sorted(totals.items()):
        print(f'{status}: {count}')
    return int(bool(errors))


def selftest():
    with pymupdf.open() as doc:
        p = doc.new_page()
        p.insert_text((50, 50), 'Invoice date and provider are clearly visible here.')
        assert inspect_page(p).status == 'TEXT_PRESENT'
        p = doc.new_page()
        assert inspect_page(p).status == 'NEAR_BLANK'
        p = doc.new_page()
        p.draw_rect(pymupdf.Rect(50, 50, 250, 150), fill=(0, 0, 0))
        assert inspect_page(p).status == 'NO_TEXT_VISIBLE_CONTENT'
        p.insert_text((50, 180), '1234')
        assert inspect_page(p).status == 'SPARSE_TEXT_VISIBLE_CONTENT'
    print('V4.6 OCR-Qualitaetspruefung-Selbsttest OK.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path)
    args = parser.parse_args()
    if args.folder is None:
        selftest()
    else:
        raise SystemExit(report(args.folder))
