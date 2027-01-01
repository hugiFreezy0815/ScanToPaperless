"""Find text that the program reads but a person cannot see, for example white or invisible text (#7, #13).

- The place of each text on the rendered page is compared: if it shows a single colour, there is nothing to see.
- Text in the colour of its background is hidden, even if other text or a line shows at the same place.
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
SAME_COLOUR = 0.6       # share of the place that already has the colour of the text; letters alone cover less
INVISIBLE = 3           # type of a text in the trace of PyMuPDF


def misleads(path, pages, values):
    """Whether the PDF has hidden text that can have changed the analysis.

    `pages` are the results of the text recognition (ki_scan_ocr.PageResult), `values` the texts used for the filing.
    """
    seen, hidden = [], []
    with pymupdf.open(path) as doc:
        for page, result in zip(doc, pages, strict=True):
            picture = _render(page)
            if _has_unseen_text(page, picture):
                return True
            loose = []
            for text, visible, on_picture, box in _texts(page, picture):
                if visible or (result.kind == 'scan' and not result.ocr_text and not result.error):
                    seen.append(text)       # a page that the settings exclude from the recognition is not compared
                elif on_picture or result.source == 'tesseract':
                    hidden.append(text)
                else:
                    loose.append((text, box))
            if _has_word(loose):
                return True
            seen.append(result.ocr_text)
    seen, hidden = '\n'.join(seen), '\n'.join(hidden)
    return any(_names(hidden, value) and not _names(seen, value) for value in values if _letters(value))


def _letters(text):
    return sum(c.isalnum() for c in text)


def _has_word(pieces):
    """Whether one of the (text, place), or several next to each other, has enough letters to name something."""
    pieces = [(_letters(text), box) for text, box in pieces if _letters(text)]
    for _count, box in pieces:
        reach = min(box.width, box.height) / 2
        near = box + (-reach, -reach, reach, reach)
        if sum(count for count, other in pieces if near.intersects(other)) >= MIN_LETTERS:
            return True
    return False


def _render(page):
    zoom = min(DPI / 72, MAX_PIXELS / max(page.rect.width, page.rect.height))
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB)


def _on_picture(page, picture, place):
    """The pixels of a place that is given without the rotation of the page."""
    zoom = picture.width / page.rect.width, picture.height / page.rect.height
    return (pymupdf.Rect(place) * (page.rotation_matrix * pymupdf.Matrix(*zoom))).irect & picture.irect


def _has_unseen_text(page, picture):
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
    gray = pymupdf.Pixmap(pymupdf.csGRAY, picture)
    return any(_contrast(gray, _on_picture(page, picture, span['bbox'])) < MIN_CONTRAST for span in spans)


def _pixels(picture, area):
    starts = [y * picture.stride + area.x0 * picture.n for y in range(area.y0, area.y1)]
    return b''.join(picture.samples_mv[start:start + area.width * picture.n] for start in starts)


def _contrast(picture, area):
    pixels = _pixels(picture, area)
    return max(pixels, default=0) - min(pixels, default=0)


def _has_colour_of_background(picture, area, colour):
    """Whether most of the area has the colour of the text, so that the letters do not stand out."""
    pixels, same = _pixels(picture, area), -1
    for channel, value in enumerate(colour):
        close = bytes(abs(n - value * 255) < MIN_CONTRAST for n in range(256))
        same &= int.from_bytes(pixels[channel::3].translate(close))     # one byte for each pixel, 1 if it is close
    return same.bit_count() >= SAME_COLOUR * len(pixels) / 3


def _texts(page, picture):
    """Each text on the page as (text, visible, on a picture, place)."""
    parts = [part for part in _drawn_texts(page) if not _on_picture(page, picture, part[3]).is_empty]
    shown = [(basics.norm(text), box) for text, visible, _on, box, colour in parts
             if visible and not _has_colour_of_background(picture, _on_picture(page, picture, box), colour)]
    for text, drawn, on_picture, box, colour in parts:
        visible = drawn
        if drawn and _has_colour_of_background(picture, _on_picture(page, picture, box), colour):
            middle = (box.tl + box.br) / 2      # the light edge around a visible text is the same text again
            visible = any(middle in place and basics.norm(text) in other for other, place in shown)
        yield text, visible, on_picture, box


def _drawn_texts(page):
    """As `_texts`, with the colour, but without a look at it. A picture that is drawn later covers the text."""
    drawings = enumerate(page.get_bboxlog())
    pictures = [(n, pymupdf.Rect(box)) for n, (kind, box) in drawings if kind in ('fill-image', 'fill-imgmask')]
    for part in page.get_texttrace():
        box = pymupdf.Rect(part['bbox'])
        middle = (box.tl + box.br) / 2
        below = [n for n, picture in pictures if middle in picture]
        drawn = part['type'] != INVISIBLE and part['opacity'] >= MIN_OPACITY
        text = ''.join(chr(c[0]) for c in part['chars'] if c[0] > 0)
        yield text, drawn and all(n < part['seqno'] for n in below), bool(below), box, part['color']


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
