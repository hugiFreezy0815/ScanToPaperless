"""Tests for documents that are taken out of review without filing them (#9, #4).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_safe_filing as filing  # noqa: E402 - found through the path added above


class SetAsideCase(filing.FilingCase):

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.set_aside = importlib.import_module('set_aside')
        cls.history = importlib.import_module('history')

    def duplicate(self) -> dict[str, Any]:
        """A document is filed and nearly the same one is in review."""
        self.assertTrue(self.scan.process(self.scanned(), self.root, self.model))
        path = self.scanned(name='b.pdf')
        path.write_bytes(path.read_bytes() + b'\n')      # never the same bytes
        self.assertTrue(self.scan.process(path, self.root, self.model))
        [item] = self.reviews()
        return item

    def encrypted(self) -> dict[str, Any]:
        with pymupdf.open(self.scanned()) as doc:
            doc.save(self.inbox / 'locked.pdf', encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw='x', owner_pw='y')
        (self.inbox / 'a.pdf').unlink()
        self.scan.process(self.inbox / 'locked.pdf', self.root, self.model)
        [item] = self.reviews()
        return item


class RunTest(SetAsideCase):

    def test_duplicate_is_set_aside_and_brought_back(self) -> None:
        item = self.duplicate()
        [filed] = self.filed()
        self.assertEqual(self.set_aside.duplicate_of(self.root, item), filed)
        content, originals = item['pdf'].read_bytes(), sorted((self.root / '03_Originale').iterdir())
        correction = self.set_aside.run(self.root, item, '  Duplikat\nvon X ')
        self.assertEqual((self.reviews(), self.filed()), ([], [filed]))
        self.assertEqual(sorted((self.root / '03_Originale').iterdir()), originals)
        [closed] = (self.root / 'Programm' / 'Pruefabschluss').iterdir()
        record = json.loads(closed.read_text(encoding='utf-8'))
        self.assertEqual((record['pruefstatus'], record['set_aside_reason']), ('zurueckgelegt', 'Duplikat von X'))
        document = item['daten']['part_id']
        self.assertIn('Zurueckgelegt (Duplikat von X)', self.history.describe(self.history.trace(self.root, document)))
        run = self.history.trace(self.root, document)[-1]
        self.assertEqual((run['action'], run['status'], run['reason']),
                         (self.set_aside.KIND, 'set_aside', 'Duplikat von X'))
        self.base.CorrectionJournal(self.root).undo(correction)
        [back] = self.reviews()
        self.assertEqual((back['pdf'].read_bytes(), back['daten']), (content, item['daten']))
        self.assertEqual(self.history.trace(self.root, document)[-1]['kind'], 'undo')
        self.assertFalse(closed.exists())

    def test_unreadable_file_is_never_opened(self) -> None:
        item = self.encrypted()
        self.assertEqual(item['grund_code'], 'PDF_VERSCHLUESSELT')
        with patch.object(pymupdf, 'open', side_effect=AssertionError('opened')):
            correction = self.set_aside.run(self.root, item, 'Passwort fehlt')
            self.assertEqual(self.reviews(), [])
            self.base.CorrectionJournal(self.root).undo(correction)
        self.assertTrue(item['pdf'].exists())

    def test_resumed_batch_does_not_bring_it_back(self) -> None:
        finish = self.base.BatchJournal.finish
        for prepare in (self.duplicate, self.encrypted):
            for undone in (False, True):
                with self.subTest(prepare.__name__, undone=undone):
                    self.new_root(self.case)
                    with patch.object(self.base.BatchJournal, 'finish',
                                      lambda batch, *a: finish(batch, *a) if not self.reviews() else None):
                        item = prepare()
                    correction = self.set_aside.run(self.root, item, 'x')
                    if undone:
                        self.base.CorrectionJournal(self.root).undo(correction)
                    [batch] = self.base.open_batches(self.root)
                    self.assertTrue(self.scan.process(None, self.root, self.model, resume_journal=batch))
                    self.assertEqual([r['pdf'] for r in self.reviews()], [item['pdf']] if undone else [])
                    self.assertEqual(self.base.open_batches(self.root), [])

    def test_open_request_for_another_analysis_ends_with_the_review(self) -> None:
        settings = self.scan.load_settings(self.root)
        config = self.scan.runtime_config(self.root, settings)
        item = self.duplicate()
        values = {**item['werte'], 'route': self.case['model']['route'], 'entity': '', 'dateiname': ''}
        for close in (lambda: self.set_aside.run(self.root, item, 'x'),
                      lambda: self.actions.finalize_review(self.root, item, values, config, settings)[1]):
            request = self.actions.request_reanalysis(self.root, item['pdf'])
            correction = close()
            self.assertEqual(self.actions.requests(self.root, ('angefordert',)), [])
            self.base.CorrectionJournal(self.root).undo(correction)
            self.assertEqual([r['id'] for r in self.actions.requests(self.root, ('angefordert',))], [request])
            self.actions.reject_reanalysis(self.root, request)

    def test_file_without_review_data(self) -> None:
        pdf = self.root / '02_Pruefen' / 'fremd.pdf'
        pdf.parent.mkdir(exist_ok=True)
        pdf.write_bytes(b'x')
        [item] = self.reviews()
        self.set_aside.run(self.root, item, 'gehoert nicht hierher')
        self.assertEqual((pdf.exists(), self.reviews()), (False, []))

    def test_nothing_happens_without_a_reason_or_a_file_in_review(self) -> None:
        item = self.duplicate()
        [filed] = self.filed()
        for changed, reason in ((item, ' \n'), ({**item, 'pdf': filed}, 'x'),
                                ({**item, 'pdf': item['pdf'].with_name('weg.pdf')}, 'x')):
            with self.subTest(changed['pdf'].name, reason=reason), self.assertRaises(self.actions.ActionError):
                self.set_aside.run(self.root, changed, reason)
        self.assertEqual((len(self.reviews()), self.filed()), (1, [filed]))

    def test_filed_document_that_is_gone_or_elsewhere_is_no_duplicate(self) -> None:
        item = self.duplicate()
        elsewhere = {'daten': {'duplicate_of': str(Path(__file__))}}
        self.assertIsNone(self.set_aside.duplicate_of(self.root, elsewhere))
        self.filed()[0].unlink()
        self.assertIsNone(self.set_aside.duplicate_of(self.root, item))


class ButtonsTest(SetAsideCase):

    def setUp(self) -> None:
        super().setUp()
        try:
            tk = importlib.import_module('tkinter')
            self.gui = importlib.import_module('set_aside_gui')
            tk.Tk().destroy()
        except ImportError as exc:
            self.skipTest(f'no window: {exc}')
        except tk.TclError as exc:
            self.skipTest(f'no window: {exc}')
        test, self.errors, self.opened = self, [], []

        class Window(self.gui.SetAsideButtons, tk.Tk):
            ROOT = test.root
            current = None

            def __init__(self) -> None:
                super().__init__()
                self.reason = tk.Label(self)
                self.reason.pack()
                self.build_set_aside(self)

            def open_path(self, path: Path) -> None:
                test.opened.append(path)

            def load_reviews(self) -> None:
                self.current = None

            def error(self, exc: Exception) -> None:
                test.errors.append(str(exc))
        self.window = Window()
        self.addCleanup(self.window.destroy)

    def show(self, item: dict[str, Any]) -> None:
        self.window.current = item
        self.window.show_twin_button()

    def answer(self, *answers: str | None) -> Any:
        return patch.object(self.gui.simpledialog, 'askstring', side_effect=answers)

    def test_duplicate_can_be_compared_and_set_aside(self) -> None:
        self.show(self.duplicate())
        self.assertEqual(self.window.twin_button.winfo_manager(), 'pack')
        self.window.open_twin()
        self.assertEqual(self.opened, self.filed())
        with self.answer(None, '', 'Duplikat') as asked, patch.object(self.gui.messagebox, 'showinfo') as shown:
            self.window.set_aside_review()
            self.window.set_aside_review()
            self.assertEqual((len(self.reviews()), len(self.errors)), (1, 1))
            self.window.set_aside_review()
        self.assertIn('Duplikat von 01_Fertig/', asked.call_args.kwargs['initialvalue'])
        self.assertEqual((self.reviews(), shown.call_count, self.window.current), ([], 1, None))

    def test_filed_document_disappears_while_the_review_is_open(self) -> None:
        self.show(self.duplicate())
        self.filed()[0].unlink()
        with patch.object(self.gui.messagebox, 'showinfo') as shown:
            self.window.open_twin()
        self.assertEqual((self.opened, shown.call_count, self.window.twin_button.winfo_manager()), ([], 1, ''))

    def test_other_documents_have_nothing_to_compare(self) -> None:
        self.show(self.encrypted())
        self.assertEqual(self.window.twin_button.winfo_manager(), '')
        self.window.current = None
        with self.answer() as asked:
            self.window.set_aside_review()
        asked.assert_not_called()


if __name__ == '__main__':
    unittest.main()
