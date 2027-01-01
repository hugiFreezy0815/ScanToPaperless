"""Golden results of the pipeline on a fixed synthetic corpus (first recorded with K23, issue #3; since D-14 with V5).

Every case writes one synthetic PDF into the inbox of a fresh, isolated installation with its own archive folder, runs
the pipeline (`ki_scan.process`) with a simulated local model, and records what it produced: target folder,
relative path and file name, selected XMP fields, the review reason, the archive database rows, and the state K23
keeps for later (names register, observations and rules, supplement list, inbox). Volatile values (times, run IDs,
hashes of generated files) are removed, so two runs of the same code give the same result.

Usage (from the repository root):

    python -B tests/characterisation/k23_golden.py --check     # compare with the stored golden file (default)
    python -B tests/characterisation/k23_golden.py --record    # write the golden file from the current code
    python -B tests/characterisation/k23_golden.py --show ID   # print the result of one case

Exit code 0 = identical, 1 = differences (listed per case and field), 2 = usage or setup error.

Later refactoring steps must reproduce these results exactly, or change the golden file in the same pull request
with the intended difference explained. No real documents or names are used.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pymupdf
import qrcode

REPO = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).with_name('golden') / 'k23_pipeline.json'

# XMP fields that change on every run or depend on the bytes of a generated file.
VOLATILE_XMP = {
    'processingId', 'processingDate', 'originalSHA256', 'sourcePartSHA256', 'reviewSourceSHA256', 'sourcePartId',
    'documentId', 'programVersion', 'programBuild',
}
# Keys of the PART_EVENTS that are timings or run-specific identifiers.
VOLATILE_EVENT = re.compile(
    r'(sekunden|_s$|^s_|zeit|dauer|ms$|token|batch|part_id|hash|sha|pfad|ziel|quelle_datei)', re.IGNORECASE)
# Database columns that depend on file bytes, file times or the moment of indexing.
VOLATILE_DB = {'sha', 'groesse', 'mtime', 'indexiert', 'doc_id', 'text', 'suchtext'}
# Times and the ID of the correction transaction in observations and rules (table 'kv').
VOLATILE_KV = {'zeit', 'erstellt', 'korrektur'}
# Documents without a usable identity are named after the run: '<date>-<time>-<random>_Dokument-001.pdf'.
RUN_ID = re.compile(r'^\d{8}-\d{6}-[0-9a-f]+(?=_)')
PART_EVENTS = ('Part finished', 'Part indexed review', 'Part review')

EMPLOYER_A = 'Alpenblick Treuhand AG'
EMPLOYER_B = 'Seewald Logistik AG'


@dataclass(frozen=True)
class Answer:
    """What the simulated model answers for a case."""

    sender: str
    doctype: str
    subject: str
    route: str | None
    entity: str | None = None


@dataclass(frozen=True)
class Case:
    """One synthetic document and the state of the test root before it is processed."""

    case_id: str
    purpose: str
    pages: tuple[tuple[str, ...], ...]
    answer: Answer
    setup: tuple[str, ...] = ()
    separator_after_page: tuple[int, ...] = ()
    process_twice: bool = False
    extra: dict[str, str] = field(default_factory=dict)


def _letter(sender: str, place: str, date_line: str, *lines: str) -> tuple[str, ...]:
    return (sender, place, date_line, *lines)


CORPUS: tuple[Case, ...] = (
    Case('C01_payslip_clear_heading', 'Clear heading: filed automatically',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Lohnabrechnung Maerz 2026',
                  'Monatslohn CHF 7000.00', 'AHV/IV/EO-Beitrag CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung Maerz 2026', 'arbeit_lohn')),
    Case('C02_payslip_without_heading', 'R3 today: correct type without heading goes to review',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Angaben fuer den Monat Maerz',
                  'Betrag CHF 7000.00', 'Abzug CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung', 'arbeit_lohn')),
    Case('C03_type_contradicted_by_content', 'Model names a type that the content contradicts: review',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Arbeitsvertrag',
                  'Zwischen den Parteien wird vereinbart', 'Beginn am 1. Maerz 2026'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung', 'arbeit_lohn')),
    Case('C04_type_confirmed_for_sender', 'R3 today: no heading, type confirmed for this sender',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Angaben fuer den Monat Maerz',
                  'Betrag CHF 7000.00', 'Abzug CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung', 'arbeit_lohn'),
         setup=('confirm_type',)),
    Case('C05_payslip_may_subject', 'R1, payroll profile off (default): the subject is stored as the model gives it',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Mai 2026', 'Lohnabrechnung Mai 2026',
                  'Monatslohn CHF 7050.00', 'AHV/IV/EO-Beitrag CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Mai 2026', 'arbeit_lohn')),
    Case('C06_other_employer_with_rule', 'Confirmed rule for employer A is not applied to employer B (compare C16)',
         (_letter(EMPLOYER_B, 'Hafenweg 3, 8590 Romanshorn', 'Romanshorn, 27. November 2026',
                  'Lohnabrechnung November 2026', 'Monatslohn CHF 7110.00', 'AHV/IV/EO-Beitrag CHF -375.00'),),
         Answer(EMPLOYER_B, 'Lohnabrechnung', 'Lohnabrechnung November 2026', 'arbeit_lohn'),
         setup=('rule_employer_a',)),
    Case('C07_telecom_invoice', 'Ordinary invoice with heading and amount',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026', 'wohnen_telekom')),
    Case('C08_insurance_policy', 'Insurance policy, sender named only in letterhead and footer',
         (_letter('Muster Versicherung AG', 'Postfach, 8000 Zuerich', 'Zuerich, 9. August 2026',
                  'Versicherungsschein Hausrat 2026', 'Versicherungssumme CHF 80000.00',
                  'Muster Versicherung AG, Postfach, 8000 Zuerich'),),
         Answer('Muster Versicherung AG', 'Versicherungsschein', 'Versicherungsschein Hausrat 2026', 'vers_hausrat')),
    Case('C09_letter_without_date', 'No date on the document: review instead of filing',
         (('Muster Versicherung AG', 'Postfach, 8000 Zuerich', 'Versicherungsschein Hausrat',
           'Versicherungssumme CHF 80000.00'),),
         Answer('Muster Versicherung AG', 'Versicherungsschein', 'Versicherungsschein Hausrat', 'vers_hausrat')),
    Case('C10_sender_short_form', 'R2: letterhead shows a short form, footer the full legal name',
         (_letter('Muster Import', 'Industriestrasse 9, 6340 Baar', 'Baar, 30. November 2026', 'Rechnung',
                  'Lieferung Bueromaterial CHF 120.00',
                  'Swiss Import Muster AG, Industriestrasse 9, 6340 Baar'),),
         Answer('Muster Import', 'Rechnung', 'Rechnung Bueromaterial', 'einkauf')),
    Case('C11_folder_with_other_legal_form', 'R4: a folder for the same name with another legal form exists',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026', 'wohnen_telekom'),
         setup=('similar_folder',)),
    Case('C12_batch_with_separator', 'Two documents in one scan, separated by a QR separator sheet',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),
          _letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 2. November 2026', 'Monatsrechnung Oktober 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung')),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung', 'wohnen_telekom'),
         separator_after_page=(1,)),
    Case('C13_same_file_twice', 'The same file is put into the inbox twice: no second archive entry',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026', 'wohnen_telekom'),
         process_twice=True),
    Case('C14_date_far_in_future', 'A date far in the future is not accepted as document date: review',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2099', 'Monatsrechnung November 2099',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2099', 'wohnen_telekom')),
    Case('C15_payslip_may_profile_on', 'R1, payroll profile on: the subject keeps the document type',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Mai 2026', 'Lohnabrechnung Mai 2026',
                  'Monatslohn CHF 7050.00', 'AHV/IV/EO-Beitrag CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Mai 2026', 'arbeit_lohn'),
         setup=('payroll_profile',)),
    Case('C16_same_employer_with_rule', 'Confirmed rule for employer A decides the category, not the model',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Lohnabrechnung Maerz 2026',
                  'Monatslohn CHF 7000.00', 'AHV/IV/EO-Beitrag CHF -375.00'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung Maerz 2026', 'wohnen_telekom'),
         setup=('rule_employer_a',)),
    Case('C17_counter_heading_type_confirmed', 'R3: a real counter-heading outweighs the confirmed type, review',
         (_letter(EMPLOYER_A, 'Seestrasse 7, 6300 Zug', 'Zug, 25. Maerz 2026', 'Arbeitsvertrag',
                  'Zwischen den Parteien wird vereinbart', 'Beginn am 1. Maerz 2026'),),
         Answer(EMPLOYER_A, 'Lohnabrechnung', 'Lohnabrechnung', 'arbeit_lohn'),
         setup=('confirm_type',)),
    Case('C18_sender_not_identified', 'The model names no sender: review without a proposed name',
         (_letter('Seestrasse 7, 6300 Zug', 'Postfach', 'Zug, 25. Maerz 2026', 'Mitteilung', 'Besten Dank'),),
         Answer('', 'Mitteilung', 'Mitteilung', None)),
    Case('C19_new_sender', 'First document of a sender that the user has not confirmed: review',
         (_letter('Mustertel AG', 'Bahnhofstrasse 1, 9500 Wil', 'Wil, 1. Dezember 2026', 'Monatsrechnung November 2026',
                  'Abo monatlich CHF 49.00', 'Besten Dank fuer Ihre Zahlung'),),
         Answer('Mustertel AG', 'Monatsrechnung', 'Monatsrechnung November 2026', 'wohnen_telekom'),
         setup=('new_sender',)),
)
# Only past dates and dates far in the future are used, so the results do not change as time passes.


def _program_folder() -> Path:
    """Assemble the flat program folder (as installed and as packaged) in a temporary directory."""
    sys.path.insert(0, str(REPO / 'tools'))
    import assemble_package

    folder = Path(tempfile.mkdtemp(prefix='K23-golden-program-'))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    assemble_package.assemble(folder)
    return folder


def _import_product() -> dict[str, Any]:
    """Import the unchanged K23 modules and the test helpers from the assembled program folder."""
    sys.path.insert(0, str(_program_folder()))
    import Selbsttest_KI_Scan as fx  # noqa: N813

    fx.testwurzel_isolieren()  # never touch an installation, even when started from a program folder
    import ki_scan as scan
    import ki_scan_base as base
    import ki_scan_db as kdb
    import ki_scan_learning as learning
    import ki_scan_model as model
    import ki_scan_names as names
    import ki_scan_naming as naming
    import Selbsttest_K22 as k22  # noqa: N813

    return {'fx': fx, 'base': base, 'kdb': kdb, 'learning': learning, 'model': model, 'names': names,
            'naming': naming, 'scan': scan, 'k22': k22}


def _simulated_model(mods: dict[str, Any], answer: Answer) -> Any:
    """Real model class with the call to Ollama replaced by fixed answers (same pattern as the K23 self-tests)."""
    base_model = mods['model'].Model

    class SimulatedModel(base_model):  # type: ignore[misc, valid-type]
        def __init__(self) -> None:
            super().__init__(None, 'direkt')

        def api(self, path: str, data: dict[str, Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
            data = data or {}
            if not data.get('prompt'):
                return {'models': []}
            reply = self.reply(json.loads(data['prompt']), data['format'])
            return {'done_reason': 'stop', 'response': json.dumps(reply), 'load_duration': 0,
                    'prompt_eval_count': 1000, 'prompt_eval_duration': 1, 'eval_count': 50, 'eval_duration': 1}

        @staticmethod
        def reply(payload: Any, schema: dict[str, Any]) -> dict[str, Any]:
            props = schema['properties']
            source = payload.get('source', payload) if isinstance(payload, dict) else {}
            key = next(iter(source)) if isinstance(source, dict) and source else ''
            if 'sender_ref' in props:
                return {'absender': answer.sender, 'sender_ref': key, 'dokumentart': answer.doctype,
                        'betreff': answer.subject, 'subject_ref': key}
            if 'issuer' in props:
                return {'issuer': 'confirmed', 'issuer_beleg': '', 'subject': 'confirmed', 'subject_beleg': ''}
            if 'verdict' in props:
                return {'verdict': 'confirmed'}
            if 'selection' in props:
                options = payload.get('options') or []
                first = next((o for o in options if o['precision'] == 'day'), None)
                return {'selection': first['id'] if first else '', 'role': 'issue' if first else 'uncertain'}
            if 'route' in props:
                offered = json.dumps(props['route'])
                route = answer.route if answer.route and f'"{answer.route}"' in offered else None
                return {'route': route, 'entity': answer.entity}
            return {k: '' for k in props}

    return SimulatedModel()


def _write_pdf(mods: dict[str, Any], path: Path, case: Case) -> None:
    with pymupdf.open() as doc:
        for number, lines in enumerate(case.pages, start=1):
            page = doc.new_page()
            for row, line in enumerate(lines):
                page.insert_text((60, 90 + row * 30), line, fontsize=14)
            if number in case.separator_after_page:
                for _ in range(2):  # double-sided separator sheet, as in the K23 self-tests
                    sheet = doc.new_page()
                    sheet.insert_image(pymupdf.Rect(150, 150, 450, 450), stream=_qr_png(mods['scan'].MARK))
        doc.set_metadata({})
        doc.save(path, no_new_id=True)


def _qr_png(text: str) -> bytes:
    buffer = io.BytesIO()
    qrcode.make(text).save(buffer, format='PNG')
    return buffer.getvalue()


def _prepare_root(mods: dict[str, Any], root: Path, case: Case) -> None:
    base, kdb, names = mods['base'], mods['kdb'], mods['names']
    kdb.startup(root)  # an existing database makes K23 index every filed document
    if 'confirm_type' in case.setup:
        registry = names.Registry.load(root / 'Programm' / mods['scan'].NAMES_FILE)
        registry.apply([('sender_new', EMPLOYER_A), ('type_new', EMPLOYER_A, case.answer.doctype)])
        registry.senders[EMPLOYER_A]['dokumentarten'][case.answer.doctype]['status'] = names.CONFIRMED
        registry.save()
    if 'rule_employer_a' in case.setup:
        learning = mods['learning']
        with base.CorrectionJournal(root).transaction('test', 'confirmed rule') as tx:
            learning.create_rule(tx, root, learning.SPECIFIC, EMPLOYER_A, 'Lohnabrechnung', 'arbeit_lohn')
    if 'payroll_profile' in case.setup:
        base.atomic_json(root / 'Programm' / mods['naming'].PROFILE_FILE, {'lohnabrechnung': True})
    if 'similar_folder' in case.setup:
        rel = 'Mustertel/2026-10-01_Mustertel_Monatsrechnung-Oktober-2026.pdf'
        mods['k22'].pdf_mit_xmp(root, rel, ['Monatsrechnung Oktober 2026'],
                                {'provider': 'Mustertel GmbH', 'documentType': 'Monatsrechnung',
                                 'subject': 'Monatsrechnung Oktober 2026', 'category': 'Wohnen',
                                 'subcategory': 'Telekommunikation', 'categoryStatus': 'confirmed',
                                 'documentdate': '2026-10-01'})


@contextlib.contextmanager
def _portable(mods: dict[str, Any]) -> Iterator[None]:
    """Same portable publishing the K23 self-tests use outside Windows; on Windows the real publishing runs."""
    scan, fx, k22 = mods['scan'], mods['fx'], mods['k22']
    json_writer = scan.create_json if os.name == 'nt' else fx.portable_json
    with k22.ablage_portabel(), patch.object(scan, 'create_json', json_writer):
        yield


@contextlib.contextmanager
def _quiet_logging() -> Iterator[list[tuple[str, dict[str, Any]]]]:
    events: list[tuple[str, dict[str, Any]]] = []

    class Collector(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if isinstance(record.args, tuple) and len(record.args) == 3:  # noqa: PLR2004 - K23 event format
                with contextlib.suppress(ValueError, TypeError):
                    events.append((str(record.args[1]), json.loads(record.args[2])))

    handler, logger = Collector(), logging.getLogger()
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield events
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


def _stable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in sorted(value.items()) if not VOLATILE_EVENT.search(str(k))}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    return value


def _xmp(mods: dict[str, Any], pdf: Path) -> dict[str, str]:
    fields = mods['scan'].read_xmp(pdf)
    result = {k: v for k, v in sorted(fields.items()) if k not in VOLATILE_XMP}
    if 'fieldProvenance' in result:
        with contextlib.suppress(ValueError):
            result['fieldProvenance'] = _stable(json.loads(result['fieldProvenance']))
    return result


def _database(mods: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    path = mods['kdb'].path(root)
    if not path.is_file():
        return []
    with contextlib.closing(sqlite3.connect(path)) as con:
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute('SELECT * FROM dokumente ORDER BY rel')]
    for row in rows:
        for column in VOLATILE_DB:
            row.pop(column, None)
        with contextlib.suppress(ValueError, TypeError):
            row['xmp'] = {k: v for k, v in sorted(json.loads(row['xmp']).items()) if k not in VOLATILE_XMP}
    return rows


def _learned(mods: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    """Observations and rules (table 'kv'). The keys contain document IDs, so only the area and the value are kept."""
    with contextlib.closing(sqlite3.connect(mods['kdb'].path(root))) as con:
        rows = con.execute('SELECT bereich, wert FROM kv').fetchall()
    entries = [{'bereich': area, **{k: v for k, v in json.loads(value).items() if k not in VOLATILE_KV}}
               for area, value in rows]
    return sorted(entries, key=lambda e: json.dumps(e, sort_keys=True))


def _names_register(mods: dict[str, Any], root: Path) -> dict[str, Any]:
    data = mods['base'].read_json(root / 'Programm' / mods['scan'].NAMES_FILE, {}) or {}
    return {k: data[k] for k in ('absender', 'getrennt', 'offene_fragen') if k in data}


def _supplements(mods: dict[str, Any], root: Path) -> list[dict[str, Any]]:
    """Supplement list (documents with an open date); paths relative to the archive folder."""
    archive = mods['k22'].ablage(root)
    data = mods['base'].read_json(root / 'Programm' / mods['base'].SUPPLEMENT_FILE, {}) or {}
    entries = []
    for entry in data.get('eintraege', {}).values():
        entries.append({**{k: v for k, v in entry.items() if k != 'zeit'},
                        'pfad': Path(entry['pfad']).relative_to(archive).as_posix()})
    return sorted(entries, key=lambda e: e['pfad'])


def run_case(mods: dict[str, Any], case: Case) -> dict[str, Any]:
    """Process one case in a fresh root and return its normalised result."""
    scan = mods['scan']
    with tempfile.TemporaryDirectory(prefix='K23-golden-', ignore_cleanup_errors=True) as tmp:
        confirmed = [case.answer.sender] if case.answer.sender and 'new_sender' not in case.setup else []
        root = mods['k22'].neue_wurzel(tmp, *confirmed)
        archive = mods['k22'].ablage(root)
        (root / '00_Eingang').mkdir()
        _prepare_root(mods, root, case)
        before = {p for p in archive.rglob('*.pdf')}
        runs = 2 if case.process_twice else 1
        with _quiet_logging() as events, _portable(mods):
            processed, inbox_left = [], []
            for _ in range(runs):
                inbox = root / '00_Eingang' / 'input.pdf'
                _write_pdf(mods, inbox, case)
                processed.append(bool(scan.process(inbox, root, _simulated_model(mods, case.answer))))
                inbox_left.append(sorted(p.name for p in inbox.parent.iterdir()))  # K23 has to empty the inbox itself
                inbox.unlink(missing_ok=True)
        outputs = []
        for folder, path in (('01_Fertig', archive), ('02_Pruefen', root / '02_Pruefen')):
            for pdf in sorted(path.rglob('*.pdf')):
                if pdf in before:
                    continue
                review = pdf.with_suffix(mods['base'].REVIEW_SUFFIX)
                record = json.loads(review.read_text(encoding='utf-8')) if review.is_file() else {}
                rel = RUN_ID.sub('<run>', pdf.relative_to(path).as_posix())
                outputs.append({'folder': folder, 'path': rel,
                                'xmp': _xmp(mods, pdf),
                                'review': {k: record.get(k) for k in ('grund_code', 'status', 'kategorie_quelle')
                                           if k in record}})
        parts = [_stable(data) for name, data in events if name in PART_EVENTS]
        return {'purpose': case.purpose, 'processed': processed, 'inbox_left': inbox_left,
                'outputs': outputs, 'part_events': parts,
                'originals': len(list((root / '03_Originale').iterdir())), 'database': _database(mods, root),
                'learned': _learned(mods, root), 'names_register': _names_register(mods, root),
                'supplements': _supplements(mods, root)}


def run_corpus(only: str | None = None) -> dict[str, Any]:
    """Run every case (or one) and return {case_id: result}."""
    mods = _import_product()
    return {c.case_id: run_case(mods, c) for c in CORPUS if only in (None, c.case_id)}


MISSING = '<missing>'  # a missing field differs from a field with the value null


def _diff(expected: Any, actual: Any, where: str, out: Callable[[str], None]) -> int:
    if isinstance(expected, dict) and isinstance(actual, dict):
        keys = sorted(set(expected) | set(actual))
        return sum(_diff(expected.get(k, MISSING), actual.get(k, MISSING), f'{where}.{k}', out) for k in keys)
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return sum(_diff(e, a, f'{where}[{i}]', out) for i, (e, a) in enumerate(zip(expected, actual, strict=True)))
    if expected != actual:
        out(f'  {where}: expected {json.dumps(expected, ensure_ascii=False)[:200]}, '
            f'got {json.dumps(actual, ensure_ascii=False)[:200]}')
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """Command line entry point; see the module docstring."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='compare with the golden file (default)')
    mode.add_argument('--record', action='store_true', help='write the golden file from the current code')
    mode.add_argument('--show', metavar='CASE_ID', help='print the result of one case')
    args = parser.parse_args(argv)
    if args.show:
        print(json.dumps(run_corpus(args.show), ensure_ascii=False, indent=1))
        return 0
    results = run_corpus()
    if args.record:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(results, ensure_ascii=False, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        print(f'Recorded {len(results)} cases in {GOLDEN.relative_to(REPO).as_posix()}')
        return 0
    if not GOLDEN.is_file():
        print(f'Golden file missing: {GOLDEN.relative_to(REPO).as_posix()} (run with --record first)')
        return 2
    golden = json.loads(GOLDEN.read_text(encoding='utf-8'))
    differences = 0
    for case_id in sorted(set(golden) | set(results)):
        lines: list[str] = []
        count = _diff(golden.get(case_id), results.get(case_id), case_id, lines.append)
        print(f'{"OK  " if not count else "DIFF"} {case_id}' + (f' ({count} difference(s))' if count else ''))
        for line in lines:
            print(line)
        differences += count
    print(f'{len(results)} cases, {differences} difference(s)')
    return 1 if differences else 0


if __name__ == '__main__':
    raise SystemExit(main())
