# 0003. Originals stay unchanged; the archived copy carries the metadata

- Status: Accepted (product owner, 2026-12-28, D-04)
- Date: 2026-12-28
- Issues: #4, #8, #14

## Context

- K23 secures every inbox file in `03_Originale/<token>_Original` with exclusive create and SHA-256 before
  processing. This meets the original-protection requirement.
- `split()` rebuilds every part page by page, also a file without separator sheets, and `embed()` saves with
  `garbage=3`. A signed portal PDF loses its signature in the archive copy.
- Later corrections refuse signed, encrypted and damaged PDFs (`write_check()`).
- Goal 3 of #1 requires the category in the PDF metadata of every archived document.

## Decision

1. The original in `H:\ScanToPaperless\03_Originale` is never modified.
2. Files **with** separator sheets (own batch scans) are split as today; each part is a new PDF with full metadata.
3. Files **without** separator sheets are not rebuilt. The archive copy starts as a byte copy of the original; the
   metadata is added with an incremental save, so the original revision stays byte-identical inside the file.
4. Encrypted PDFs are not modified; they go to review (#4).
5. Signed PDFs get the incremental metadata update only if a test with a real signed sample shows the signature still
   valid for the signed revision (#4). Otherwise the signature wins: they are archived unchanged and the metadata
   stays in the database only (D-04).
6. Every write is checked: page count and page fingerprint unchanged, metadata read back equal to the database.

## Consequences

- Portal PDFs keep their signature and their exact bytes in the archive.
- The resume logic must not depend on rewriting the file: `sourcePartId` can still be stored in the incremental
  update; otherwise the journal plus SHA-256 identify a published part.
- Implementation detail for PyMuPDF: an incremental save writes into the opened file, so the byte copy is written to a
  temp file on the same volume, updated there, verified, then published with exclusive create.
