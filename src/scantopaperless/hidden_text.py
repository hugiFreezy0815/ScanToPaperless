"""Find text that the program reads but a person cannot see, for example white or invisible text (#7, #13).

- The place of each text on the rendered page is compared: if it shows a single colour, there is nothing to see.
- Text that is drawn invisible is only normal on a picture, as the text layer of a scan. Elsewhere it is hidden.
- On a picture the text recognition decides. There, hidden text counts only if it gives a value that is used for the
  filing and that nobody can see in the document. A few words that the recognition misread do no harm.
"""

import difflib
import re

import pymupdf

import analysis_basics as basics

DPI = 100
MAX_PIXELS = 4000       # longest side of the rendered page
MIN_CONTRAST = 30       # of 255; lighter than the faintest print that is still readable
MIN_SIZE = 3            # points
MIN_LETTERS = 3         # shorter marks, such as signature fields, cannot name a sender
MIN_OPACITY = 0.1
SAME_WORD = 0.8         # a word with one or two letters that the text recognition misread
INVISIBLE = 3           # type of a text in the trace of PyMuPDF


def misleads(path, pages, values):
    """Whether the PDF has hidden text that can have changed the analysis.

    `pages` are the results of the text recognition (ki_scan_ocr.PageResult), `values` the texts used for the filing.
    """
    seen, hidden = [], []
    with pymupdf.open(path) as doc:
        for page, result in zip(doc, pages, strict=True):
            if _has_unseen_text(page):
                return True
            for text, visible, on_picture in _texts(page):
                if visible or (result.kind == 'scan' and not result.ocr_text and not result.error):
                    seen.append(text)       # a page that the settings exclude from the recognition is not compared
                elif on_picture or result.source == 'tesseract':
                    hidden.append(text)
                elif _letters(text) >= MIN_LETTERS:
                    return True
            seen.append(result.ocr_text)
    seen, hidden = '\n'.join(seen), '\n'.join(hidden)
    return any(_names(hidden, value) and not _names(seen, value) for value in values if _letters(value))


def _letters(text):
    return sum(c.isalnum() for c in text)


def _has_unseen_text(page):
    """Text that is too small or shows nothing on the rendered page."""
    spans = [
        span
        for block in page.get_text('dict', flags=pymupdf.TEXTFLAGS_TEXT)['blocks']
        for line in block.get('lines', ())
        for span in line['spans']
        if _letters(span['text']) >= MIN_LETTERS
    ]
    if not spans or any(span['size'] < MIN_SIZE for span in spans):
        return bool(spans)
    zoom = min(DPI / 72, MAX_PIXELS / max(page.rect.width, page.rect.height))
    to_pixels = page.rotation_matrix * pymupdf.Matrix(zoom, zoom)
    picture = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    return any(_contrast(picture, pymupdf.Rect(span['bbox']) * to_pixels) < MIN_CONTRAST for span in spans)


def _contrast(picture, place):
    area = place.irect & picture.irect
    starts = [y * picture.stride + area.x0 for y in range(area.y0, area.y1)]
    pixels = b''.join(picture.samples_mv[start:start + area.width] for start in starts)
    return max(pixels, default=0) - min(pixels, default=0)


def _texts(page):
    """Each text on the page as (text, visible, on a picture). A picture that is drawn later covers the text."""
    drawings = enumerate(page.get_bboxlog())
    pictures = [(n, pymupdf.Rect(box)) for n, (kind, box) in drawings if kind in ('fill-image', 'fill-imgmask')]
    for part in page.get_texttrace():
        box = pymupdf.Rect(part['bbox'])
        middle = (box.tl + box.br) / 2
        below = [n for n, picture in pictures if middle in picture]
        drawn = part['type'] != INVISIBLE and part['opacity'] >= MIN_OPACITY
        text = ''.join(chr(c[0]) for c in part['chars'] if c[0] > 0)
        yield text, drawn and all(n < part['seqno'] for n in below), bool(below)


def _names(text, value):
    """Whether `text` holds `value`; words may be misread and spaces may be missing, numbers must be the same."""
    text, value = basics.norm(text), basics.norm(value)
    if re.sub(r'\W', '', value) in re.sub(r'\W', '', text):
        return True
    words = set(re.findall(r'\w+', text))
    return all(
        word in words or (not any(c.isdigit() for c in word) and difflib.get_close_matches(word, words, 1, SAME_WORD))
        for word in re.findall(r'\w+', value)
    )
