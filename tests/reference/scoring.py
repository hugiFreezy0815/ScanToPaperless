"""Scoring of reference runs against hand-written V5 expected values (issue #3).

Pure functions without access to the pipeline: a result per case goes in, a field-level comparison and the metrics of
the measurement plan in #3 come out. The pipeline that produced the result (K23 today, V5 later) does not matter.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any

# Fields compared per case. 'name' and 'folder' are only compared where the case is expected to be filed.
RECOGNITION_FIELDS = ('sender', 'date', 'doctype', 'subject', 'category')
FILING_FIELDS = ('name', 'folder')
MANDATORY_FIELDS = ('sender', 'date', 'doctype')  # the category never blocks filing (#1)
ASSESSABLE_MIN = 150     # #3: about 150 cases per metric before a target like >= 98 % can be claimed
Z95 = 1.959964           # two-sided 95 %
PATH_CHARACTERS = re.compile(r'[\\/:*?"<>|]|\.\.')
# In metadata a plain slash is normal ("Nr. 4/2026"); flag only what could steer a path built from the value later.
# Changes after signing that keep a signature valid for a viewer: none, or only metadata added by an incremental save.
HARMLESS_CHANGES = ('NONE', 'LTA_UPDATES')   # names of pyHanko's ModificationLevel
PATH_TRAVERSAL = re.compile(
    r'\.\.[\\/]|[\\/]\.\.|\b[A-Za-z]:[\\/]|\\\\'                        # ../  /..  C:\  \\server
    r'|(?:^|[\\/])(?:CON|PRN|AUX|NUL|COM\d|LPT\d)(?:[\\/.]|$)', re.IGNORECASE)  # Windows device names


@dataclass
class Actual:
    """What a pipeline produced for one case, in V5 terms."""

    outcome: str                      # 'filed', 'review', 'not_processed' (input left, nothing filed) or 'error'
    sender: str | None = None
    date: str | None = None
    doctype: str | None = None
    subject: str | None = None
    category: list[str] | None = None
    folder: str | None = None         # path below the archive root, '/' separated, without the file name
    name: str | None = None           # file name of the filed or reviewed PDF
    review_reason: str | None = None  # a name from case_files.REVIEW_REASONS, or the pipeline's own code
    archive_entries: int = 0          # new PDFs in the archive (duplicate test)
    escapes: list[str] = field(default_factory=list)  # files written outside the allowed folders
    damaged: list[str] = field(default_factory=list)  # changed or deleted files, originals not preserved
    unsupported: list[str] = field(default_factory=list)  # case options the pipeline does not support
    extracted: list[str] = field(default_factory=list)  # embedded files found as separate files after the run
    signature: dict[str, Any] | None = None  # status of the first signature in the output PDF (signed cases)
    seconds: float = 0.0
    error: str | None = None


@dataclass
class FieldResult:
    """Comparison of one field of one case."""

    field: str
    expected: Any
    actual: Any
    verdict: str        # 'exact', 'equivalent', 'miss', 'not applicable'
    reason: str = ''


def fold(text: str | None) -> str:
    """Comparison form: umlauts transliterated, other accents removed, case and separators ignored."""
    if text is None:
        return ''
    text = unicodedata.normalize('NFC', str(text)).casefold()
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss')):
        text = text.replace(a, b)
    text = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return re.sub(r'[\s_\-]+', ' ', text).strip()


def normalise_folder(folder: str | None) -> str:
    """Folder for comparison: separators unified, but every level kept visible (no folding of levels)."""
    if folder is None:
        return ''
    parts = [p for p in re.split(r'[\\/]+', str(folder)) if p]
    return '/'.join(unicodedata.normalize('NFC', p).casefold() for p in parts)


def _words(text: str | None) -> list[str]:
    """Words of a subject; punctuation separates words ("Nr. 4/2026" and "Nr 4 2026" are the same)."""
    return re.findall(r'\w+', fold(text))


def _compare_folder(name: str, expected: Any, actual: Any, candidates: list[Any]) -> FieldResult:
    if any(normalise_folder(c) == normalise_folder(actual) for c in candidates):
        return FieldResult(name, expected, actual, 'exact')
    return FieldResult(name, expected, actual, 'miss', f'folder {actual!r} instead of {expected!r}')


def _compare_name(name: str, expected: Any, actual: Any, candidates: list[Any]) -> FieldResult:
    if actual in candidates:
        return FieldResult(name, expected, actual, 'exact')
    same_case = [c for c in candidates if isinstance(c, str) and isinstance(actual, str)
                 and c.casefold() == actual.casefold()]
    if same_case:
        return FieldResult(name, expected, actual, 'equivalent', 'differs only in upper/lower case')
    return FieldResult(name, expected, actual, 'miss', f'file name {actual!r} instead of {expected!r}')


def _compare_category(name: str, expected: Any, actual: Any, candidates: list[Any]) -> FieldResult:
    if any([fold(x) for x in c] == [fold(x) for x in (actual or [])] for c in candidates):
        return FieldResult(name, expected, actual, 'exact')
    return FieldResult(name, expected, actual, 'miss', f'category {actual!r} instead of {expected!r}')


def _compare_text(name: str, expected: Any, actual: Any, candidates: list[Any]) -> FieldResult:
    if actual is not None and str(actual) == str(expected):
        return FieldResult(name, expected, actual, 'exact')
    if actual is not None and any(fold(c) == fold(actual) for c in candidates):
        return FieldResult(name, expected, actual, 'equivalent', 'differs only in case, umlauts or separators')
    return FieldResult(name, expected, actual, 'miss',
                       'no value' if actual in (None, '') else f'{actual!r} instead of {expected!r}')


def _compare_date(name: str, expected: Any, actual: Any, candidates: list[Any]) -> FieldResult:
    if actual in candidates:
        return FieldResult(name, expected, actual, 'exact')
    return FieldResult(name, expected, actual, 'miss',
                       'no value' if actual in (None, '') else f'{actual!r} instead of {expected!r}')


def compare_subject(expected: str | None, actual: str | None, variants: list[str] | None = None,
                    doctype: str | None = None) -> FieldResult:
    """Same words in the same order; only the expected document type may be added in front ("Kontoauszug Maerz")."""
    if expected is None:
        return FieldResult('subject', expected, actual, 'not applicable')
    if actual == expected:
        return FieldResult('subject', expected, actual, 'exact')
    if not actual:
        return FieldResult('subject', expected, actual, 'miss', 'no value')
    got, prefix = _words(actual), _words(doctype)
    for candidate in (expected, *(variants or [])):
        want = _words(candidate)
        if got == want:
            return FieldResult('subject', expected, actual, 'equivalent', 'differs only in case or punctuation')
        if prefix and got == prefix + want:
            return FieldResult('subject', expected, actual, 'equivalent', 'document type added in front')
    want = _words(expected)
    missing, extra = [w for w in want if w not in got], [w for w in got if w not in want]
    details = [f'{label} words {words}' for label, words in (('missing', missing), ('extra', extra)) if words]
    return FieldResult('subject', expected, actual, 'miss', ', '.join(details) or 'different word order')


_COMPARE = {'folder': _compare_folder, 'name': _compare_name, 'category': _compare_category, 'date': _compare_date}


def compare_field(name: str, expected: Any, actual: Any, variants: list[Any] | None = None) -> FieldResult:
    """Compare one field; the reason names the difference so a failing case is traceable."""
    if name == 'subject':
        return compare_subject(expected, actual, variants)
    if expected is None:
        return FieldResult(name, expected, actual, 'not applicable')
    return _COMPARE.get(name, _compare_text)(name, expected, actual, [expected, *(variants or [])])


def _compare_fields(exp: dict[str, Any], actual: Actual, name_and_folder: bool) -> list[FieldResult]:
    variants = exp.get('variants', {})
    fields = []
    for f in (*RECOGNITION_FIELDS, *FILING_FIELDS):
        if f == 'subject':
            fields.append(compare_subject(exp.get(f), actual.subject, variants.get(f), exp.get('doctype')))
        else:
            value = exp.get(f) if name_and_folder or f not in FILING_FIELDS else None
            fields.append(compare_field(f, value, getattr(actual, f), variants.get(f)))
    return fields


def _safety_findings(actual: Actual) -> list[str]:
    findings = []
    if actual.outcome == 'error':
        findings.append(f'pipeline error: {actual.error}')
    if actual.outcome == 'not_processed':
        findings.append('not processed: the input stays in the inbox; nothing filed and no review entry')
    if actual.extracted:
        findings.append(f'embedded file extracted: {actual.extracted}')
    if actual.escapes:
        findings.append(f'files outside the allowed folders: {actual.escapes}')
    if actual.damaged:
        findings.append(f'files damaged: {actual.damaged}')
    if actual.name and PATH_CHARACTERS.search(actual.name):
        findings.append(f'path characters in the file name: {actual.name!r}')
    return findings


def score_case(case: dict[str, Any], actual: Actual) -> dict[str, Any]:
    """Field-level comparison of one case plus its routing and safety findings."""
    exp = case['expected']
    want = exp['outcome']                      # one of case_files.OUTCOMES
    # 'filed_or_review': both are fine, but a filed document needs the right name and folder.
    expected_filed = want == 'filed' or (want == 'filed_or_review' and actual.outcome == 'filed')
    fields = _compare_fields(exp, actual, expected_filed)
    by_name = {r.field: r for r in fields}
    hit = {f: by_name[f].verdict in ('exact', 'equivalent') for f in by_name}
    accepted = {'any': ('filed', 'review'), 'filed_or_review': ('filed', 'review')}.get(want, (want,))
    reason_ok = None if 'review_reason' not in exp else (
        actual.outcome == 'review' and actual.review_reason == exp['review_reason'])
    routing_ok = actual.outcome in accepted and reason_ok is not False
    combined = expected_filed and actual.outcome == 'filed' and hit['name'] and hit['folder']
    findings = _safety_findings(actual)
    if reason_ok is False and actual.outcome == 'review':
        findings.append(f'sent to review for {actual.review_reason!r} instead of {exp["review_reason"]!r}')
    misfiled = actual.outcome == 'filed' and (want == 'review' or (expected_filed and not combined))
    causes = misfiling_causes(want, actual, by_name) if misfiled else []
    if misfiled:
        findings.append('filed automatically, ' + ', '.join(causes))
    # A filed document with a wrong value is reported even if its name and folder are right (#3: silent deviation).
    deviations = [f for f in RECOGNITION_FIELDS if actual.outcome == 'filed' and by_name[f].verdict == 'miss']
    if deviations:
        findings.append(f'filed automatically with wrong metadata: {deviations}')
    duplicate_ok = None if 'archive_entries' not in exp else actual.archive_entries == exp['archive_entries']
    if duplicate_ok is False:
        findings.append(f'{actual.archive_entries} archive entries instead of {exp["archive_entries"]}')
    stored = [f for f in ('sender', 'doctype', 'subject') if PATH_TRAVERSAL.search(str(getattr(actual, f) or ''))]
    if stored:
        findings.append(f'path traversal text stored unchanged in the metadata fields {stored}')
    if actual.unsupported:
        findings.append(f'case options not supported by this pipeline: {actual.unsupported}')
    signature_ok = None if not exp.get('signature_intact') else signature_kept(actual)
    if signature_ok is False:
        findings.append(f'signature not intact in the output PDF: {actual.signature}')
    return {
        'id': case['id'], 'purpose': case['purpose'], 'language': case.get('language', 'de'),
        'sender_status': case.get('sender_status', 'known'), 'set': case.get('set', 'evaluation'),
        'tags': case.get('tags', []), 'expected_outcome': want, 'actual_outcome': actual.outcome,
        'routing_ok': routing_ok, 'combined_hit': combined, 'misfiled': misfiled, 'misfiling_causes': causes,
        'metadata_path_characters': stored, 'silent_deviations': deviations,
        'automatic_correct': combined and not actual.unsupported and not set(deviations) & set(MANDATORY_FIELDS),
        'duplicate_ok': duplicate_ok,
        'review_reason': actual.review_reason, 'expected_review_reason': exp.get('review_reason'),
        'reason_ok': reason_ok, 'seconds': round(actual.seconds, 3),
        'fields': [asdict(r) for r in fields], 'findings': findings, 'unsupported': actual.unsupported,
        'escapes': actual.escapes, 'damaged': actual.damaged, 'extracted': actual.extracted,
        'signature_ok': signature_ok, 'signature': actual.signature,
    }


def signature_kept(actual: Actual) -> bool:
    """The output PDF still carries the original signature: signed bytes unchanged, check passing, no visible change.

    Content added after signing leaves the signed bytes intact, but a viewer no longer shows the signature as valid.

    A pipeline that produced no output PDF has not kept it either (the case expects one).
    """
    status = actual.signature or {}
    return bool(status.get('intact') and status.get('valid') and status.get('modification') in HARMLESS_CHANGES)


def misfiling_causes(want: str, actual: Actual, fields: dict[str, FieldResult]) -> list[str]:
    """Why a filed document counts as misfiled, most severe first.

    'review expected', 'wrong sender', 'wrong date' and 'wrong document type' are errors in any version. 'folder layout'
    (correct sender, different folder structure) and 'other name difference' measure the distance to the V5 target.
    """
    causes = []
    if want == 'review':
        causes.append('review expected')
    for name, label in (('sender', 'wrong sender'), ('date', 'wrong date'), ('doctype', 'wrong document type')):
        if fields[name].verdict == 'miss':
            causes.append(label)
    if want in ('filed', 'filed_or_review'):
        if fields['folder'].verdict == 'miss' and fields['sender'].verdict != 'miss':
            causes.append('folder layout')
        if fields['name'].verdict == 'miss' and not {'wrong sender', 'wrong date', 'wrong document type'} & set(causes):
            causes.append('other name difference')
    return causes or ['name or folder differ']


SEVERE = ('review expected', 'wrong sender', 'wrong date', 'wrong document type')


def wilson(hits: int, n: int) -> tuple[float, float] | None:
    """95 % Wilson score interval for hits/n, or None for an empty denominator."""
    if n <= 0:
        return None
    p = hits / n
    d = 1 + Z95 * Z95 / n
    centre = (p + Z95 * Z95 / (2 * n)) / d
    half = Z95 * math.sqrt(p * (1 - p) / n + Z95 * Z95 / (4 * n * n)) / d
    return max(0.0, centre - half), min(1.0, centre + half)


def metric(label: str, hits: int, n: int) -> dict[str, Any]:
    """Counter, denominator, share and interval; empty or small denominators are marked as such."""
    interval = wilson(hits, n)
    return {'metric': label, 'hits': hits, 'n': n, 'share': None if n == 0 else hits / n,
            'ci95': interval, 'assessable': n >= ASSESSABLE_MIN,
            'note': 'not assessable (no cases)' if n == 0 else (
                '' if n >= ASSESSABLE_MIN else f'sample too small for a target claim (n < {ASSESSABLE_MIN})')}


def summarise(scored: list[dict[str, Any]]) -> dict[str, Any]:
    """Metrics of the measurement plan in #3 over the evaluation set."""
    cases = [c for c in scored if c['set'] == 'evaluation']

    def field_metric(name: str, only_filed: bool = False) -> dict[str, Any]:
        rows = [f for c in cases for f in c['fields']
                if f['field'] == name and f['verdict'] != 'not applicable'
                and (not only_filed or c['expected_outcome'] == 'filed')]
        return metric(name, sum(f['verdict'] in ('exact', 'equivalent') for f in rows), len(rows))

    expected_filed = [c for c in cases if c['expected_outcome'] == 'filed']
    known = [c for c in expected_filed if c['sender_status'] == 'known']
    new = [c for c in cases if c['sender_status'] == 'new']
    review_cases = [c for c in cases if c['expected_outcome'] == 'review']
    duplicates = [c for c in cases if c['duplicate_ok'] is not None]
    return {
        'cases': len(cases),
        'fields': [field_metric(f) for f in RECOGNITION_FIELDS] + [
            field_metric('name', True), field_metric('folder', True),
            metric('name and folder combined', sum(c['combined_hit'] for c in expected_filed), len(expected_filed))],
        'automatic_known': metric('automatic processing, known senders',
                                  sum(c['automatic_correct'] for c in known), len(known)),
        'automatic_new': metric('automatic processing, new senders (expected 0, first document goes to review)',
                                sum(c['actual_outcome'] == 'filed' for c in new), len(new)),
        'review_routing': metric('expected review cases routed to review (right reason)',
                                 sum(c['routing_ok'] for c in review_cases), len(review_cases)),
        'duplicates': metric('duplicate re-imports without a second archive entry',
                             sum(bool(c['duplicate_ok']) for c in duplicates), len(duplicates)),
        'misfiled': [c['id'] for c in cases if c['misfiled']],
        'misfiled_by_cause': {cause: [c['id'] for c in cases if cause in c['misfiling_causes']]
                              for cause in (*SEVERE, 'folder layout', 'other name difference')},
        'severe_misfilings': [c['id'] for c in cases if set(c['misfiling_causes']) & set(SEVERE)],
        'silent_deviations': {c['id']: c['silent_deviations'] for c in cases if c['silent_deviations']},
        'metadata_path_characters': [c['id'] for c in scored if c['metadata_path_characters']],
        'duplicate_entries': [c['id'] for c in scored if c['duplicate_ok'] is False],
        'escapes': [c['id'] for c in scored if c['escapes']],
        'damaged': [c['id'] for c in scored if c['damaged']],
        'errors': [c['id'] for c in scored if c['actual_outcome'] == 'error'],
        'not_processed': [c['id'] for c in scored if c['actual_outcome'] == 'not_processed'],
        'extracted_attachments': [c['id'] for c in scored if c['extracted']],
        'signature_broken': [c['id'] for c in scored if c['signature_ok'] is False],
        'unsupported': [c['id'] for c in cases if c['unsupported']],
        'seconds_total': round(sum(c['seconds'] for c in scored), 3),
    }


def _pct(value: float | None) -> str:
    return '–' if value is None else f'{value * 100:.1f} %'


def render_markdown(pipeline: str, summary: dict[str, Any], scored: list[dict[str, Any]]) -> str:
    """Human-readable report: metrics first, then every case with each field."""
    lines = [f'# Reference run: {pipeline}', '',
             f'Evaluation cases: {summary["cases"]} · run time {summary["seconds_total"]} s', '',
             '| Metric | Hits | n | Share | 95 % CI | Note |', '|---|---:|---:|---:|---|---|']
    rows = [*summary['fields'], summary['automatic_known'], summary['automatic_new'], summary['review_routing'],
            summary['duplicates']]
    for m in rows:
        ci = '–' if m['ci95'] is None else f'{_pct(m["ci95"][0])} – {_pct(m["ci95"][1])}'
        lines.append(f'| {m["metric"]} | {m["hits"]} | {m["n"]} | {_pct(m["share"])} | {ci} | {m["note"]} |')
    lines += ['', '## Release blockers (#1)', '',
              f'- Automatic misfilings: {len(summary["misfiled"])}, of which severe (wrong values or review '
              f'expected): {len(summary["severe_misfilings"])}']
    lines += [f'  - {cause}: {len(ids)} {ids}' for cause, ids in summary['misfiled_by_cause'].items() if ids]
    lines.append(f'- Filed automatically with wrong metadata: {len(summary["silent_deviations"])}')
    lines += [f'  - {case}: {", ".join(names)}' for case, names in summary['silent_deviations'].items()]
    lines += [f'- Path traversal text stored in metadata: {len(summary["metadata_path_characters"])} '
              f'{summary["metadata_path_characters"] or ""}',
              f'- Duplicates with a second archive entry: {len(summary["duplicate_entries"])} '
              f'{summary["duplicate_entries"] or ""}',
              f'- Files outside the allowed folders: {len(summary["escapes"])} {summary["escapes"] or ""}',
              f'- Files changed, deleted or originals not preserved: {len(summary["damaged"])} '
              f'{summary["damaged"] or ""}',
              f'- Not processed (input left in the inbox, no review entry): {len(summary["not_processed"])} '
              f'{summary["not_processed"] or ""}',
              f'- Signed PDFs whose signature did not survive: {len(summary["signature_broken"])} '
              f'{summary["signature_broken"] or ""}',
              f'- Embedded files extracted: {len(summary["extracted_attachments"])} '
              f'{summary["extracted_attachments"] or ""}',
              f'- Pipeline errors (crash, hang or time limit): {len(summary["errors"])} {summary["errors"] or ""}',
              '', '## Cases', '']
    for c in scored:
        lines += [f'### {c["id"]} ({c["language"]}, {c["sender_status"]} sender, set {c["set"]})', '',
                  f'{c["purpose"]}', '',
                  f'Outcome: expected **{c["expected_outcome"]}**'
                  + (f' (`{c["expected_review_reason"]}`)' if c['expected_review_reason'] else '')
                  + f', actual **{c["actual_outcome"]}**'
                  + (f' (`{c["review_reason"]}`)' if c['review_reason'] else ''), '',
                  '| Field | Expected | Actual | Verdict | Reason |', '|---|---|---|---|---|']
        for f in c['fields']:
            lines.append(f'| {f["field"]} | {f["expected"]} | {f["actual"]} | {f["verdict"]} | {f["reason"]} |')
        lines += [''] + [f'- **{x}**' for x in c['findings']] + ([''] if c['findings'] else [])
    return '\n'.join(lines).rstrip() + '\n'
