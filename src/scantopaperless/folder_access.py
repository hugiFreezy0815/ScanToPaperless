"""Who can open the folders with the documents: only the user who installs, Windows and administrators (#14).

Windows usually lets every user of the computer read a new folder on a data drive.
"""

import os
import re
import subprocess
import tempfile
from pathlib import Path

HINT = ('{}: auch andere Benutzer dieses PCs koennten diesen Ordner oeffnen. In seinen Eigenschaften (Sicherheit) '
        'pruefen, wer Zugriff hat.')
# Groups that hold more than the user: everyone, network, interactive, anonymous, signed-in users, users, guests, power
# users, local accounts.
GROUPS = {'WD': 'S-1-1-0', 'NU': 'S-1-5-2', 'IU': 'S-1-5-4', 'AN': 'S-1-5-7', 'AU': 'S-1-5-11', 'BU': 'S-1-5-32-545',
          'BG': 'S-1-5-32-546', 'PU': 'S-1-5-32-547', 'S-1-5-113': 'S-1-5-113'}
# All users and all guests of a company directory. Their number starts with that of the directory.
DIRECTORY_GROUPS = {'DU': '513', 'DG': '514'}
DIRECTORY_GROUP = re.compile(r'S-1-5-21-[\d-]+-51[34]')
ALLOWED = re.compile(r'\(X?A;[^;)]*;[^;)]*;[^;)]*;[^;)]*;([\w-]+)[;)]')
TIMEOUT_S = 600


def is_open(folder):
    """True if one of the groups has any access to the folder."""
    return os.name == 'nt' and _names_a_group(_entries(folder))


def _entries(folder):
    with tempfile.TemporaryDirectory() as temporary:
        saved = Path(temporary) / 'access.txt'
        _run('icacls', folder, '/save', saved)
        return saved.read_bytes().decode('utf-16-le')


def _names_a_group(text):
    return 'NO_ACCESS_CONTROL' in text or bool(_groups(text))


def _groups(text):
    known = {*GROUPS, *GROUPS.values(), *DIRECTORY_GROUPS}
    return {name for name in ALLOWED.findall(text) if name in known or DIRECTORY_GROUP.fullmatch(name)}


def restrict(folder):
    """Take the access from the groups. Access that was given to a single other user stays."""
    if os.name != 'nt':
        return
    user = _user()
    # The user first, so that nobody is ever locked out.
    _run('icacls', folder, '/grant', f'*{user}:(OI)(CI)F')
    _run('icacls', folder, '/inheritance:d')
    groups = _groups(_entries(folder))      # Windows refuses a group that this computer does not know
    if groups:
        _run('icacls', folder, '/remove:g', *(f'*{_number(group, user)}' for group in groups))
    if is_open(folder):
        raise OSError('access not changed')


def _user():
    found = re.search(rb'S-1-(5-21|12-1)-[\d-]+', _run('whoami', '/user', '/fo', 'csv', '/nh'))
    if not found:
        raise OSError('user not known')
    return found[0].decode()


def _number(group, user):
    """The security ID of a group. Windows shortens those of the directory that the computer and the user belong to."""
    if group in DIRECTORY_GROUPS:
        return f"{user.rpartition('-')[0]}-{DIRECTORY_GROUPS[group]}"
    return GROUPS.get(group, group)


def _run(name, *arguments):
    program = Path(os.environ['SystemRoot']) / 'System32' / f'{name}.exe'
    return subprocess.run([str(program), *map(str, arguments)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=TIMEOUT_S, check=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
