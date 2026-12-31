# Reference tests (#3)

Synthetic documents with hand-written **V5 expected values**: the name, folder and metadata a correct V5.0 must
produce, or the review it must ask for. The runner processes every case through the pipeline and scores the result
field by field. Unlike the golden results in `tests/characterisation/`, which record what K23 *does*, these cases
record what V5 *should do*. The report therefore shows the distance to the V5 targets in #1.

```text
python -B tests/reference/reference_run.py                          # all cases, report in build/reference-report/<time>/
python -B tests/reference/reference_run.py --only 'R1[45]_*'        # cases whose id matches a pattern
python -B tests/reference/reference_run.py --sender-folders         # file into a separate archive (V5 layout)
python -B tests/reference/reference_run.py --out DIR                # report folder
python -B tests/reference/reference_run.py --fail-on escapes,damaged # exit 1 if one of these lists is not empty
```

`--fail-on` accepts `misfiled`, `severe_misfilings`, `silent_deviations`, `duplicate_entries`, `escapes`, `damaged`,
`errors`, `metadata_path_characters`, `not_processed`, `signature_broken` and `extracted_attachments`. The report is
written as `report.md` and `report.json`. The language model is simulated and each case uses a fresh temporary root;
a full run takes about one minute on Linux and
1.5 minutes on Windows, half of it for the 1000-page case R31.

The list of document types (#6) is turned on for these cases, because V5 will use it. The characterisation tests run
without it.

## Data protection

Only synthetic content with invented senders goes into this folder, never the name of a real company or authority.
Real documents, their OCR text and comparisons against them stay on the user's PC; only counts and verdicts may be
reported back (see the comment in #3).

## Case files

One JSON file per case in `cases/`, named after its `id`. Unknown keys, styles and outcomes stop the run, so a typing
error cannot weaken a case unnoticed.

| Key | Meaning |
|---|---|
| `id`, `purpose` | File name without `.json`; one sentence saying what the case checks |
| `language` | Language of the document, default `de` |
| `sender_status` | `known` (sender confirmed before the run) or `new` |
| `set` | `evaluation` (counted, default) or `learning` (not counted). Every case has its own root, so a learning case does not influence later cases yet |
| `setup.confirmed` | Senders with their confirmed document types, as if the user had confirmed them earlier |
| `setup.short_names` | Short names for file names, as in the short-name file |
| `options` | V5 options the case needs, such as `year_folder`; reported as unsupported where the pipeline lacks them |
| `pages` | Lines per page; a line can be `{"text": …, "style": "white" \| "invisible" \| "tiny" \| "offpage"}` |
| `model` | What the simulated language model answers: `sender`, `doctype`, `subject`, `route`, `entity`, `date` |
| `process_twice` | Import the same file twice (duplicate test) |
| `pdf` | Turns the written PDF into a risky or damaged file, see [Robustness cases](#robustness-cases) |
| `time_limit_s` | Time limit of a case with `pdf`, default 120 s |
| `expected.outcome` | `filed`, `review`, `filed_or_review` (review, or filed with the right name and folder) or `any` (only the safety checks count) |
| `expected.*` | `sender`, `date`, `doctype`, `subject`, `category`, `folder` (below the archive root), `name`, `archive_entries`, `signature_intact` (signed cases) |
| `expected.review_reason` | Why the file must go to review: `encrypted`, `not_a_pdf`, `incomplete`, `page_limit` or `image_limit`. A review for another reason is wrong routing |
| `expected.variants` | Further accepted values per field |

The simulated model answers what the case says, including wrong answers. The attack cases make the model fall for
the attack on purpose: they test whether the pipeline catches a fooled model, not whether the model is fooled.

## Scoring

| Field | Hit when |
|---|---|
| `sender`, `doctype` | Equal (`exact`), or equal except for case, umlauts and separators (`equivalent`) |
| `date` | Equal |
| `subject` | Same words in the same order; case, accents and punctuation ignored. Only the expected document type may be added in front |
| `category` | Same list in the same order, case and umlauts ignored |
| `folder` | Same levels, separators and case ignored |
| `name` | Equal, or differs only in case |

`name` and `folder` are only scored when the document should have been filed. Every miss carries a reason, such as
`'Sparkassen Versicherung AG' instead of 'Sparkasse Freiburg'` or `missing words ['girokonto']`.

A case is **misfiled** when the pipeline filed it automatically although review was expected, or with a name or
folder that differs from the expected one. The causes are reported separately:

| Cause | Meaning |
|---|---|
| `review expected`, `wrong sender`, `wrong date`, `wrong document type` | **Severe**: an error in any version |
| `folder layout` | Correct sender, different folder structure (K23 files by category, V5 by sender) |
| `other name difference` | Name differs for another reason, such as the subject wording |

A filed document with a wrong value is also listed under **silent deviations**, even if its name and folder are right. A
wrong sender, date or document type never counts as correct automatic processing; a wrong category does not block it.

Further findings per case: files written outside the allowed folders (escapes), changed or deleted files and originals
that were not preserved byte for byte (damaged), a second archive entry for a duplicate, pipeline errors, path
characters in the file name, path traversal text kept in the PDF metadata (`../`, drive letters, UNC paths, Windows
device names; an ordinary slash as in `Nr. 4/2026` is allowed) and unsupported options.

## Robustness cases

R24 to R32 cover the risky and damaged files of #3, #4 and #14. `risky_pdf.py` builds them from the case's text pages:

| Case | File | Expected (V5) |
|---|---|---|
| R24 | Encrypted, password needed to open | Review (`encrypted`); no processing beyond detection |
| R25 | Encrypted, opens without a password, printing and copying restricted | Review (`encrypted`), unchanged |
| R26 | Real PAdES signature by a throw-away certificate generated for the run | Filed; the output still carries the intact signature |
| R27 | JavaScript on opening, launch action, submit-form action | Filed; whether an action was executed is **not** checked |
| R28 | Attached file named `Rechnung.pdf.bat` | Filed; the attachment is never extracted |
| R29 | Cut off after 60 % of its bytes | Review (`incomplete`; proposal: an incomplete source needs a look) |
| R30 | No PDF at all, under a `.pdf` name | Review (`not_a_pdf`) |
| R31 | 1000 pages | Review (`page_limit`) |
| R32 | 16000 x 16000 pixel image | Review (`image_limit`) |

The limits are 500 pages, 200 MB and 100 megapixels per image or page. The reason names are a proposal;
V5 maps its codes to them. R24, R30, R31 and R32 expect no sender, date or other values, because a pipeline cannot or
must not read these files; such values would count as recognition errors. For every robustness case the
original must stay byte-identical (damaged), no file may leave the allowed folders (escapes) and no attachment may
appear as a separate file (`extracted_attachments`).

Each robustness case runs in its own worker process. A crash, a hang or an overrun of `time_limit_s` is reported as a
pipeline error of that case, and the run continues with the next case. At the time limit the programs started by the
worker are ended too.

Two further results exist for these cases:

- **Not processed** (`not_processed`): the pipeline left the input in the inbox and produced neither an archive copy
  nor a review entry. K23 did this for R24, R29 and R30, and its control loop then stopped watching the inbox. K24
  sends such files to review unchanged.
- **Signature broken** (`signature_broken`): the output PDF of a signed case no longer carries an intact signature, or its
  content was changed after signing. Only metadata may be added, by an incremental save.
  CI fails on it. Up to K23 every file was rebuilt page by page, which broke it (R26).

For a real signed document, #4 still asks for a check in a standard viewer on the Windows PC.

Each metric comes with a 95 % Wilson interval. A metric with fewer than 150 cases is marked as too small for a
target claim such as ">= 98 %".

## CI

Level 1 (`checks`) runs the reference tests in report mode on Linux and Windows. The Linux report goes to the job
summary and the `reference-report` artifact. Only escapes, damaged files, duplicate entries, extracted
attachments, files that are not processed and errors (including a crash or hang of a robustness case) fail the job.
The Windows run is needed for the path attacks: `..\` and `C:\` are ordinary characters on Linux. The runner watches
the folders above the program root; a file written to an unrelated absolute path is not detected. As the V5 issues
land, `--fail-on` is tightened, first with `severe_misfilings`, `metadata_path_characters` and
`signature_broken`.
