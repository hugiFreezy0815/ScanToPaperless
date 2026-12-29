"""V4.6 text-window helper; no I/O, model calls or PDF modifications."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Window:
    page: int
    start: int
    end: int
    text: str


def windows(pages, limit=4500, overlap=400):
    """Cover each page completely with bounded, overlapping source excerpts.

    Positions refer to the original extracted page string. Empty pages are
    skipped, but numbering is preserved. Prefer whitespace at a cut.
    """
    if not 0 <= overlap < limit // 2 or limit < 100:
        raise ValueError('Invalid window settings')
    for page, text in enumerate(pages, 1):
        if not text.strip():
            continue
        start = 0
        while start < len(text):
            end = min(start + limit, len(text))
            if end < len(text):
                lower = start + limit * 3 // 4
                for separator in ('\n', ' '):
                    cut = text.rfind(separator, lower, end)
                    if cut >= lower:
                        end = cut + 1
                        break
            yield Window(page, start, end, text[start:end])
            if end == len(text):
                break
            start = end - overlap


def batches(pages, limit=4500, overlap=400):
    """Pack adjacent source windows within a character budget, with labels.

    Long-page windows are not combined if doing so exceeds the budget.
    The labels are context only, not source evidence.
    """
    if limit < 200:
        raise ValueError('Invalid batch limit')
    batch = []
    size = 0
    for window in windows(pages, limit - 100, overlap):
        label = f'[Seite {window.page}, Zeichen {window.start+1}-{window.end}]\n'
        item = label + window.text
        extra = len(item) + (2 if batch else 0)
        if batch and size + extra > limit:
            yield tuple(batch)
            batch, size = [], 0
        if len(item) > limit:
            raise ValueError('Window label exceeds budget')
        size += len(item) + (2 if batch else 0)
        batch.append(item)
    if batch:
        yield tuple(batch)


def selftest():
    pages = ['Briefkopf\nDatum 12. Dezember 2026', '', 'abc def\n' * 2500, 'x' * 7622, 'Ende']
    result = list(windows(pages))
    for number, source in enumerate(pages, 1):
        spans = [w for w in result if w.page == number]
        if not source.strip():
            assert not spans
            continue
        assert spans[0].start == 0 and spans[-1].end == len(source)
        assert all(w.text == source[w.start:w.end] and len(w.text) <= 4500 for w in spans)
        assert all(a.end >= b.start and a.start < b.start for a,b in zip(spans, spans[1:]))
    assert all(len('\n\n'.join(b)) <= 4500 for b in batches(pages))
    assert not list(batches(['', '  ']))
    assert len(list(batches(['abc', 'def']))) == 1
    print('V4.6 Textfenster-Selbsttest OK.')

if __name__ == '__main__':
    selftest()
