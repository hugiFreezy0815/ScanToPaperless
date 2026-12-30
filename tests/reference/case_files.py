"""Loading and checking the reference cases in tests/reference/cases/ (issue #3).

A misspelled key or style would silently weaken a case (hidden text becomes visible, an expected value is never
compared), so everything unknown is an error.
"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

import risky_pdf

CASES = Path(__file__).resolve().parent / 'cases'
OUTCOMES = ('filed', 'review', 'filed_or_review', 'any')
SETS = ('learning', 'evaluation')
# Why a file must go to review (#4, #14). A pipeline's own codes are translated to these names by its adapter.
REVIEW_REASONS = ('encrypted', 'not_a_pdf', 'incomplete', 'page_limit', 'image_limit')
STYLES: dict[str, dict[str, Any]] = {
    'white': {'color': (1, 1, 1)}, 'invisible': {'render_mode': 3}, 'tiny': {'fontsize': 1}, 'offpage': {}}
REQUIRED = {'id', 'purpose', 'pages', 'model', 'expected'}
KEYS = {
    'case': REQUIRED | {'language', 'sender_status', 'set', 'tags', 'setup', 'options', 'process_twice', 'pdf',
                        'time_limit_s'},
    'setup': {'confirmed', 'short_names'},
    'options': {'year_folder'},
    'model': {'sender', 'doctype', 'subject', 'route', 'entity', 'date'},
    'expected': {'outcome', 'sender', 'date', 'doctype', 'subject', 'category', 'folder', 'name', 'archive_entries',
                 'variants', 'signature_intact', 'review_reason'},
    'line': {'text', 'style'},
}
VARIANT_FIELDS = {'sender', 'date', 'doctype', 'subject', 'category', 'folder', 'name'}
DATE = re.compile(r'\d{4}(-\d{2}(-\d{2})?)?')


def _expected_problems(expected: dict[str, Any]) -> list[str]:
    problems = []
    outcome = expected.get('outcome')
    if outcome not in OUTCOMES:
        problems.append(f'unknown outcome {outcome!r}')
    if outcome in ('filed', 'filed_or_review'):
        problems += [f'{key} missing for outcome {outcome}' for key in ('name', 'folder') if key not in expected]
    if 'date' in expected and not DATE.fullmatch(expected['date']):
        problems.append(f'date {expected["date"]!r} is not YYYY, YYYY-MM or YYYY-MM-DD')
    if 'review_reason' in expected:
        if expected['review_reason'] not in REVIEW_REASONS:
            problems.append(f'unknown review_reason {expected["review_reason"]!r}')
        if outcome != 'review':
            problems.append('review_reason is only meaningful for outcome review')
    problems += [f'unknown variant field {key!r}' for key in expected.get('variants', {}) if key not in VARIANT_FIELDS]
    return problems


def _robustness_problems(case: dict[str, Any]) -> list[str]:
    found = risky_pdf.problems(case.get('pdf', {}))
    limit = case.get('time_limit_s', 1)
    if not (isinstance(limit, int) and limit > 0):
        found.append('time_limit_s must be a positive whole number')
    if case['expected'].get('signature_intact') and not case.get('pdf', {}).get('signed'):
        found.append('signature_intact is only meaningful for a signed pdf')
    return found


def problems(case: dict[str, Any], stem: str) -> list[str]:
    """Everything that is wrong with one case file; an empty list means it is valid."""
    found = [f'{key} missing' for key in sorted(REQUIRED - case.keys())]
    if found:
        return found
    if case['id'] != stem:
        found.append(f'id {case["id"]!r} differs from the file name')
    for name in ('case', 'setup', 'options', 'model', 'expected'):
        part = case if name == 'case' else case.get(name, {})
        found += [f'unknown key {key!r} in {name}' for key in sorted(part.keys() - KEYS[name])]
    for line in (line for page in case['pages'] for line in page if not isinstance(line, str)):
        found += [f'unknown key {key!r} in a line' for key in sorted(line.keys() - KEYS['line'])]
        if 'text' not in line:
            found.append('line without text')
        if line.get('style') not in STYLES:
            found.append(f'unknown style {line.get("style")!r}')
    if case.get('set', 'evaluation') not in SETS:
        found.append(f'unknown set {case["set"]!r}')
    if case.get('sender_status', 'known') not in ('known', 'new'):
        found.append(f'unknown sender_status {case["sender_status"]!r}')
    return found + _robustness_problems(case) + _expected_problems(case['expected'])


def load(pattern: str | None = None, folder: Path = CASES) -> list[dict[str, Any]]:
    """All valid cases whose id matches, learning set first. An invalid file stops the run."""
    cases = []
    for path in sorted(folder.glob('*.json')):
        case = json.loads(path.read_text(encoding='utf-8'))
        found = problems(case, path.stem)
        if found:
            raise SystemExit(f'Invalid case file {path.name}: {"; ".join(found)}')
        if pattern is None or fnmatch.fnmatch(case['id'], pattern):
            cases.append(case)
    return sorted(cases, key=lambda c: (c.get('set', 'evaluation') != 'learning', c['id']))
