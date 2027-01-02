"""Set up a new installation from a package, file documents with it, update it and roll it back (D-06, D-14).

Usage: python new_installation.py <package-directory> <work-directory> <full|quick>
  full   install with the regression tests that the installer runs
  quick  without them

The documents are synthetic, the answers of the language model are simulated. Everything else is real: the installer,
the installed program files, the text recognition and the published files.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import test_installations as installations

CI = Path(__file__).resolve().parent
PHASES = ('umschaltung', 'migration')
SENDER = 'Musterkasse Beispielstadt'
FAULT = 'KI_SCAN_INSTALL_FEHLER'


class NewInstallation:

    def __init__(self, package: Path, work: Path):
        folder = work / 'new installation'      # with a space, for the start files
        shutil.rmtree(folder, ignore_errors=True)
        self.package = package
        self.root = folder / 'ScanToPaperless'
        self.program = self.root / 'Programm'
        self.archive = folder / 'DigitalDocuments'
        self.models = folder / 'Ollama'
        self.archive.mkdir(parents=True)
        installations.create_models(self.models)

    def installer(self, action: str, *options: str, root: Path | None = None, code: int = 0) -> str:
        """The command that a user enters."""
        arguments = [str(self.package / 'Install_KI_Scan.py'), action, *options, '--ziel', str(root or self.root)]
        return self._run(arguments, '', code)

    def step(self, action: str, *options: str, fault: str = '', code: int = 0) -> str:
        """The same installer without its regression tests."""
        arguments = [str(CI / 'install_step.py'), str(self.package), action, str(self.root), *options]
        return self._run(arguments, fault, code)

    @staticmethod
    def _run(arguments: list[str], fault: str, code: int) -> str:
        environment = {k: v for k, v in os.environ.items() if k not in ('KI_SCAN_ROOT', FAULT)}
        environment['PYTHONUTF8'] = '1'
        if fault:
            environment[FAULT] = fault
        result = subprocess.run([sys.executable, '-B', *arguments], env=environment, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=1800, check=False)
        output = result.stdout + result.stderr
        assert result.returncode == code, (arguments[1:], result.returncode, output[-4000:])
        return output

    @property
    def folders(self) -> tuple[str, ...]:
        return '--archiv', str(self.archive), '--ollama', str(self.models)

    def documents(self) -> dict[str, str]:
        return {path.relative_to(self.root.parent).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for folder in (self.archive, self.root / '02_Pruefen', self.root / '03_Originale')
                for path in folder.rglob('*.pdf')}

    def program_files(self) -> dict[str, str]:
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in self.program.iterdir()
                if path.suffix in ('.py', '.cmd', '.json')}

    def process(self, action: str, month: str) -> str:
        return self._run([str(CI / 'process_document.py'), str(self.root), action, month], '', 0)

    def check(self) -> None:
        """The setting and the start files are right, and the program may start."""
        location = json.loads((self.program / 'archive_location.json').read_text(encoding='utf-8'))
        assert location == {'version': 1, 'installation': str(self.root), 'archive': str(self.archive)}, location
        assert not (self.root / '01_Fertig').exists()
        settings = json.loads((self.program / 'ki_scan_v480_einstellungen.json').read_text(encoding='utf-8'))
        assert settings['ollama_ordner'] == str(self.models), settings
        assert json.loads((self.program / 'document_types.json').read_text(encoding='utf-8'))['enabled']
        start = (self.program / 'KI-Scan-V480-starten.cmd').read_text(encoding='utf-8')
        assert str(self.program) in start, start
        for lock in ('installation.lock', 'installation.state.json', '.staging-v480', 'processing.pending.json'):
            assert not (self.program / lock).exists(), lock
        self.process('start-check', '-')
        self.check_access(self.root, self.archive)

    def check_access(self, *folders: Path) -> None:
        """Other users of the computer cannot open these folders."""
        other_users = ('import sys; sys.path.insert(0, sys.argv[1]); import folder_access; '
                       'sys.exit(any(map(folder_access.is_open, sys.argv[2:])))')
        self._run(['-c', other_users, str(self.program), *map(str, folders)], '', 0)

    def build(self) -> str:
        return installations.installed_build(self.root)


def old_version_is_not_touched(new: NewInstallation) -> None:
    root = new.root.parent / 'KI-Scan'
    installations.create_old_version(root)
    before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
    installer = str(new.package / 'Install_KI_Scan.py')
    backup = ('--vollsicherung', str(root.with_name('old backup')))
    for action in (('--installieren',), ('--zuruecksetzen',), ('--startdateien',), backup):
        output = new._run([installer, *action, '--ziel', str(root)], '', 1)
        assert 'aeltere Version' in output, output
    left = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
    assert left == before, set(left) ^ set(before)
    print('OK: an old version is refused and stays unchanged')


def refused_without_archive(new: NewInstallation) -> None:
    output = new.installer('--installieren', code=1)
    assert '--archiv' in output, output
    output = new.installer('--installieren', '--archiv', str(new.archive / 'missing'), *new.folders[2:], code=1)
    assert 'nicht erreichbar' in output, output
    assert not new.root.exists()
    print('OK: refused without a usable archive folder, nothing created')


def install(new: NewInstallation, mode: str) -> None:
    new.step('install', *new.folders, fault='umschaltung:exit', code=9)
    new.installer('--zuruecksetzen')
    output = new.installer('--installieren', *new.folders) if mode == 'full' else new.step('install', *new.folders)
    assert 'Installation abgeschlossen' in output, output[-3000:]
    new.check()
    print('OK: installed, also after an interrupted first attempt')


def file_documents(new: NewInstallation) -> None:
    new.process('review', 'Maerz')      # the first document of an unknown sender
    assert not list(new.archive.rglob('*.pdf'))
    new.process('confirm', 'Maerz')
    new.process('filed', 'April')
    names = sorted(path.relative_to(new.archive).as_posix() for path in new.archive.rglob('*.pdf'))
    expected = [f'{SENDER}/{date}_{SENDER.replace(" ", "-")}_Kontoauszug-Girokonto-{month}-2026.pdf'
                for date, month in (('2026-03-31', 'Maerz'), ('2026-04-30', 'April'))]
    assert names == expected, names
    print('OK: first document confirmed, the next one of the same sender filed automatically')


def failing_self_test_changes_nothing(new: NewInstallation) -> None:
    broken = new.root.parent / 'package with a failing test'
    shutil.copytree(new.package, broken)
    test = broken / 'Selbsttest_Diagnose.py'
    test.write_text('raise SystemExit("deliberate test failure")\n', encoding='utf-8')
    (broken / 'Selbsttest_KI_Scan.py').write_text('print("skipped")\n', encoding='utf-8')
    before = new.program_files()
    output = new._run([str(broken / 'Install_KI_Scan.py'), '--installieren', '--ziel', str(new.root)], '', 1)
    assert 'deliberate test failure' in output, output[-3000:]
    assert new.program_files() == before
    new.check()
    print('OK: failing self-test aborted the update without changing it')


def protected(new: NewInstallation) -> None:
    """The only program cannot be removed by a reset, and its archive cannot be used by another installation."""
    files, documents = new.program_files(), new.documents()
    output = new.installer('--zuruecksetzen', code=6)
    assert 'kein Programm' in output, output
    second = new.root.with_name('Second')
    output = new.installer('--installieren', *new.folders, root=second, code=1)
    assert 'gehoert zu einer anderen Installation' in output, output
    assert not second.exists()
    assert (new.program_files(), new.documents()) == (files, documents)
    print('OK: reset to no program and second installation with the same archive refused, nothing changed')


def update_and_roll_back(new: NewInstallation) -> None:
    build = new.build()
    installations.pretend_older_build(new.root)
    failing_self_test_changes_nothing(new)
    files, documents = new.program_files(), new.documents()
    for phase in PHASES:
        new.step('install', fault=phase + ':exit', code=9)
        assert new.program_files() != files, phase
        new.step('rollback')
        assert new.program_files() == files, phase
    new.step('install')
    assert new.build() == build
    assert not (new.program / installations.DROPPED_FILE).exists()
    new.check()
    assert new.documents() == documents
    new.process('filed', 'Mai')
    documents = new.documents()
    new.step('rollback')
    assert new.build() == installations.OLD_BUILD
    assert (new.program / installations.DROPPED_FILE).exists(), 'the rollback did not bring the dropped file back'
    assert new.documents() == documents, 'the rollback of the program changed documents'
    new.step('install')
    new.check()
    assert new.documents() == documents
    print('OK: update interrupted in two phases and undone, updated, rolled back, updated again; all documents kept')


def back_up(new: NewInstallation) -> None:
    target = new.root.parent / 'backup'
    new.installer('--vollsicherung', str(target))
    [backup] = target.iterdir()
    new.check_access(backup)
    output = new.installer('--sicherung-pruefen', str(backup))
    assert 'Rueckstellprobe bestanden' in output, output[-2000:]
    print('OK: full backup with the separate archive verified')


def main(package: str, work: str, mode: str) -> None:
    new = NewInstallation(Path(package).resolve(), Path(work).resolve())
    old_version_is_not_touched(new)
    refused_without_archive(new)
    install(new, mode)
    file_documents(new)
    protected(new)
    update_and_roll_back(new)
    back_up(new)


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main(*sys.argv[1:])
