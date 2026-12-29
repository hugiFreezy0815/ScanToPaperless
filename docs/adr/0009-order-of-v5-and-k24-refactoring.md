# 0009. Order of V5 and the K24 refactoring

- Status: Accepted (product owner, 2026-12-28, D-09, D-10)
- Date: 2026-12-28
- Issues: #2; [refactoring plan](../refactoring-plan.md)

## Context

The K24 refactoring plan (product owner, 2026-12-28) is scheduled after the K23 acceptance: golden results,
package structure, replacing the V4.6–V4.7.3 modules, English identifiers, a migration of persisted names (including
top-level folders), and ruff for the whole code base. V5 changes the same modules. Doing both independently means
two large rewrites of the same code and two archive migrations.

## Decision

1. ~~Finish the K23 acceptance (unchanged).~~ Dropped by the product owner on 2026-12-29: the software is not in
   productive use, so the refactoring starts directly; the golden results (`tests/characterisation/`) protect the
   K23 behaviour.
2. K24 steps 1–3: characterisation (golden results), package structure, replacement of the V4.6–V4.7.3 modules.
   The V5 reference tests (#3) start here and reuse the golden results.
   Refined by [ADR-0010](0010-repository-layout-before-package-imports.md): only the repository layout (2a) is done
   here; package imports and the installed layout (2b) come with the V5.0 installer (point 4).
3. V5 features (#4–#13) on the cleaned modules, written in English to CONTRIBUTING.md.
4. One combined migration (#15 together with K24 step 5): new roots `H:\ScanToPaperless` and `H:\DigitalDocuments`
   with English persisted names, registers and rules converted, K14 root `H:\KI-Scan` untouched (ADR-0008).
5. K24 step 6 (ruff for everything) as part of the V5 CI baseline (#14).

## Consequences

- Product owner input (2026-12-29): the software was not trusted in use, mainly because of wrong names or
  folders, slow processing and too many reviews. Priority order for V5: (1) correct file names and folders,
  (2) fewer unnecessary reviews, (3) speed. When (1) and (2) conflict, correctness wins: an extra review is
  acceptable, a wrong name or folder is not. Speed only has to stay within the #14 budget (not slower than K23).
  V5 is measured against the K23 baseline in #3 on these points.
- The K24 plan's risk "renaming the top-level folders moves every archived PDF" disappears: the new root is created
  with the new names, legacy files are not moved.
- The K24 assumption that category folders stay German is replaced by ADR-0004 (no category folders).
- The refactoring plan needs an update after this record is accepted.
