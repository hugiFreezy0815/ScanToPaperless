# ScanToPaperless (KI-Scan)

Local document scanning pipeline for Windows: scanned PDFs are split at QR separator sheets, recognised with
Tesseract OCR, classified by a local language model (Ollama) and filed into a folder archive with XMP metadata.
All processing stays on the local machine.

## Status

Version 4.8.0, build K23 (second test candidate). **Not released for production.** Production runs build K14.

## Layout

| Path | Content |
|---|---|
| `src/` | Product code, installer, self-tests and the Windows control script of the current build |
| `ci/` | Windows acceptance test and its helpers |
| `.github/workflows/` | GitHub Actions workflow running the acceptance test on `windows-latest` |
| `tests/characterisation/` | Golden results of the K23 pipeline on a synthetic corpus (refactoring step 1) |
| `docs/` | Refactoring plan, V5.0 code inventory and open decisions (`docs/architecture/`), architecture decision records (`docs/adr/`) |

Earlier builds are available as import commits:

| Build | Commit |
|---|---|
| V4.7.3 | `ecaacc3` |
| K14 (production) | `d00c600` |
| K22 | `359b1da` |
| K23 R2 | `c85736f` |

The application files must stay together in one folder, because the installer copies them as a set.

## Running the tests

Requirements: Python 3.15, Tesseract 5 with the `deu` language model,
`pip install pymupdf==1.28.2 pillow zxing-cpp jsonschema qrcode`.

```text
cd src
python -B Selbsttest_KI_Scan_V480.py --portable kategorien.json   # regression tests
python -B Pruefskript_K23.py --ausgabe <empty-folder>            # full technical check
```

All tests use synthetic data and a simulated language model. Exit code 4 means "incomplete": mandatory checks were
not executed, so the result is not releasable.

## Language

New code, comments and documentation are written in English. The existing product code still uses German
identifiers and comments; migrating it is planned after the K23 acceptance. The user interface and user-facing
messages stay German. See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/refactoring-plan.md](docs/refactoring-plan.md).

## Data protection

Personal names and data in test fixtures have been replaced by fictitious ones. Do not commit real documents.
