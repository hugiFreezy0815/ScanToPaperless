# 0002. The database is the source of truth; PDF metadata is a portable copy

- Status: Accepted (product owner, 2026-12-28)
- Date: 2026-12-28
- Issues: #5, #8, #11

## Context

K23 keeps document data in three places: XMP in the PDF (own namespace, about 40 fields such as `provider`,
`documentType`, `category`, `subcategory`, `fieldProvenance`, `sourcePartId`), the SQLite database
(`Programm/ki_scan_v480.sqlite`, index rebuilt from XMP) and JSON registers (names, short names, rules). The archive
index is described as a cache that is rebuilt from the PDFs (`Install_KI_Scan_V480.DATA_FILES` comment).

V5 adds a decision history per field and check run (#5) that does not fit into XMP, and requires the category in
the PDF (goal 3 of #1).

## Decision

- The database is binding for fields, statuses, decision history, rules and configuration versions.
- The PDF metadata holds a portable copy of the core fields and the category (field list in #8), so the archive is
  understandable without the application.
- After every write the metadata is read back and compared with the database. A consistency check (on demand and in
  the monthly fixity job of #11) reports every difference; the database value wins, and a correction goes through the
  journaled change path.
- The JSON registers move into the database during the K24/V5 migration (D-09), with an export for backup (#11).

## Consequences

- Rebuilding the database from the PDFs alone is no longer complete (history is lost), so database backups are
  mandatory (#11).
- XMP can be smaller: provenance details stay in the database; only a document ID and a reference remain in the PDF.
- The decision history (`history.py`, #5) has its own version number in the table `meta` instead of raising
  `PRAGMA user_version`: programs up to K23 refuse a database with a newer schema, so a rollback would fail. Every run
  is also kept in the journal of its batch or correction, or in the request for the reanalysis, from where it can be
  restored.
- Restore tests check that PDF metadata and database agree (#11).
