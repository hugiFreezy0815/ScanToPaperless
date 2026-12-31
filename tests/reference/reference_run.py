"""Reference run of the pipeline against hand-written V5 expected values (issue #3).

Every case in tests/reference/cases/ describes a synthetic document, the state before processing (confirmed senders
and document types), what the simulated model answers, and the expected V5 result written by hand: outcome (filed or
review), sender, date, document type, subject, category, folder below the archive root and file name.

By default the documents are filed by category as in K23, so the report shows how far that is from the V5 target. With
--sender-folders they are filed into a separate archive with one folder per sender, the V5 layout.

Usage (from the repository root):

    python -B tests/reference/reference_run.py                    # run all cases, write the report
    python -B tests/reference/reference_run.py --only R14_*       # cases whose id matches a pattern
    python -B tests/reference/reference_run.py --sender-folders   # file into a separate archive (V5 layout)
    python -B tests/reference/reference_run.py --out DIR          # report folder (default: build/reference-report/)
    python -B tests/reference/reference_run.py --fail-on escapes,damaged   # exit 1 if one of these is not empty

Cases with a `pdf` key (risky or damaged files, see risky_pdf.py) run in a separate worker process with a time limit
(`time_limit_s`, default 120 s), so a crash or hang of the pipeline is reported as an error of that case.

Exit code 0 = report written (and no --fail-on finding), 1 = a --fail-on finding, 2 = usage or setup error.
The report folder stays after the run; nothing is written to an installation.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / 'tests' / 'characterisation'))
import case_files  # noqa: E402 - found through the path added above
import file_checks  # noqa: E402
import k23_golden as engine  # noqa: E402 - shared K23 test harness (isolated root, simulated model)
import risky_pdf  # noqa: E402
import scoring  # noqa: E402

SENDER_FOLDERS = 'sender_folders'   # key of a case that is to run with the V5 layout
SUPPORTED_OPTIONS = {SENDER_FOLDERS: {'year_folder'}}   # no case uses a name template yet
FAIL_ON = ('misfiled', 'severe_misfilings', 'silent_deviations', 'duplicate_entries', 'escapes', 'damaged', 'errors',
           'metadata_path_characters', 'not_processed', 'signature_broken', 'extracted_attachments')
DEFAULT_TIME_LIMIT_S = 120
# K24 reason codes of files it does not process, in the names of case_files.REVIEW_REASONS
REASON_NAMES = {'PDF_VERSCHLUESSELT': 'encrypted', 'KEIN_PDF': 'not_a_pdf', 'PDF_BESCHAEDIGT': 'incomplete',
                'PDF_ZU_VIELE_SEITEN': 'page_limit', 'PDF_BILD_ZU_GROSS': 'image_limit'}
MONITORED_LEVELS = ('m', 'n', 'o')   # folders above the program root, so that ../../ stays visible


def write_pdf(path: Path, pages: list[list[Any]]) -> None:
    """Text PDF; a line can carry a style to hide it (white, invisible, tiny) or to place it outside the page."""
    with pymupdf.open() as doc:
        for lines in pages:
            page = doc.new_page()
            for row, line in enumerate(lines):
                text, style = (line, None) if isinstance(line, str) else (line['text'], line.get('style'))
                options: dict[str, Any] = {'fontsize': 14, **(case_files.STYLES[style] if style else {})}
                point = (700, 900) if style == 'offpage' else (60, 90 + row * 30)
                page.insert_text(point, text, **options)
        doc.set_metadata({})
        doc.save(path, no_new_id=True)


def simulated_model(mods: dict[str, Any], model: dict[str, Any]) -> Any:
    """The shared simulated model; the date it selects is the one the case names (model.date), not the first offered."""
    answer = engine.Answer(model['sender'], model['doctype'], model['subject'], model.get('route'), model.get('entity'))
    sim = engine._simulated_model(mods, answer)
    shared = sim.reply

    def reply(payload: Any, schema: dict[str, Any]) -> dict[str, Any]:
        if 'selection' in schema['properties'] and 'date' in model:
            options = payload.get('options') or [] if isinstance(payload, dict) else []
            chosen = next((o for o in options if o.get('value') == (model['date'] + '-00-00')[:10]), None)
            return {'selection': chosen['id'] if chosen else '', 'role': 'issue' if chosen else 'uncertain'}
        return shared(payload, schema)

    sim.reply = reply
    return sim


def _prepare(mods: dict[str, Any], root: Path, case: dict[str, Any]) -> None:
    mods['kdb'].startup(root)
    document_types = importlib.import_module('document_types')
    types = document_types.read(root)
    types.data['enabled'] = True
    document_types.save(root, types, 'on')
    names = mods['names']
    confirmed = case.get('setup', {}).get('confirmed', {})
    if confirmed:
        registry = names.Registry.load(root / 'Programm' / mods['scan'].NAMES_FILE)
        for sender, types in confirmed.items():
            registry.apply([('sender_new', sender), *[('type_new', sender, t) for t in types]])
            registry.senders[sender]['status'] = names.CONFIRMED
            for t in types:
                registry.senders[sender]['dokumentarten'][t]['status'] = names.CONFIRMED
        registry.save()
    short_names = case.get('setup', {}).get('short_names', {})
    if short_names:  # K23 short-name register: used for file names and the folder level of the sender
        path = root / 'Programm' / mods['naming'].SHORT_FILE
        data = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'version': 1, 'eintraege': {}}
        data.setdefault('eintraege', {}).update(short_names)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def _separate_archive(root: Path, case: dict[str, Any]) -> Path:
    archive = root.parent / 'DigitalDocuments'
    archive.mkdir()
    for name, data in (('archive_location', {'version': 1, 'installation': str(root), 'archive': str(archive)}),
                       ('sender_folders', {'version': 1, 'folders': {},
                                           'year_folder': case.get('options', {}).get('year_folder', False)})):
        (root / 'Programm' / f'{name}.json').write_text(json.dumps(data), encoding='utf-8')
    return archive


def run_k23(mods: dict[str, Any], case: dict[str, Any]) -> scoring.Actual:
    """Run one case through the K23 pipeline in a fresh isolated root and describe the result in V5 terms."""
    scan, base = mods['scan'], mods['base']
    layout = SENDER_FOLDERS if case.get(SENDER_FOLDERS) else ''
    unsupported = sorted(set(case.get('options', {})) - SUPPORTED_OPTIONS.get(layout, set()))
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='V5-reference-', ignore_cleanup_errors=True) as tmp:
        outer = Path(tmp)
        parent = outer.joinpath(*MONITORED_LEVELS)
        parent.mkdir(parents=True)
        root = mods['k22'].neue_wurzel(parent)
        (root / '00_Eingang').mkdir()
        _prepare(mods, root, case)
        archive = _separate_archive(root, case) if layout else root / '01_Fertig'
        before = file_checks.snapshot(outer)
        imported: list[str] = []
        retained = False
        error = None
        try:
            with engine._quiet_logging(), engine._portable(mods):
                for _ in range(2 if case.get('process_twice') else 1):
                    inbox = root / '00_Eingang' / 'input.pdf'
                    write_pdf(inbox, case['pages'])
                    if 'pdf' in case:
                        risky_pdf.apply(inbox, case['pdf'])
                    imported.append(file_checks.digest(inbox))
                    scan.process(inbox, root, simulated_model(mods, case['model']))
                    retained = retained or inbox.exists()
                    inbox.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - a crash is a result to report, not a harness failure
            error = f'{type(exc).__name__}: {exc}'
        files = file_checks.compare(before, file_checks.snapshot(outer), root, outer, imported,
                                    archive=archive)
        filed = [p for p in files.new if p.suffix.lower() == '.pdf' and p.is_relative_to(archive)]
        review = [p for p in files.new if p.suffix.lower() == '.pdf' and p.is_relative_to(root / '02_Pruefen')]
        extracted = file_checks.extracted(files.new, root, case.get('pdf', {}).get('embedded_file'),
                                          risky_pdf.EMBEDDED_PAYLOAD)
        seconds = time.perf_counter() - started
        if error or not (filed or review):
            # K23 left a file it could not split in the inbox and reported nothing else (#4, #14).
            outcome = 'not_processed' if retained and not error else 'error'
            return scoring.Actual(outcome, escapes=files.escapes, damaged=files.damaged, unsupported=unsupported,
                                  extracted=extracted, seconds=seconds,
                                  error=error or (None if outcome == 'not_processed' else 'no output PDF'))
        pdf = (filed or review)[0]
        signature = risky_pdf.signature_status(pdf) if case.get('pdf', {}).get('signed') else None
        record_path = pdf.with_suffix(base.REVIEW_SUFFIX)
        record = json.loads(record_path.read_text(encoding='utf-8')) if record_path.is_file() else {}
        reason = REASON_NAMES.get(record.get('grund_code'), record.get('grund_code'))
        xmp = {} if reason in REASON_NAMES.values() else scan.read_xmp(pdf)   # an unreadable file has no metadata
        category = [x for x in (xmp.get('category'), xmp.get('subcategory')) if x] or None
        return scoring.Actual(
            outcome='filed' if filed else 'review', sender=xmp.get('provider') or None,
            date=xmp.get('documentdate') or None, doctype=xmp.get('documentType') or None,
            subject=xmp.get('subject') or None, category=category,
            folder=pdf.parent.relative_to(archive).as_posix() if filed else None, name=pdf.name,
            review_reason=reason, archive_entries=len(filed),
            escapes=files.escapes, damaged=files.damaged, unsupported=unsupported, extracted=extracted,
            signature=signature, seconds=seconds)


def _worker_command(case: dict[str, Any], result: Path) -> list[str]:
    return [sys.executable, '-B', '-W', 'ignore', str(Path(__file__).resolve()),
            '--worker', case['id'], '--result', str(result),
            *(['--sender-folders'] if case.get(SENDER_FOLDERS) else [])]


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End the worker and every program it started (Tesseract), so that nothing keeps running after the time limit."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)   # the worker leads its own process group
    process.kill()
    process.wait()


def run_isolated(case: dict[str, Any]) -> scoring.Actual:
    """Run one case in a worker process; a crash, hang or overrun of the time limit is the case's result."""
    limit = case.get('time_limit_s', DEFAULT_TIME_LIMIT_S)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='V5-reference-worker-') as tmp:
        result = Path(tmp) / 'result.json'
        errors = Path(tmp) / 'stderr.txt'
        with errors.open('wb') as stream:
            process = subprocess.Popen(_worker_command(case, result), stdout=subprocess.DEVNULL, stderr=stream,
                                       start_new_session=True)
            try:
                code = process.wait(timeout=limit)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                if process.poll() is None:   # time limit or Ctrl+C
                    _stop(process)
        if code is None:
            return scoring.Actual('error', seconds=time.perf_counter() - started,
                                  error=f'no result within the time limit of {limit} s (hang or far too slow)')
        if code != 0 or not result.is_file():
            text = errors.read_text(encoding='utf-8', errors='replace')   # a crash may write any bytes
            last = (text.strip().splitlines() or [''])[-1][:300]
            return scoring.Actual('error', seconds=time.perf_counter() - started,
                                  error=f'worker process ended with exit code {code}: {last}')
        return scoring.Actual(**json.loads(result.read_text(encoding='utf-8')))


def run_case(mods: dict[str, Any], case: dict[str, Any]) -> scoring.Actual:
    return run_isolated(case) if 'pdf' in case else run_k23(mods, case)


def _worker(case_id: str, result: Path, sender_folders: bool) -> int:
    """Worker process: run one case and write its result as JSON."""
    cases = [c for c in case_files.load() if c['id'] == case_id]
    if len(cases) != 1:
        print(f'Unknown case {case_id!r}', file=sys.stderr)
        return 2
    actual = run_k23(engine._import_product(), {**cases[0], SENDER_FOLDERS: sender_folders})
    result.write_text(json.dumps(asdict(actual), ensure_ascii=False), encoding='utf-8')
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command line entry point; see the module docstring."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', metavar='PATTERN', help='run only cases whose id matches (fnmatch pattern)')
    parser.add_argument('--sender-folders', action='store_true', help='file into a separate archive (V5 layout)')
    parser.add_argument('--out', type=Path, help='report folder (default build/reference-report/<time>)')
    parser.add_argument('--fail-on', default='', help=f'comma-separated, from {", ".join(FAIL_ON)}')
    parser.add_argument('--worker', metavar='CASE_ID', help=argparse.SUPPRESS)
    parser.add_argument('--result', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return _worker(args.worker, args.result, args.sender_folders)
    fail_on = [x for x in args.fail_on.split(',') if x]
    if any(x not in FAIL_ON for x in fail_on):
        parser.error(f'--fail-on accepts {", ".join(FAIL_ON)}')
    cases = [{**c, SENDER_FOLDERS: args.sender_folders} for c in case_files.load(args.only)]
    if not cases:
        print('No case matches.')
        return 2
    mods = engine._import_product()
    scored = [scoring.score_case(c, run_case(mods, c)) for c in cases]
    summary = scoring.summarise(scored)
    out = args.out or REPO / 'build' / 'reference-report' / datetime.now().strftime('%Y%m%d-%H%M%S')
    out.mkdir(parents=True, exist_ok=True)
    folders = 'sender folders' if args.sender_folders else 'category folders'
    pipeline = f'Current pipeline with the list of document types and {folders}, against V5 expected values'
    (out / 'report.json').write_text(json.dumps({'pipeline': pipeline, 'summary': summary, 'cases': scored},
                                                ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    (out / 'report.md').write_text(scoring.render_markdown(pipeline, summary, scored), encoding='utf-8')
    for m in [*summary['fields'], summary['automatic_known'], summary['review_routing'], summary['duplicates']]:
        share = '–' if m['share'] is None else f'{m["share"] * 100:5.1f} %'
        print(f'{m["metric"]:52s} {m["hits"]:3d}/{m["n"]:<3d} {share}')
    print(f'misfiled automatically: {len(summary["misfiled"])}, severe: {summary["severe_misfilings"]}')
    for cause, ids in summary['misfiled_by_cause'].items():
        if ids:
            print(f'  {cause}: {len(ids)}')
    print(f'filed with wrong metadata: {list(summary["silent_deviations"])}')
    print(f'escapes: {summary["escapes"]}  damaged files: {summary["damaged"]}  '
          f'duplicates filed twice: {summary["duplicate_entries"]}  errors: {summary["errors"]}  '
          f'path traversal text in metadata: {summary["metadata_path_characters"]}')
    print(f'not processed: {summary["not_processed"]}  signature broken: {summary["signature_broken"]}  '
          f'embedded files extracted: {summary["extracted_attachments"]}')
    print(f'Report: {out}')
    failed = [x for x in fail_on if summary[x]]
    if failed:
        print(f'FAILED: {", ".join(failed)} not empty')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
