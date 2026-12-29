# Characterisation tests (K24 refactoring step 1)

Golden results of the unchanged K23 pipeline on a fixed synthetic corpus. They freeze what K23 does today, so that
the refactoring (package structure, replacing the V4.6–V4.7.3 modules, English names) and the V5.0 work can prove
they change only what they intend to change. See [docs/refactoring-plan.md](../../docs/refactoring-plan.md) and
[ADR-0009](../../docs/adr/0009-order-of-v5-and-k24-refactoring.md).

## Run

```bash
python -B tests/characterisation/k23_golden.py --check     # default; exit 1 on any difference
python -B tests/characterisation/k23_golden.py --show C05_payslip_may_subject
python -B tests/characterisation/k23_golden.py --record    # rewrite the golden file
```

Requirements: the same Python packages as the regression tests (`pymupdf==1.28.2`, `pillow`, `zxing-cpp`, `jsonschema`,
`qrcode`). No local model and no Tesseract are needed: the model is simulated and the PDFs carry a text layer. A full
run takes a few seconds.

CI runs the check on Linux (`.github/workflows/checks.yml`) and on Windows with the real publishing
(`.github/workflows/windows-acceptance.yml`), so both platforms must give the same results.

## What is recorded

For each case, in a fresh test root (the process is isolated with `testwurzel_isolieren()` and never reaches an
installation):

- whether `ki_scan_v480.process` succeeded, and the number of secured originals;
- every new PDF: folder (`01_Fertig` or `02_Pruefen`), relative path and file name, XMP fields;
- the review record (`grund_code`, `status`, `kategorie_quelle`);
- the `Part finished` / `Part indexed review` events (release decision, document type verdict, provenance);
- the rows of the archive database table `dokumente`.

Removed as volatile: processing IDs and dates, program version and build, hashes and sizes of generated files,
file times, indexing time, document IDs, stored full text. Only past dates and dates far in the future (2099) are
used, so the results do not change as time passes.

## Corpus

| Case | Purpose | K23 result today |
|---|---|---|
| C01 | Payslip with a clear heading | Filed |
| C02 | Correct type without heading (**R3**) | Review `DOKUMENTART_NICHT_BELEGT` |
| C03 | Type contradicted by the content | Review `DOKUMENTART_NICHT_BELEGT` |
| C04 | No heading, type confirmed for this sender | Filed |
| C05 | Payroll subject (**R1**) | Filed; subject `Mai 2026` without the document type |
| C06 | Rule for employer A, document from employer B | Filed under employer B |
| C07 | Telecom invoice | Filed |
| C08 | Insurance policy | Filed |
| C09 | No date on the document | Filed as `0000-00-00_…`, date open |
| C10 | Letterhead short form, full name in the footer (**R2**) | Filed; short form stored as sender |
| C11 | Folder for the same name with another legal form exists (**R4**) | Review `NAMENSKONFLIKT_ORDNER` |
| C12 | Two documents separated by a QR separator sheet | Two filed parts |
| C13 | Same file put into the inbox twice | One archive entry |
| C14 | Date far in the future | Filed as `0000-00-00_…`, date open |

R1–R4 are the regression tests listed in issue #3. Today's results record the K23 defects on purpose; when V5 fixes
one, its golden values change in the same pull request.

## Changing the golden file

1. Run `--check` and read every difference.
2. If all differences are intended, run `--record` and commit `golden/k23_pipeline.json` together with the code
   change.
3. Explain each intended difference in the pull request.
