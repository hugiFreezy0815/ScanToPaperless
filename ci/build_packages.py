"""Build the release packages the Windows acceptance test works with.

Creates the ZIP and checksum file for K24 and K22, plus the K24 control script stamped with the package hash.
Usage: python build_packages.py <output-directory>   (run from a tree created by materialize_versions.py)
"""
import hashlib
import sys
import zipfile
from pathlib import Path

TREE = Path(__file__).resolve().parent.parent
PACKAGES = {'k24': 'KI-Scan-V480-K24.zip', 'k22': 'KI-Scan-V480-K22.zip'}
CONTROL_SCRIPT = 'KI-Scan-K24.ps1'
HASH_PLACEHOLDER = b'@@PAKET_SHA256@@'


def build(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    digests = {}
    for folder, name in PACKAGES.items():
        with zipfile.ZipFile(output / name, 'w', zipfile.ZIP_DEFLATED) as package:
            for path in sorted((TREE / folder).iterdir()):
                if path.is_file() and path.suffix != '.ps1':
                    package.write(path, path.name)
        digests[folder] = hashlib.sha256((output / name).read_bytes()).hexdigest()
        (output / f'{name}.sha256').write_text(f'{digests[folder]}  {name}\n', encoding='ascii')
        print(name, digests[folder])
    script = (TREE / 'k24' / CONTROL_SCRIPT).read_bytes()
    if script.count(HASH_PLACEHOLDER) != 1:
        raise SystemExit('Control script must contain the hash placeholder exactly once.')
    stamped = script.replace(HASH_PLACEHOLDER, digests['k24'].encode('ascii'))
    (output / CONTROL_SCRIPT).write_bytes(stamped)


if __name__ == '__main__':
    build(Path(sys.argv[1]))
