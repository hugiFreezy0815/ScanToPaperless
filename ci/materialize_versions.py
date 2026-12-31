"""Lay out all product versions side by side for packaging and upgrade tests.

Older versions are taken from their import commits, the current version is assembled from the working tree
(tools/assemble_package.py, ADR-0010) into the same flat folder the older versions have.
Usage: python materialize_versions.py <target-directory>
"""
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
EARLIER_VERSIONS = {
    'v473': 'ecaacc369031cf7afee5a0d9b4246b5afada5767',  # V4.7.3 baseline
    'k14': 'd00c6005b80cd2d6ad2b0194e51881da71e295a8',   # V4.8.0 K14, the production state
    'k22': '359b1dad97d2e9877f4d0e1b9f166b95ac2583cd',   # V4.8.0 K22
    'k23': 'c85736f527aa1543949decfb3de275f04692d43b',   # V4.8.0 K23 R2
}


def materialize(target: Path) -> None:
    """Create <target>/{ci,tests,v473,k14,k22,k23,k24}; an existing target is replaced."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for folder, commit in EARLIER_VERSIONS.items():
        archive = subprocess.run(['git', '-C', str(REPOSITORY), 'archive', '--format=tar', f'{commit}:src'],
                                 check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(target / folder, filter='data')
    sys.path.insert(0, str(REPOSITORY / 'tools'))
    import assemble_package

    assemble_package.assemble(target / 'k24')
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    for folder in ('ci', 'tests'):
        shutil.copytree(REPOSITORY / folder, target / folder, ignore=ignore)


if __name__ == '__main__':
    materialize(Path(sys.argv[1]).resolve())
