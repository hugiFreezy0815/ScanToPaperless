"""Find text that the program reads but a person cannot see, for example white or invisible text (#13).

The place of each text on the rendered page is compared: if it shows a single colour, there is nothing to see. The
invisible text of a scanned page passes, because the scan shows the words at the same place. Hidden text that lies on
a picture or on other text is not found; that needs the comparison with the text recognition (#7).
"""

import pymupdf

DPI = 100
MAX_PIXELS = 4000       # longest side of the rendered page
MIN_CONTRAST = 30       # of 255; lighter than the faintest print that is still readable
MIN_SIZE = 3            # points
MIN_LETTERS = 3         # shorter marks, such as signature fields, cannot name a sender


def page_with_hidden_text(path):
    """Number of the first page with text that nobody can see, or 0."""
    with pymupdf.open(path) as doc:
        return next((page.number + 1 for page in doc if _has_hidden_text(page)), 0)


def _has_hidden_text(page):
    spans = [
        span
        for block in page.get_text('dict', flags=pymupdf.TEXTFLAGS_TEXT)['blocks']
        for line in block.get('lines', ())
        for span in line['spans']
        if sum(c.isalnum() for c in span['text']) >= MIN_LETTERS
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
