"""Checks that a date has to pass before it counts as the date of the document (#6). They only look at the text."""

import datetime as dt
import re

import ki_scan_core as core

# Day, month and a year with two digits.
SHORT_YEAR = re.compile(r'(?<![\w./-])(?P<d>\d{1,2})\s*([./-])\s*(?P<m>\d{1,2})\s*\2\s*(?P<y>\d\d)(?!\w|[./-]\s*\d)')
OTHER_ROLES = ('zahlungsfrist', 'geburt', 'beginn', 'ablauf')     # what a label says about its date
NOT_CERTAIN = ('DATUM_KEINE_KANDIDATEN', 'DATUM_ROLLE_MEHRDEUTIG')


def check(tolerance, date, pages):
    """The result of a date search, or the reason why its date stays open.

    `tolerance`: days that a date may lie in the future. The user confirmed the label of a date rule, so only this check
    applies to its date."""
    valid = date['date_status'] == 'DATE_VALID'
    latest = dt.date.today() + dt.timedelta(days=tolerance)
    named = valid and date['datum'] in _labelled(pages)     # a label and the full year: clear, whatever else is there
    if date.get('date_source') != 'regel' and not named and (valid or date.get('date_grund') in NOT_CERTAIN):
        short = _short_years(pages, latest)
        if short:
            [(value, page), *others] = short.items()
            proposal = {} if others else {'datum_vorschlag': {'wert': value, 'seite': page, 'lesart': ''}}
            return _open('DATUM_JAHR_ZWEISTELLIG', date, **proposal)
    if not valid:
        return date
    year, month, day = map(int, date['datum'].split('-'))
    if dt.date(year, month or 1, day or 1) > latest:
        return _open('DATUM_IN_ZUKUNFT', date)
    roles = {found['hinweis'] for found in core.date_candidates(pages) if found['value'] == date['datum']}
    if date['date_source'] != 'regel' and roles and roles <= set(OTHER_ROLES) and not named:
        return _open('DATUM_ANDERE_BEDEUTUNG', date)
    return date


def _open(reason, date, **extra):
    if date['date_status'] == 'DATE_VALID':
        extra['datum_abgelehnt'] = {'wert': date['datum'], 'grund': reason}
    return core.pending(reason, **extra)


def _short_years(pages, latest):
    """Dates with a label such as 'Rechnungsdatum' and a year of two digits, but not if the full date is there as well.
    The century is assumed, so such a date is only good for a proposal."""
    def full(match):
        try:
            date = dt.date(2000 + int(match['y']), int(match['m']), int(match['d']))
        except ValueError:
            return match.group()
        before = date.year - 100
        year = before if date > latest and core.year_ok(before, core.FIRST_YEAR) else date.year
        return f"{match['d']}.{match['m']}.{year}"

    completed = [SHORT_YEAR.sub(full, page) for page in pages]
    in_full = {option['value'] for option in core.date_candidates(pages)}
    return {value: page for value, page in _labelled(completed).items() if value not in in_full}


def _labelled(pages):
    """Dates of the main document that a label or 'place, date' names as its date, with the page. Columns of a table do
    not count: the heading 'Datum' stands over the bookings of every bank statement."""
    return {value: number for number, page in enumerate(pages, 1) if not core.attachment_page(page)
            for value, _line, _text, kind in core.labelled_dates(page) if value and kind != 'spalte'}
