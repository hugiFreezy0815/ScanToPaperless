"""The log of each day, with a limit for its size and its age (#14).

The logs hold technical steps only, never text or names from a document.
"""

import datetime as dt
import logging
import os
import re
from pathlib import Path

FOLDER = '04_Protokolle'
KEEP_DAYS = 90
MAX_BYTES = 50 * 1024 * 1024       # a normal day has less than 1 MB
NAME = re.compile(r'(?:ollama-)?(\d{4}-\d\d-\d\d)\.log')


class DailyLog(logging.Handler):
    """One log file per day. The mark at its start tells Windows PowerShell 5.1 that it is UTF-8."""

    def __init__(self, root):
        super().__init__()
        self.root = Path(root)
        self.folder = self.root / FOLDER
        self.full = None

    def emit(self, record):
        path = self.folder / f'{dt.datetime.fromtimestamp(record.created):%Y-%m-%d}.log'
        if path == self.full:
            return
        if not path.exists():       # the first entry of a day, also if the program runs for weeks
            remove_old(self.root)
        with path.open('a', encoding='utf-8-sig') as file:
            if os.fstat(file.fileno()).st_size > MAX_BYTES:
                self.full = path
                file.write('Das Protokoll dieses Tages ist voll; weitere Eintraege fehlen.\n')
            else:
                file.write(self.format(record) + '\n')


def remove_old(root):
    """Delete the logs that are older than KEEP_DAYS. Reports and all other files stay."""
    oldest = dt.date.today() - dt.timedelta(days=KEEP_DAYS)
    for path in (Path(root) / FOLDER).glob('*.log'):
        match = NAME.fullmatch(path.name)
        try:
            if match and dt.date.fromisoformat(match[1]) < oldest:
                path.unlink()
        except (OSError, ValueError):       # open in another program, or not a date
            continue
