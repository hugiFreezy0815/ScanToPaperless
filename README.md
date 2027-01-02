# ScanToPaperless (KI-Scan)

Local document scanning pipeline for Windows: scanned PDFs are split at QR separator sheets, recognised with
Tesseract OCR, classified by a local language model (Ollama) and filed into a folder archive with XMP metadata.
All processing stays on the local machine.

## Status

Version 4.8.0, build K24 (`V480-K24-20261229`): the test candidate K23 R2 with refactored code and one
fix: a PDF that is encrypted, damaged or no PDF goes to review and no longer stops the other scans. **Not released and
not in productive use** (product owner, 2026-12-29). Work on V5.0 has started; see issue #1 and
[docs/refactoring-plan.md](docs/refactoring-plan.md).

## Layout

| Path | Content |
|---|---|
| `src/scantopaperless/` | Product modules and the default configuration `kategorien.json` |
| `tests/regression/` | Self-tests of the build (also shipped and run by the installer) and their test data |
| `tools/measurement/` | Measurement and check scripts (`Messlauf.py`, `Dauerlauf.py`, `Pruefskript.py`) |
| `tools/assemble_package.py` | Assembles the flat program folder from the four folders above |
| `installer/` | Installer and Windows control script |
| `ci/` | Windows acceptance test and its helpers |
| `.github/workflows/` | The three test levels, see [Test levels](#test-levels) |
| `tests/unit/` | Unit tests of the repository tools and of single product functions |
| `tests/characterisation/` | Golden results of the K23 pipeline on a synthetic corpus (refactoring step 1) |
| `tests/reference/` | Reference tests: synthetic cases with the V5 expected values and a scored report (#3) |
| `docs/` | Refactoring plan, V5.0 code inventory and open decisions (`docs/architecture/`), architecture decision records (`docs/adr/`) |

Earlier builds are available as import commits:

| Build | Commit |
|---|---|
| V4.7.3 | `ecaacc3` |
| K14 (production) | `d00c600` |
| K22 | `359b1da` |
| K23 R2 | `c85736f` |

The installed program, the release ZIP and the regression tests work with one flat folder, because the files import
each other by name and the installer copies them as a set. `tools/assemble_package.py` builds that folder from the
repository layout (ADR-0010). Until refactoring step 2a the result was byte-identical to K23 R2; since step 3a it
contains fewer files. The original K23 R2 is commit `c85736f`.

## Running the tests

Requirements: Python 3.15, Tesseract 5 with the `deu` language model,
`pip install --require-hashes -r requirements/tests.txt`. The installed program only needs `requirements/program.txt`.

```text
python -B tools/assemble_package.py build/k24                     # flat program folder; delete build/k24 before repeating
cd build/k24
python -B Selbsttest_KI_Scan.py --portable kategorien.json   # regression tests
python -B Pruefskript.py --ausgabe <empty-folder>            # full technical check
cd ../..
python -B tests/characterisation/k23_golden.py --check            # golden results (assembles its own folder)
python -B -m unittest discover -s tests/unit                      # unit tests
python -B tests/reference/reference_run.py                        # reference report against the V5 targets
```

All tests use synthetic data and a simulated language model. Exit code 4 means "incomplete": mandatory checks were
not executed, so the result is not releasable.

### Test levels

| Level | Workflow | Runs | Content |
|---|---|---|---|
| 1 Quick | `checks` | every pull request, every push to `main` | Lint, unit tests, golden results on Linux and Windows, reference report; search for secrets, personal data and packages with known vulnerabilities (also every Monday) |
| 2 Regression | `windows-regression` | pull requests that change `src/`, `tests/regression/`, `tools/`, `installer/`, `ci/` or `requirements/` | A new installation with documents, update and rollback; regression suite once on Windows |
| 3 Full | `windows-acceptance` | by hand, and for every version tag (`v…`) | Full technical check, new installation, update, rollback and aborted installations with the control script (about 70 minutes) |

Level 3 is **required** before a new version, at the end of each refactoring step, and before merging a change to
`installer/` or `ci/`. Start it under *Actions → windows-acceptance → Run workflow* and select the branch.

### Pinned downloads

The tests only download fixed versions with a known checksum: Python packages (`requirements/*.txt`), GitHub Actions
(commit), Tesseract and its language files (`ci/install_tesseract.ps1`). To update the packages, change `requirements/*.in` if
needed and run this in `requirements/`, `program` first:

```text
uv pip compile program.in --universal --python-version 3.15 --generate-hashes --only-binary :all: --emit-build-options --upgrade -o program.txt
uv pip compile tests.in --universal --python-version 3.15 --generate-hashes --only-binary :all: --emit-build-options --upgrade -o tests.txt
uv pip compile audit.in --universal --python-version 3.15 --generate-hashes --only-binary :all: --emit-build-options --upgrade -o audit.txt
```

## Language

New code, comments and documentation are written in English. The existing product code still uses German
identifiers and comments; migrating it is step 4 of the refactoring plan. The user interface and user-facing
messages stay German. See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/refactoring-plan.md](docs/refactoring-plan.md).

## Data protection

Personal names and data in test fixtures have been replaced by fictitious ones. Do not commit real documents.
