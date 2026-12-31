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
     self-tests and the installers for V4.7.3 and V4.7.3.2. Installed copies on existing installations were left
     untouched at first; since step 4 the update removes them.
   - **3b**: remove the remaining old layers **from the top down**, one item per pull request, each with the golden
     results and the regression suite unchanged. Delete what V4.8 does not use; move only what it does use:
     1. (done) Move the helpers `ki_scan_v480` still took from `ki_scan_v473` into `ki_scan_v480` (`is_marker`,
        `folder_reason`, `note_folder_problem`, `review_record`, `REASON_CODES`, `FIELDS`, `precision_of`;
        `inspect_page` was then imported directly from `ki_scan_ocr_v46`), then delete `ki_scan_v473` and
        `ki_scan_scoring_v473`.
     2. (done) Drop the V4.7.3 comparison from `ki_scan_ursache_v480`, then delete `ki_scan_core_v473`. The analysis
        tool stays; its anonymous report has the new format `ursachenanalyse-2`. `tests/unit/test_cause_analysis.py`
        runs its self-test, which nothing did before.
     3. (done) Move what V4.8 used from `ki_scan_v45` and `ki_scan_v46`, then delete both: publishing, log and folder
        choice into `ki_scan_v480`; `clean`, `date_value`, `title` and the path check into `ki_scan_naming_v480`; the
        XMP namespace into `ki_scan_base_v480`. `v46.atomic_json` is now `create_json`, because it never replaces a
        file. `tests/unit/test_filing.py` covers "never overwrite" and interrupted writes.
     4. (done) Move what V4.8 used from `ki_scan_final_v46`, `ki_scan_identity_v46_r26` and `ki_scan_quality_v46_r24`,
        then delete all three. The prompts, the check of the proposals and the original date text are in the analysis
        core. Text evidence, bounded requests and the Ollama connection are in the new `analysis_basics`, because the
        model transport, progress, names and naming modules need them too and must not depend on the core. The
        prompts are unchanged; `tests/unit/test_analysis_basics.py` pins them by hash. `ki_scan_names_v472` and
        `ki_scan_progress_v473` only changed an import, so they are in `NEW_FILES` now. Nothing imports
        `ki_scan_ocr_repair_v46` any more; item 5 removes it.
     5. (done) Delete `ki_scan_ocr_repair_v46` (unused), `ki_scan_ocr_v46` and `ki_scan_text_v46`. V4.8 used only the
        test for nearly blank pages (now `near_blank` in `ki_scan_ocr_v480`) and the division of a page into excerpts
        (now `windows` in `analysis_basics`). Step 3b is complete.

     `ki_scan_date_v46`, `ki_scan_names_v472`, `ki_scan_progress_v473` and `archive_v4` were kept and renamed in step 4.

     **Rule for old files:** the installer compares every file in `BASE_FILES` with the installed copy and refuses
     the upgrade if they differ (`preflight`). A deleted file leaves `BASE_FILES`. A file that has to be edited, for
     example because a module it imports moves, goes from `BASE_FILES` to `NEW_FILES` in the same pull request. In both
     cases its entry in `BASIS` (`Selbsttest_K22.py`) is removed. This is why the order is top down: bottom up,
     every file above the folded layer would have to be edited first.
   - **Build name (done):** `main` has its own build ID `V480-K24-20261229`, package name and control script
     (now `KI-Scan.ps1`), because a rollback skips backups of the same build. The date is the day the ID was
     introduced. Give every package that is really installed a build ID of its own; `tests/unit/test_build_id.py`
     checks that all files agree.
4. Rename identifiers and comments module by module. Persisted names stay as they are in this step.
   - **File names** (done): Git keeps the versions, so the file names have no version and build suffixes any more
     (`ki_scan_base_v480` is now `ki_scan_base`). Three names say what the file does: `archive_routing` (was
     `archive_v4`), `ki_scan_gui_archive` (was `..._k15_v480`) and `ki_scan_gui_reanalysis` (was `..._k16_v480`).
     `Selbsttest_K22`, `Selbsttest_K23` and `Test_K18_T_Ordnervorschau` keep the name of the work package they test.
   - The update backs up the files with old names (`RENAMED` in the installer) and the V4.6 to V4.7.3 files without a
     successor (`REMOVED`), installs the new names and then removes the old ones. A rollback brings them back.
     `ci/upgrade_paths.py` proves this for K14, K22 and K23, also for an update that is interrupted.
   - A rollback to V4.7.3 uses the backup of the first V4.8 installer, which did not list every V4.7.3 file. The missing
     ones, for example `ki_scan_control_v473`, come from the backup of the update that removed them.
   - Use the K24 package for a rollback. The K23 package restores K23 as well, but does not know the new names and leaves
     those files unused in the program folder. The next K24 update recognises this and cleans up. Never use the K23
     package to go back to V4.7.3: it cannot bring back the files mentioned above. A rollback with the K24 package
     repairs that.
   - Start files (`KI-Scan-V480-*.cmd`, used by shortcuts) and data files in an installation (`ki_scan_v480.sqlite`,
     settings, learned rules) keep their names until step 5.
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
