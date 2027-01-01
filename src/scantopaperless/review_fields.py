"""What the user has to check in a document in review, why, and where it stands in the PDF (#9). No window code."""

NAMES = {'absender': 'Aussteller', 'dokumentart': 'Dokumentart', 'betreff': 'Betreff', 'datum': 'Datum'}
IDENTITY = ('absender', 'dokumentart', 'betreff')
# Reason code: the fields that settle it. Every other reason is shown for the whole document.
SETTLED_BY = {
    'IDENTITAET_UNGEKLAERT': IDENTITY, 'TEXT_VERBORGEN': tuple(NAMES),
    'ABSENDER_NEU': ('absender',), 'ABSENDER_BESTAETIGEN': ('absender',), 'NAMENSKONFLIKT_ORDNER': ('absender',),
    'DOKUMENTART_NICHT_BELEGT': ('dokumentart',), 'DOKUMENTART_UNBEKANNT': ('dokumentart',),
    'NAMENSMUSTER_PRUEFEN': ('betreff',), 'PFAD_ZU_LANG': ('betreff',), 'DATEINAME_FEHLER': ('betreff',),
    'DATUM_OFFEN': ('datum',), 'DATUM_UNPLAUSIBEL': ('datum',),
}
NO_DATE = '0000-00-00'
MONTHS = ('Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November',
          'Dezember')
MAX_TEXT = 80       # longer values never stand in one piece in a document


def open_fields(item):
    """The fields that need the user, each with the reason. A field is only left out if the analysis confirmed it."""
    stored = item['daten'].get('felder') or {}
    found = {}
    for name in NAMES:
        reasons = [text for code, text in item['gruende'] if name in _settled_by(item, code)]
        value = item['werte'].get(name)
        if name == 'datum' and value in (None, '', NO_DATE) and item['datum_vorschlag'].get('wert'):
            page = item['datum_vorschlag'].get('seite') or '?'
            reasons.append(f'Vorschlag der KI (Seite {page}) - bitte am Dokument pruefen')
        if not value or value == NO_DATE:
            reasons = reasons or ['Nicht erkannt - bitte eintragen']
        elif (stored.get(name) or {}).get('status') != 'geprueft':
            reasons = reasons or ['Nicht sicher erkannt - bitte pruefen']
        if reasons:
            found[name] = '; '.join(reasons)
    return found


def general_reasons(item):
    """The reasons that no single field settles."""
    return [text for code, text in item['gruende'] if not _settled_by(item, code)]


def _settled_by(item, code):
    if code == 'OCR_WIDERSPRUCH':
        conflicts = (item['daten'].get('ocr') or {}).get('freigabe_widersprueche') or []
        return tuple(c.get('feld') for c in conflicts if c.get('feld') in NAMES)
    return SETTLED_BY.get(code, ())


def evidence(item, name):
    """The page on which a value probably stands (from 1, or None) and the texts to look for, the best one first."""
    stored = (item['daten'].get('felder') or {}).get(name) or {}
    value, page = item['werte'].get(name), None
    texts = [stored.get('original'), value]
    if name == 'datum':
        proposal = item['datum_vorschlag']
        if not value or value == NO_DATE:
            value, page = proposal.get('wert'), proposal.get('seite')
        texts = [stored.get('original'), *date_texts(value)]
    return page, list(dict.fromkeys(t.strip() for t in texts if t and 1 < len(t.strip()) <= MAX_TEXT))


def date_texts(value):
    """The usual ways to print a date; nothing for a date without a day."""
    year, month, day = (value or NO_DATE).split('-')
    if '00' in (month, day):
        return []
    name = MONTHS[int(month) - 1]
    names = dict.fromkeys((name, name.replace('ä', 'ae'), name[:3]))
    return [f'{day}.{month}.{year}', f'{int(day)}.{int(month)}.{year}', value, f'{day}/{month}/{year}',
            *(f'{int(day)}{dot} {n} {year}' for n in names for dot in ('.', '')), f'{day}.{month}.{year[2:]}']
