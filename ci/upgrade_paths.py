"""Upgrade a fresh installation to K24 twice and roll it back, checking that nothing belonging to the user is lost.

Usage: python upgrade_paths.py <k14|k22|k23> <full|quick|selftest-failure>
  full              install including the regression tests the installer runs
  quick             install without the installer's regression tests
  selftest-failure  like quick, but first prove that a failing self-test leaves the installation untouched

Environment: KI_SCAN_PAKET = package directory to install, KI_SCAN_ARBEIT = scratch directory.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CI = Path(__file__).resolve().parent
TREE = CI.parent
K14 = TREE / 'k14'
K22 = TREE / 'k22'
K23 = TREE / 'k23'
V473 = TREE / 'v473'
TARGET = Path(os.environ['KI_SCAN_PAKET'])
WORK = Path(os.environ['KI_SCAN_ARBEIT'])
ARCHIVE_FOLDERS = ('01_Fertig', '02_Pruefen', '03_Originale')
USER_FILES = ('kategorien.json', 'kurznamen_v480.json', 'namen_v472.json', 'ergaenzungen_v480.json')
PROGRAM_SUFFIXES = ('.py', '.cmd', '.json')
TARGET_BUILD = 'V480-K24'


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def archive_hashes(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): sha256(path)
            for folder in ARCHIVE_FOLDERS for path in sorted((root / folder).rglob('*.pdf'))}


def program_hashes(program: Path) -> dict:
    return {path.name: sha256(path) for path in program.iterdir()
            if path.is_file() and path.suffix in PROGRAM_SUFFIXES}


def module_hashes(program: Path) -> dict:
    return {path.name: sha256(path) for path in program.glob('*.py')}


def install_step(package: Path, action: str, root: Path, expect_failure: bool = False) -> str:
    result = subprocess.run([sys.executable, '-B', str(CI / 'install_step.py'), str(package), action, str(root)],
                            capture_output=True, text=True, timeout=1500, check=False)
    if (result.returncode != 0) != expect_failure:
        print(result.stdout[-3000:], result.stderr[-4000:])
        raise SystemExit(f'Step failed: {action}')
    return result.stdout + result.stderr


def module(program: Path, name: str) -> str:
    """The name of a program module in this folder: with the version suffix up to K23, without it from K24 on."""
    return name if (program / f'{name}.py').exists() else f'{name}_v480'


def run_python(program: Path, code: str) -> str:
    """Run code in a fresh interpreter that imports from the given program directory."""
    prelude = f'import sys; sys.path.insert(0, {str(program)!r})\nimport json\nfrom pathlib import Path\n'
    result = subprocess.run([sys.executable, '-B', '-c', prelude + code], capture_output=True, text=True, timeout=600,
                            check=False)
    assert result.returncode == 0, result.stderr[-3000:]
    return result.stdout


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def add_documents(root: Path, documents: list) -> None:
    # K14 cannot write archive metadata itself, so the K22 modules create the documents.
    run_python(K22, f'sys.path.insert(0, {str(CI)!r})\nfrom make_pdf import Document, make_pdf\n'
               f'for fields in {documents!r}:\n    make_pdf(Path({str(root)!r}), Document(*fields))\n')


def v473_modules() -> list[str]:
    base_files = json.loads(run_python(K14, 'import Install_KI_Scan_V480 as i\nprint(json.dumps(i.BASE_FILES))'))
    return [*base_files, 'ki_scan_control_v473.py', 'ki_scan_diagnose_v4732.py']


def create_k14_installation(root: Path) -> None:
    """A K14 installation with user data: archive, own category route and aliases, settings, learned entries."""
    program = root / 'Programm'
    program.mkdir(parents=True)
    for name in v473_modules():
        shutil.copy2(V473 / name, program / name)
    shutil.copy2(K14 / 'kategorien.json', program / 'kategorien.json')
    (program / 'ki_scan_v473_einstellungen.json').write_text(
        json.dumps({'modell_strategie': '9b_dann_27b', 'cpu_threads': 6}))
    (program / 'namen_v472.json').write_text(json.dumps({'format': 'ki-scan-namen-v471-1', 'absender': {}}))
    for model in ('qwen3.5/9b', 'qwen3.5/27b'):
        (root / 'Ollama/Modelle/manifests/registry.ollama.ai/library' / model).mkdir(parents=True)
    for folder in ('00_Eingang', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp'):
        (root / folder).mkdir()
    install_step(K14, 'install', root)

    config = read_json(program / 'kategorien.json')
    config['routes']['eigene_route'] = {'path': ['Verein', '{entity}'], 'description': 'Eigene Kategorie',
                                        'entity': 'provider'}
    config['shared_auto_aliases'].update({'Korvi 7X': 'Korvi-7X', 'Korvi 4KT': 'Korvi-4KT',
                                          'Korvi 4KT Launch Edition': 'Korvi-4KT'})
    (program / 'kategorien.json').write_text(json.dumps(config, ensure_ascii=False, indent=1), encoding='utf-8')
    add_documents(root, [
        ('Finanzen/Steuern/Stadt-Ruebendorf/2026-03-01_Stadt-Ruebendorf_Steuerrechnung-2025.pdf', 'Stadt Ruebendorf',
         'Steuerrechnung', 'Steuerrechnung 2025', '2026-03-01', 'steuer', 'Stadt-Ruebendorf', 'p1'),
        ('Arbeit/Lohn/Muster-AG/2026-02-25_Muster_Lohnabrechnung-Februar.pdf', 'Muster AG', 'Lohnabrechnung',
         'Lohnabrechnung Februar BVG', '2026-02-25', 'arbeit_lohn', 'Muster-AG', 'p2')])
    (root / '03_Originale/scan-1.pdf').write_bytes(b'%PDF-1.4 original')

    settings = read_json(program / 'ki_scan_v480_einstellungen.json')
    settings.update(ocr_modelle='best', betreff_ziellaenge=70)
    (program / 'ki_scan_v480_einstellungen.json').write_text(json.dumps(settings))
    (program / 'kategorie_lernen_v480.json').write_text(json.dumps({'version': 1, 'eintraege': {
        'muster ag | lohnabrechnung': {'aussteller': 'Muster AG', 'dokumentart': 'Lohnabrechnung', 'korrigiert': False,
                                       'routen': {'arbeit_lohn|': {'automatisch': 2, 'manuell': 1,
                                                                   'zuletzt': ''}}}}}))
    short_names = read_json(program / 'kurznamen_v480.json')
    short_names['eintraege']['Kantonales Steueramt Zuerich'] = 'Steueramt-ZH'
    (program / 'kurznamen_v480.json').write_text(json.dumps(short_names))
    # K20: a foreign, badly formed batch path must survive and must not break anything.
    (program / 'Stapel').mkdir(exist_ok=True)
    (program / 'Stapel' / '20260101-000000-abc.json').write_text(json.dumps({
        'token': '20260101-000000-abc', 'status': 'abgeschlossen', 'original': 'H:\\KI-Scan\\03_Originale\\x.pdf',
        'eingang': '', 'teile': {}}))


def upgrade_to_k22(root: Path) -> None:
    """Move the installation to K22 and add data that only exists from K16 on."""
    install_step(K22, 'install', root)
    run_python(root / 'Programm', f"""
import ki_scan_base_v480 as base, ki_scan_learning_v480 as learning, ki_scan_db_v480 as database
import ki_scan_archive_v480 as archive
root = Path({str(root)!r})
database.startup(root)
with base.CorrectionJournal(root).transaction('test', 'K21-Regel') as transaction:
    learning.create_rule(transaction, root, learning.SPECIFIC, 'Beispiel AG', 'Police', 'vers_hausrat')
archive.ArchiveIndex(root).refresh()
base.atomic_json(root / 'Programm' / base.SUPPLEMENT_FILE,
                 {{'eintraege': {{}}, 'bewusst_unbekannt': {{'p2.pdf': '2026-12-01'}}}})
""")


def learned_rules(root: Path) -> str:
    return run_python(root / 'Programm', f"import {module(root / 'Programm', 'ki_scan_db')} as database\n"
                      f"print(json.dumps(database.learning_data(Path({str(root)!r}))['regeln'], sort_keys=True))")


def prove_failing_selftest_changes_nothing(root: Path, archive_before: dict) -> None:
    program = root / 'Programm'
    broken = root.parent / 'package-with-failing-test'
    shutil.copytree(TARGET, broken)
    selftest = broken / 'Selbsttest_KI_Scan.py'
    source = selftest.read_text(encoding='utf-8')
    marker = 'def k22_tests(base):'
    assert source.count(marker) == 1
    selftest.write_text(source.replace(
        marker, marker + '\n    assert False, "deliberate test failure"\n\ndef _unused(base):'), encoding='utf-8')
    before = program_hashes(program)
    output = install_step(broken, 'install_full', root, expect_failure=True)
    assert 'deliberate test failure' in output, output[-3000:]
    after = program_hashes(program)
    changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
    assert not changed, ('changed after a failing self-test', changed)
    assert archive_hashes(root) == archive_before
    for leftover in ('installation.lock', 'installation.state.json', '.staging-v480'):
        assert not (program / leftover).exists(), ('leftover', leftover)
    print('OK: failing self-test aborted the installation without changing it')


def target_modules() -> set[str]:
    names = json.loads(run_python(TARGET, 'import Install_KI_Scan as i\nprint(json.dumps(i.NEW_FILES + i.BASE_FILES))'))
    return {name for name in names if name.endswith('.py')}


def prove_interrupted_update_is_undone(root: Path, archive_before: dict) -> None:
    """The process ends without any clean-up while files are replaced, while old names are removed, and later."""
    before = program_hashes(root / 'Programm')
    for phase in ('umschaltung', 'entfernen', 'migration'):
        os.environ['KI_SCAN_INSTALL_FEHLER'] = phase + ':exit'
        install_step(TARGET, 'install', root, expect_failure=True)
        del os.environ['KI_SCAN_INSTALL_FEHLER']
        assert program_hashes(root / 'Programm') != before, ('the update was not interrupted', phase)
        install_step(TARGET, 'rollback_latest', root)
        assert program_hashes(root / 'Programm') == before, ('changed after an interrupted update', phase)
        assert archive_hashes(root) == archive_before, phase
    print('OK: update interrupted in three phases and undone completely')


class Upgrade:
    """One installation of an earlier build that is upgraded to the target package."""

    def __init__(self, version: str):
        # Long folder name with spaces: start files must be written per installation.
        self.version = version
        self.root = WORK / (version + ' installation with a longer folder name ' + 'x' * 60) / 'KI-Scan-Test'
        self.program = self.root / 'Programm'
        self.previous_build = 'V480-' + version.upper()
        shutil.rmtree(self.root.parent, ignore_errors=True)
        create_k14_installation(self.root)
        if version in ('k22', 'k23'):
            upgrade_to_k22(self.root)
        if version == 'k23':
            install_step(K23, 'install', self.root)
        assert self.previous_build in self.installed_build()
        self.modules_before = module_hashes(self.program)
        self.archive_before = archive_hashes(self.root)
        self.user_files = {name: sha256(self.program / name) for name in USER_FILES if (self.program / name).exists()}
        self.settings_before = read_json(self.program / 'ki_scan_v480_einstellungen.json')
        self.rules_before = learned_rules(self.root) if version != 'k14' else ''

    def plan(self) -> dict:
        return json.loads(install_step(TARGET, 'plan', self.root).strip().splitlines()[-1])

    def installed_build(self) -> str:
        return (self.program / (module(self.program, 'ki_scan_base') + '.py')).read_text()

    def check_user_data(self, label: str) -> None:
        assert archive_hashes(self.root) == self.archive_before, f'{label}: archive changed'
        for name, digest in self.user_files.items():
            assert sha256(self.program / name) == digest, (label, name)
        now = read_json(self.program / 'ki_scan_v480_einstellungen.json')
        assert all(now.get(key) == value for key, value in self.settings_before.items()), (label, now)
        if self.version != 'k14':
            assert learned_rules(self.root) == self.rules_before, label
        start_files = [path for path in self.program.glob('KI-Scan-V480-*.cmd') if 'starten' in path.name]
        assert start_files, label
        for path in start_files:
            text = path.read_text(encoding='utf-8', errors='replace')
            assert str(self.program) in text or str(self.program).replace('/', '\\') in text, (label, path.name)

    def install_twice(self, mode: str) -> None:
        plan = self.plan()
        print(self.version, 'preview: files', len(plan['dateien']), 'migrations', plan['migrationen_offen'])
        assert 'ki_scan_base.py' in plan['dateien'] and 'ki_scan_base_v480.py' in plan['entfernt'], plan
        if mode == 'selftest-failure':
            prove_failing_selftest_changes_nothing(self.root, self.archive_before)
        prove_interrupted_update_is_undone(self.root, self.archive_before)
        output = install_step(TARGET, 'install_full' if mode == 'full' else 'install', self.root)
        assert 'Installation abgeschlossen' in output, output[-3000:]
        assert TARGET_BUILD in self.installed_build()
        self.check_user_data('first installation')
        # Only the files of the new package: no module is left under its old name.
        assert set(module_hashes(self.program)) == target_modules()
        assert self.plan() == {'dateien': [], 'entfernt': [], 'migrationen_offen': []}
        output = install_step(TARGET, 'install', self.root)
        assert 'Installation abgeschlossen' in output and 'M480-' not in output, output[-2000:]
        self.check_user_data('repeated installation')

    def verify_backup(self) -> None:
        check = json.loads(run_python(self.program, 'import ki_scan_betrieb as operations\n'
                                      f'print(json.dumps(operations.startpruefung(Path({str(self.root)!r}))))'))
        assert not check['blockiert'], check
        backups = self.root.parent / 'backup'
        run_installer('--vollsicherung', str(backups), '--ziel', str(self.root))
        output = run_installer('--sicherung-pruefen', str(next(backups.iterdir())), '--ziel', str(self.root))
        assert 'bestanden' in output, output[-2000:]

    def roll_back_and_update_again(self) -> None:
        """A document filed after the update must survive the rollback of the program."""
        add_documents(self.root, [('Finanzen/Steuern/Stadt-Ruebendorf/2026-12-22_Stadt-Ruebendorf_Nach-Update.pdf',
                                   'Stadt Ruebendorf', 'Schreiben', 'Nach Update', '2026-12-22', 'steuer',
                                   'Stadt-Ruebendorf', 'p9')])
        archive_with_new_document = archive_hashes(self.root)
        profile = self.program / 'namensprofile_v480.json'
        profile.write_text('{"lohnabrechnung": true}')  # switched on after the update
        install_step(TARGET, 'rollback_latest', self.root)
        assert self.previous_build in self.installed_build()
        assert archive_hashes(self.root) == archive_with_new_document
        for name, digest in self.user_files.items():
            assert sha256(self.program / name) == digest, ('rollback', name)
        assert module_hashes(self.program) == self.modules_before, 'rollback: program modules differ'
        assert not profile.exists()
        assert list(self.root.parent.rglob(profile.name)), 'naming profile was not preserved'
        code = f'print(json.dumps(base.load_settings(Path({str(self.root)!r})), default=str))'
        base_module = module(self.program, 'ki_scan_base')
        settings = json.loads(run_python(self.program, f'import {base_module} as base\n' + code))
        assert settings['ocr_modelle'] == 'best'
        install_step(TARGET, 'install', self.root)
        assert TARGET_BUILD in self.installed_build()
        assert archive_hashes(self.root) == archive_with_new_document

    def roll_back_to_v473(self) -> None:
        """The first backup is from the K14 installer, which did not back up every file of V4.7.3."""
        archive_before = archive_hashes(self.root)
        install_step(TARGET, 'rollback_before_v48', self.root)
        assert module_hashes(self.program) == {name: sha256(V473 / name) for name in v473_modules()}
        assert archive_hashes(self.root) == archive_before


def run_installer(*arguments: str) -> str:
    result = subprocess.run([sys.executable, '-B', str(TARGET / 'Install_KI_Scan.py'), *arguments],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    return result.stdout


def main(version: str, mode: str) -> None:
    upgrade = Upgrade(version)
    upgrade.install_twice(mode)
    upgrade.verify_backup()
    upgrade.roll_back_and_update_again()
    upgrade.roll_back_to_v473()
    print(f'{version} OK: installed twice, user data and archive unchanged, backup verified, '
          f'rollback to {upgrade.previous_build} keeps new documents, updated again, rollback to V4.7.3 complete')


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main(sys.argv[1], sys.argv[2])
