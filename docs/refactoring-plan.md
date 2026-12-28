# Refactoring plan: English code base and coding standards (planned for K24)

## Decisions (product owner, 2026-12-28)

| Topic | Decision |
|---|---|
| Timing | After K23 has been accepted. K23 is not restructured. |
| Persisted names | Also renamed to English (database columns, JSON keys, command line parameters, folders such as `01_Fertig`), with a migration. |
| Modules from V4.6 to V4.7.3 | Replaced. The installer no longer requires them to be byte-identical. |
| User-visible texts | Stay German. |

## Starting point (K23 R2)

67 Python files with about 37,000 lines, mostly German identifiers and comments, about one third of the
functions documented, about 4,750 findings of a strict ruff run (more than half of them line length).

## Order of work

Each step ends with the regression tests and the Windows acceptance test passing.

1. Characterisation: freeze the behaviour of K23 (archive paths, file names, XMP, database content) as golden
   results on synthetic data.
2. Package structure (`src/` package with tests separated from product code); installer adapted.
3. Replace the V4.6 to V4.7.3 modules.
4. Rename identifiers and comments module by module. Persisted names stay as they are in this step.
5. Versioned data migration to English names: backup first, dry run, verification, rollback.
6. Turn on ruff for the whole code base in CI.

## Risks to settle before step 5

- Renaming the top-level folders moves every archived PDF. File contents and file names stay unchanged.
- The NAPS2 scanner profile writes into `00_Eingang` and has to be changed together with the rename.
- Backups, shortcuts and anything else pointing to the old paths stop working.
- Rolling back to K23 must restore folder names and database.

## Assumption to confirm

Category folders created from the user's configuration (for example `Finanzen/Steuern`) are user content and
stay German.
