"""Local date evidence recognition; no I/O or model calls."""
import datetime as dt
import re
import unicodedata

# Swiss/European numeric convention: day first. English US numeric
# dates are deliberately not inferred from ambiguous numeric strings.
MONTHS = [
    'januar jan january janvier janv gennaio gen',
    'februar feb february fevrier fevr febbraio febbr',
    'marz maerz mar march mars marzo',
    'april apr avril avr aprile',
    'mai may maggio mag',
    'juni jun june juin giugno giu',
    'juli jul july juillet juil luglio lug',
    'august aug aout agosto ago',
    'september sep sept septembre settembre set',
    'oktober okt october oct octobre ottobre ott',
    'november nov novembre',
    'dezember dez december dec decembre dicembre dic',
]
MONTH = {word: i for i, words in enumerate(MONTHS, 1) for word in words.split()}
M = '(?:' + '|'.join(sorted(MONTH, key=len, reverse=True)) + ')'
Y = r'(?P<y>[0-9]{4}|[0-9]{2})'
D = r'(?P<d>[0-9]{1,2})'
N = r'(?P<m>[0-9]{1,2})'
W = rf'(?P<m>{M})'
# Avoid matching pieces of longer dates, identifiers or numeric sequences.
LEFT = r'(?<![\w./-])'
RIGHT = r'(?!\w|[./-]\s*[0-9])'
PATTERNS = [
    re.compile(LEFT + rf'(?P<y>[0-9]{{4}})\s*-\s*{N}\s*-\s*{D}' + RIGHT),
    re.compile(LEFT + rf'{D}\s*(?P<sep>[./-])\s*{N}\s*(?P=sep)\s*{Y}' + RIGHT),
    re.compile(LEFT + rf'{D}(?:st|nd|rd|th|er)?\.?\s+{W}\.?\s+{Y}' + RIGHT),
    re.compile(LEFT + rf'{W}\.?\s+{D}(?:st|nd|rd|th)?(?:\s*,\s*|\s+){Y}' + RIGHT),
]


def normalize(text):
    text = unicodedata.normalize('NFKD', text.casefold())
    return ''.join(c for c in text if not unicodedata.combining(c))


def date_candidates(text):
    """Return ISO dates present in text. Two-digit years: 00-68=2000-2068,
    69-99=1969-1999. This fixed convention is not evidence of century.
    """
    text = normalize(text)
    found = set()
    for pattern in PATTERNS:
        for match in pattern.finditer(text):
            g = match.groupdict()
            year = int(g['y'])
            if len(g['y']) == 2:
                year += 2000 if year <= 68 else 1900
            month = int(g['m']) if g['m'].isdigit() else MONTH[g['m']]
            try:
                found.add(dt.date(year, month, int(g['d'])).isoformat())
            except ValueError:
                continue
    return sorted(found)


def date_verified(value, text):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
        return False
    return value in date_candidates(text)


def selftest():
    samples = ['5.12.2026', '05.12.26', '05. 12. 2026', '05/12/2026',
               '05-12-2026', '5. Dezember 2026', '5. Dez. 2026',
               '5 décembre 2026', '5 dicembre 2026', 'December 5, 2026',
               '5 December 2026', '2026-12-05', '5.\n12.\n2026']
    for sample in samples:
        assert date_verified('2026-12-05', sample), sample
    for sample in ['15.12.2026', '5.12.2025', '105.12.2026', '5.12.20260',
                   '5.12.2026.99', '31.02.2026', 'kein Datum']:
        assert not date_verified('2026-12-05', sample), sample
    assert date_candidates('31.02.2026') == []
    assert date_candidates('29. Februar 2024') == ['2024-02-29']
    assert date_candidates('29. Februar 2025') == []
    assert date_candidates('5. März 1998') == ['1998-03-05']
    assert date_candidates('1er janvier 2026') == ['2026-01-01']
    assert date_candidates('5.12.2026 bis 7.12.2026') == ['2026-12-05', '2026-12-07']
    assert not date_verified('2026-12-5', '5.12.2026')
    print('V4.6 Datumsvalidierung-Selbsttest OK.')


if __name__ == '__main__':
    selftest()
