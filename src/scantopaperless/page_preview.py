"""The page preview of the windows: turns pages and marks where a text stands (#9). It only reads the PDF."""

import contextlib
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import pymupdf

import ki_scan as scan
import pdf_check

MAX_SEARCHED = 20       # pages
MIN_SIZE, DEFAULT_SIZE = 60, (370, 520)       # of the preview; it is smaller than this until the window is drawn
NO_PREVIEW = 'Keine Vorschau: Datei nicht lesbar, passwortgeschuetzt oder Bild zu gross'


@contextlib.contextmanager
def open_checked(path):
    """Open a PDF for the preview, unless the analysis found that this is not safe."""
    if scan.unsafe_to_open(path):
        raise ValueError('Not safe to open')
    with pymupdf.open(path) as doc:
        if pdf_check.has_oversized_image(doc):
            raise ValueError('Image too large')
        yield doc


def find(doc, texts, page=None):
    """The page index and the text of the first match, best text first; `page` (from 1) is searched first."""
    pages = list(range(min(len(doc), MAX_SEARCHED)))
    if page and page <= len(doc):
        pages.insert(0, page - 1)
    for text in texts:
        for index in pages:
            if doc[index].search_for(text):
                return index, (text,)
    return None


class PagePreview(ttk.Frame):
    """Seitenvorschau eines PDFs mit Blaettern (nur Anzeige)."""

    def __init__(self, master):
        super().__init__(master)
        nav = ttk.Frame(self)
        nav.pack(fill='x', side='bottom')      # Blaettern bleibt sichtbar, auch in schmalen Bereichen
        self.canvas = tk.Label(self, background='#f2f2f2')
        self.canvas.pack(fill='both', expand=True)
        ttk.Button(nav, text='<', width=3, command=lambda: self.turn(-1)).pack(side='left')
        self.label = ttk.Label(nav, text='')
        self.label.pack(side='left', padx=6)
        ttk.Button(nav, text='>', width=3, command=lambda: self.turn(1)).pack(side='left')
        self.path, self.page, self.count, self.image, self.texts = None, 0, 0, None, ()
        self.pending, self.box = None, None
        self.canvas.bind('<Configure>', self.resized)

    def resized(self, event):
        """K22 (F31): Seite an die verfuegbare Flaeche anpassen (verzoegert, damit Ziehen nicht ruckelt)."""
        box = (event.width // 20, event.height // 20)
        if box == self.box:
            return
        self.box = box
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(150, self.redraw)

    def redraw(self):
        self.pending = None
        if self.path and Path(self.path).is_file():
            self.show(self.path, self.page, self.texts)

    def show_text(self, path, texts, page=None):
        """Turn to the page with the first of these texts and mark it there; False if it is not found."""
        try:
            with open_checked(path) as doc:
                found = find(doc, texts, page)
        except Exception:       # `show` tells the user why there is no preview
            found = None
        if found:
            self.show(path, *found)
        return bool(found)

    def show(self, path, page=0, texts=()):
        self.path, self.page, self.texts = path, page, texts
        if not path:
            self.canvas.configure(image='', text='')
            self.label.configure(text='')
            return
        try:
            with open_checked(path) as doc:
                self.count = len(doc)
                self.page = max(0, min(page, self.count - 1))
                pg = doc[self.page]
                for text in self.texts:
                    if places := pg.search_for(text):       # only in memory, the file is never saved
                        pg.add_highlight_annot(places)
                width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
                width = width - 8 if width > MIN_SIZE else DEFAULT_SIZE[0]
                height = height - 8 if height > MIN_SIZE else DEFAULT_SIZE[1]
                zoom = max(0.2, min(width / max(pg.rect.width, 1), height / max(pg.rect.height, 1), 1.6))
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        except Exception:   # encrypted, damaged, no PDF or a huge image: never keep showing the previous document
            self.image = None
            self.canvas.configure(image='', text=NO_PREVIEW)
            self.label.configure(text='')
            return
        self.image = tk.PhotoImage(data=pix.tobytes('png'))
        self.canvas.configure(image=self.image, text='')
        self.label.configure(text=f'Seite {self.page + 1} von {self.count}')

    def turn(self, step):
        if self.path:
            self.show(self.path, self.page + step, self.texts)
