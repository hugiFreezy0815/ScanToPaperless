"""Checks of the computer that the program runs on: the drive of the documents, and who can reach the local AI (#14)."""

import ctypes
import os
import socket

FIXED = 3       # answer of GetDriveTypeW for a built-in drive
TEXT_LENGTH = 1024
TIMEOUT_S = 1


def drive_problem(folder):
    """Why documents cannot be stored safely on the drive of `folder`, or ''.

    Moving a file in one step and its safe writing need a local NTFS drive. Windows reports an external hard disk as a
    built-in one, so that cannot be noticed.
    """
    kind, file_system = _drive(folder)
    if kind != FIXED:
        return f'{folder} liegt auf einem Netzlaufwerk oder Wechseldatentraeger. Noetig ist ein eingebautes Laufwerk.'
    if file_system != 'NTFS':
        return f'Das Laufwerk von {folder} ist mit {file_system} formatiert. Noetig ist NTFS.'
    return ''


def _drive(folder):
    """Kind and file system of the drive. Other systems than Windows are only used for tests."""
    if os.name != 'nt':
        return FIXED, 'NTFS'
    windows = ctypes.WinDLL('kernel32', use_last_error=True)
    root, file_system = (ctypes.create_unicode_buffer(TEXT_LENGTH) for _ in range(2))
    if not windows.GetVolumePathNameW(os.path.realpath(folder), root, TEXT_LENGTH):
        raise ctypes.WinError(ctypes.get_last_error())
    kind = windows.GetDriveTypeW(root)
    if kind == FIXED and not windows.GetVolumeInformationW(root, None, 0, None, None, None, file_system, TEXT_LENGTH):
        raise ctypes.WinError(ctypes.get_last_error())
    return kind, file_system.value


def reachable_from_network(port):
    """True if a program on this computer accepts connections from other computers on this port.

    It connects to the addresses that this computer has in the network. This does not leave the computer.
    """
    for address in _network_addresses():
        try:
            socket.create_connection((address, port), timeout=TIMEOUT_S).close()
        except OSError:
            continue
        return True
    return False


def _network_addresses():
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(socket.gethostname(), None)}
    except OSError:         # without a network
        return []
    return sorted(address for address in found if address != '::1' and not address.startswith('127.'))
