"""Try out a PDF in a separate process before the pipeline opens it (#14).

MuPDF is native code: a malicious or damaged file can make it hang or crash, and that cannot be stopped from within the
same process. The checking process opens the file and renders every page as the pipeline does later. If it hangs or
crashes, only this process is lost and the file goes to review.

The process stays alive for the next file and ends with the program that started it.
"""

import contextlib
import faulthandler
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pymupdf

# Larger files are not processed but go to review (product owner, 2026-12-30). An A3 scan at 600 dpi has 70 megapixels.
MAX_FILE_BYTES = 200 * 1024 * 1024
MAX_PAGES = 500
MAX_PIXELS = 100_000_000
MARKER_DPI = 200            # resolution in which the pipeline looks for separator sheets
OCR_DPI = 300
PAGE_LIMIT_S = 60           # opening the file, or one page
FILE_LIMIT_S = 1800
START_LIMIT_S = 120
DOCUMENT_LIMIT_S = 7200     # text recognition and all requests to the AI for one document
SCRIPT = Path(__file__).resolve()


def limit_status(path):
    """Review status of a file that is too large to process, otherwise ''. Nothing is rendered or decompressed."""
    if Path(path).stat().st_size > MAX_FILE_BYTES:
        return 'REVIEW_FILE_LIMIT'
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            return ''
        if len(doc) > MAX_PAGES:
            return 'REVIEW_PAGE_LIMIT'
        return 'REVIEW_IMAGE_LIMIT' if has_oversized_image(doc) else ''


def has_oversized_image(doc):
    """True if an image, or a page rendered to look for a separator sheet, has more than MAX_PIXELS."""
    def number(xref, key):
        kind, value = doc.xref_get_key(xref, key)
        if kind == 'xref':
            value = doc.xref_object(int(value.split()[0]))
        return int(value) if value.isdigit() else 0

    def pixels(xref):
        try:
            return number(xref, 'Width') * number(xref, 'Height') if doc.xref_is_image(xref) else 0
        except pymupdf.mupdf.FzErrorBase:       # a number without an object, as in many signed files
            return 0
    return (any(pixels(x) > MAX_PIXELS for x in range(1, doc.xref_length()))
            or any(page.rect.width * page.rect.height * (MARKER_DPI / 72) ** 2 > MAX_PIXELS for page in doc))


def try_out(path, page_done):
    """Do with the file what the pipeline does later. Returns the status of limit_status."""
    status = limit_status(path)
    if not status:
        with pymupdf.open(path) as doc, pymupdf.open() as copy:
            for page in doc:
                page_done()
                page.get_pixmap(dpi=OCR_DPI, colorspace=pymupdf.csGRAY, alpha=False)
                page.get_text()
                copy.insert_pdf(doc, from_page=page.number, to_page=page.number)
    return status


def serve():
    """The checking process: one path per line on standard input; 'page' and 'done STATUS' on standard output.

    MuPDF prints messages with text from the file to standard output, too. They must not reach the program, because they
    could look like an answer. So the answers get their own handle, and standard output goes where the errors go.
    """
    answers = os.fdopen(os.dup(sys.stdout.fileno()), 'w', encoding='ascii')
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout.reconfigure(errors='replace')

    def answer(text):
        print(text, file=answers, flush=True)

    answer('ready')
    for line in sys.stdin:
        # Ends this process even during a hang in native code, in case the program itself is gone by then.
        faulthandler.dump_traceback_later(FILE_LIMIT_S + PAGE_LIMIT_S, exit=True)
        try:
            status = try_out(json.loads(line), lambda: answer('page'))
        except Exception:  # noqa: BLE001 - the pipeline meets the same error and names the reason
            status = ''
        faulthandler.cancel_dump_traceback_later()
        answer('done ' + status)


class Checker:
    """Runs the checking process and watches its time."""

    def __init__(self):
        self.process = self.lines = None

    def check(self, path):
        """Review status of a file that must not be processed, otherwise ''. OSError if the check cannot run."""
        for _ in range(2):      # a hang or crash counts only if it happens again: the computer may have been asleep
            status = self._try(path)
            if status not in ('REVIEW_PDF_TIME', 'REVIEW_PDF_CRASH'):
                break
        return status

    def _try(self, path):
        if self.process is None or self.process.poll() is not None:
            self._start()
        end = time.monotonic() + FILE_LIMIT_S
        try:
            self.process.stdin.write(json.dumps(str(path)) + '\n')
            self.process.stdin.flush()
            while True:
                line = self.lines.get(timeout=max(0, min(PAGE_LIMIT_S, end - time.monotonic())))
                if line is None:
                    self.stop()
                    return 'REVIEW_PDF_CRASH'
                if line.startswith('done'):
                    return line.split(' ', 1)[1].strip()
        except queue.Empty:
            self.stop()
            return 'REVIEW_PDF_TIME'
        except BaseException:
            self.stop()
            raise

    def _start(self):
        self.stop()
        # Ctrl+C asks the program to end after the batch; it must not reach the check.
        if os.name == 'nt':
            options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        else:
            options = {'start_new_session': True}
        self.process = subprocess.Popen([sys.executable, '-B', str(SCRIPT)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='ascii',
                                        cwd=tempfile.gettempdir(), **options)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.process.stdout, self.lines), daemon=True).start()
        try:
            line = self.lines.get(timeout=START_LIMIT_S)
        except queue.Empty:
            line = None
        if line is None or line.strip() != 'ready':
            self.stop()
            raise OSError('PDF check did not start')

    @staticmethod
    def _read(stream, lines):
        with contextlib.suppress(OSError, ValueError):     # closed while stopping
            for line in stream:
                lines.put(line)
        lines.put(None)

    def stop(self):
        process, self.process = self.process, None
        if process is None:
            return
        process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout):
            with contextlib.suppress(OSError, ValueError):
                stream.close()


CHECKER = Checker()


if __name__ == '__main__':
    serve()
