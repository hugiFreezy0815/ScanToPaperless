# 0007. Threat model

- Status: Accepted (product owner, 2026-12-28), including the accepted risks
- Date: 2026-12-28
- Issues: #14 (and #3, #4, #7, #8, #11)

## Scope and assumptions

One Windows PC, one user, local internal drive H:, local model (Ollama), private GitHub repository with Windows CI.
Inputs: own scans and PDFs downloaded from portals (bank, insurer, authorities). Portal PDFs are untrusted input.

## Assets

| Asset | Why it matters |
|---|---|
| Personal documents, originals, OCR text, metadata | Private and financial data |
| Correct name and folder | The two primary goals; a silent misfiling is a release blocker |
| Archive availability | Only one disk holds the working data |
| Integrity of program, dependencies and model | A compromised component can leak or corrupt documents |

## Threats and controls

| # | Threat | Existing control (K23) | V5 control |
|---|---|---|---|
| T1 | Document data leaves the PC | Model on `127.0.0.1`, proxy bypassed (`ki_scan_model_v480`); diagnostic export by positive list | Start check that Ollama listens only on loopback; cloud features off; network-blocked test (#7) |
| T2 | Personal data committed to GitHub or in CI artifacts | Synthetic test data; isolation guard in self-tests | Secret and PII scans in CI; only synthetic data in artifacts (#14) |
| T3 | Prompt injection changes a value (sender, date, name) | Text passed as data; schema output; sender must appear in text; document roles | Attack tests (#3); text-layer vs. render check (#7); `decide_filing()` (#13) |
| T4 | Hidden or extra text in a portal PDF | – | Compare text layer with OCR of the rendered page (#7) |
| T5 | Path injection through recognised values | `segment()` sanitiser, model returns IDs not paths | Full sanitising rules and inside-root check (#8) |
| T6 | Malicious or oversized PDF (crash, hang, memory) | Timeouts on AI calls | Review above 200 MB, 500 pages or 100 megapixels and after 60 s per page or 2 h of text recognition and analysis; a separate process tries out every PDF first. Open (#14): the program still opens the PDF itself afterwards |
| T7 | JavaScript, launch actions, embedded files | Not executed by PyMuPDF | Explicitly ignored and never extracted (#4) |
| T8 | Signature lost or document altered | Original secured; corrections refuse signed PDFs | Byte copy plus incremental metadata (ADR-0003) |
| T9 | Disk failure, theft, fire | Daily database backup with rotation; daily backup of everything with earlier states on each connected backup drive, and a warning if one is missing (`backup.py`, `backup_plan.py`) | 3-2-1 backup, off-site copy, BitLocker on H: and backups (#11) |
| T10 | Ransomware encrypts archive and backup | – | Versioned backups, one copy not permanently connected (#11) |
| T11 | Compromised dependency, language file, model or installer | `pymupdf` pinned | Hash-pinned dependencies, verified downloads, Actions pinned by SHA, model digest, signed hash manifest for packages (#14) |
| T12 | Other local process uses the unauthenticated Ollama API | Loopback only | Accepted risk for a single-user PC; documented |
| T13 | Logs or database reveal content | No document text in logs; diagnostic positive list | Remove stored full text with the search (D-05); a test checks the logs, which are deleted after 90 days |

## Accepted risks

- T12 (local processes can reach Ollama) on a single-user PC.
- T7: the archive copy of a portal PDF keeps its scripts, actions and attachments, because removing them would break the
  signature and the original bytes (ADR-0003). KI-Scan never runs or extracts them, but a PDF viewer might. Keep the viewer
  up to date and switch off JavaScript in it. (Added 2026-12-31 with #4.)
- T6: the limits are constants, not settings as #14 asks, because older versions refuse to start with an unknown setting,
  for example after a rollback.
- Signed PDFs whose viewer rejects incremental updates keep their category in the database only (D-04).
