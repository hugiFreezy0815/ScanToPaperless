"""Upgrade a fresh installation to K23 twice and roll it back, checking that nothing belonging to the user is lost.

Usage: python upgrade_paths.py <k14|k22> <full|quick|selftest-failure>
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
V473 = TREE / 'v473'
TARGET = Path(os.environ['KI_SCAN_PAKET'])
WORK = Path(os.environ['KI_SCAN_ARBEIT'])
ARCHIVE_FOLDERS = ('01_Fertig', '02_Pruefen', '03_Originale')
USER_FILES = ('kategorien.json', 'kurznamen_v480.json', 'namen_v472.json', 'ergaenzungen_v480.json')
PROGRAM_SUFFIXES = ('.py', '.cmd', '.json')
TARGET_BUILD = 'V480-K23'


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def archive_hashes(root: Path) -> dict:
    return {path.relative_to(root).as_posix(): sha256(path)
            for folder in ARCHIVE_FOLDERS for path in sorted((root / folder).rglob('*.pdf'))}


def program_hashes(program: Path) -> dict:
    return {path.name: sha256(path) for path in program.iterdir()
            if path.is_file() and path.suffix in PROGRAM_SUFFIXES}


def install_step(package: Path, action: str, root: Path, expect_failure: bool = False) -> str:
    result = subprocess.run([sys.executable, '-B', str(CI / 'install_step.py'), str(package), action, str(root)],
                            capture_output=True, text=True, timeout=1500)
    if (result.returncode != 0) != expect_failure:
        print(result.stdout[-3000:], result.stderr[-4000:])
        raise SystemExit(f'Step failed: {action}')
    return result.stdout + result.stderr


def run_python(program: Path, code: str) -> str:
    """Run code in a fresh interpreter that imports from the given program directory."""
    prelude = f'import sys; sys.path.insert(0, {str(program)!r})\nimport json\nfrom pathlib import Path\n'
    result = subprocess.run([sys.executable, '-B', '-c', prelude + code], capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stderr[-3000:]
    return result.stdout


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def add_documents(root: Path, documents: list) -> None:
    # K14 cannot write archive metadata itself, so the K22 modules create the documents.
    run_python(K22, f'sys.path.insert(0, {str(CI)!r})\nfrom make_pdf import make_pdf\n'
               f'for document in {documents!r}:\n    make_pdf(Path({str(root)!r}), *document)\n')


def create_k14_installation(root: Path) -> None:
    """A K14 installation with user data: archive, own category route and aliases, settings, learned entries."""
    program = root / 'Programm'
    program.mkdir(parents=True)
    base_files = json.loads(run_python(K14, 'import Install_KI_Scan_V480 as i\nprint(json.dumps(i.BASE_FILES))'))
    for name in base_files + ['ki_scan_control_v473.py', 'ki_scan_diagnose_v4732.py']:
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
    return run_python(root / 'Programm', 'import ki_scan_db_v480 as database\n'
                      f"print(json.dumps(database.learning_data(Path({str(root)!r}))['regeln'], sort_keys=True))")


def prove_failing_selftest_changes_nothing(root: Path, archive_before: dict) -> None:
    program = root / 'Programm'
    broken = root.parent / 'package-with-failing-test'
    shutil.copytree(TARGET, broken)
    selftest = broken / 'Selbsttest_KI_Scan_V480.py'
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


def main(version: str, mode: str) -> None:
    # Long folder name with spaces: start files must be written per installation.
    root = WORK / (version + ' installation with a longer folder name ' + 'x' * 60) / 'KI-Scan-Test'
    shutil.rmtree(root.parent, ignore_errors=True)
    program = root / 'Programm'
    create_k14_installation(root)
    if version == 'k22':
        upgrade_to_k22(root)
    previous_build = 'V480-' + version.upper()
    assert previous_build in (program / 'ki_scan_base_v480.py').read_text()

    archive_before = archive_hashes(root)
    user_files = {name: sha256(program / name) for name in USER_FILES if (program / name).exists()}
    settings_before = read_json(program / 'ki_scan_v480_einstellungen.json')
    rules_before = learned_rules(root) if version == 'k22' else ''

    plan = json.loads(install_step(TARGET, 'plan', root).strip().splitlines()[-1])
    print(version, 'preview: files', len(plan['dateien']), 'migrations', plan['migrationen_offen'])
    assert 'Selbsttest_K23_V480.py' in plan['dateien'] and 'archive_v4.py' not in plan['dateien'], plan
    if mode == 'selftest-failure':
        prove_failing_selftest_changes_nothing(root, archive_before)

    output = install_step(TARGET, 'install_full' if mode == 'full' else 'install', root)
    assert 'Installation abgeschlossen' in output, output[-3000:]
    assert TARGET_BUILD in (program / 'ki_scan_base_v480.py').read_text()

    def check_user_data(label: str) -> None:
        assert archive_hashes(root) == archive_before, f'{label}: archive changed'
        for name, digest in user_files.items():
            assert sha256(program / name) == digest, (label, name)
        now = read_json(program / 'ki_scan_v480_einstellungen.json')
        assert all(now.get(key) == value for key, value in settings_before.items()), (label, settings_before, now)
        if version == 'k22':
            assert learned_rules(root) == rules_before, label
        start_files = [path for path in program.glob('KI-Scan-V480-*.cmd') if 'starten' in path.name]
        assert start_files, label
        for path in start_files:
            text = path.read_text(encoding='utf-8', errors='replace')
            assert str(program) in text or str(program).replace('/', '\\') in text, (label, path.name)

    check_user_data('first installation')
    plan = json.loads(install_step(TARGET, 'plan', root).strip().splitlines()[-1])
    assert plan == {'dateien': [], 'migrationen_offen': []}, plan
    output = install_step(TARGET, 'install', root)
    assert 'Installation abgeschlossen' in output and 'M480-' not in output, output[-2000:]
    check_user_data('repeated installation')

    check = json.loads(run_python(program, 'import ki_scan_betrieb_v480 as operations\n'
                                  f'print(json.dumps(operations.startpruefung(Path({str(root)!r}))))'))
    assert not check['blockiert'], check
    installer = str(TARGET / 'Install_KI_Scan_V480.py')
    backups = root.parent / 'backup'
    result = subprocess.run([sys.executable, '-B', installer, '--vollsicherung', str(backups), '--ziel', str(root)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    result = subprocess.run([sys.executable, '-B', installer, '--sicherung-pruefen', str(next(backups.iterdir())),
                             '--ziel', str(root)], capture_output=True, text=True)
    assert result.returncode == 0 and 'bestanden' in result.stdout, result.stdout[-2000:]

    # A document filed after the update must survive the rollback of the program.
    add_documents(root, [('Finanzen/Steuern/Stadt-Ruebendorf/2026-12-22_Stadt-Ruebendorf_Nach-Update.pdf',
                          'Stadt Ruebendorf', 'Schreiben', 'Nach Update', '2026-12-22', 'steuer', 'Stadt-Ruebendorf',
                          'p9')])
    archive_with_new_document = archive_hashes(root)
    (program / 'namensprofile_v480.json').write_text('{"lohnabrechnung": true}')  # K23: switched on under K23
    install_step(TARGET, 'rollback_latest', root)
    assert previous_build in (program / 'ki_scan_base_v480.py').read_text()
    assert archive_hashes(root) == archive_with_new_document
    for name, digest in user_files.items():
        assert sha256(program / name) == digest, ('rollback', name)
    assert not (program / 'Selbsttest_K23_V480.py').exists()
    assert not (program / 'namensprofile_v480.json').exists()
    assert list(root.parent.rglob('namensprofile_v480.json')), 'naming profile was not preserved'
    settings = json.loads(run_python(program, 'import ki_scan_base_v480 as base\n'
                                     f'print(json.dumps(base.load_settings(Path({str(root)!r})), default=str))'))
    assert settings['ocr_modelle'] == 'best'

    install_step(TARGET, 'install', root)
    assert TARGET_BUILD in (program / 'ki_scan_base_v480.py').read_text()
    assert archive_hashes(root) == archive_with_new_document
    print(f'{version} OK: installed twice, user data and archive unchanged, backup verified, '
          f'rollback to {previous_build} keeps new documents, updated again')


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main(sys.argv[1], sys.argv[2])
