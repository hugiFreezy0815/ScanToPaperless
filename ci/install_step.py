"""Run one installer action of a given package against an installation directory.

Usage: python install_step.py <package-directory> <install|install_full|plan|rollback_latest> <installation>
"""
import importlib.util
import json
import sys
from pathlib import Path


def load_installer(package: Path):
    sys.path.insert(0, str(package))
    spec = importlib.util.spec_from_file_location('installer', package / 'Install_KI_Scan_V480.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log(message) -> None:
    print(message, flush=True)


def main(package: Path, action: str, installation: Path) -> None:
    installer = load_installer(package)
    if action in ('install', 'install_full'):
        installer.install(installation, log, run_selftests=action == 'install_full')
    elif action == 'plan':
        plan = installer.plan(installation)
        log(json.dumps({'dateien': [name for name, _ in plan['dateien']],
                        'migrationen_offen': plan['migrationen_offen']}))
    elif action == 'rollback_latest':
        installer.rollback(installation, log, latest=True)
    else:
        raise SystemExit(f'Unknown action: {action}')


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
