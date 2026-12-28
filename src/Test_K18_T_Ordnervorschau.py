"""K18-T aus Review K17, angepasst für K21/K22. Nur synthetische Testdaten.
Im isolierten entpackten Testbuild starten. Simulierte Dialoge und portable Veröffentlichung.
"""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import Selbsttest_KI_Scan_V480 as fixtures
if 'KI_SCAN_ROOT' not in os.environ:
    fixtures.testwurzel_isolieren()   # K19: nie mit einer vorhandenen Installation
import ki_scan_gui_v480 as gui
import ki_scan_v480 as scan

SRC = 'Finanzen/Sonstiges/Muster-AG'
DST = 'Finanzen/Bank/Muster-AG'


class Vorschau(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ('Programm','01_Fertig','02_Pruefen','03_Originale','04_Protokolle','05_Temp'):
            (self.root / folder).mkdir()
        shutil.copy(fixtures.TESTKONFIG, self.root / 'Programm' / 'kategorien.json')
        self.archive = self.root / '01_Fertig'
        self.x = self.make(1)
        self.y = self.make(2)
        self.copy = self.archive / DST / 'Kopie.pdf'
        self.copy.parent.mkdir(parents=True)
        shutil.copy2(self.x, self.copy)

    def make(self, i):
        return fixtures.k15_pdf(self.root, SRC + f'/2026-01-0{i}_Muster_Beleg{i}.pdf',
            'Muster AG','Kontoauszug','Kontoauszug Januar',f'2026-01-0{i}',
            'finanz_sonst','Muster-AG',f'pid{i}')

    def state(self):
        return {p.relative_to(self.archive): p.read_bytes() for p in self.archive.rglob('*.pdf')}

    def merge(self, change):
        errors, snapshots = [], []
        def confirm(*args, **kwargs):
            if snapshots:
                return False  # keine erneute Freigabe einer geänderten Vorschau
            change()
            snapshots.append(self.state())
            return True

        app = SimpleNamespace(merge_src=SimpleNamespace(get=lambda: str(self.x.parent)),
            merge_dst=SimpleNamespace(get=lambda: str(self.copy.parent)), error=errors.append)
        with patch.object(gui, 'ROOT', self.root), patch.object(scan, 'publish', fixtures.portable_publish), \
             patch.object(gui.messagebox, 'askyesno', confirm), \
             patch.object(gui.messagebox, 'showwarning') as warning, \
             patch.object(gui.messagebox, 'showinfo') as info:
            gui.App.merge(app)
        self.assertTrue(snapshots, str(errors))
        self.warning, self.info = warning, info
        return errors, snapshots[0]

    def require_abort(self, change):
        errors, before = self.merge(change)
        self.assertTrue(before == self.state(), 'Archiv trotz geänderter Vorschau verändert')
        self.assertFalse(errors)
        self.info.assert_not_called()
        self.warning.assert_called_once()
        self.assertEqual(self.warning.call_args.args[0], 'Vorschau veraltet')

    def test_delete(self):
        self.require_abort(self.copy.unlink)

    def test_move(self):
        self.require_abort(lambda: self.copy.rename(self.root / '05_Temp' / 'moved.pdf'))

    def test_change(self):
        self.require_abort(lambda: self.copy.write_bytes(self.copy.read_bytes() + b'\n%changed'))

    def test_added_source(self):
        self.require_abort(lambda: self.make(3))

    def test_xmp(self):
        errors, _ = self.merge(lambda: None)
        self.assertFalse(errors)
        self.warning.assert_not_called()
        self.assertTrue(self.copy.is_file())
        self.assertFalse(self.x.exists())
        self.assertFalse(self.y.exists())
        files = list(self.copy.parent.glob('*.pdf'))
        self.assertEqual(2, len(files))
        for pdf in files:
            self.assertEqual(DST, scan.read_xmp(pdf)['archivePath'], pdf.name)
        self.info.assert_called_once()


if __name__ == '__main__':
    unittest.main(verbosity=2)
