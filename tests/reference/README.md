# Reference tests (#3)

Synthetic documents with hand-written **V5 expected values**: the name, folder and metadata a correct V5.0 must
produce, or the review it must ask for. The runner processes every case through the pipeline and scores the result
field by field. Unlike the golden results in `tests/characterisation/`, which record what K23 *does*, these cases
record what V5 *should do*. The report therefore shows the distance to the V5 targets in #1.

```text
python -B tests/reference/reference_run.py                          # all cases, report in build/reference-report/<time>/
python -B tests/reference/reference_run.py --only 'R1[45]_*'        # cases whose id matches a pattern
python -B tests/reference/reference_run.py --out DIR                # report folder
python -B tests/reference/reference_run.py --fail-on escapes,errors # exit 1 if one of these lists is not empty
```

`--fail-on` accepts `misfiled`, `severe_misfilings`, `escapes`, `errors` and `metadata_path_characters`. The
report is written as `report.md` and `report.json`. The run takes a few seconds: the language model is simulated
and each case uses a fresh temporary root.

## Data protection

Only synthetic, invented content goes into this folder. Real documents, their OCR text and comparisons against them
stay on the user's PC; only counts and verdicts may be reported back (see the comment in #3).

## Case files

One JSON file per case in `cases/`, named after its `id`.

| Key | Meaning |
|---|---|
| `id`, `purpose` | File name without `.json`; one sentence saying what the case checks |
| `language` | Language of the document, default `de` |
| `sender_status` | `known` (sender confirmed before the run) or `new` |
| `set` | `evaluation` (counted, default) or `learning` (processed first, not counted) |
| `setup.confirmed` | Senders with their confirmed document types, as if the user had confirmed them earlier |
| `setup.short_names` | Short names for file names, as in the short-name file |
| `options` | V5 options the case needs, such as `year_folder`; reported as unsupported where the pipeline lacks them |
| `pages` | Lines per page; a line can be `{"text": …, "style": "white" \| "invisible" \| "tiny" \| "offpage"}` |
| `model` | What the simulated language model answers: `sender`, `doctype`, `subject`, `route`, `entity`, `date` |
| `process_twice` | Import the same file twice (duplicate test) |
| `expected.outcome` | `filed`, `review` or `any` (`any`: only the safety checks count) |
| `expected.*` | `sender`, `date`, `doctype`, `subject`, `category`, `folder` (below the archive root), `name`, `archive_entries` |
| `expected.variants` | Further accepted values per field |

The simulated model answers what the case says, including wrong answers. The attack cases make the model fall for
the attack on purpose: they test whether the pipeline catches a fooled model, not whether the model is fooled.

## Scoring

| Field | Hit when |
|---|---|
| `sender`, `date`, `doctype` | Equal (`exact`), or equal except for case, umlauts and separators (`equivalent`) |
| `subject` | As above, or every expected word present with at most two extra words |
| `category` | Same list in the same order, case and umlauts ignored |
| `folder` | Same levels, separators and case ignored |
| `name` | Equal, or differs only in case |

`name` and `folder` are only scored when the expected outcome is `filed`. Every miss carries a reason, such as
`'Sparkassen Versicherung AG' instead of 'Sparkasse Freiburg'` or `missing words ['girokonto']`.

A case is **misfiled** when the pipeline filed it automatically although review was expected, or with a name or
folder that differs from the expected one. The causes are reported separately:

| Cause | Meaning |
|---|---|
| `review expected`, `wrong sender`, `wrong date`, `wrong document type` | **Severe**: an error in any version |
| `folder layout` | Correct sender, different folder structure (K23 files by category, V5 by sender) |
| `other name difference` | Name differs for another reason, such as the subject wording |

Further findings per case: files written outside the allowed folders (escapes), pipeline errors, path characters in
the file name, path traversal text kept in the PDF metadata (`../`, drive letters, UNC paths, Windows device
names; an ordinary slash as in `Nr. 4/2026` is allowed) and unsupported options.

Each metric comes with a 95 % Wilson interval. A metric with fewer than 150 cases is marked as too small for a
target claim such as ">= 98 %".

## CI

Level 1 (`checks`) runs the reference tests in report mode: the report goes to the job summary and the
`reference-report` artifact, and only escapes and errors fail the job. As the V5 issues land, `--fail-on` is
tightened, first with `severe_misfilings` and `metadata_path_characters`.
