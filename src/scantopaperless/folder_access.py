"""Who can open the folders with the documents: only the user who installs, Windows and administrators (#14).

Windows usually lets every user of the computer read a new folder on a data drive.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path

# Groups that hold more than the user: everyone, network, interactive, anonymous, signed-in users, users, guests.
GROUPS = {'WD': 'S-1-1-0', 'NU': 'S-1-5-2', 'IU': 'S-1-5-4', 'AN': 'S-1-5-7', 'AU': 'S-1-5-11', 'BU': 'S-1-5-32-545',
          'BG': 'S-1-5-32-546'}
ALLOWED = re.compile(r'\(X?A;[^;)]*;[^;)]*;[^;)]*;[^;)]*;(\w\w)[;)]')
TIMEOUT_S = 600


def is_open(folder):
    """True if one of the groups has any access to the folder."""
    if os.name != 'nt':
        return False
    with tempfile.TemporaryDirectory() as temporary:
        saved = Path(temporary) / 'access.txt'
        _run('icacls', folder, '/save', saved)
        text = saved.read_bytes().decode('utf-16-le')
    return _names_a_group(text)


def _names_a_group(text):
    return 'NO_ACCESS_CONTROL' in text or not GROUPS.keys().isdisjoint(ALLOWED.findall(text))


def restrict(folder):
    """Take the access from the groups. Access that was given to a single other user stays."""
    if os.name != 'nt':
        return
    user = re.search(rb'S-1-(5-21|12-1)-[\d-]+', _run('whoami', '/user', '/fo', 'csv', '/nh'))
    if not user:
        raise OSError('user not known')
    # The user first, so that nobody is ever locked out.
    _run('icacls', folder, '/grant', f'*{user[0].decode()}:(OI)(CI)F')
    _run('icacls', folder, '/inheritance:d')
    _run('icacls', folder, '/remove:g', *(f'*{group}' for group in GROUPS.values()))
    if is_open(folder):
        raise OSError('access not changed')


def _run(name, *arguments):
    program = Path(os.environ['SystemRoot']) / 'System32' / f'{name}.exe'
    return subprocess.run([str(program), *map(str, arguments)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=TIMEOUT_S, check=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
