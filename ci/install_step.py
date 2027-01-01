"""Run one installer action of a given package against an installation, without the regression tests of the installer.

Usage: python install_step.py <package-directory> <install|rollback> <installation>
                              [--archiv <folder> --ollama <folder>]   (new installation)
"""
import importlib.util
import sys
from pathlib import Path


def load_installer(package: Path):
    sys.path.insert(0, str(package))
    spec = importlib.util.spec_from_file_location('installer', package / 'Install_KI_Scan.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def log(message) -> None:
    print(message, flush=True)


def main(package: Path, action: str, installation: Path, archive: Path | None = None,
         ollama: Path | None = None) -> None:
    installer = load_installer(package)
    if action == 'install':
        installer.install(installation, log, run_selftests=False, archive=archive, ollama=ollama)
    elif action == 'rollback':
        installer.rollback(installation, log)
    else:
        raise SystemExit(f'Unknown action: {action}')


if __name__ == '__main__':
    options = dict(zip(sys.argv[4::2], sys.argv[5::2], strict=True))
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]),
         *(Path(options[name]) if name in options else None for name in ('--archiv', '--ollama')))
