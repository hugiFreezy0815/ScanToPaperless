"""KI-Scan V4.8.0 OCR-Stufe (AP2, F85-F124, R02, R03).

Ablauf je Stapel, vollstaendig VOR dem ersten KI-Aufruf (F113, F117):
  1. Jede Dokumentseite wird eingeordnet: leer (bleibt erhalten, keine OCR), digital (Textebene mit
     Schrift, keine Bilder: Sonderpfad), Scan.
  2. Scanseiten werden standardmaessig neu mit Tesseract erkannt (TSV mit Wortkonfidenzen, 300 dpi),
     parallel ueber den ganzen Stapel. Zuerst Deutsch; zeigt der Text eine andere Sprache, gezielt neu.
  3. Bewertung pro Seite mit Kennzahlen statt Textmenge (F98-F100). Der Scannertext hat keine
     Konfidenzwerte; deshalb fliesst die Konfidenz NICHT in den Vergleich ein (R02).
  4. Pro Seite wird ein Text als Ganzes gewaehlt, nie gemischt. Abweichungen bei Zahlen, Daten und
     Namen zwischen beiden Lesarten werden mit Seitenbezug festgehalten (F124).
     R15: Die Abweichungen entscheiden die Wahl mit. Jede abweichende Stelle wird fuer BEIDE Lesarten nach
     denselben Regeln beurteilt (gueltiges Datum, Zeichenverwechslung, Fehlzeichen, Bestaetigung an anderer
     Stelle des Dokuments). Gewinnt eine Lesart mehr Stellen, wird sie gewaehlt. Die Textlaenge spielt dabei
     keine Rolle; die Herkunft (Scanner, Tesseract fast/best) ebenfalls nicht. Nur bei sonst gleichwertigen
     Varianten gilt eine sehr hohe Wortkonfidenz der neuen OCR (>= 90) als Beleg fuer deren eigene Lesart.
  5. Textebene der archivierten PDF: nur wo die neue OCR gewaehlt wurde, wird das BEREITS vorliegende
     Tesseract-Ergebnis unsichtbar eingesetzt, ohne zweite Erkennung (R03). Seitenzahl, Reihenfolge und
     Seitenbild werden danach gegen das Original geprueft; bei Abweichung bleibt die Seite unveraendert.
Schreibt nie in die Eingabedatei. Keine KI-Aufrufe (F103, F121).
"""
import concurrent.futures as cf
import copy
import datetime as dt
import difflib
import hashlib
import re
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
import pymupdf
import pdf_check
import pdf_update

WIN_TESSERACT = Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe')
DPI = 300
MIN_ALNUM = 25        # fewer letters and digits than this are weak evidence of text on a page
BLANK_INK = 0.0005    # share of dark pixels up to which such a page counts as blank
LANG_DEFAULT = 'deu'
LANG_ALL = 'deu+eng+fra+ita'
STOPWORDS = {
    'deu': {'der', 'die', 'und', 'das', 'ist', 'nicht', 'mit', 'sie', 'den', 'von', 'zu', 'ihre', 'wir', 'fuer', 'für', 'auf', 'des', 'bitte'},
    'fra': {'le', 'la', 'les', 'des', 'et', 'est', 'pour', 'vous', 'une', 'dans', 'du', 'votre', 'nous', 'sur', 'pas', 'au'},
    'ita': {'il', 'di', 'che', 'per', 'della', 'una', 'sono', 'del', 'gli', 'alla', 'nel', 'vostra', 'non', 'con', 'dei'},
    'eng': {'the', 'and', 'of', 'to', 'your', 'you', 'for', 'is', 'with', 'this', 'are', 'please', 'our', 'we', 'not'},
}
VOWELS = set('aeiouyäöüéèêàâîôûáíóú')


def tesseract_exe():
    if WIN_TESSERACT.is_file():
        return str(WIN_TESSERACT)
    found = shutil.which('tesseract')
    if not found:
        raise FileNotFoundError('Tesseract nicht gefunden')
    return found


# ---------------------------------------------------------------- Tesseract
@dataclass
class Word:
    text: str
    conf: float
    left: int
    top: int
    width: int
    height: int
    block: int
    par: int
    line: int


def parse_tsv(tsv):
    words = []
    for row in tsv.splitlines()[1:]:
        cols = row.split('\t')
        if len(cols) < 12 or cols[0] != '5' or not cols[11].strip():
            continue
        try:
            words.append(Word(cols[11].strip(), float(cols[10]), int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9]),
                              int(cols[2]), int(cols[3]), int(cols[4])))
        except ValueError:
            continue
    return words


def words_to_text(words):
    lines, last_block, cur, key = [], None, [], None
    for w in words:
        k = (w.block, w.par, w.line)
        if k != key and cur:
            lines.append(' '.join(cur))
            cur = []
        if last_block is not None and w.block != last_block and lines:
            lines.append('')
        cur.append(w.text)
        key, last_block = k, w.block
    if cur:
        lines.append(' '.join(cur))
    return '\n'.join(lines).strip()


COLUMN_GAP = 1.2    # K7: Abstand > 1.2 x Worthoehe = Spaltengrenze (drei Leerzeichen im Analysetext)
PARAGRAPH_GAP = 1.0  # K7: senkrechter Abstand > 1.0 x Worthoehe = Leerzeile
COLUMN_SEP = '   '


def words_to_layout(words):
    """K7 (Ursache K6-R03/R04): Analysetext in raeumlicher Anordnung statt Tesseract-Blockreihenfolge.
    Tesseract (--psm 3) liefert Spalten als getrennte Bloecke: Beschriftungen ('Rechnungsdatum') und Werte
    ('30.11.2026') stehen dann viele Zeilen auseinander, und Adressteile verschmelzen mit der Nachbarspalte
    ('Herr Rechnungsnummer'). Hier bleiben Tesseracts eigene Zeilen (schraeglagefest) die Einheit; Zeilen mit
    gleicher Hoehe auf der Seite werden zu einer Textzeile zusammengefuegt, links nach rechts, Spaltenluecken als
    drei Leerzeichen; grosse senkrechte Abstaende als Leerzeile. Kein Wort geht verloren oder kommt hinzu."""
    groups = {}
    for w in words:
        if w.text.strip():
            groups.setdefault((w.block, w.par, w.line), []).append(w)
    if not groups:
        return ''
    heights = sorted(w.height for g in groups.values() for w in g if w.height > 0) or [10]
    h = heights[len(heights) // 2]
    lines = []
    for g in groups.values():
        top = min(w.top for w in g)
        bottom = max(w.top + w.height for w in g)
        lines.append({'top': top, 'bottom': bottom, 'left': min(w.left for w in g), 'words': g})
    lines.sort(key=lambda x: ((x['top'] + x['bottom']) / 2, x['left']))
    rows = []
    for ln in lines:
        row = rows[-1] if rows else None
        if row is not None:
            overlap = min(row['bottom'], ln['bottom']) - max(row['top'], ln['top'])
            if overlap >= 0.5 * min(row['bottom'] - row['top'], ln['bottom'] - ln['top'], 2 * h):
                row['lines'].append(ln)
                row['top'], row['bottom'] = min(row['top'], ln['top']), max(row['bottom'], ln['bottom'])
                continue
        rows.append({'top': ln['top'], 'bottom': ln['bottom'], 'lines': [ln]})
    out, prev_bottom = [], None
    for row in rows:
        ws = sorted((w for ln in row['lines'] for w in ln['words']), key=lambda w: w.left)
        parts, last_right = [], None
        for w in ws:
            if last_right is not None:
                parts.append(COLUMN_SEP if w.left - last_right > COLUMN_GAP * h else ' ')
            parts.append(w.text)
            last_right = max(last_right or 0, w.left + w.width)
        if prev_bottom is not None and row['top'] - prev_bottom > PARAGRAPH_GAP * h and out:
            out.append('')
        out.append(''.join(parts))
        prev_bottom = row['bottom']
    return '\n'.join(out).strip()


def run_tesseract(png, lang, exe, tessdata=None, timeout=180):
    cmd = [exe, 'stdin', 'stdout', '-l', lang, '--psm', '3']
    if tessdata:
        cmd[1:1] = ['--tessdata-dir', str(tessdata)]
    r = subprocess.run(cmd + ['tsv'], input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=True,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))   # K23 (F07): kein Konsolenfenster aus der Oberflaeche
    return parse_tsv(r.stdout.decode('utf-8', errors='replace'))


def detect_language(text):
    tokens = re.findall(r'[a-zäöüéèàçùâêîôû]+', text.lower())
    counts = {lang: sum(t in sw for t in tokens) for lang, sw in STOPWORDS.items()}
    best = max(counts, key=counts.get)
    if best != 'deu' and counts[best] >= 5 and counts[best] > 2 * counts['deu']:
        return best
    return 'deu'


# ---------------------------------------------------------------- Bewertung (F98-F100, R02)
def _clean_token(t):
    return t.strip('.,;:!?()[]{}"\'«»„“”’-–—')


def quality(text, words=None):
    """Kennzahlen einer Lesart. Konfidenz wird nur berichtet, nicht verglichen (R02)."""
    tokens = [_clean_token(t) for t in text.split()]
    tokens = [t for t in tokens if t]
    n = len(tokens)
    alnum = sum(c.isalnum() for c in text)
    plausible = garbage = confusion = 0
    for t in tokens:
        low = t.lower()
        if re.fullmatch(r"[a-zäöüéèàçùâêîôûáíóúß][a-zäöüéèàçùâêîôûáíóúß'’\-]*", low):
            plausible += (len(low) == 1) or any(c in VOWELS for c in low)
        elif re.fullmatch(r'[\d.,:/\-\'’]+%?|CHF|EUR|Fr\.?|[A-Z]{1,4}[\d\-]+|\d+[A-Za-z]{1,3}', t):
            plausible += 1
        elif re.fullmatch(r'[\w.\-]+@[\w.\-]+|www\.[\w.\-]+|[\w\-]+\.(ch|de|com|at|li|fr|it)', low):
            plausible += 1
        if re.search(r'[a-zäöü][0158][a-zäöü]', t) or (re.fullmatch(r'[\d.,/\-OIlS]+', t) and re.search(r'[OIlS]', t)
                                                        and sum(c.isdigit() for c in t) >= 3):
            confusion += 1
        bad = sum(not c.isalnum() for c in t)
        if '\ufffd' in t or (len(t) >= 3 and bad / len(t) > 0.5) or unicodedata.category(t[0]) in ('Co', 'Cs'):
            garbage += 1
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 12]
    repetition = (len(lines) - len(set(lines))) / len(lines) if lines else 0.0
    dates = len(re.findall(r'\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b', text))
    amounts = len(re.findall(r'\b\d{1,3}(?:[\'’ ]\d{3})*[.,]\d{2}\b', text))
    if n:
        score = 100.0 * plausible / n - 30.0 * garbage / n - 40.0 * confusion / n - 20.0 * repetition
        score += min(10.0, 2.0 * (alnum ** 0.25)) if alnum else 0.0
    else:
        score = 0.0
    out = {'woerter': n, 'zeichen': alnum, 'plausibel': round(plausible / n, 3) if n else 0.0,
           'fehlzeichen': round(garbage / n, 3) if n else 0.0, 'verwechslung': round(confusion / n, 3) if n else 0.0,
           'wiederholung': round(repetition, 3), 'daten': dates, 'betraege': amounts, 'score': round(score, 1)}
    if words:
        confs = [w.conf for w in words if w.conf >= 0]
        out['konfidenz_mittel'] = round(sum(confs) / len(confs), 1) if confs else None
        out['konfidenz_niedrig'] = round(sum(c < 60 for c in confs) / len(confs), 3) if confs else None
    return out


DATE_RE = re.compile(r'(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{2}|\d{4})(?!\d)')
CONFUSION_RE = re.compile(r'\d[OoIl|]|[OoIl|]\d')
CONF_SUPPORT = 90.0
DECISIVE_MARGIN = 10.0  # Abweichungen entscheiden nur, wenn die Gesamtkennzahl nicht deutlich schlechter ist


def _date_validity(s):
    """+2 gueltiges Kalenderdatum, -2 datumsaehnlich aber ungueltig, 0 kein Datum."""
    found = 0
    for m in DATE_RE.finditer(s):
        d, mon, y = int(m[1]), int(m[2]), int(m[3])
        y = y + 2000 if y < 100 else y
        try:
            dt.date(y, mon, d)
            found = max(found, 2)
        except ValueError:
            return -2
    return found


def variant_validity(s):
    """Formale Plausibilitaet einer Lesart an einer abweichenden Stelle (gleiche Regeln fuer beide Lesarten)."""
    score = _date_validity(s)
    for t in s.split():
        t = _clean_token(t)
        if not t:
            continue
        digits = sum(c.isdigit() for c in t)
        if digits >= 2 and CONFUSION_RE.search(t) and not re.fullmatch(r'[A-Za-z]{1,4}\d+', t):
            score -= 2  # 0/O, 1/l/I im Zahlenteil
        if '\ufffd' in t or any(unicodedata.category(c) in ('Co', 'Cs', 'Cc') for c in t):
            score -= 2
        elif len(t) >= 3 and sum(not c.isalnum() for c in t) / len(t) > 0.5:
            score -= 2
    return score


def _occurrences(needle, haystacks):
    n = _norm(needle)
    if len(n) < 2:
        return 0
    pat = re.compile(r'(?<![\wäöüß])' + re.escape(n) + r'(?![\wäöüß])')
    return sum(len(pat.findall(_norm(h))) for h in haystacks)


def _ocr_confidence(variant, words):
    toks = [_clean_token(t) for t in variant.split() if _clean_token(t)]
    confs = [w.conf for w in words if w.conf >= 0 and _clean_token(w.text) in toks]
    return sum(confs) / len(confs) if confs else None


def judge_conflict(c, words, doc_scanner, doc_ocr):
    """R15: 'ocr', 'scanner' oder 'gleich' fuer eine abweichende Stelle. Bestaetigung: dieselbe Variante steht im
    Dokument noch an anderer Stelle (die eigene Fundstelle zaehlt nicht)."""
    sa, sb = c['scanner'], c['ocr']
    va, vb = variant_validity(sa), variant_validity(sb)
    support_a = _occurrences(sa, doc_scanner + doc_ocr) - _occurrences(sa, [c.get('_zeile_scanner', '')]) \
        - _occurrences(sa, [c.get('_zeile_ocr', '')])
    support_b = _occurrences(sb, doc_scanner + doc_ocr) - _occurrences(sb, [c.get('_zeile_scanner', '')]) \
        - _occurrences(sb, [c.get('_zeile_ocr', '')])
    a = va + min(2, max(0, support_a))
    b = vb + min(2, max(0, support_b))
    if a != b:
        return 'ocr' if b > a else 'scanner'
    conf = _ocr_confidence(sb, words)
    if conf is not None and conf >= CONF_SUPPORT:
        return 'ocr'
    return 'gleich'


def choose(scanner_q, ocr_q, verdicts=()):
    """Ganze Seite: 'scanner' oder 'tesseract' + Grund. Gleichstand -> Scannertext (Original bleibt).
    verdicts: Beurteilung der abweichenden Stellen (R15), entscheidet vor den Gesamtkennzahlen."""
    if ocr_q is None:
        return 'scanner', 'ocr_nicht_verfuegbar'
    if scanner_q['zeichen'] < 25:
        return ('tesseract', 'scannertext_fehlt') if ocr_q['zeichen'] >= 25 else ('scanner', 'kein_text')
    if ocr_q['zeichen'] < 25:
        return 'scanner', 'ocr_ohne_text'
    win_ocr, win_scan = sum(v == 'ocr' for v in verdicts), sum(v == 'scanner' for v in verdicts)
    if win_ocr > win_scan and ocr_q['score'] >= scanner_q['score'] - DECISIVE_MARGIN:
        return 'tesseract', 'abweichungen_zugunsten_ocr'
    if win_scan > win_ocr and scanner_q['score'] >= ocr_q['score'] - DECISIVE_MARGIN:
        return 'scanner', 'abweichungen_zugunsten_scanner'
    if ocr_q['score'] >= scanner_q['score'] + 3:
        return 'tesseract', 'bessere_kennzahlen'
    if ocr_q['zeichen'] >= 1.3 * scanner_q['zeichen'] and ocr_q['score'] >= scanner_q['score'] - 5:
        return 'tesseract', 'fehlende_textbereiche'
    return 'scanner', 'gleichwertig_oder_besser'


# ---------------------------------------------------------------- Abweichungen (F124)
def _norm_line(s):
    return ' '.join(unicodedata.normalize('NFKC', s).split())


def conflicts(scanner_text, ocr_text, page, limit=25):
    """Abweichende Zahlen, Daten und Namen zwischen beiden Lesarten derselben Zeile."""
    a = [_norm_line(x) for x in scanner_text.splitlines() if x.strip()]
    b = [_norm_line(x) for x in ocr_text.splitlines() if x.strip()]
    out = []
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != 'replace':
            continue
        for la in a[i1:i2]:
            lb = max(b[j1:j2], key=lambda x: difflib.SequenceMatcher(a=la, b=x).ratio())
            if difflib.SequenceMatcher(a=la, b=lb).ratio() < 0.6:
                continue
            ta = [_clean_token(t) for t in la.split()]
            tb = [_clean_token(t) for t in lb.split()]
            for op2, x1, x2, y1, y2 in difflib.SequenceMatcher(a=ta, b=tb, autojunk=False).get_opcodes():
                if op2 != 'replace':
                    continue
                sa, sb = ' '.join(ta[x1:x2]), ' '.join(tb[y1:y2])
                if not sa or not sb:
                    continue
                if re.search(r'\d', sa + sb):
                    kind = 'datum' if re.search(r'\d{1,2}[./]\d{1,2}[./]\d{2,4}', sa + ' ' + sb) else 'zahl'
                elif re.search(r'\b[A-ZÄÖÜ][\w\-]{2,}', sa + ' ' + sb):
                    kind = 'name'
                else:
                    continue
                out.append({'seite': page, 'art': kind, 'scanner': sa[:80], 'ocr': sb[:80], '_zeile_scanner': la, '_zeile_ocr': lb})
                if len(out) >= limit:
                    return out
    return out


def _ntoks(s):
    return set(re.findall(r'[\wäöüÄÖÜß]+', unicodedata.normalize('NFKC', s).casefold()))


def field_conflicts(found, fields, texts_a, texts_b):
    """R02: Abweichungen, die ein freizugebendes Feld betreffen und nicht in beiden Lesarten belegt sind."""
    hits = []
    both = lambda v: (_norm(v) in _norm(texts_a)) and (_norm(v) in _norm(texts_b))
    for name, value in fields.items():
        if not value:
            continue
        vt = _ntoks(value)
        for c in found:
            ca, cb = _ntoks(c['scanner']), _ntoks(c['ocr'])
            if (vt & (ca - cb) or vt & (cb - ca)) and not both(value):
                hits.append({'feld': name, **c})
    return hits


def _norm(s):
    return ' '.join(unicodedata.normalize('NFKC', s).casefold().split())


# ---------------------------------------------------------------- Seiten und Dokumente
@dataclass
class PageResult:
    page: int
    kind: str = 'scan'
    scanner_text: str = ''
    ocr_text: str = ''
    ocr_block_text: str = ''
    words: list = field(default_factory=list)
    lang: str = ''
    scanner_q: dict = None
    ocr_q: dict = None
    source: str = 'scanner'
    reason: str = ''
    seconds: float = 0.0
    error: str = ''
    conflicts: list = field(default_factory=list)
    status: str = 'UNCHANGED'
    image_px: tuple = (0, 0)

    @property
    def text(self):
        return self.ocr_text if self.source == 'tesseract' else self.scanner_text

    @property
    def alternative(self):
        return self.scanner_text if self.source == 'tesseract' else self.ocr_text


@dataclass
class DocResult:
    path: Path
    pages: list
    seconds: float = 0.0
    parallel: int = 1       # pages at the same time

    @property
    def elapsed_s(self):
        """Time that the recognition of this document takes if nothing else is running."""
        return sum(p.seconds for p in self.pages) / self.parallel

    @property
    def texts(self):
        return [p.text for p in self.pages]

    @property
    def alt_texts(self):
        return [p.alternative or p.text for p in self.pages]

    def report(self):
        return [dict(page=p.page, quality=p.kind, status=p.status, quelle=p.source, grund=p.reason) for p in self.pages]

    def all_conflicts(self):
        return [c for p in self.pages for c in p.conflicts]

    def stats(self):
        return {'seiten': len(self.pages), 'leer': sum(p.kind == 'leer' for p in self.pages),
                'digital': sum(p.kind == 'digital' for p in self.pages),
                'neu_erkannt': sum(bool(p.ocr_q) for p in self.pages),
                'verbessert': sum(p.source == 'tesseract' for p in self.pages),
                'unveraendert': sum(p.source == 'scanner' for p in self.pages),
                'abweichungen': len(self.all_conflicts()), 'fehler': sum(bool(p.error) for p in self.pages),
                'abweichungen_ocr': sum(c.get('bewertung') == 'ocr' for c in self.all_conflicts()),
                'abweichungen_scanner': sum(c.get('bewertung') == 'scanner' for c in self.all_conflicts()),
                'abweichungen_gleich': sum(c.get('bewertung') == 'gleich' for c in self.all_conflicts()),
                'sekunden': round(self.seconds, 2),
                'sprachen': sorted({p.lang for p in self.pages if p.lang}),
                'ungueltig': len(self.invalid_pages())}

    def invalid_pages(self):
        """K15 (B03): Scanseiten ohne verwertbares Ergebnis - OCR-Fehler oder leere Ausgabe ohne Scannertext."""
        return [p.page for p in self.pages if p.kind == 'scan' and (p.error or (not (p.ocr_text or '').strip()
                                                                               and not (p.scanner_text or '').strip()))]


def alnum_count(page: pymupdf.Page) -> int:
    """Number of letters and digits in the text of the page."""
    return sum(c.isalnum() for c in page.get_text())


def near_blank(page: pymupdf.Page) -> bool:
    """Hardly any text and practically no dark pixels. A heuristic, not proof that the page is empty."""
    if alnum_count(page) >= MIN_ALNUM:
        return False
    samples = page.get_pixmap(dpi=100, colorspace=pymupdf.csGRAY, alpha=False).samples
    return sum(v < 220 for v in samples) / max(1, len(samples)) <= BLANK_INK


def classify(page: pymupdf.Page) -> str:
    """Kind of the page: 'leer' (nearly blank), 'digital' (text without images) or 'scan'."""
    if alnum_count(page) >= MIN_ALNUM:
        return 'scan' if page.get_images(full=False) else 'digital'
    return 'leer' if near_blank(page) else 'scan'


REQUIRED_CONFIGS = ('configs/tsv',)


def tessdata_problems(folder, languages=('deu',)):
    """R17: Ein eigenes tessdata-Verzeichnis braucht die Sprachdateien UND die Konfigurationsordner configs und
    tessconfigs (fuer die TSV-Ausgabe mit Wortkonfidenzen). Rueckgabe: Liste fehlender Bestandteile."""
    folder = Path(folder)
    missing = [f'{lang}.traineddata' for lang in languages if not (folder / f'{lang}.traineddata').is_file()]
    missing += [c for c in REQUIRED_CONFIGS if not (folder / c).is_file()]
    if not (folder / 'tessconfigs').is_dir():
        missing.append('tessconfigs/')
    return missing


class OcrConfigError(RuntimeError):
    pass


class OcrEngine:
    """Fuehrt die OCR fuer alle Seiten eines Stapels parallel aus (nur Tesseract-Prozesse parallel).
    R17: ocr_modelle='best' mit unvollstaendigem Software\\tessdata_best -> Standardmodelle und Hinweis
    (strict=True: Fehler, fuer den Benchmark). Eine Scanseite mit sichtbarem Text, fuer die Tesseract keine
    Woerter liefert, gilt als OCR-Fehler (OCR_LEER) statt als gueltiges Ergebnis mit Kennzahl 0."""

    def __init__(self, settings, root=None, exe=None, runner=run_tesseract, strict=False):
        self.settings = settings
        self.exe = exe
        self.runner = runner
        self.problem = []
        best = Path(root) / 'Software' / 'tessdata_best' if root else None
        self.tessdata = None
        if settings.get('ocr_modelle') == 'best':
            langs = ('deu', 'eng', 'fra', 'ita')
            if not best or not best.is_dir():
                self.problem = ['Software/tessdata_best fehlt']
            else:
                self.problem = tessdata_problems(best, langs)
            if self.problem and strict:
                raise OcrConfigError('tessdata_best unvollstaendig: ' + ', '.join(self.problem))
            if not self.problem:
                self.tessdata = best
        self.model_note = 'best' if self.tessdata else ('fast_statt_best' if self.problem else 'fast')

    def _recognise(self, png, lang):
        exe = self.exe or tesseract_exe()
        return self.runner(png, lang, exe, self.tessdata)

    def _task(self, res, png, document):
        if document.elapsed_s >= pdf_check.DOCUMENT_LIMIT_S:
            res.error = 'OCR_ZEITLIMIT'
            return
        t = time.monotonic()
        try:
            lang = LANG_ALL if self.settings.get('ocr_sprachen') == 'alle' else LANG_DEFAULT
            words = self._recognise(png, lang)
            text = words_to_text(words)
            if lang == LANG_DEFAULT:
                other = detect_language(text)
                if other != 'deu':
                    words = self._recognise(png, other + '+deu')
                    text = words_to_text(words)
                    lang = other + '+deu'
            if not words and res.scanner_q and res.scanner_q['zeichen'] >= 25:
                # R17: Seite hat sichtbaren Text, Tesseract liefert nichts -> Fehler, nicht Kennzahl 0
                res.error = 'OCR_LEER'
                res.seconds = time.monotonic() - t
                return
            # K7: Analysetext raeumlich (words_to_layout); Kennzahlen und Abweichungsvergleich (R15/R02) unveraendert
            # auf der bisherigen Blockfolge, damit die OCR-Auswahl und die Feldsperre nicht anders entscheiden
            res.words, res.ocr_text, res.ocr_block_text, res.lang = words, words_to_layout(words), text, lang
            res.ocr_q = quality(text, words)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            res.error = type(exc).__name__
        res.seconds = time.monotonic() - t

    def run(self, paths, progress=lambda **k: None):
        docs, jobs = [], []
        parallel = max(1, int(self.settings.get('ocr_parallel', 4)))
        start = time.monotonic()
        for path in paths:
            pages = []
            document = DocResult(Path(path), pages, parallel=parallel)
            docs.append(document)
            with pymupdf.open(path) as doc:
                for page in doc:
                    res = PageResult(page.number + 1)
                    res.kind = classify(page)
                    res.scanner_text = page.get_text().strip()
                    res.scanner_q = quality(res.scanner_text)
                    pages.append(res)
                    need = res.kind == 'scan' or (res.kind == 'digital' and res.scanner_q['score'] < 50)
                    if need and self.settings.get('ocr_strategie') == 'nur_bei_schlechter_qualitaet':
                        need = res.scanner_q['zeichen'] < 25 or res.scanner_q['score'] < 60
                    if need:
                        if page.rect.width * page.rect.height * (DPI / 72) ** 2 > 40_000_000:
                            res.error = 'SeiteZuGross'
                            continue
                        pix = page.get_pixmap(dpi=DPI, colorspace=pymupdf.csGRAY, alpha=False)
                        res.image_px = (pix.width, pix.height)
                        jobs.append((res, pix.tobytes('png'), document))
        done = 0
        with cf.ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = [pool.submit(self._task, *job) for job in jobs]
            for _ in cf.as_completed(futures):
                done += 1
                progress(phase='ocr', done=done, total=len(jobs))
        for d in docs:
            for p in d.pages:
                if p.kind == 'leer':
                    p.source, p.reason, p.status = 'scanner', 'leere_seite', 'UNCHANGED'
                    continue
                if p.ocr_q is None:
                    p.source, p.reason = 'scanner', ('ocr_fehler' if p.error else ('digital' if p.kind == 'digital' else 'nicht_erforderlich'))
                    # Kein verwertbarer Text trotz sichtbarem Inhalt -> echte OCR-Luecke (AP2.11)
                    p.status = 'OCR_FAILED' if p.error and p.scanner_q['zeichen'] < 25 else 'UNCHANGED'
                    continue
                verdicts = []
                if p.scanner_q['zeichen'] >= 25 and p.ocr_q['zeichen'] >= 25:
                    p.conflicts = conflicts(p.scanner_text, p.ocr_block_text or p.ocr_text, p.page)
                    doc_scanner = [x.scanner_text for x in d.pages]
                    doc_ocr = [x.ocr_block_text or x.ocr_text for x in d.pages if x.ocr_text]
                    for c in p.conflicts:
                        c['bewertung'] = judge_conflict(c, p.words, doc_scanner, doc_ocr)
                        verdicts.append(c['bewertung'])
                    for c in p.conflicts:
                        c.pop('_zeile_scanner', None)
                        c.pop('_zeile_ocr', None)
                p.source, p.reason = choose(p.scanner_q, p.ocr_q, verdicts)
                p.status = 'OCR_TEXT_SELECTED' if p.source == 'tesseract' else 'OCR_NO_IMPROVEMENT'
            d.seconds = sum(p.seconds for p in d.pages)
        progress(phase='ocr_fertig', seconds=round(time.monotonic() - start, 2))
        return docs


# ---------------------------------------------------------------- Textebene (R03, AP2.12)
def _render_hash(page):
    pix = page.get_pixmap(dpi=40, colorspace=pymupdf.csGRAY, alpha=False)
    return hashlib.sha256(pix.samples).hexdigest()


# K5-04: Die unsichtbare Textebene nutzt die eingebaute Schrift (Latin-1). Typografische Zeichen werden in ihre
# Latin-1-Entsprechung umgesetzt; der Analysetext bleibt unveraendert. K23 (F03): Woerter mit anderen Zeichen werden
# unveraendert mit der eingebetteten Unicode-Schrift geschrieben. Kennt auch diese ein Zeichen nicht: bei einem sicher
# erkannten Wort Rueckfall der Seite (TEXTEBENE_ZEICHEN), sonst bleibt nur dieses Fragment ohne Textebene (gemeldet).
# Nie ein stilles Ersatzzeichen.
LAYER_MAP = {'\u2019': "'", '\u2018': "'", '\u201a': "'", '\u2032': "'", '\u00b4': "'", '\u201c': '"', '\u201d': '"', '\u201e': '"',
             '\u2033': '"', '\u2013': '-', '\u2014': '-', '\u2010': '-', '\u2011': '-', '\u2212': '-', '\u20ac': 'EUR', '\u2026': '...',
             '\u2022': '\u00b7', '\u00a0': ' ', '\u202f': ' ', '\u2009': ' ', '\ufb01': 'fi', '\ufb02': 'fl', '\u2039': '<', '\u203a': '>'}
REASON_CODES = {'seitenzahl': 'TEXTEBENE_SEITENZAHL', 'seitenbild': 'TEXTEBENE_SEITENBILD', 'andere_seite_veraendert': 'TEXTEBENE_ANDERE_SEITE',
                'doppelte_textebene': 'TEXTEBENE_DOPPELT', 'kein_ocr_text': 'TEXTEBENE_KEIN_OCR_TEXT', 'abweichung': 'TEXTEBENE_ABWEICHUNG',
                'fehlende_angaben': 'TEXTEBENE_FEHLENDE_ANGABEN', 'zeichen': 'TEXTEBENE_ZEICHEN', 'nicht_durchsuchbar': 'TEXTEBENE_NICHT_DURCHSUCHBAR',
                'gedreht': 'TEXTEBENE_GEDREHT', 'zweiter_durchgang': 'TEXTEBENE_ZWEITER_DURCHGANG', 'schreibfehler': 'TEXTEBENE_SCHREIBFEHLER',
                'signiert': 'TEXTEBENE_SIGNIERT'}


def layer_text(text):
    """Text fuer die unsichtbare Ebene (Latin-1). Rueckgabe (text, nicht_darstellbar)."""
    out = ''.join(LAYER_MAP.get(c, c) for c in unicodedata.normalize('NFC', text))
    bad = [c for c in out if ord(c) > 255]
    return out, bad


def reason_code(why):
    """Rueckfallgrund (z.B. 'abweichung_0.85') -> stabiler Grundcode fuer Protokoll und Diagnose."""
    return REASON_CODES.get(why.split('_')[0] if why.startswith(('abweichung', 'fehlende')) and not why.startswith('fehlende_angaben')
                            else ('fehlende_angaben' if why.startswith('fehlende_angaben') else why), 'TEXTEBENE_ANDERER')


UNICODE_FONT = 'KIScanU'
SICHER_KONFIDENZ = 60
_unicode_font = None


def unicode_font():
    global _unicode_font
    if _unicode_font is None:
        _unicode_font = pymupdf.Font('helv')            # in PyMuPDF enthalten; Latin erweitert, Griechisch, Kyrillisch
    return _unicode_font


def ohne_glyphe(text):
    """Zeichen ausserhalb von Latin-1, die auch die Unicode-Schrift nicht kennt."""
    return [c for c in layer_text(text)[1] if not unicode_font().has_glyph(ord(c))]


def layer_words(words):
    """(Woerter fuer die Textebene, ausgelassene unsichere Fragmente, sicher erkannte nicht darstellbare Woerter)."""
    used, skipped, blocking = [], [], []
    for w in words:
        if w.conf >= 0 and w.text.strip() and ohne_glyphe(w.text):
            (blocking if w.conf >= SICHER_KONFIDENZ and any(c.isalnum() for c in w.text) else skipped).append(w)
        else:
            used.append(w)
    return used, skipped, blocking


def _tokens(text):
    return [t for t in (unicodedata.normalize('NFKC', x).casefold() for x in re.split(r'\s+', text or '')) if t]


def _relevant(tokens):
    """Namen, Zahlen, Datumsangaben und Sonderzeichen (R10)."""
    return [t for t in tokens if re.search(r'\d', t) or re.search(r'[@€$%&/§#+*=<>|]', t) or len(t) >= 3 and t[0].isalpha()]


def verify_page_text(extracted, res, page=None):
    """R10: Extrahierter PDF-Text muss dem gewaehlten OCR-Ergebnis inhaltlich entsprechen (keine Mindestzeichenzahl).
    Verglichen wird mit der Latin-1-Fassung (K5-04). Mit page: Stichprobe ueber die Suche (tatsaechlich durchsuchbar).
    Gibt (ok, grund) zurueck."""
    want = _tokens(layer_text(' '.join(w.text for w in res.words if w.conf >= 0 and w.text.strip()))[0])
    got = _tokens(extracted)
    if not want:
        return False, 'kein_ocr_text'
    want_s, got_s = ''.join(want), ''.join(got)
    if len(got) > len(want) * 1.05 + 2 and len(got_s) > len(want_s) * 1.05 + 10:
        return False, 'doppelte_textebene'
    ratio = difflib.SequenceMatcher(a=want, b=got, autojunk=False).ratio()
    if ratio < 0.97:
        # K5-04: PDF-Auslesung fuegt eng stehende Woerter zusammen oder trennt sie anders; dann zeichenweise ohne
        # Leerraum vergleichen (gleiche Schwelle, Reihenfolge bleibt massgeblich)
        ratio = difflib.SequenceMatcher(a=want_s, b=got_s, autojunk=False).ratio()
        if ratio < 0.97:
            return False, f'abweichung_{ratio:.2f}'
    found = set(got)
    missing = [t for t in _relevant(want) if t not in found and t not in got_s]
    if missing:
        return False, f'fehlende_angaben_{len(missing)}'
    if page is not None:
        # K23 (F03): Suchprobe mit der geschriebenen Schreibweise. Die normalisierte Form (casefold) macht aus
        # "Strasse" mit scharfem s "strasse" und findet das Wort im Dokument nicht.
        geschrieben = [t for w in res.words if w.conf >= 0 for t in layer_text(w.text)[0].split()]
        probe = [t for t in geschrieben if len(t) >= 4 and t.isalnum() and (re.search(r'\d', t) or t[0].isalpha())][:3]
        if probe and not all(page.search_for(t) for t in probe):
            return False, 'nicht_durchsuchbar'
    return True, 'ok'


def _write_layer(src, dest, targets):
    with pdf_update.changed_copy(src, dest) as doc:
        for pno, res in targets.items():
            page = doc[pno - 1]
            rot = page.rotation
            view = page.rect  # Sicht wie gerendert (bei Drehung vertauschte Seiten)
            sx = view.width / res.image_px[0]
            sy = view.height / res.image_px[1]
            if page.get_text().strip():
                page.add_redact_annot(page.rect, fill=False)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                      text=pymupdf.PDF_REDACT_TEXT_REMOVE)
            unicode_da = False
            for w in res.words:
                if w.conf < 0 or not w.text.strip():
                    continue
                text, fremd = layer_text(w.text)
                font = 'helv'
                if fremd:
                    if not unicode_da:
                        page.insert_font(fontname=UNICODE_FONT, fontbuffer=unicode_font().buffer)
                        unicode_da = True
                    font = UNICODE_FONT
                einheit = unicode_font().text_length(text, fontsize=1) if fremd else \
                    pymupdf.get_text_length(text, fontname='helv', fontsize=1)
                breite = max(1.0, w.width) * sx
                size = max(3.0, w.height * sy * 0.85)
                # K23 (F03): Schrift nie breiter als das Wortfeld setzen und nicht zusammenstauchen. Gestauchte gleiche
                # Zeichen ("11", "00") liegen sonst uebereinander und gehen beim Auslesen verloren.
                if einheit:
                    size = max(1.0, min(size, breite / einheit))
                x, y = w.left * sx, (w.top + w.height) * sy - w.height * sy * 0.15
                try:
                    if rot:  # K5-04: gedrehte Seite - Punkt in ungedrehte Koordinaten, Schrift mitdrehen
                        pt = pymupdf.Point(x, y) * page.derotation_matrix
                        page.insert_text(pt, text, fontname=font, fontsize=size, render_mode=3, rotate=rot)
                        continue
                    tl = einheit * size
                    page.insert_text((x, y), text, fontname=font, fontsize=size, render_mode=3,
                                     morph=((pymupdf.Point(x, y), pymupdf.Matrix(breite / tl, 1))) if tl else None)
                except (ValueError, RuntimeError):
                    continue


def embed_text_layer(src, dest, result):
    """Setzt fuer Seiten mit Quelle 'tesseract' das vorhandene OCR-Ergebnis als unsichtbaren Text ein (R03).
    Jede Seite wird danach inhaltlich gegen das OCR-Ergebnis geprueft (R10) und auf Durchsuchbarkeit (K5-04); Seiten,
    die die Pruefung nicht bestehen, bleiben im Original. Hinweise je Seite mit Grund und Grundcode.
    Gibt (pfad, geaenderte_seiten, hinweise) zurueck."""
    targets = {p.page: p for p in result.pages if p.source == 'tesseract' and p.words and p.image_px[0]}
    notes = []

    def note(pno, why):
        notes.append({'seite': pno, 'hinweis': 'textebene_rueckfall', 'grund': why, 'code': reason_code(why)})
    for pno, res in list(targets.items()):
        used, skipped, blocking = layer_words(res.words)
        if blocking:
            note(pno, 'zeichen')
            targets.pop(pno)
        elif skipped:                                    # Kopie: das Erkennungsergebnis selbst bleibt unveraendert
            targets[pno] = copy.copy(res)
            targets[pno].words = used
            notes.append({'seite': pno, 'hinweis': 'textebene_ausgelassen', 'grund': f'ausgelassen_{len(skipped)}',
                          'anzahl': len(skipped)})
    with pymupdf.open(src) as doc:
        if pdf_update.is_signed(doc):       # a text layer would count as a change after signing
            for pno in targets:
                note(pno, 'signiert')
            return Path(src), [], notes
        before = [_render_hash(pg) for pg in doc]
        count = len(doc)
    for attempt in range(2):
        if not targets:
            return Path(src), [], notes
        try:
            _write_layer(src, dest, targets)
        except (OSError, RuntimeError, ValueError):
            Path(dest).unlink(missing_ok=True)
            for pno in list(targets):
                note(pno, 'schreibfehler')
            return Path(src), [], notes
        failed = {}
        with pymupdf.open(dest) as out:
            if len(out) != count:
                failed = {p: 'seitenzahl' for p in targets}
            else:
                after = [_render_hash(pg) for pg in out]
                for pno, res in targets.items():
                    if after[pno - 1] != before[pno - 1]:
                        failed[pno] = 'seitenbild'
                        continue
                    ok, why = verify_page_text(out[pno - 1].get_text(), res, out[pno - 1])
                    if not ok:
                        failed[pno] = why
                if any(a != b for i, (a, b) in enumerate(zip(after, before), 1) if i not in targets):
                    failed = {p: 'andere_seite_veraendert' for p in targets}
        if not failed:
            return Path(dest), sorted(targets), notes
        Path(dest).unlink(missing_ok=True)
        for pno, why in failed.items():
            note(pno, why)
            targets.pop(pno)
    notes.append({'seite': 0, 'hinweis': 'textebene_rueckfall', 'grund': 'zweiter_durchgang', 'code': 'TEXTEBENE_ZWEITER_DURCHGANG'})
    return Path(src), [], notes


def selftest():
    import tempfile
    assert detect_language('Le client et la facture pour vous dans le mois de la commande et des frais') == 'fra'
    assert detect_language('Die Rechnung ist fuer Sie und das Konto') == 'deu'
    q1 = quality('Rechnung Muster AG Konto Betrag 120.50 CHF Datum 01.12.2026')
    q2 = quality('Rech%ung Mu$ter A# K0nto Betr@g 12O.5O CHF Da!um O1.12.2O26')
    assert q1['score'] > q2['score'] + 20 and len('Rechnung Muster') == len('Rech%ung Mu$ter')
    assert choose({'zeichen': 0, 'score': 0}, {'zeichen': 200, 'score': 80})[0] == 'tesseract'
    assert choose({'zeichen': 200, 'score': 80}, {'zeichen': 205, 'score': 81})[0] == 'scanner'
    c = conflicts('Swiss Import AG\nRechnung vom 01.12.2026\nBetrag 120.50', 'Swiss lmport AG\nRechnung vom 07.12.2026\nBetrag 120.50', 1)
    kinds = {x['art'] for x in c}
    assert 'datum' in kinds and 'name' in kinds, c
    hit = field_conflicts(c, {'absender': 'Swiss Import AG'}, 'Swiss Import AG', 'Swiss lmport AG')
    assert hit and hit[0]['feld'] == 'absender'
    assert not field_conflicts(c, {'absender': 'Muster AG'}, 'x', 'y')
    # R15: wenige entscheidende Abweichungen (Datum, Typbezeichnung) bei fast gleicher Gesamtkennzahl
    body = '\n'.join(f'Position {i} Zubehoer und Ausstattung gemaess Bestellung Nummer {1000 + i}' for i in range(30))
    scan = 'Korvi Switzerland AG\nKaufvertrag Fahrzeug KORVI 7GI Privilege\nZuerich, 3O.11.2026\nModell 4KT\n' + body
    good = 'Korvi Switzerland AG\nKaufvertrag Fahrzeug KORVI 4KT Privilege\nZuerich, 30.11.2026\nModell 4KT\n' + body
    ws = [Word(t, 85.0, 0, 0, 0, 0, 1, 1, 1) for t in good.split()]
    qs, qg = quality(scan), quality(good, ws)
    assert abs(qs['score'] - qg['score']) < 3 and choose(qs, qg)[0] == 'scanner'  # bisherige Regel: Scannertext
    found = conflicts(scan, good, 1)
    verdicts = [judge_conflict(c, ws, [scan], [good]) for c in found]
    assert verdicts == ['ocr', 'ocr'] and choose(qs, qg, verdicts) == ('tesseract', 'abweichungen_zugunsten_ocr'), verdicts
    # gleiche Regeln umgekehrt: neue OCR verliest -> Scannertext, auch wenn die OCR mehr Text liefert
    longer = scan.replace('3O.11', '30.11').replace('7GI', '4KT')
    worse = longer.replace('30.11.2026', '3O.11.2026') + '\nKundendienst Telefon Montag bis Freitag erreichbar'
    ww = [Word(t, 85.0, 0, 0, 0, 0, 1, 1, 1) for t in worse.split()]
    v2 = [judge_conflict(c, ww, [longer], [worse]) for c in conflicts(longer, worse, 1)]
    assert v2 == ['scanner'] and choose(quality(longer), quality(worse, ww), v2)[0] == 'scanner', v2
    # Name ohne formales Merkmal: nur sehr hohe OCR-Konfidenz belegt die OCR-Lesart, sonst Gleichstand
    c4 = conflicts('Stadt Rubendorf\nSteuerrechnung 2025', 'Stadt Rübendorf\nSteuerrechnung 2025', 1)
    assert judge_conflict(c4[0], [Word('Rübendorf', 95, 0, 0, 0, 0, 1, 1, 1)], [], []) == 'ocr'
    assert judge_conflict(c4[0], [Word('Rübendorf', 70, 0, 0, 0, 0, 1, 1, 1)], [], []) == 'gleich'
    assert variant_validity('31.13.2026') == -2 and variant_validity('30.11.2026') == 2 and variant_validity('A4 X5 4KT') == 0
    # K7 (Ursache K6-R03/R04): raeumlicher Analysetext. Tesseract liefert Spalten als eigene Bloecke; Beschriftung und Wert
    # muessen in derselben Textzeile bleiben, Adresse und Nachbarspalte getrennt (Spaltenluecke = drei Leerzeichen).
    W = lambda t, x, y, b, ln, w=None: Word(t, 90.0, x, y, w or 18 * len(t), 30, b, 1, ln)
    two_col = [W('Herr', 200, 600, 1, 1), W('Alexander', 200, 650, 1, 2), W('Beispiel', 380, 650, 1, 2),
               W('Rechnungsdatum', 1380, 650, 2, 1), W('Zahlbar', 1380, 700, 2, 2), W('bis', 1520, 700, 2, 2),
               W('Neufahrzeugrechnung', 200, 900, 3, 1), W('30.11.2026', 1870, 650, 4, 1), W('30.12.2026', 1870, 700, 4, 2)]
    block = words_to_text(two_col)
    assert block.index('Rechnungsdatum') < block.index('Neufahrzeugrechnung') < block.index('30.11.2026')  # Fehlerbild K6
    lay = words_to_layout(two_col).splitlines()
    assert lay[0] == 'Herr' and lay[1] == 'Alexander Beispiel   Rechnungsdatum   30.11.2026', lay
    assert lay[2] == 'Zahlbar bis   30.12.2026' and lay[-1] == 'Neufahrzeugrechnung' and lay[-2] == '', lay
    assert sorted(words_to_layout(two_col).split()) == sorted(w.text for w in two_col)   # kein Wort verloren oder doppelt
    skew = [Word('Modell', 90, 100, 300, 110, 30, 1, 1, 1), Word('4KT', 90, 900, 306, 60, 30, 2, 1, 1)]  # leichte Schraeglage
    assert words_to_layout(skew) == 'Modell   4KT'
    try:  # echte Tesseract-Erkennung einer zweispaltigen Seite (falls Tesseract vorhanden)
        exe = tesseract_exe()
    except (OSError, FileNotFoundError, RuntimeError):
        exe = None
    if exe:
        with pymupdf.open() as d:
            pg = d.new_page(width=595, height=842)
            for x, y, t in ((50, 150, 'Herr'), (50, 163, 'Alexander Beispiel'), (330, 150, 'Rechnungsnummer'), (450, 150, 'RE-2026-1187'),
                            (330, 163, 'Rechnungsdatum'), (450, 163, '30.11.2026'), (50, 250, 'Neufahrzeugrechnung')):
                pg.insert_text((x, y), t, fontsize=10, fontname='helv')
            png = pg.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY, alpha=False).tobytes('png')
        try:
            real = words_to_layout(run_tesseract(png, 'deu', exe))
        except (OSError, subprocess.SubprocessError):
            real = ''
        if real:
            row = next(x for x in real.splitlines() if 'Rechnungsdatum' in x)
            assert re.search(r'Rechnungsdatum\s{3}30\.11\.2026', row) and 'Herr Rechnungsnummer' not in real, real
    with tempfile.TemporaryDirectory() as tmp:
        # R17: unvollstaendiges tessdata_best -> Standardmodelle mit Hinweis; strict -> Fehler
        (Path(tmp) / 'Software' / 'tessdata_best').mkdir(parents=True)
        e = OcrEngine({'ocr_modelle': 'best'}, tmp)
        assert e.tessdata is None and e.model_note == 'fast_statt_best' and 'configs/tsv' in e.problem
        try:
            OcrEngine({'ocr_modelle': 'best'}, tmp, strict=True)
            raise AssertionError('unvollstaendiges tessdata nicht erkannt')
        except OcrConfigError:
            pass
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'scan.pdf'
        with pymupdf.open() as doc:
            pg = doc.new_page()
            pg.insert_text((72, 100), 'Muster AG Rechnung Nr 4711 vom 1. Dezember 2026', fontsize=14)
            pg.insert_text((72, 130), 'Betrag CHF 120.50 zahlbar bis 31.12.2026', fontsize=14)
            pix = pg.get_pixmap(dpi=150)
            doc.new_page()  # leere Seite
            img = doc.new_page()
            img.insert_image(img.rect, stream=pix.tobytes('png'))
            doc.save(p)
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        res = OcrEngine({'ocr_parallel': 2, 'ocr_sprachen': 'deu_gezielt', 'ocr_strategie': 'immer_neu'}).run([p])[0]
        kinds = [x.kind for x in res.pages]
        assert kinds == ['digital', 'leer', 'scan'], kinds
        assert res.pages[2].source == 'tesseract' and 'Rechnung' in res.pages[2].text, res.pages[2].reason
        assert res.pages[1].status == 'UNCHANGED' and res.pages[1].text == ''
        out, changed, notes = embed_text_layer(p, Path(tmp) / 'mit-text.pdf', res)
        assert changed == [3], (changed, notes)
        with pymupdf.open(out) as d:
            assert len(d) == 3 and 'Rechnung' in d[2].get_text()
        assert hashlib.sha256(p.read_bytes()).hexdigest() == h  # Eingabe unveraendert
        # R10: Wort, das die PDF-Schrift nicht darstellen kann -> diese Seite faellt auf das Original zurueck
        bad = res.pages[2]
        bad.words = bad.words + [Word('\u5c71\u7530-5', 95.0, 10, 10, 80, 20, 9, 1, 1)]
        out2, changed2, notes2 = embed_text_layer(p, Path(tmp) / 'mit-text-2.pdf', res)
        assert changed2 == [] and out2 == p and any(n['hinweis'] == 'textebene_rueckfall' for n in notes2), notes2
        ok, why = verify_page_text('Muster AG Rechnung Muster AG Rechnung Muster AG Rechnung', res.pages[2])
        assert not ok
        # K5-04: typografische Zeichen, gedrehte Seiten (90/270), Scanner-Ebene im XObject, nicht darstellbare Zeichen
        def k5_scan(name, rotate=0, hidden=None, xobject=False):
            src = pymupdf.open()
            pg = src.new_page()
            pg.insert_text((72, 100), 'Swiss Import AG Rechnung 4711', fontsize=16)
            pg.insert_text((72, 140), 'Verfuegungsdatum 25.06.2026 Liegenschaften', fontsize=16)
            img = pg.get_pixmap(dpi=200).tobytes('png')
            d = pymupdf.open()
            if rotate:
                sp = d.new_page(width=pg.rect.height, height=pg.rect.width)
                sp.insert_image(sp.rect, stream=img, rotate=rotate)
                sp.set_rotation(rotate)
            else:
                sp = d.new_page(width=pg.rect.width, height=pg.rect.height)
                sp.insert_image(sp.rect, stream=img)
            if hidden and xobject:
                tl = pymupdf.open()
                tl.new_page(width=sp.rect.width, height=sp.rect.height).insert_text((72, 100), hidden, fontsize=16, render_mode=3)
                sp.show_pdf_page(sp.rect, tl, 0)
            elif hidden:
                sp.insert_text((72, 100), hidden, fontsize=16, render_mode=3)
            target = Path(tmp) / name
            d.save(target)
            return target

        def k5_embed(path, extra=()):
            r = OcrEngine({'ocr_parallel': 1, 'ocr_strategie': 'immer_neu'}).run([path])[0]
            for pg in r.pages:
                pg.source = 'tesseract'
                pg.words = pg.words + list(extra)
            dest = path.with_name(path.stem + '-neu.pdf')
            return embed_text_layer(path, dest, r), dest
        quotes = [Word(t, 95.0, 100 + 150 * i, 600, 140, 30, 1, 1, 20 + i) for i, t in enumerate(('61’900.00', '„Launch', 'Edition“', '–', '€'))]
        (outp, changed, notes), dest = k5_embed(k5_scan('k5-zeichen.pdf', hidden='Swiss lmport AG Rechnung 47l1'), quotes)
        with pymupdf.open(dest) as d:
            txt = d[0].get_text()
            assert changed == [1] and not notes and "61'900.00" in txt and '"launch' in txt.casefold() and 'EUR' in txt, (notes, txt)
            assert d[0].search_for("61'900.00") and d[0].search_for('Rechnung') and 'lmport' not in txt  # alte Ebene ersetzt
        for rot in (90, 270):
            (outp, changed, notes), dest = k5_embed(k5_scan(f'k5-gedreht-{rot}.pdf', rotate=rot))
            with pymupdf.open(dest) as d:
                assert changed == [1] and not notes and d[0].search_for('Liegenschaften'), (rot, notes)
        (outp, changed, notes), dest = k5_embed(k5_scan('k5-xobject.pdf', hidden='Swiss lmport AG', xobject=True))
        with pymupdf.open(dest) as d:
            assert changed == [1] and 'lmport' not in d[0].get_text() and d[0].get_text().count('Rechnung') == 1
        (outp, changed, notes), dest = k5_embed(k5_scan('k5-polnisch.pdf'), [Word('Łódź', 95.0, 100, 700, 100, 30, 1, 1, 30)])
        with pymupdf.open(dest) as d:                       # K23: unveraendert mit Unicode-Schrift durchsuchbar
            assert changed == [1] and not notes and 'Łódź' in d[0].get_text() and d[0].search_for('Łódź'), notes
        (outp, changed, notes), dest = k5_embed(k5_scan('k5-fremd.pdf'), [Word('\u5c71\u7530', 95.0, 100, 700, 100, 30, 1, 1, 30)])
        assert changed == [] and notes[0]['code'] == 'TEXTEBENE_ZEICHEN' and outp.name == 'k5-fremd.pdf'
        assert reason_code('abweichung_0.85') == 'TEXTEBENE_ABWEICHUNG' and reason_code('fehlende_angaben_2') == 'TEXTEBENE_FEHLENDE_ANGABEN'
        # R17: Tesseract liefert fuer eine Seite mit sichtbarem Text keine Woerter -> OCR_LEER, Scannertext bleibt
        p3 = Path(tmp) / 'scan-mit-text.pdf'
        with pymupdf.open() as doc:
            sp = doc.new_page()
            sp.insert_image(sp.rect, stream=pix.tobytes('png'))
            sp.insert_text((72, 100), 'Muster AG Rechnung Nr 4711 vom 1. Dezember 2026', fontsize=14, render_mode=3)
            doc.save(p3)
        res3 = OcrEngine({'ocr_parallel': 1, 'ocr_strategie': 'immer_neu'}, runner=lambda *a: []).run([p3])[0]
        pg3 = res3.pages[0]
        assert pg3.kind == 'scan' and pg3.error == 'OCR_LEER' and pg3.ocr_q is None and pg3.source == 'scanner', pg3
        assert pg3.status == 'UNCHANGED' and 'Rechnung' in pg3.text
    print('V4.8.0 OCR-Stufe Selbsttest OK.')


if __name__ == '__main__':
    selftest()
