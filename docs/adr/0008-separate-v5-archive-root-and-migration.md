# 0008. Separate V5 archive root and migration from V4.8

- Status: Accepted (product owner, 2026-12-28, D-06)
- Date: 2026-12-28
- Issues: #12, #15

## Context

The K14 production archive at `H:\KI-Scan\01_Fertig` uses category folders. #1 requires the legacy archive to stay
unchanged and legacy documents to enter V5 only as copies through the inbox. K23 already derives its root from the
program folder or `KI_SCAN_ROOT` and runs test installations in their own root (`H:\KI-Scan-Test`).

V4.8 state that V5 needs: sender register `namen_v472.json` (confirmed variants), short names `kurznamen_v480.json`,
name profiles `namensprofile_v480.json`, learned rules and observations in SQLite, user categories
`kategorien_benutzer_v480.json`, open reviews in `02_Pruefen` with sidecars of several formats, settings.

## Decision

- The program runs in a new root `H:\ScanToPaperless` with its own `00_Eingang`, `02_Pruefen`, `03_Originale`,
  `04_Protokolle`, `05_Temp` and database.
- Filed documents live in a separate archive root `H:\DigitalDocuments` (sender folders, optional year level).
  The archive root is a setting; every write is checked to stay inside it. Both roots must be on the same volume,
  so publishing stays an atomic same-volume rename (start check, #14).
- The K14 root is opened read-only by the migration and never written to.
- Migration (#15) copies and converts: sender identities and confirmed variants, short names, confirmed rules (marked
  "migrated", revocable), the category list from routes and user categories, settings that still apply. Unconfirmed
  items become proposals. Open reviews are re-fed through the inbox.
- Dry run first with a report; real run only after confirmation; idempotent.
- Legacy documents are copied into the V5 inbox in controlled batches after the acceptance sample (#12).
- Rollback = stop V5 and keep using the K14 root.

## Consequences

- No mixed folder structure; no V5 tool can change a legacy file.
- Disk space for copies of re-fed legacy documents (originals plus archive copies) must be planned.
- The NAPS2 scanner profile has to point to `H:\ScanToPaperless\00_Eingang` when V5 goes live.
- K23 derives the archive as `<root>\01_Fertig` (`fertig()`, `gehoert_zu()`); these become the configurable
  archive root.
- Backups (#11) cover both roots.
