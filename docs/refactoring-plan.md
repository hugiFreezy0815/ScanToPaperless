# Refactoring plan: English code base and coding standards (planned for K24)

## Decisions (product owner, 2026-12-28)

| Topic | Decision |
|---|---|
| Timing | ~~After K23 has been accepted.~~ Changed 2026-12-29: start now. The software is not in productive use, so there is no accepted state to protect; the golden results of step 1 guard the behaviour instead. The K23 R2 commit stays available as the comparison baseline. |
| Persisted names | Also renamed to English (database columns, JSON keys, command line parameters, folders such as `01_Fertig`), with a migration. |
| Modules from V4.6 to V4.7.3 | Replaced. The installer no longer requires them to be byte-identical. |
| User-visible texts | Stay German. |

## Starting point (K23 R2)

67 Python files with about 37,000 lines, mostly German identifiers and comments, about one third of the
functions documented, about 4,750 findings of a strict ruff run (more than half of them line length).

## Order of work

Each step ends with the regression tests and the Windows acceptance test passing. The acceptance test no longer runs on
every push: start it by hand at the end of the step (see "Test levels" in the [README](../README.md)).

1. Characterisation: freeze the behaviour of K23 (archive paths, file names, XMP, database content) as golden
   results on synthetic data.
2. Package structure (`src/` package with tests separated from product code); installer adapted. Split into two
   parts ([ADR-0010](adr/0010-repository-layout-before-package-imports.md)):
   - **2a** (done): repository layout with product, regression tests, measurement tools and installer in separate
     folders; `tools/assemble_package.py` builds the unchanged flat program folder for packaging and tests.
   - **2b**: real package imports and the installed layout, built together with the V5.0 installation in the new
     roots (step 5 and #15), so no in-place layout migration of K23 installations is written.
3. Replace the V4.6 to V4.7.3 modules.
   - **3a** (done): remove the ten files nothing uses any more: `ki_scan_analysis_v46`, `ki_scan_category_v46`,
     `ki_scan_retry_v46`, `ki_scan_control_v473`, `ki_scan_review_v46`, `ki_scan_diagnose_v4732`, their two
     self-tests and the installers for V4.7.3 and V4.7.3.2. Installed copies on existing installations are left
     untouched, as the installer does for every file it does not list.
   - **3b**: fold the remaining old layers into the V4.8 modules from the bottom up, one layer per pull request,
     each with the golden results and the regression suite unchanged: (1) `ki_scan_text_v46`,
     `ki_scan_ocr_v46`, `ki_scan_ocr_repair_v46` into the V4.8 OCR and text code; (2) `ki_scan_quality_v46_r24`,
     `ki_scan_identity_v46_r26`, `ki_scan_final_v46` into the analysis core; (3) `ki_scan_scoring_v473` and
     `ki_scan_core_v473` (with `ki_scan_ursache_v480`'s use of it); (4) `ki_scan_v473`, `ki_scan_v46`,
     `ki_scan_v45` into the V4.8 pipeline and archive modules. `ki_scan_date_v46`, `ki_scan_names_v472`,
     `ki_scan_progress_v473` and `archive_v4` are kept and only renamed in step 4. Each folded file leaves
     `BASE_FILES` in the installer, its function moves to a `NEW_FILES` module.
4. Rename identifiers and comments module by module. Persisted names stay as they are in this step.
5. Versioned data migration to English names: backup first, dry run, verification, rollback.
6. Turn on ruff for the whole code base in CI.

## Risks to settle before step 5

- Renaming the top-level folders moves every archived PDF. File contents and file names stay unchanged.
- The NAPS2 scanner profile writes into `00_Eingang` and has to be changed together with the rename.
- Backups, shortcuts and anything else pointing to the old paths stop working.
- Rolling back to K23 must restore folder names and database.

## Category folders (settled 2026-12-28)

V5.0 has no category folders: documents are filed in one folder per sender under `H:\DigitalDocuments`, and the
category is metadata ([ADR-0004](adr/0004-one-folder-per-sender-category-as-metadata.md)). Category names stay German
as user content in the metadata. Existing category folders remain only in the read-only K14 archive.

## Coordination with V5.0 (settled 2026-12-28)

Steps 1–3 run before the V5.0 features; step 5 is done together with the V5.0 migration into the new roots
`H:\ScanToPaperless` and `H:\DigitalDocuments`, so no archived PDF of the K14 archive is moved
([ADR-0008](adr/0008-separate-v5-archive-root-and-migration.md),
[ADR-0009](adr/0009-order-of-v5-and-k24-refactoring.md)).
