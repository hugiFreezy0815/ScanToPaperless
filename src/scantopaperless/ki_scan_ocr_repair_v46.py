"""Targeted OCR for analysis only. Never writes PDFs or prints document text."""
import argparse
from pathlib import Path
import subprocess
import unicodedata
import pymupdf
from ki_scan_ocr_v46 import inspect_page

TESSERACT = Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe')
LANG = 'deu+eng+fra+ita'
TARGETS = {'NO_TEXT_VISIBLE_CONTENT', 'SPARSE_TEXT_VISIBLE_CONTENT', 'SUSPICIOUS_CHARACTERS'}


def recognise(page, exe=TESSERACT, languages=LANG):
    # Render only the affected page. No intermediate file on disk.
    if page.rect.width * page.rect.height * (300/72)**2 > 30_000_000:
        raise ValueError('Page too large for targeted OCR')
    pix = page.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY, alpha=False)
    result = subprocess.run([str(exe), 'stdin', 'stdout', '-l', languages, '--psm', '3'],
                            input=pix.tobytes('png'), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=180, check=True)
    return result.stdout.decode('utf-8', errors='strict').strip()


def metrics(text):
    alnum = sum(c.isalnum() for c in text)
    bad = sum(c == '\ufffd' or unicodedata.category(c) in ('Co', 'Cs') for c in text)
    return alnum, bad / max(1, len(text))


def better(old, new):
    a, b = metrics(old)
    c, d = metrics(new)
    # A conservative heuristic, not semantic proof of OCR accuracy.
    return c >= 25 and d < 0.02 and (c >= max(a + 15, a * 1.25) or
                                      (b >= 0.02 and d < b / 2 and c >= a * 0.8))


def recover_pages(path, ocr=recognise, progress=lambda **kw: None):
    """Return page texts and per-page status; preserve input PDF bytes."""
    texts, report = [], []
    with pymupdf.open(path) as doc:
        for page in doc:
            q = inspect_page(page)
            old = page.get_text().strip()
            chosen, status = old, 'UNCHANGED'
            if q.status in TARGETS:
                try:
                    candidate = ocr(page)
                    if better(old, candidate):
                        chosen, status = candidate, 'OCR_TEXT_SELECTED'
                    else:
                        status = 'OCR_NO_IMPROVEMENT'
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    status = 'OCR_FAILED'
            row = dict(page=q.page, quality=q.status, status=status,
                       before=len(old), after=len(chosen))
            texts.append(chosen)
            report.append(row)
            progress(**row)
    return texts, report


def selftest():
    import tempfile
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'test.pdf'
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50, 50), 'Existing text should be preserved without another OCR.')
            doc.new_page()
            doc.new_page().draw_rect(pymupdf.Rect(50,50,250,150), fill=(0,0,0))
            doc.save(path)
        before = hashlib.sha256(path.read_bytes()).digest()
        called = []
        def fake(page):
            called.append(page.number)
            return 'Example of a recovered text with sufficient characters.'
        texts, rows = recover_pages(path, fake)
        assert called == [2]
        assert [r['status'] for r in rows] == ['UNCHANGED','UNCHANGED','OCR_TEXT_SELECTED']
        assert texts[1] == '' and texts[2].startswith('Example')
        assert recover_pages(path, lambda page: '')[1][2]['status'] == 'OCR_NO_IMPROVEMENT'
        def fail(page):
            raise subprocess.TimeoutExpired('ocr', 180)
        assert recover_pages(path, fail)[1][2]['status'] == 'OCR_FAILED'
        assert hashlib.sha256(path.read_bytes()).digest() == before
    print('V4.6 Gezielte OCR-Selbsttest OK.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', type=Path)
    args = parser.parse_args()
    if args.folder is None:
        selftest()
        return 0
    if not args.folder.is_dir() or not TESSERACT.is_file():
        print('Ordner oder Tesseract fehlt.')
        return 1
    totals = {}
    errors = 0
    for i, path in enumerate(sorted(args.folder.rglob('*.pdf')), 1):
        try:
            _, rows = recover_pages(path)
            print(f'Dokument {i}: {len(rows)} Seiten')
            for r in rows:
                key = r['status']
                totals[key] = totals.get(key, 0) + 1
                if key != 'UNCHANGED':
                    print(f"  Seite {r['page']}: {key}; Zeichen vorher={r['before']}; nachher={r['after']}")
        except Exception as exc:
            print(f'Dokument {i}: Lesefehler {type(exc).__name__}')
            errors += 1
    print(f'Lesefehler: {errors}')
    for key, value in sorted(totals.items()):
        print(f'{key}: {value}')
    return int(bool(errors or totals.get('OCR_FAILED')))


if __name__ == '__main__':
    raise SystemExit(main())
