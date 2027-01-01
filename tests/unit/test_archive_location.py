"""Tests for a separate folder for the filed documents, outside the installation (#8, D-06, ADR-0008).

Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPOSITORY / 'tests' / 'reference'), str(REPOSITORY / 'installer')]
import case_files  # noqa: E402 - found through the path added above
import reference_run  # noqa: E402

STATEMENT = case_files.load('R01_*')[0]
UNDATED = case_files.load('R11_*')[0]


class Base(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.mods = reference_run.engine._import_product()
        cls.scan = cls.mods['scan']
        for name, module in (('location', 'archive_location'), ('actions', 'ki_scan_actions'), ('base', 'ki_scan_base'),
                             ('archive', 'ki_scan_archive'), ('operation', 'ki_scan_betrieb'), ('history', 'history'),
                             ('reanalysis', 'ki_scan_bestand'), ('installer', 'Install_KI_Scan'),
                             ('diagnosis', 'ki_scan_diagnose')):
            setattr(cls, name, importlib.import_module(module))

    def setUp(self) -> None:
        for context in (reference_run.engine._quiet_logging(), reference_run.engine._portable(self.mods)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.root = self.mods['k22'].neue_wurzel(self.folder)
        (self.root / '00_Eingang').mkdir(exist_ok=True)
        self.file = self.root / 'Programm' / self.location.FILE
        self.documents = self.location.folder(self.root)
        (self.root / 'Programm' / 'ki_scan.py').touch()       # not a new installation for the installer

    def configure(self, **changes: Any) -> None:
        data = {'version': 1, 'installation': str(self.root), 'archive': str(self.documents), **changes}
        self.file.write_text(json.dumps(data), encoding='utf-8')


class LocationTest(Base):

    def test_folder(self) -> None:
        self.assertEqual(self.location.folder(self.root), self.documents)
        self.assertEqual(self.location.problem(self.root), '')
        self.file.unlink()
        with self.assertRaisesRegex(self.location.ArchiveLocationError, 'keinen Archivordner'):
            self.location.folder(self.root)
        [finding] = self.operation.startpruefung(self.root)['befunde']
        self.assertEqual((finding['code'], finding['stufe']), ('ARCHIV_ORT', 'blockiert'))

    def test_invalid_location_is_refused(self) -> None:
        for changes in ({'archive': 'DigitalDocuments'}, {'archive': 5}, {'version': 2}, {'extra': 1},
                        {'archive': str(self.root)}, {'archive': str(self.root / 'Programm')},
                        {'archive': str(self.folder)}, {'archive': str(self.folder.anchor)}):
            with self.subTest(changes):
                self.configure(**changes)
                with self.assertRaises(self.location.ArchiveLocationError):
                    self.location.folder(self.root)
        self.file.write_text('{', encoding='utf-8')
        self.assertIn('nicht lesbar', self.location.problem(self.root))

    def test_copied_installation_does_not_touch_the_archive(self) -> None:
        copy = self.folder / 'copy' / self.root.name
        shutil.copytree(self.root, copy)
        with self.assertRaisesRegex(self.location.ArchiveLocationError, 'anderen Installation'):
            self.location.folder(copy)
        [finding] = self.operation.startpruefung(copy)['befunde']
        self.assertEqual((finding['code'], finding['stufe']), ('ARCHIV_ORT', 'blockiert'))

    def test_missing_folder_or_another_drive_blocks_the_start(self) -> None:
        real = Path.stat

        def other_drive(path: Path, **options: Any) -> Any:
            state = real(path, **options)
            return SimpleNamespace(st_dev=-1, st_mode=state.st_mode) if path == self.documents else state
        with patch.object(Path, 'stat', other_drive):
            self.assertIn('demselben Laufwerk', self.location.problem(self.root))
        shutil.rmtree(self.documents)
        self.assertTrue(self.operation.startpruefung(self.root)['blockiert'])
        self.base.ensure_dirs(self.root)
        self.assertFalse(self.documents.exists())

    def test_documents_in_the_old_folder_block_everything(self) -> None:
        old = self.root / '01_Fertig' / 'Finanzen'
        old.mkdir(parents=True)
        self.assertEqual(self.location.problem(self.root), '')
        (old / 'a.PDF').write_bytes(b'x')
        (self.documents / 'b.pdf').write_bytes(b'x')
        [finding] = self.operation.startpruefung(self.root)['befunde']
        self.assertEqual((finding['code'], finding['stufe']), ('ARCHIV_ORT', 'blockiert'))
        self.assertIn('noch Dokumente', finding['text'])
        with self.assertRaisesRegex(self.operation.BetriebError, 'noch Dokumente'):
            self.operation.vollsicherung(self.root, self.folder / 'backup')
        errors, _, _ = self.installer.preflight(self.root, require_models=False)
        self.assertTrue([e for e in errors if 'noch Dokumente' in e], errors)

    def test_diagnosis_reports_a_damaged_location(self) -> None:
        self.assertNotIn('archivort_gestoert', self.diagnosis.build(self.root, 7)['quellen'])
        self.file.write_text('{', encoding='utf-8')
        report = self.diagnosis.build(self.root, 7)
        self.assertEqual(report['quellen']['archivort_gestoert'], 1)
        self.assertIn('archivort_gestoert=1', self.diagnosis.render(report))

    def test_short_path(self) -> None:
        for path, short in ((self.documents / 'A' / 'b.pdf', '01_Fertig/A/b.pdf'), (self.root / 'x.pdf', 'x.pdf')):
            self.assertEqual(self.location.short_path(self.root, path), short)
        with self.assertRaises(ValueError):
            self.location.short_path(self.root, self.folder / 'x.pdf')

    def test_installer_checks_the_archive(self) -> None:
        (self.documents / 'a.pdf').write_bytes(b'x')
        self.assertEqual(list(self.installer.archive_list(self.root)), ['01_Fertig/a.pdf'])
        self.documents.rename(self.folder / 'moved')
        errors, _, info = self.installer.preflight(self.root, require_models=False)
        self.assertTrue([e for e in errors if 'nicht erreichbar' in e], errors)
        self.assertNotIn('archiv_pdfs', info)

    def new_installation(self, *options: str) -> tuple[int, str]:
        root, output = self.folder / 'New' / 'ScanToPaperless', io.StringIO()
        with contextlib.redirect_stdout(output):
            code = self.installer.main(['--pruefen', '--ziel', str(root), *options])
        self.assertFalse(root.exists())
        return code, output.getvalue()

    def test_new_installation_needs_an_empty_archive_folder(self) -> None:
        full = self.folder / 'full'
        full.mkdir()
        (full / 'a.PDF').write_bytes(b'x')
        letter, used = self.folder / 'letter', self.folder / 'used'
        for folder, name in ((letter, 'Brief.docx'), (used, self.location.OWNER)):
            folder.mkdir()
            (folder / name).write_text(str(self.root), encoding='utf-8')
        inside = self.folder / 'New' / 'ScanToPaperless' / 'Archiv'
        for options, message in (((), 'zum Beispiel --archiv'), (('--archiv', 'relative'), 'vollstaendige Pfade'),
                                 (('--archiv', str(self.folder / 'missing')), 'nicht erreichbar'),
                                 (('--archiv', str(full)), 'nicht leer'),
                                 (('--archiv', str(letter)), 'Brief.docx'),
                                 (('--archiv', str(used)), 'gehoert zu einer anderen Installation'),
                                 (('--archiv', str(self.documents), '--ollama', 'Ollama'), '--ollama braucht'),
                                 (('--archiv', str(inside)), 'ausserhalb der Installation')):
            with self.subTest(options):
                code, output = self.new_installation(*options)
                self.assertEqual((code, message in output), (1, True), output)
        empty = self.folder / 'empty'
        empty.mkdir()
        self.assertEqual(self.location.problem_for_new(self.folder / 'New', empty), '')
        self.location.write(self.root, self.documents)      # a new installation that failed can be repeated
        self.assertEqual(self.location.problem_for_new(self.root, self.documents), '')

    def test_new_installation_over_old_documents_is_refused(self) -> None:
        old = self.folder / 'Old'
        (old / '01_Fertig' / 'Bank').mkdir(parents=True)
        (old / '01_Fertig' / 'Bank' / 'a.pdf').write_bytes(b'x')
        self.assertIn('ein anderes Ziel', self.location.problem_for_new(old, self.documents))

    def test_reset_never_removes_the_only_program(self) -> None:
        (self.root / 'Programm' / 'ki_scan_base.py').write_text("BUILD = 'installed'\n", encoding='utf-8')
        backups = self.root / 'Sicherungen'
        for number, before in enumerate(('neu', 'V4.8.0'), 1):
            backup = backups / f'V480-Installation-{number}'
            backup.mkdir(parents=True)
            (backup / 'manifest.json').write_text(json.dumps(
                {'version_vorher': before, 'build_vorher': '', 'dateien': {}}), encoding='utf-8')
            files = sorted(self.root.rglob('*'))
            with patch.object(self.installer, 'restore') as restore:
                if before == 'neu':
                    with self.assertRaisesRegex(self.installer.InstallError, 'kein Programm'):
                        self.installer._rollback(self.root, print, None)
                    restore.assert_not_called()
                    self.assertEqual(sorted(self.root.rglob('*')), files)
                else:       # after an update: back to the program before it
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.installer._rollback(self.root, print, None)
                    self.assertEqual(restore.call_args.args[1], backup)

    def test_new_installation_uses_existing_models(self) -> None:
        models = self.folder / 'Ollama'
        empty = self.folder / 'empty'
        empty.mkdir()
        archive = ('--archiv', str(empty))
        self.assertIn('KI-Modelle fehlen', self.new_installation(*archive, '--ollama', str(models))[1])
        for model in self.installer.MODELS:
            (models / 'Modelle' / 'manifests' / 'registry.ollama.ai' / 'library' / model).mkdir(parents=True)
        self.assertNotIn('KI-Modelle fehlen', self.new_installation(*archive, '--ollama', str(models))[1])

    def test_inventory_covers_the_archive_folder(self) -> None:
        (self.documents / 'Muster').mkdir()
        pdf = self.documents / 'Muster' / 'a.pdf'
        pdf.write_bytes(b'x')
        before = self.installer.inventar(self.root)
        self.assertIn('(Archivordner)/Muster/a.pdf', before)
        pdf.unlink()
        missing = self.installer.archive_compare(before, self.installer.inventar(self.root))['fehlt']
        self.assertEqual(missing, ['(Archivordner)/Muster/a.pdf'])
        shutil.rmtree(self.documents)
        with self.assertRaises(self.installer.InstallError):
            self.installer.inventar(self.root)

    def test_inventory_of_an_old_version(self) -> None:
        self.file.unlink()
        files = self.installer.inventar(self.root)
        self.assertIn('Programm/ki_scan.py', files)
        self.assertFalse([name for name in files if name.startswith('(Archivordner)')])

    def test_interrupted_write_leaves_no_damaged_file(self) -> None:
        path = self.root / 'Programm' / 'new.json'
        with patch.object(self.installer.os, 'replace', side_effect=OSError), self.assertRaises(OSError):
            self.installer.write_json(path, {'a': 1})
        self.assertFalse(path.exists())
        self.installer.write_json(path, {'a': 1})
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), {'a': 1})

    def test_existing_installation_keeps_its_archive(self) -> None:
        errors = self.installer.preflight(self.root, require_models=False, archive=self.documents)[0]
        self.assertTrue([e for e in errors if 'nur fuer eine neue Installation' in e], errors)

    def test_written_location_is_read_back(self) -> None:
        self.file.unlink()
        self.location.write(self.root, self.documents)
        self.assertEqual((self.location.folder(self.root), self.location.problem(self.root)), (self.documents, ''))
        self.assertEqual([p.name for p in self.file.parent.glob(self.location.FILE + '*')], [self.location.FILE])


class PipelineTest(Base):

    def process(self, case: dict[str, Any]) -> Path:
        reference_run._prepare(self.mods, self.root, case)
        path = self.root / '00_Eingang' / 'a.pdf'
        reference_run.write_pdf(path, case['pages'])
        self.assertTrue(self.scan.process(path, self.root, reference_run.simulated_model(self.mods, case['model'])))
        self.assertFalse((self.root / '01_Fertig').exists())
        [document] = [p for f in (self.documents, self.root / '02_Pruefen') for p in f.rglob('*.pdf')]
        return document

    @property
    def options(self) -> tuple[Any, Any]:
        settings = self.scan.load_settings(self.root)
        return self.scan.runtime_config(self.root, settings), settings

    def test_document_is_filed_corrected_and_corrected_back(self) -> None:
        pdf = self.process(STATEMENT)
        self.assertTrue(pdf.is_relative_to(self.documents), pdf)
        content = pdf.read_bytes()
        document = self.history.document_id(self.scan.read_xmp(pdf))
        path = '01_Fertig/' + pdf.relative_to(self.documents).as_posix()
        self.assertEqual(self.history.trace(self.root, document)[-1]['path'], path)
        self.assertFalse(self.operation.startpruefung(self.root)['befunde'])
        items = self.archive.plan(self.root, [self.archive.rel_of(self.root, pdf)], {'datum': '2026-03-30'},
                                  *self.options)
        [result], correction = self.archive.apply(self.root, items, 'test', 'test')
        changed = Path(result['pfad'])
        self.assertTrue(changed.is_relative_to(self.documents) and changed.name.startswith('2026-03-30_'), changed)
        journal = self.base.CorrectionJournal(self.root)
        self.assertTrue(all(p.startswith('01_Fertig/') for p, _ in journal.preview_undo(correction)['dateien']))
        journal.undo(correction)
        self.assertEqual((changed.exists(), pdf.read_bytes()), (False, content))

    def test_same_file_again_is_a_duplicate(self) -> None:
        pdf = self.process(STATEMENT)
        self.assertEqual(self.process(STATEMENT), pdf)

    def test_review_is_filed_in_the_separate_folder(self) -> None:
        self.assertEqual(self.process(UNDATED).parent.name, '02_Pruefen')
        [item] = self.actions.review_documents(self.root)
        values = {**item['werte'], **item['kategorie'], 'dateiname': '', 'datum': '2026-03-30'}
        filed, _ = self.actions.finalize_review(self.root, item, values, *self.options)
        self.assertTrue(filed.is_relative_to(self.documents), filed)

    def test_reanalysis_and_reconciliation(self) -> None:
        pdf = self.process(STATEMENT)
        config = self.options[0]
        self.reanalysis.index_archive(self.root, full=True)
        self.actions.request_reanalysis(self.root, pdf)
        self.scan.reanalyse_pending(self.root, reference_run.simulated_model(self.mods, STATEMENT['model']))
        [request] = self.actions.requests(self.root)
        self.assertEqual((request['bereich'], request['status']), ('archiv', 'ergebnis_bereit'))
        self.archive.reconcile(self.root, config)
        pdf.unlink()
        self.documents.rename(self.folder / 'moved')
        with self.assertRaises(self.base.StorageUnavailable):
            self.archive.reconcile(self.root, config)
        self.assertTrue(self.operation.startpruefung(self.root)['blockiert'])

    def test_full_backup_contains_the_separate_archive(self) -> None:
        pdf = self.process(STATEMENT)
        with self.assertRaises(self.operation.BetriebError):
            self.operation.vollsicherung(self.root, self.documents / 'backup')
        backup = self.operation.vollsicherung(self.root, self.folder / 'backup')
        copy = backup / '01_Fertig' / pdf.relative_to(self.documents)
        self.assertEqual(copy.read_bytes(), pdf.read_bytes())
        pdf.write_bytes(b'changed after the backup')        # the trial must not read the real archive
        report = self.operation.rueckstellprobe(backup, self.folder / 'trial')
        self.assertTrue(report['ok'], report)
        self.assertEqual(self.location.folder(self.folder / 'trial' / 'KI-Scan'), self.folder / 'trial' / 'Archiv')
        self.assertEqual(report['dokumente_archiv'], 1)
        self.assertEqual([p.name for p in self.documents.rglob('*.pdf')], [pdf.name])

    def test_restored_installation_can_undo_after_the_documents_are_moved_back(self) -> None:
        pdf = self.process(STATEMENT)
        content = pdf.read_bytes()
        items = self.archive.plan(self.root, [self.archive.rel_of(self.root, pdf)], {'datum': '2026-03-30'},
                                  *self.options)
        _, correction = self.archive.apply(self.root, items, 'test', 'test')
        backup = self.operation.vollsicherung(self.root, self.folder / 'backup')
        manifest = json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['archivordner'], str(self.documents))
        shutil.rmtree(self.root)
        shutil.rmtree(self.documents)
        shutil.copytree(backup, self.root)
        self.assertTrue(self.operation.startpruefung(self.root)['blockiert'])
        self.documents.mkdir()
        self.assertIn('noch Dokumente', self.location.problem(self.root))
        self.documents.rmdir()
        (self.root / '01_Fertig').rename(self.documents)
        self.assertFalse(self.operation.startpruefung(self.root)['blockiert'])
        self.base.CorrectionJournal(self.root).undo(correction)
        self.assertEqual(pdf.read_bytes(), content)

    @unittest.skipIf(os.name == 'nt', 'symbolic links need special rights on Windows')
    def test_link_into_the_installation_is_refused(self) -> None:
        link = self.folder / 'link'
        link.symlink_to(self.root / '02_Pruefen', target_is_directory=True)
        self.configure(archive=str(link))
        self.assertIn('ausserhalb', self.location.problem(self.root))


if __name__ == '__main__':
    unittest.main()
