"""Read-only retry preview for V4.6. No publishing, moving or deleting PDFs."""
import argparse
import hashlib
import json
from pathlib import Path
from collections import Counter
import pymupdf
import archive_v4 as archive
from ki_scan_analysis_v46 import analyse_pages, AnalysisError
from ki_scan_category_v46 import categorise_pages
from ki_scan_ocr_repair_v46 import recover_pages

ROOT = Path(r'H:\KI-Scan')

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def preview(path, config, recover=recover_pages, analyse=analyse_pages,
            classify=categorise_pages):
    before = digest(path)
    row = {'file': path.name, 'sha256': before}
    try:
        pages, report = recover(path)
        row['pages'] = len(pages)
        row['ocr'] = dict(Counter(r['status'] for r in report))
        index = analyse(pages)
        row['index'] = index.copy()
        row['status'] = 'INDEX_VALID_CATEGORY_PENDING'
        try:
            combined = classify(pages, index.copy(), config)
            route, entity = archive.selection(combined, '\n\n'.join(pages), config)
            row['route'] = combined['route']
            row['proposed_path'] = '/'.join(entity if x == '{entity}' else x for x in route['path'])
            row['status'] = 'INDEX_AND_CATEGORY_VALID'
        except Exception as exc:
            row['category_error'] = type(exc).__name__
    except AnalysisError as exc:
        row['status'] = 'INDEX_REVIEW'
        row['reason'] = str(exc)
    except Exception as exc:
        row['status'] = 'TECHNICAL_ERROR'
        row['reason'] = type(exc).__name__
    finally:
        if digest(path) != before:
            raise RuntimeError('Source changed during preview; stop test')
    return row

def selftest():
    import tempfile
    config = {'routes': {'bank': {'path':['Finanzen','Bank','{entity}'], 'entity':'provider','description':'Bank'}}, 'aliases':{}, 'shared_auto_aliases':{}}
    index = {'datum':'2026-12-05','absender':'Muster AG','betreff':'Kontoauszug Dezember'}
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'test.pdf'
        with pymupdf.open() as doc:
            doc.new_page().insert_text((50,50),'Muster AG 5.12.2026 Kontoauszug Dezember')
            doc.save(p)
        before = digest(p)
        def recover(p): return ['Muster AG 5.12.2026 Kontoauszug Dezember'], [{'status':'UNCHANGED'}]
        def analyse(pages): return index.copy()
        def classify(pages, idx, cfg): return {**idx,'route':'bank','entity':None}
        def fail(*args): raise archive.ArchiveError('Uncertain')
        def bad(*args): raise AnalysisError('Missing metadata')
        assert preview(p, config, recover, analyse, classify)['status'] == 'INDEX_AND_CATEGORY_VALID'
        row = preview(p, config, recover, analyse, fail)
        assert row['status'] == 'INDEX_VALID_CATEGORY_PENDING' and row['index'] == index
        assert preview(p, config, recover, bad, classify)['status'] == 'INDEX_REVIEW'
        assert digest(p) == before and list(Path(tmp).iterdir()) == [p]
    print('V4.6 Wiederverarbeitung-Vorschau-Selbsttest OK.')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preview', action='store_true')
    parser.add_argument('--limit', type=int)
    args = parser.parse_args()
    if not args.preview:
        selftest(); return
    if args.limit is not None and args.limit < 1:
        parser.error('--limit must be positive')
    config = archive.load(ROOT/'Programm'/'kategorien.json')
    folder = ROOT/'02_Pruefen'
    if not folder.is_dir(): raise SystemExit('Review folder missing')
    files = sorted(p for p in folder.glob('*.pdf') if p.is_file() and not p.is_symlink())
    if args.limit is not None: files = files[:args.limit]
    counts = Counter()
    for i,p in enumerate(files,1):
        print(json.dumps({'document':i,'total':len(files),'file':p.name}),flush=True)
        row = preview(p,config)
        counts[row['status']] += 1
        print(json.dumps(row,ensure_ascii=True),flush=True)
    print(json.dumps({'summary':dict(counts),'documents':len(files)},ensure_ascii=True),flush=True)

if __name__ == '__main__': main()
