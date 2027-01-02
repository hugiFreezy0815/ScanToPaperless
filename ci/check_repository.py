"""Finds files and texts that could be personal data (T2 in the threat model). All test data has to be synthetic.

Usage (from the repository root): python -B ci/check_repository.py
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

# Anything else could hold a document: PDF, image, database, archive. Tests create their documents when they run.
TEXT_FILES = {'.in', '.json', '.md', '.ps1', '.py', '.toml', '.txt', '.yml'}
TEXT_NAMES = {'.editorconfig', '.gitattributes', '.gitignore'}

EMAIL = re.compile(r'[\w.%+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}')
RESERVED_DOMAIN = re.compile(r'(?:@|\.)(?:example\.(?:com|net|org)|example|invalid|test)$', re.IGNORECASE)
IBAN_LENGTH = {'AT': 20, 'CH': 21, 'DE': 22, 'FR': 27, 'IT': 27, 'LI': 21}
IBAN = re.compile(rf'\b(?:{"|".join(IBAN_LENGTH)})\d\d(?: ?[0-9A-Z]){{16,23}}\b')
SWISS_INSURANCE_NUMBER = re.compile(r'\b756[. ]?\d{4}[. ]?\d{4}[. ]?\d{2}\b')

# Invented data in the tests, and the examples from the public documentation of these numbers.
SAMPLES = {'info@muster-zürich.ch', '756.1234.5678.97', 'CH93 0076 2011 6238 5295 7', 'DE89 3704 0044 0532 0130 00'}


def is_personal_email(text: str) -> bool:
    return not RESERVED_DOMAIN.search(text)


def is_real_iban(text: str) -> bool:
    iban = text.replace(' ', '')
    return len(iban) == IBAN_LENGTH[iban[:2]] and int(''.join(str(int(c, 36)) for c in iban[4:] + iban[:4])) % 97 == 1


def is_real_insurance_number(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    return (sum(digits[0::2]) + 3 * sum(digits[1::2])) % 10 == 0


CHECKS: tuple[tuple[str, re.Pattern[str], Callable[[str], bool]], ...] = (
    ('e-mail address', EMAIL, is_personal_email),
    ('IBAN', IBAN, is_real_iban),
    ('Swiss insurance number', SWISS_INSURANCE_NUMBER, is_real_insurance_number),
)


def findings(name: str, content: bytes) -> Iterator[str]:
    """What is wrong with one file. The text itself is not shown, because logs are kept."""
    path = Path(name)
    if path.suffix.lower() not in TEXT_FILES and path.name not in TEXT_NAMES:
        yield f'{name}: this type of file is not allowed'
        return
    for number, line in enumerate(content.decode('utf-8', 'replace').splitlines(), 1):
        for label, pattern, is_real in CHECKS:
            if any(match[0] not in SAMPLES and is_real(match[0]) for match in pattern.finditer(line)):
                yield f'{name}:{number}: {label}'


def main() -> int:
    names = subprocess.run(['git', 'ls-files', '-z'], check=True, capture_output=True).stdout.decode().split('\0')
    found = [text for name in names if name for text in findings(name, Path(name).read_bytes())]
    print('\n'.join(found) or f'{len(names) - 1} files, nothing found')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
