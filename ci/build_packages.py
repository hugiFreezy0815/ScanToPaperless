"""Build the release package: ZIP, checksum file and the control script stamped with the hash of the ZIP.

The unpacked files stay in <output-directory>/package, for tests that call the installer directly.
Usage: python build_packages.py <output-directory>
"""
import hashlib
import sys
import zipfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
PACKAGE = 'KI-Scan-V480-K24.zip'
CONTROL_SCRIPT = 'KI-Scan.ps1'
HASH_PLACEHOLDER = b'@@PAKET_SHA256@@'


def build(output: Path) -> None:
    sys.path.insert(0, str(REPOSITORY / 'tools'))
    import assemble_package

    folder = output / 'package'
    assemble_package.assemble(folder)
    with zipfile.ZipFile(output / PACKAGE, 'w', zipfile.ZIP_DEFLATED) as package:
        for path in sorted(folder.iterdir()):
            if path.suffix != '.ps1':
                package.write(path, path.name)
    digest = hashlib.sha256((output / PACKAGE).read_bytes()).hexdigest()
    (output / f'{PACKAGE}.sha256').write_text(f'{digest}  {PACKAGE}\n', encoding='ascii')
    print(PACKAGE, digest)
    script = (folder / CONTROL_SCRIPT).read_bytes()
    if script.count(HASH_PLACEHOLDER) != 1:
        raise SystemExit('Control script must contain the hash placeholder exactly once.')
    (output / CONTROL_SCRIPT).write_bytes(script.replace(HASH_PLACEHOLDER, digest.encode('ascii')))


if __name__ == '__main__':
    build(Path(sys.argv[1]))
