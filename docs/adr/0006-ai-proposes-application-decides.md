# 0006. The AI proposes, the application decides

- Status: Accepted (product owner, 2026-12-28)
- Date: 2026-12-28
- Issues: #2, #7, #8, #13

## Context

K23 already separates proposals from decisions in many places: the model returns route IDs and evidence, never
paths (`archive_v4`); rules from pre-analysis are hints only (`ki_scan_rules_v480`); names are rule-based without AI
(`ki_scan_naming_v480`). The decision "file or review" is, however, spread over status checks in
`ki_scan_v480.analyse_steps`, `destination()` and later checks that set `row['freigabe']`
([inventory, section 2](../architecture/v5-code-inventory.md)).

## Decision

Responsibilities per step (V5 target; K23 module in brackets where it exists):

| Step | Proposes | Decides | Reports the real result |
|---|---|---|---|
| Secure original | – | Intake (`ki_scan_v480`) | SHA-256 of copy and source, batch journal |
| Split | QR detection (`ki_scan_v473`) | Intake: exact QR content only | Journal: parts and page ranges |
| Text | OCR and text layer (`ki_scan_ocr_v480`) | OCR stage: text layer used only if it matches the rendered page (#7) | Page sources in the database |
| Sender | AI (`ki_scan_core_v480`), pre-analysis, document roles (`ki_scan_rollen_v480`) | Identity matching against confirmed register entries (`ki_scan_names_v472`) | Field status and evidence (#5) |
| Document type, date, subject | AI with evidence | Validation against vocabulary, date rules, evidence in text (#6, #7) | Field status and evidence |
| Category | Confirmed rules, AI proposal | Category resolver (#6) | Category status (non-blocking) |
| Name and folder | – | Naming engine, deterministic (#8) | Preview |
| File or review | – | **One pure function `decide_filing()`** with reason codes (#13) | Decision record with inputs and rule version |
| Write | – | Archive writer: temp file, verify, exclusive create (`ki_scan_v480.publish`) | Real path and SHA-256 compared with the preview (#8) |
| Learning | User confirmation | Rule store (`ki_scan_learning_v480`) | Versioned rule history (#9) |

Rules:

- AI output never triggers a file-system action and never becomes a path component without the naming engine.
- `decide_filing()` has no side effects and is the only place that can send a document to the archive `H:\DigitalDocuments`.
- The AI's self-reported confidence is never a sufficient condition.

## Consequences

- The scattered checks in `ki_scan_v480` are replaced by field statuses plus one decision function; reason codes stay
  compatible with the K23 codes where they exist (`DOKUMENTART_NICHT_BELEGT`, `PFAD_ZU_LANG`, `OCR_WIDERSPRUCH`,
  `ABSENDER_BESTAETIGEN`).
- `KATEGORIE_OFFEN` becomes the non-blocking `CATEGORY_UNCONFIRMED`.
