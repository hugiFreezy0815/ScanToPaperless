"""Lay out all product versions side by side for packaging and upgrade tests.

Older versions are taken from their git tags, the current version from the working tree.
Usage: python materialize_versions.py <target-directory>
"""
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
TAGGED_VERSIONS = {'v473': 'v4.7.3', 'k14': 'k14', 'k22': 'k22'}


def materialize(target: Path) -> None:
    """Create <target>/{ci,v473,k14,k22,k23}; an existing target is replaced."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for folder, tag in TAGGED_VERSIONS.items():
        archive = subprocess.run(['git', '-C', str(REPOSITORY), 'archive', '--format=tar', f'{tag}:src'],
                                 check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(target / folder, filter='data')
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc')
    shutil.copytree(REPOSITORY / 'src', target / 'k23', ignore=ignore)
    shutil.copytree(REPOSITORY / 'ci', target / 'ci', ignore=ignore)


if __name__ == '__main__':
    materialize(Path(sys.argv[1]).resolve())
