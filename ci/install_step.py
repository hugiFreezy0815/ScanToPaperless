"""Run one installer action of a given package against an installation directory.

Usage: python install_step.py <package-directory> <install|install_full|plan|rollback_latest> <installation>
                              [--archiv <folder> --ollama <folder>]   (new installation)
"""
import importlib.util
import json
import sys
from pathlib import Path


def load_installer(package: Path):
    sys.path.insert(0, str(package))
    # Packages up to K23 have version suffixes in their file names.
    path = package / 'Install_KI_Scan.py'
    spec = importlib.util.spec_from_file_location(
        'installer', path if path.exists() else package / 'Install_KI_Scan_V480.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log(message) -> None:
    print(message, flush=True)


def main(package: Path, action: str, installation: Path, archive: Path | None = None,
         ollama: Path | None = None) -> None:
    installer = load_installer(package)
    if action in ('install', 'install_full'):
        folders = {'archive': archive, 'ollama': ollama} if archive else {}     # unknown to older packages
        installer.install(installation, log, run_selftests=action == 'install_full', **folders)
    elif action == 'plan':
        plan = installer.plan(installation)
        log(json.dumps({'dateien': [name for name, _ in plan['dateien']], 'entfernt': plan.get('entfernt', []),
                        'migrationen_offen': plan['migrationen_offen']}))
    elif action == 'rollback_latest':
        installer.rollback(installation, log, latest=True)
    elif action == 'rollback_before_v48':
        installer.rollback(installation, log)
    else:
        raise SystemExit(f'Unknown action: {action}')


if __name__ == '__main__':
    options = dict(zip(sys.argv[4::2], sys.argv[5::2], strict=True))
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]),
         *(Path(options[name]) if name in options else None for name in ('--archiv', '--ollama')))
