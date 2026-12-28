# 0005. Local SQLite on one internal disk

- Status: Accepted (product owner, 2026-12-28: H: is an internal disk, one PC, one user)
- Date: 2026-12-28
- Issues: #2, #4, #11, #14

## Context

`ki_scan_db_v480` uses SQLite from the Python standard library with WAL, `synchronous=FULL` and `busy_timeout=15000`;
the GUI reads while the pipeline writes. The schema is versioned with `PRAGMA user_version` (currently 1) and a backup
is taken before each migration. Writes are serialised by a file lock (`base.write_lock`). WAL is not supported on
network file systems, so the drive type decides whether this design is safe.

## Decision

- Keep SQLite with WAL, `synchronous=FULL`, the single write lock and schema versioning.
- All data (inbox, originals, archive, database, logs, temp) is on the internal NTFS drive H:; one PC, one user.
- The application refuses to start if the root is on a network or removable drive (start check, #14).

## Consequences

- One disk holds everything: backup on separate media, an off-site copy and encryption become mandatory (#11, #14).
- Multi-user or network operation would need a new decision (out of scope for V5.0).
