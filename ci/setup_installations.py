"""Set up a synthetic installation in the state of K14 (production) or K22 (test installation).

Usage: python setup_installations.py <installation> <k14|k22>
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CI = Path(__file__).resolve().parent
TREE = CI.parent
INBOX_FOLDERS = ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp')
MODELS = ('qwen3.5/9b', 'qwen3.5/27b')
DOCUMENTS = (
    ('Finanzen/Steuern/Muster-Ort/2026-03-01_Muster-Ort_Steuerrechnung-2025.pdf', 'Stadt Muster-Ort',
     'Steuerrechnung', 'Steuerrechnung 2025', '2026-03-01', 'steuer', 'Muster-Ort', 'p1'),
    ('Arbeit/Lohn/Muster-AG/2026-02-25_Muster_Lohnabrechnung-Februar.pdf', 'Muster AG',
     'Lohnabrechnung', 'Lohnabrechnung Februar', '2026-02-25', 'arbeit_lohn', 'Muster-AG', 'p2'),
)


def create_installation(root: Path, version: str) -> None:
    program = root / 'Programm'
    program.mkdir(parents=True)
    sys.path.insert(0, str(TREE / 'k14'))
    import Install_KI_Scan_V480 as k14_installer

    for name in k14_installer.BASE_FILES + ['ki_scan_control_v473.py', 'ki_scan_diagnose_v4732.py']:
        shutil.copy2(TREE / 'v473' / name, program / name)
    shutil.copy2(TREE / 'k14' / 'kategorien.json', program / 'kategorien.json')
    (program / 'ki_scan_v473_einstellungen.json').write_text(
        json.dumps({'modell_strategie': '9b_dann_27b', 'cpu_threads': 6}))
    (program / 'namen_v472.json').write_text(json.dumps({'format': 'ki-scan-namen-v471-1', 'absender': {}}))
    for model in MODELS:
        (root / 'Ollama/Modelle/manifests/registry.ollama.ai/library' / model).mkdir(parents=True)
    for folder in INBOX_FOLDERS:
        (root / folder).mkdir()
    (root / '03_Originale' / 'scan-1.pdf').write_bytes(b'%PDF-1.4 original')
    subprocess.run([sys.executable, '-B', str(CI / 'install_step.py'), str(TREE / version), 'install', str(root)],
                   check=True)
    code = ('import json, sys\nfrom pathlib import Path\nsys.path[:0] = [sys.argv[1], sys.argv[2]]\n'
            'from make_pdf import Document, make_pdf\n'
            'for fields in json.loads(sys.argv[4]):\n    make_pdf(Path(sys.argv[3]), Document(*fields))\n')
    subprocess.run([sys.executable, '-B', '-c', code, str(CI), str(TREE / 'k22'), str(root), json.dumps(DOCUMENTS)],
                   check=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))


if __name__ == '__main__':
    create_installation(Path(sys.argv[1]), sys.argv[2])
    print('Installation created:', sys.argv[1], sys.argv[2])
