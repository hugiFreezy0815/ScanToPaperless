"""K22-01: Auftragsverzeichnisse unter 05_Temp.

Regel: Geloescht wird ausschliesslich, was diese Komponente selbst in einem eigenen, neu angelegten Verzeichnis erzeugt
und per claim() mit Dateiidentitaet vermerkt hat. Bei jeder Unsicherheit bleibt die Datei liegen und wird protokolliert.
Nie werden uebergebene Pfade geloescht, nie wird 05_Temp pauschal aufgeraeumt.
"""
import datetime as dt
import os
import stat
import uuid
from pathlib import Path

TEMP = '05_Temp'
LOG = 'temp-bereinigung.log'


class TempError(RuntimeError):
    pass


def _ist_verknuepfung(path):
    """Symlink oder Windows-Junction (Reparse Point)."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction and isjunction(path):
        return True
    try:
        attrs = getattr(os.lstat(path), 'st_file_attributes', 0)
    except OSError:
        return False
    return bool(attrs & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def _identitaet(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


class Job:
    """Exklusives Verzeichnis 05_Temp/<art>-<uuid> mit vermerkten eigenen Dateien."""

    def __init__(self, root, art):
        self.root = Path(root)
        temp = self.root / TEMP
        temp.mkdir(exist_ok=True)
        self.dir = temp / f'{art}-{uuid.uuid4().hex}'
        os.mkdir(self.dir)                       # exklusiv: ein vorhandenes Verzeichnis waere ein Fehler
        self._eigen = {}                         # Name -> Identitaet
        if self._verzeichnisgrund():
            raise TempError('Temporaeres Verzeichnis nicht sicher: ' + self._verzeichnisgrund())

    def path(self, name):
        if Path(name).name != name or name in ('', '.', '..'):
            raise TempError('Ungueltiger temporaerer Name')
        return self.dir / name

    def claim(self, name):
        """Nach dem Erzeugen aufrufen: Datei als eigene vermerken."""
        st = os.lstat(self.path(name))
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or _ist_verknuepfung(self.path(name)):
            raise TempError('Erzeugte Datei ist keine eigenstaendige Datei')
        self._eigen[name] = _identitaet(st)

    def _verzeichnisgrund(self):
        if not os.path.isdir(self.dir) or _ist_verknuepfung(self.dir) or _ist_verknuepfung(self.root / TEMP):
            return 'verzeichnis_verknuepft_oder_fehlt'
        if Path(os.path.realpath(self.dir)).parent != Path(os.path.realpath(self.root)) / TEMP:
            return 'verzeichnis_ausserhalb'
        return None

    def check(self, name, geschuetzt=()):
        """None, wenn die Datei unveraendert die eigene ist; sonst der Grund."""
        grund = self._verzeichnisgrund()
        if grund:
            return grund
        p = self.path(name)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            return 'fehlt'
        except OSError:
            return 'nicht_lesbar'
        if name not in self._eigen:
            return 'nicht_eigene_datei'
        if _ist_verknuepfung(p) or not stat.S_ISREG(st.st_mode):
            return 'verknuepfung'
        if st.st_nlink != 1:
            return 'hardlink'
        if _identitaet(st) != self._eigen[name]:
            return 'identitaet_abweichend'
        for quelle in geschuetzt:
            try:
                if os.path.samefile(p, quelle):
                    return 'ist_quelle'
            except OSError:
                pass
        return None

    def cleanup(self, geschuetzt=()):
        """Eigene Dateien entfernen. Rueckgabe: Liste (name, grund) der bewusst belassenen Dateien."""
        belassen = []
        for name in list(self._eigen):
            grund = self.check(name, geschuetzt)
            if grund is None:
                try:
                    os.unlink(self.path(name))
                except OSError:
                    grund = 'loeschen_gesperrt'
            if grund and grund != 'fehlt':
                belassen.append((name, grund))
            else:
                self._eigen.pop(name, None)
        if not self._verzeichnisgrund():
            try:
                os.rmdir(self.dir)               # nur wenn leer; Fremdes bleibt erhalten
            except OSError:
                fremd = sorted(os.listdir(self.dir))
                if fremd:
                    belassen += [(n, 'fremde_datei') for n in fremd if n not in dict(belassen)]
        for _name, grund in belassen:
            protokoll(self.root, self.dir.name, grund)
        return belassen


def protokoll(root, auftrag, code):
    """Nur Auftragskennung und Code, keine Dateinamen."""
    try:
        folder = Path(root) / '04_Protokolle'
        folder.mkdir(exist_ok=True)
        with (folder / LOG).open('a', encoding='utf-8') as f:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} {auftrag} belassen: {code}\n")
    except OSError:
        pass
