# Architecture decision records

One file per decision, numbered, never renumbered. A decision that changes later gets a new record that supersedes
the old one; the old record stays.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-application-owns-a-plain-folder-archive.md) | The application owns a plain folder archive | Accepted |
| [0002](0002-database-is-the-source-of-truth.md) | The database is the source of truth; PDF metadata is a portable copy | Accepted |
| [0003](0003-originals-unchanged-archived-copy-carries-metadata.md) | Originals stay unchanged; the archived copy carries the metadata | Accepted |
| [0004](0004-one-folder-per-sender-category-as-metadata.md) | One folder per sender; the category is metadata | Accepted |
| [0005](0005-local-sqlite-on-one-internal-disk.md) | Local SQLite on one internal disk | Accepted |
| [0006](0006-ai-proposes-application-decides.md) | The AI proposes, the application decides | Accepted |
| [0007](0007-threat-model.md) | Threat model | Accepted |
| [0008](0008-separate-v5-archive-root-and-migration.md) | Separate V5 archive root and migration from V4.8 | Accepted |
| [0009](0009-order-of-v5-and-k24-refactoring.md) | Order of V5 and the K24 refactoring | Accepted |
| [0010](0010-repository-layout-before-package-imports.md) | Repository layout before package imports | Accepted |

Records 0001–0009 were accepted by the product owner on 28 Dec 2026 (see the V5.0 issues #1 and #2 and PR #16),
record 0010 on 29 Dec 2026. New records start as **Proposed** until the product owner accepts them.

## Template

```markdown
# NNNN. Title

- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD
- Issues: #n

## Context
Why a decision is needed; facts from the code.

## Decision
What we do.

## Consequences
What becomes easier or harder; follow-up work.
```
