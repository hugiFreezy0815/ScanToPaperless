# 0004. One folder per sender; the category is metadata

- Status: Accepted (product owner, 2026-12-28)
- Date: 2026-12-28
- Issues: #1, #6, #8, #13

## Context

K23 files by category route: `kategorien.json` defines 34 folder templates such as `Finanzen/Bank/{entity}`,
`Arbeit/{entity}/Lohnabrechnungen` or `Autos/{entity}/Kauf`. The category is an extra classification that is often
ambiguous; by default an uncertain category sends the document to review (`kategorie_unsicher = 'pruefen'`).

The product owner wants the solution that files at least 90 % of documents automatically and is easiest to search in
the file system, and requires the category in the PDF metadata.

## Decision

- Folder: `H:\DigitalDocuments\<sender short name>\`, plus `<year>\` only if the year option is enabled (archive
  root from ADR-0008). Folder names are readable, with spaces and umlauts (D-01). No category, document
  type, object or month folders.
- Category: two levels (main and detail category) from a configurable list derived from the K23 routes
  ([inventory, section 6](../architecture/v5-code-inventory.md)). Written into the PDF metadata (XMP and PDF Info
  `Keywords`) and the database.
- Determination order: confirmed rule for sender and document type → confirmed default of the sender → AI proposal.
  Keywords alone never decide.
- The category never blocks filing; an unconfirmed category is listed for later confirmation (D-03).

## Consequences

- The sender, already needed for the file name, decides the folder: no additional error source.
- A category change only updates metadata; the file never moves.
- Vehicle documents are filed under the issuing sender; the vehicle becomes an object reference (D-07).
- The K24 refactoring plan's assumption about German category folders is updated (D-10).
