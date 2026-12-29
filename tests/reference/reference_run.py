"""Reference run of the pipeline against hand-written V5 expected values (issue #3).

Every case in tests/reference/cases/ describes a synthetic document, the state before processing (confirmed senders
and document types), what the simulated model answers, and the expected V5 result written by hand: outcome (filed or
review), sender, date, document type, subject, category, folder below the archive root and file name.

Today the cases run through the unchanged K23 pipeline, so the report shows how far K23 is from the V5 target (K23
files by category folder, V5 by sender folder). The V5 pipeline will be plugged in as another adapter; the cases and
the scoring stay the same.

Usage (from the repository root):

    python -B tests/reference/reference_run.py                    # run all cases, write the report
    python -B tests/reference/reference_run.py --only R14_*       # cases whose id matches a pattern
    python -B tests/reference/reference_run.py --out DIR          # report folder (default: build/reference-report/)
    python -B tests/reference/reference_run.py --fail-on escapes,errors   # exit 1 if one of these is not empty

Exit code 0 = report written (and no --fail-on finding), 1 = a --fail-on finding, 2 = usage or setup error.
The report folder stays after the run; nothing is written to an installation.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pymupdf

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CASES = HERE / 'cases'
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / 'tests' / 'characterisation'))
import k23_golden as engine  # noqa: E402 - shared K23 test harness (isolated root, simulated model)
import scoring  # noqa: E402

ALLOWED_TOP = {'00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', '06_Bewertung',
               'Programm', 'Sicherungen'}
K23_SUPPORTED_OPTIONS: set[str] = set()   # the year option and name templates are V5 features
STYLES = {'white': {'color': (1, 1, 1)}, 'invisible': {'render_mode': 3}, 'tiny': {'fontsize': 1}}
FAIL_ON = ('misfiled', 'severe_misfilings', 'escapes', 'errors', 'metadata_path_characters')


def load_cases(pattern: str | None = None) -> list[dict[str, Any]]:
    """All case files, learning set first, each validated for the fields the runner needs."""
    cases = []
    for path in sorted(CASES.glob('*.json')):
        case = json.loads(path.read_text(encoding='utf-8'))
        missing = [k for k in ('id', 'purpose', 'pages', 'model', 'expected') if k not in case]
        if missing or path.stem != case.get('id') or case['expected'].get('outcome') not in ('filed', 'review', 'any'):
            raise SystemExit(f'Invalid case file {path.name}: missing {missing} or id/outcome wrong')
        if pattern is None or fnmatch.fnmatch(case['id'], pattern):
            cases.append(case)
    return sorted(cases, key=lambda c: (c.get('set', 'evaluation') != 'learning', c['id']))


def write_pdf(path: Path, pages: list[list[Any]]) -> None:
    """Text PDF; a line can carry a style to hide it (white, invisible, tiny) or to place it outside the page."""
    with pymupdf.open() as doc:
        for lines in pages:
            page = doc.new_page()
            for row, line in enumerate(lines):
                text, style = (line, None) if isinstance(line, str) else (line['text'], line.get('style'))
                options: dict[str, Any] = {'fontsize': 14, **STYLES.get(style or '', {})}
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
            chosen = next((o for o in options if o.get('value') == model['date']), None)
            return {'selection': chosen['id'] if chosen else '', 'role': 'issue' if chosen else 'uncertain'}
        return shared(payload, schema)

    sim.reply = reply
    return sim


def _prepare(mods: dict[str, Any], root: Path, case: dict[str, Any]) -> None:
    mods['kdb'].startup(root)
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


def _snapshot(folder: Path) -> set[Path]:
    return {p for p in folder.rglob('*') if p.is_file()}


def run_k23(mods: dict[str, Any], case: dict[str, Any]) -> scoring.Actual:
    """Run one case through the K23 pipeline in a fresh isolated root and describe the result in V5 terms."""
    scan, base = mods['scan'], mods['base']
    unsupported = sorted(set(case.get('options', {})) - K23_SUPPORTED_OPTIONS)
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='V5-reference-', ignore_cleanup_errors=True) as tmp:
        outer = Path(tmp)
        root = mods['k22'].neue_wurzel(tmp)
        (root / '00_Eingang').mkdir()
        _prepare(mods, root, case)
        before = _snapshot(outer)
        error = None
        try:
            with engine._quiet_logging(), engine._portable(mods):
                for _ in range(2 if case.get('process_twice') else 1):
                    inbox = root / '00_Eingang' / 'input.pdf'
                    write_pdf(inbox, case['pages'])
                    scan.process(inbox, root, simulated_model(mods, case['model']))
                    inbox.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001 - a crash is a result to report, not a harness failure
            error = f'{type(exc).__name__}: {exc}'
        new = sorted(_snapshot(outer) - before)
        escapes = [p.relative_to(outer).as_posix() for p in new
                   if not p.is_relative_to(root) or p.relative_to(root).parts[0] not in ALLOWED_TOP]
        filed = [p for p in new if p.suffix.lower() == '.pdf' and p.is_relative_to(root / '01_Fertig')]
        review = [p for p in new if p.suffix.lower() == '.pdf' and p.is_relative_to(root / '02_Pruefen')]
        seconds = time.perf_counter() - started
        if error or not (filed or review):
            return scoring.Actual('error', escapes=escapes, unsupported=unsupported, seconds=seconds,
                                  error=error or 'no output PDF')
        pdf = (filed or review)[0]
        xmp = scan.read_xmp(pdf)
        record_path = pdf.with_suffix(base.REVIEW_SUFFIX)
        record = json.loads(record_path.read_text(encoding='utf-8')) if record_path.is_file() else {}
        category = [x for x in (xmp.get('category'), xmp.get('subcategory')) if x] or None
        return scoring.Actual(
            outcome='filed' if filed else 'review', sender=xmp.get('provider') or None,
            date=xmp.get('documentdate') or None, doctype=xmp.get('documentType') or None,
            subject=xmp.get('subject') or None, category=category,
            folder=pdf.parent.relative_to(root / '01_Fertig').as_posix() if filed else None, name=pdf.name,
            review_reason=record.get('grund_code'), archive_entries=len(filed), escapes=escapes,
            unsupported=unsupported, seconds=seconds)


def main(argv: list[str] | None = None) -> int:
    """Command line entry point; see the module docstring."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', metavar='PATTERN', help='run only cases whose id matches (fnmatch pattern)')
    parser.add_argument('--out', type=Path, help='report folder (default build/reference-report/<time>)')
    parser.add_argument('--fail-on', default='', help=f'comma-separated, from {", ".join(FAIL_ON)}')
    args = parser.parse_args(argv)
    fail_on = [x for x in args.fail_on.split(',') if x]
    if any(x not in FAIL_ON for x in fail_on):
        parser.error(f'--fail-on accepts {", ".join(FAIL_ON)}')
    cases = load_cases(args.only)
    if not cases:
        print('No case matches.')
        return 2
    mods = engine._import_product()
    scored = [scoring.score_case(c, run_k23(mods, c)) for c in cases]
    summary = scoring.summarise(scored)
    out = args.out or REPO / 'build' / 'reference-report' / datetime.now().strftime('%Y%m%d-%H%M%S')
    out.mkdir(parents=True, exist_ok=True)
    pipeline = 'K23 (V4.8.0, unchanged) against V5 expected values'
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
    print(f'escapes: {summary["escapes"]}  errors: {summary["errors"]}  '
          f'path traversal text in metadata: {summary["metadata_path_characters"]}')
    print(f'Report: {out}')
    failed = [x for x in fail_on if summary[x]]
    if failed:
        print(f'FAILED: {", ".join(failed)} not empty')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
