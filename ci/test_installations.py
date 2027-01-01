"""Prepare installations for the tests of the installer and of the control script.

Usage: python test_installations.py <old|older-build> <installation>
  old          create a folder that looks like an installation of an old version (up to K23), with documents and models
  older-build  make an installed V5 look like an older V5 build
"""
import re
import sys
from pathlib import Path

MODELS = ('qwen3.5/9b', 'qwen3.5/27b')
OLD_BUILD = 'V480-K24-20200101'
DROPPED_FILE = 'Test_K18_T_Ordnervorschau.py'    # one of REMOVED_FILES in the installer
OLD_FILES = {
    'Programm/ki_scan_v480.py': "print('old program')\n",
    'Programm/ki_scan_base_v480.py': "BUILD = 'V480-K14-20261220'\n",
    'Programm/kategorien.json': '{}\n',
    '01_Fertig/Finanzen/Bank/2026-03-31_Bank_Kontoauszug.pdf': 'old document 1\n',
    '03_Originale/scan-1.pdf': 'old document 2\n',
}


def create_models(ollama: Path) -> None:
    for model in MODELS:
        (ollama / 'Modelle/manifests/registry.ollama.ai/library' / model).mkdir(parents=True)


def create_old_version(root: Path) -> None:
    """Old versions are neither updated nor changed (D-14), so files with the right names are enough."""
    for name, text in OLD_FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    create_models(root / 'Ollama')


def installed_build(root: Path) -> str:
    text = (root / 'Programm' / 'ki_scan_base.py').read_text(encoding='utf-8')
    return re.search(r"^BUILD = '([^']+)'", text, re.MULTILINE)[1]


def pretend_older_build(root: Path) -> None:
    """Installations of V5 are updated from an older V5 build. There is none yet, so change the installed one."""
    base = root / 'Programm' / 'ki_scan_base.py'
    text = base.read_text(encoding='utf-8')
    base.write_text(text.replace(f"BUILD = '{installed_build(root)}'", f"BUILD = '{OLD_BUILD}'"), encoding='utf-8')
    (root / 'Programm' / 'set_aside.py').write_text('# older version\n', encoding='utf-8')
    (root / 'Programm' / DROPPED_FILE).write_text('# no longer shipped\n', encoding='utf-8')
    assert installed_build(root) == OLD_BUILD


if __name__ == '__main__':
    {'old': create_old_version, 'older-build': pretend_older_build}[sys.argv[1]](Path(sys.argv[2]))
