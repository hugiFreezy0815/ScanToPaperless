# Characterisation tests (K24 refactoring step 1)

Golden results of the pipeline on a fixed synthetic corpus. They freeze what the program does today, so that every change
can prove that it changes only what it intends to change. First recorded with K23; since D-14 every case runs in an
installation with its own archive folder and confirmed senders, the only kind that V5 supports. See [docs/refactoring-plan.md](../../docs/refactoring-plan.md) and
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

- whether `ki_scan.process` succeeded, and the number of secured originals;
- every new PDF: folder (`01_Fertig` for the archive folder, or `02_Pruefen`), relative path and file name, XMP fields;
- the review record (`grund_code`, `status`, `kategorie_quelle`);
- the `Part finished` / `Part indexed review` / `Part review` events (release decision, document type verdict,
  provenance);
- the rows of the archive database table `dokumente`;
- `learned`: observations and rules in the database table `kv`;
- `names_register`: learned senders and document types (`namen_v472.json`);
- `supplements`: the supplement list for documents with an open date (`ergaenzungen_v480.json`);
- `inbox_left`: files the program left in the inbox after each run (expected: none).

Removed as volatile: processing IDs and dates, program version and build, hashes and sizes of generated files,
file times, indexing time, document IDs, stored full text, times and correction IDs in observations and rules. The run
ID in the name of an unidentified document is shown as `<run>`. Only past dates and dates far in the future (2099) are
used, so the results do not change as time passes.

## Corpus

| Case | Purpose | Result today |
|---|---|---|
| C01 | Payslip with a clear heading | Filed |
| C02 | Correct type without heading (**R3**) | Review `DOKUMENTART_NICHT_BELEGT` |
| C03 | Type contradicted by the content | Review `DOKUMENTART_NICHT_BELEGT` |
| C04 | No heading, type confirmed for this sender | Filed |
| C05 | Payroll subject (**R1**), payroll profile off (K23 default) | Filed; subject `Mai 2026`, exactly as the simulated model answers |
| C06 | Rule for employer A, document from employer B | Filed under employer B, category from the model |
| C07 | Telecom invoice | Filed |
| C08 | Insurance policy | Filed |
| C09 | No date on the document | Review `DATUM_OFFEN` (K23 filed it as `0000-00-00_…`) |
| C10 | Letterhead short form, full name in the footer (**R2**) | Filed; short form stored as sender |
| C11 | Folder for the same name with another legal form exists (**R4**) | Review `NAMENSKONFLIKT_ORDNER` |
| C12 | Two documents separated by a QR separator sheet | Two filed parts |
| C13 | Same file put into the inbox twice | One archive entry |
| C14 | Date far in the future | Review `DATUM_OFFEN` (K23 filed it as `0000-00-00_…`) |
| C15 | As C05, payroll profile on (**R1**) | Filed; subject `Lohnabrechnung Mai 2026` |
| C16 | Rule for employer A, document from employer A, model names another category | Filed; category from the rule |
| C17 | As C03, type confirmed for this sender (**R3**) | Review `DOKUMENTART_NICHT_BELEGT` (K23 filed it as payslip despite the heading `Arbeitsvertrag`) |
| C18 | No sender recognised | Review `IDENTITAET_UNGEKLAERT`, no proposed name |
| C19 | First document of a sender that is not confirmed | Review `ABSENDER_NEU` |

R1–R4 are the regression tests listed in issue #3. The results record remaining defects on purpose; when one is
fixed, its golden values change in the same pull request.

- **R1:** C05 does not show where the subject is lost with the real model. It shows that the program stores the model's subject
  unchanged while the payroll profile (`namensprofile_v480.json`) is off; C15 shows that the profile corrects it.
- **R3:** #3 requires that a real counter-heading still blocks when the type is confirmed. V5 does this (C17).

## Changing the golden file

1. Run `--check` and read every difference.
2. If all differences are intended, run `--record` and commit `golden/k23_pipeline.json` together with the code
   change.
3. Explain each intended difference in the pull request.
