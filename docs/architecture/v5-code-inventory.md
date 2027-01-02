# V5.0 code inventory (issue #2)

Status: draft for review · 28 Dec 2026 · baseline for V5.0 work

This document describes the K23 code as it is, decides per module whether V5.0 reuses, changes or removes it, and
lists everything hard-coded or out of scope. Decisions that need the product owner are in
[v5-deviations-and-open-decisions.md](v5-deviations-and-open-decisions.md); binding decisions are in
[../adr/](../adr/README.md).

## 1. Baseline

| Item | Value |
|---|---|
| Version / build | KI-Scan V4.8.0, build K23 (`V480-K23-20261223`), test candidate; production runs K14 (`d00c600`) |
| Baseline commit for #2 | `1c26583` (code upload); inventory checked against `7ee7976` (CI and documentation changes only, no product code changes) |
| Product code | 47 modules reachable from the product entry points (see section 3) |
| Regression tests (Linux, `--portable`) | 153 passed, 0 failed, 8 not run (need tkinter or real Windows publishing); exit code 4 = "incomplete" by design |
| Windows acceptance (CI) | Run on `1c26583`: success |

## 2. Processing pipeline today

Entry point `ki_scan.process()` (one batch) and `process_group()` (up to 20 waiting files, K23):

| Step | What happens | Module(s) |
|---|---|---|
| 1. Secure original | Copy the inbox file to `03_Originale/<token>_Original` with exclusive create, compare SHA-256 of source and copy, open a batch journal | `ki_scan.publish`, `ki_scan_base.BatchJournal` |
| 2. Split | *Since V5 #4 a part without separator is a byte copy.* K23: split at QR separator sheets (exact QR content). **Every** part, also a PDF without separator, is rebuilt page by page into a new PDF (`insert_pdf`) | `ki_scan.split`, `ki_scan_v473` |
| 3. OCR stage | Classify each page (blank, digital, scan); OCR scans with Tesseract (TSV, 300 dpi, parallel) before the first AI call | `ki_scan_ocr` |
| 4. Pre-analysis without AI | Known senders from the register, headings, document type hints, date candidates, vehicle names. Hints only; never confirm a field | `ki_scan_rules`, `ki_scan_rollen` |
| 5. AI phase A / B | `qwen3.5:9b` for all documents, `qwen3.5:27b` only for open fields; cross-check with four verdicts (confirmed, neutral, uncertain, contradiction) | `ki_scan_core`, `ki_scan_model`, `analysis_basics` |
| 6. Sender identity | Register match; only orthographic variants are merged automatically, legal forms never | `ki_scan_names` |
| 7. Category and folder | Category route chosen from `kategorien.json` (34 routes); folder = route template with `{entity}` | `ki_scan_categories`, `archive_routing`, `ki_scan.destination` |
| 8. File name | Rule-based, no AI: `YYYY-MM-DD_<Sender>_<DocType>-<Subject>.pdf`, short-name register, length budget 60/80, collision suffix `_002` | `ki_scan_naming` |
| 9. Metadata | XMP (own namespace `legacy.NS`) plus PDF Info fields; full rewrite with `save(garbage=3)`; read-back check | `ki_scan.embed` |
| 10. Publish or review | Exclusive create in the target folder (`01_Fertig/...`) or `02_Pruefen` with a review sidecar; journal entry; inbox file removed only if byte-identical to the secured original | `ki_scan.publish` |
| 11. Learning | Automatic observation per document ID; rules only after confirmation | `ki_scan_learning`, `ki_scan_names` |

Resume after a crash: the batch journal plus the `sourcePartId` stored in XMP (`published_index`) detect parts that
were already published (`ki_scan.complete_part`).

### Where "file automatically or review" is decided today

The decision is spread over several places (motivation for #13):

- `row['status']` not in `core.VALID` (AI/cross-check result) → review (`ki_scan.analyse_steps`, line ≈527).
- `category_status == 'PENDING'` or `archiveStatus == 'pending'` → review with code `KATEGORIE_OFFEN`
  (`ki_scan.destination`). In V5 the category never blocks (D-03).
- `row['freigabe']` set by later checks, e.g. `DOKUMENTART_NICHT_BELEGT`, `PFAD_ZU_LANG` → review.
- A missing date does **not** block: the document is filed with the placeholder prefix `0000-00-00_` and added to
  the supplement list (`supplement_add`; reason is the date code, e.g. `DATUM_KEINE_KANDIDATEN`, else `DATUM_OFFEN`); the XMP date stays empty with status `DATE_PENDING`
  (golden cases C09 and C14 in `tests/characterisation/`).

## 3. Module inventory

**File names:** since refactoring step 4 the names have no version. `ki_scan_base_v480` is now `ki_scan_base`, and so on;
`archive_v4` became `archive_routing`, `ki_scan_gui_k15_v480` became `ki_scan_gui_archive` and `ki_scan_gui_k16_v480`
became `ki_scan_gui_reanalysis`. The ADRs still use the old names. The commit history has the complete list.
Removed modules are listed under the name they had.

Reachability was computed from the import graph (static `import` statements) starting at the product entry points
`ki_scan`, `ki_scan_gui`, `ki_scan_control`, `ki_scan_diagnose`, `ki_scan_benchmark`,
`ki_scan_ursache` and `Install_KI_Scan`.

**Correction to the earlier review:** the version suffixes the files had did not mean parallel copies. V4.8 is built in layers on
top of the V4.7.3, V4.6 and V4.5 modules and imports them. Only six modules were unused (section 3.8). Replacing the
older layers is step 3 of the [K24 refactoring plan](../refactoring-plan.md).

Decision values: **Reuse** (keep behaviour, adapt only interfaces), **Change** (V5 changes behaviour), **Replace**
(fold into a V5 module, then delete), **Remove** (delete), **Tool** (keep as developer tool).

### 3.1 Orchestration and control

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan` | 1808 | Batch pipeline (section 2), group processing, re-analysis, evaluation | **Change:** extract the filing decision into one function; sender-folder destination; non-blocking category; no page rebuild for single-part PDFs | #4, #8, #13 |
| `ki_scan_v473` | 641 | V4.7.3 pipeline; its helpers moved to `ki_scan` | **Removed** (step 3b) | K24-3 |
| `ki_scan_v46` | 210 | V4.6 pipeline; folder choice and `create_json()` moved to `ki_scan`, date and title helpers to `ki_scan_naming` | **Removed** (step 3b); folder choice superseded by #8 | K24-3, #8 |
| `ki_scan_v45` | 269 | V4.5 pipeline; `publish()` (exclusive create, same-volume rename, never overwrite; Windows only) and the log moved to `ki_scan`, the XMP namespace to `ki_scan_base` | **Removed** (step 3b); reuse the `publish()` semantics in the V5 archive module | K24-3, #4 |
| `ki_scan_control` | 544 | Manual Windows starter: watcher, stop, status, resume, reset | **Reuse** | – |
| `ki_scan_progress` | 175 | Progress display, AI call measurement | **Reuse** | #3 |

### 3.2 Recognition

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_ocr` | 984 | Page classification, Tesseract OCR, OCR conflict check, **writing a text layer** (`embed_text_layer`) | **Change:** keep recognition; remove or disable text-layer writing (out of scope) | #7 |
| `ki_scan_ocr_v46` | 97 | OCR quality triage; the test for nearly blank pages moved to `ki_scan_ocr` | **Removed** (step 3b) | K24-3 |
| `ki_scan_ocr_repair_v46` | 122 | Targeted OCR for analysis only; unused since step 3b item 4 | **Removed** (step 3b) | K24-3 |
| `ki_scan_rules` | 835 | Rule-based pre-analysis: register hits, headings, `DOC_TYPES` tuple, date candidates, vehicle codes | **Change:** document types from the configurable vocabulary; vehicle becomes an object reference | #6, #7 |
| `ki_scan_rollen` | 195 | Document roles (letterhead, address field, salutation, signature); flags a "sender" that only appears as recipient | **Reuse** – matches #7 "sender from context" | #7 |
| `ki_scan_model` | 278 | Ollama client on `127.0.0.1:11434`, proxy bypass, JSON schema output, timeouts, retries, prompt caching | **Reuse**; add model digest pinning and start check | #7, #14 |
| `ki_scan_core` | 1805 | Analysis core: field escalation 9b → 27b, cross-check verdicts, date roles | **Reuse**; return explicit field statuses for #13 | #5, #13 |
| `ki_scan_core_v473` | 715 | V4.7.3 analysis core, last used by `ki_scan_ursache` | **Removed** (step 3b) | K24-3 |
| `ki_scan_identity_v46_r26` | 342 | V4.6 identity-first analysis; prompts and proposal check moved to `ki_scan_core`, bounded requests to `analysis_basics` | **Removed** (step 3b) | K24-3 |
| `ki_scan_final_v46` | 180 | V4.6 analysis; the original date text moved to `ki_scan_core` | **Removed** (step 3b) | K24-3 |
| `ki_scan_quality_v46_r24` | 291 | V4.6 quality trial; text evidence and the Ollama connection moved to `analysis_basics` | **Removed** (step 3b) | K24-3 |
| `analysis_basics` | 144 | Text evidence, bounded requests, Ollama connection; shared by core, model, progress and naming | **Reuse** | – |
| `pdf_update` | 146 | Changes a PDF by appending to a byte copy, so that the original bytes and a signature stay intact (ADR-0003); used by every place that writes metadata or a text layer | **Reuse** | #4 |
| `pdf_check` | 181 | Size and time limits; tries out a PDF in a separate process, so that a hang or crash in MuPDF sends the file to review instead of stopping the program | **Reuse** | #14 |
| `possible_duplicates` | 76 | Compares a document with others of the same date and sender, filed or in review; nearly the same text sends it to review with the name of the other document | **Reuse** | #4, #13 |
| `history` | 560 | Decision history in the program database: per run and field the value, status, source, candidates, check and correction; restored from the journals if the database is lost | **Reuse** | #5 |
| `document_types` | 272 | Controlled list of document types with synonyms and the period rule; maps the AI's words to one entry or to review. On in a new installation, elsewhere off until turned on, because rules of a V4.8 archive use free texts | **Reuse** | #6 |
| `archive_location` | 141 | Where the filed documents are: `01_Fertig` or a separate folder (D-06), with the checks that protect it | **Reuse** | #8 |
| `sender_folders` | 242 | One readable folder per sender, optionally per year, and the register that keeps it stable (ADR-0004); category as metadata | **Reuse** | #8 |
| `sender_folder_move` | 61 | Moves filed documents on request after a new short name or a change of the year option | **Reuse** | #8 |
| `sender_folders_gui` | 85 | Buttons for the sender folders | **Reuse** | #8 |
| `pdf_fields` | 42 | Cleaned metadata values and the standard PDF fields (title, author, subject, keywords) | **Reuse** | #8, #14 |
| `name_template` | 89 | Template for the last part of a file name (document type, subject, fixed words), and the longest path | **Reuse** | #8 |
| `name_template_gui` | 51 | Template with a preview while typing, and the longest path | **Reuse** | #8 |
| `stored_file` | 25 | Compares a stored file with the approved folder and name; a difference goes to review or undoes the correction; after an interrupted run it is only reported | **Reuse** | #8 |
| `filing_decision` | 72 | The rules that decide whether a document is filed automatically or goes to review, without side effects | **Reuse** | #13 |
| `hidden_text` | 149 | Finds text that the program reads but a person cannot see; on pictures by comparing the used values with the text recognition | **Reuse** | #13, #7 |
| `set_aside` | 46 | Takes a document out of review without filing it, with a reason; can be undone | **Reuse** | #9, #4 |
| `set_aside_gui` | 49 | Its buttons on the review tab, and the one that opens the document to compare with | **Reuse** | #9 |
| `category_review` | 79 | Confirms or changes the category of filed documents; changes the metadata only | **Reuse** | #9 |
| `category_review_gui` | 102 | Its window, opened from the tab for additions | **Reuse** | #9 |
| `name_pattern` | 191 | Patterns for the subject by sender and document type, confirmed by the user | **Reuse** | #9 |
| `name_pattern_gui` | 48 | Its dialogs, opened from the review and the list of rules | **Reuse** | #9 |
| `date_rule` | 157 | Date taken from behind a label that the user confirmed, by sender and document type | **Reuse** | #9 |
| `date_checks` | 66 | Checks that a date has to pass: future, other meaning by its label, year with two digits | **Reuse** | #6 |
| `configuration` | 170 | Checks all configuration files before a run and names the version in use | **Reuse** | #6 |
| `model_versions` | 64 | Notices that an AI model was replaced under the same name | **Reuse** | #7 |
| `local_environment` | 59 | Checks the drive of the documents, and that only this PC can reach the local AI | **Reuse** | #14 |
| `log_files` | 50 | Log of each day, with a limit for its size and age | **Reuse** | #14 |
| `folder_access` | 78 | Who can open the folders with the documents; used by the installer | **Reuse** | #14 |
| `backup` | 342 | Backup with all earlier states on another drive, and the way back into empty folders | **Reuse**; the older full backup in `ki_scan_betrieb` goes | #11 |
| `backup_plan` | 193 | Backup drives from a configuration file, daily backup in a process of its own, warnings | **Reuse** | #11 |
| `backup_gui` | 145 | State of the backups and the window for their drives | **Reuse** | #11 |
| `date_rule_gui` | 52 | Its dialogs, opened from the review and the list of rules | **Reuse** | #9 |
| `rule_scope` | 39 | Which documents a rule is for, also after a rename | **Reuse** | #9 |
| `rule_dialogs` | 35 | Second confirmation, for all kinds of rules | **Reuse** | #9 |
| `rule_changes` | 121 | Switches rules off and on, revokes and replaces them; each step with time and reason | **Reuse** | #9 |
| `rule_list_gui` | 118 | The list of rules on the tab Kategorien | **Reuse** | #9 |
| `review_fields` | 71 | What is open in a document in review, why, and where it stands in the PDF | **Reuse** | #9 |
| `review_gui` | 499 | The review tab: name and folder first, then the open fields | **Reuse** | #9 |
| `page_preview` | 114 | Page preview of all windows, marks a text | **Reuse** | #9 |
| `sender_names` | 71 | What a decision about the name of a sender means for later documents | **Reuse** | #9 |
| `sender_names_gui` | 201 | Tab for senders, short names, and the sender in the review | **Reuse** | #9 |
| `document_types_gui` | 113 | Tab to edit the list | **Reuse** | #6 |
| `ki_scan_text_v46` | 81 | Text windows; moved to `analysis_basics` | **Removed** (step 3b) | K24-3 |
| `ki_scan_date` | 91 | Date evidence recognition | **Reuse** | #6 |

### 3.3 Identity, categories, learning, naming

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_names` | 735 | Sender register: confirmed vs. automatic variants; legal forms and location suffixes never merged | **Reuse** – core of #9 | #9 |
| `ki_scan_learning` | 256 | Three learning states (observation, proposal, confirmed rule) stored in SQLite | **Reuse**; add rule types (naming pattern, date rule, category per sender and type) | #9 |
| `ki_scan_categories` | 490 | Category routes, user subcategories, `MAIN_HINTS` keyword lists, Swiss pension templates | **Change:** becomes the category list for metadata (main/detail); no folder paths; keywords never decide | #6 |
| `archive_routing` | 130 | Route validation, model returns route IDs not paths, `segment()` folder-name sanitiser, reserved names | **Change:** keep the sanitiser, drop route paths | #8 |
| `ki_scan_naming` | 518 | Rule-based file names, short names, length budget, legal-form removal, payroll profile, vehicle part, free name with `_002` | **Reuse**; vocabulary and profiles configurable; per-sender naming pattern | #6, #8, #9 |

### 3.4 Archive, storage, journals

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_archive` | 1433 | One change path for all corrections (`plan()`/`apply()` as journaled transactions), archive index, bulk correction, Explorer reconciliation, `write_check()` (refuses signed, encrypted, damaged PDFs), `write_pdf()`, post-OCR job, **search** | **Change:** keep the change path; remove search and post-OCR; sender-folder logic | #8, #9 |
| `ki_scan_base` | 1293 | Root path, settings with validation (`DEFAULTS`, `CHOICES`, `RANGES`), write lock, install lock, batch and correction journals | **Reuse** | #4 |
| `ki_scan_db` | 737 | SQLite (WAL, `synchronous=FULL`, `busy_timeout`), schema version via `PRAGMA user_version` with backup before migration, backup rotation, **FTS5 full-text index** | **Reuse**; drop FTS5 and stored full text | #5, #11 |
| `ki_scan_temp` | 133 | Job folders under `05_Temp`; deletes only what it created itself | **Reuse** | #4 |
| `ki_scan_ids` | 129 | Adds missing document IDs (inventory → preview → confirmation) | **Reuse** for #15 | #15 |
| `ki_scan_betrieb` | 514 | Start checks: unreachable or unexpectedly empty archive never treated as empty; external moves detected | **Reuse** | #4 |
| `ki_scan_bestand` | 761 | Legacy indexing, consistency check, controlled re-analysis | **Reuse** as input for #15 | #15 |
| `ki_scan_bestandspruefung` | 236 | Read-only check that a migration loses nothing | **Reuse** for #15 | #15 |

### 3.5 User interface and corrections

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_gui` | 838 | Tkinter window: status, review, supplements, names, senders and folders, undo, settings | **Change:** review screen per #9, category confirmation list | #9 |
| `ki_scan_gui_archive` | 1161 | Archive view **with search**, categories, settings forms | **Change:** remove search view; category list editing | #6, #9 |
| `ki_scan_gui_reanalysis` | 794 | Archive re-analysis, database maintenance | **Reuse** | #11, #15 |
| `ki_scan_actions` | 880 | Correction transactions, review processing, undo with conflict detection | **Reuse** | #9 |

### 3.6 Diagnostics, measurement, tools

| Module | Lines | Responsibility | V5 decision |
|---|---:|---|---|
| `ki_scan_diagnose` | 1111 | Diagnostic export by positive list (no document content) | **Reuse** |
| `ki_scan_scoring` | 167 | Comparison with confirmed reference values | **Reuse** for #3 |
| `ki_scan_scoring_v473` | 203 | V4.7.3 re-scoring, used only by `ki_scan_v473` | **Removed** (step 3b) |
| `ki_scan_benchmark` | 250 | OCR benchmark, text-layer probe | **Tool** (drop text-layer probe) |
| `ki_scan_ursache` | 943 | Root-cause analysis of real runs | **Tool**; V4.7.3 comparison removed (step 3b) |

### 3.7 Installer and tests

| File | Role | V5 decision |
|---|---|---|
| `Install_KI_Scan.py` (1419) | Install, migrate (`M480-01` … `M480-14`), backup, staging, rollback; ships `NEW_FILES` | **Change:** V5 migration (#15), hash manifest (#14) |
| `KI-Scan.ps1` | Package check, test install, backup, rollback, measurement | **Change** for V5 |
| `Selbsttest_KI_Scan.py`, `Selbsttest_K22.py`, `Selbsttest_K23.py`, `Selbsttest_Pruefbericht.py`, `Selbsttest_Diagnose.py`, `Selbsttest_Kategorien.json` | Regression tests with isolation guard (fails on any access to a real installation) | **Reuse**; extend for V5 |
| `Pruefskript.py`, `Messlauf.py`, `Dauerlauf.py`, `Testdaten.py`, `Test_*.py` | Windows check, measurement against the real model, long-run, test data, focused regressions | **Reuse**; `Messlauf` is the basis of the #3 comparison |

### 3.8 Unused code

All removed in refactoring step 3a. Old installations are not updated (D-14).

| Module | Finding | V5 decision |
|---|---|---|
| `ki_scan_analysis_v46` | Not imported anywhere | **Removed** (step 3a) |
| `ki_scan_category_v46` | Not imported anywhere | **Removed** (step 3a) |
| `ki_scan_retry_v46` | Not imported anywhere | **Removed** (step 3a) |
| `ki_scan_control_v473` | Not imported anywhere (replaced by `ki_scan_control`) | **Removed** (step 3a) |
| `Install_KI_Scan_V473.py`, `Install_KI_Scan_V4732.py` | Old installers | **Removed** (step 3a) |
| `ki_scan_review_v46` | Imported only by `Selbsttest_KI_Scan_V473.py`; still shipped in `BASE_FILES` and hash-checked in `Selbsttest_K22.py` | **Removed** with its test, installer list entry and hash entry (step 3a) |
| `ki_scan_diagnose_v4732` | Imported only by its own test `Selbsttest_Diagnose_V4732.py` | **Removed** with its test (step 3a) |
| `Selbsttest_KI_Scan_V473.py` | V4.7.3 tests, run only by the old installer | **Removed** (step 3a) |

## 4. Hard-coded content

| What | Where | Effect | V5 action |
|---|---|---|---|
| Category folder templates (34 routes, e.g. `Finanzen/Bank/{entity}`, `Autos/{entity}/Kauf`) | `kategorien.json`, validated in `archive_routing.load` | Folder = category path + sender or vehicle | Folder from sender only (ADR-0004); routes become the category list (section 6) |
| Keyword lists per main category (`MAIN_HINTS`, e.g. `'Behoerden': ('gemeinde', 'amt', …)`) | `ki_scan_categories.py` | Keyword hints for category routing | Hints only, never deciding; configurable (#6) |
| Swiss pension and finance templates (`saeule_3a`, `ahv_iv`, `freizuegigkeit` …) | `ki_scan_categories.TEMPLATES` | Optional subcategories | Move into the configurable category list |
| Default sender aliases (UBS, Raiffeisen, PostFinance) and vehicle aliases | `kategorien.json` (`aliases`, `shared_auto_aliases`) | Folder short names | Move to the short-name register as proposals; ship empty |
| Document type tuple `DOC_TYPES` (`rechnung`, `police`, `kontoauszug` …) | `ki_scan_rules.py` | Pre-analysis hints | Configurable vocabulary (#6) |
| Language word lists (fillers, salutations, noun endings, low-information words) | `ki_scan_naming.py`, `ki_scan_rules.py` | File-name shortening | Acceptable (linguistic, not sender-specific); move to configuration |
| Payroll profile ("Lohnabrechnung <Monat> <Jahr>") | `ki_scan_naming.payroll_profile`, `ki_scan.apply_payroll_profile` | Special case per document type | Generalise into date rules per document type (#6) |
| Vehicle special case (register, base model in file name) | `ki_scan_rules`, `ki_scan_naming`, `ki_scan_core`, `ki_scan` (≈160 references) | Vehicle folders and name part | Object reference in metadata; name part is an open decision (D-07) |
| Tesseract path `C:\Program Files\Tesseract-OCR\tesseract.exe`; Ghostscript `D:\Program Files\gs\gs10.08.0\bin` | `ki_scan_ocr.py`, `ki_scan_control.py` | Fixed tool paths | Configurable with a start check (#14) |
| Root `H:\KI-Scan` | `KI-Scan.ps1` defaults | Default paths | Root is already derived from the program folder or `KI_SCAN_ROOT`; keep script defaults as parameters |
| Organisation and place names (Steueramt Zürich, AXA, Mobiliar, Swisscom, UBS, Sanitas, Bern) | Built-in `selftest()` functions inside `ki_scan_names`, `ki_scan_core`; `tests/unit/test_naming.py` | Test fixtures only, **no effect on processing** | Move into the test package during K24-2 |

No hard-coded sender list, month or layout drives processing logic.

## 5. Out of scope for V5.0

| Feature | Where | Action |
|---|---|---|
| Full-text search and filters | `ki_scan_archive.search_db/search`, `ki_scan_db` FTS5 table `dokumente_fts`, archive view in `ki_scan_gui_archive` | Remove from UI and database (also removes the stored full text from the database) |
| Writing an OCR text layer into archived PDFs | `ki_scan_ocr.embed_text_layer`, post-OCR job in `ki_scan_archive` (≈line 1650), `ki_scan_benchmark.textlayer_probe` | Remove or disable |
| Category-based folder routing | Was in `ki_scan`, `ki_scan_actions` and `ki_scan_archive` | **Removed**; replaced by sender folders (#8) |
| `01_Fertig/Unsortiert/<Sender>` fallback | Setting `kategorie_unsicher` | **Removed**; the sender folder is the normal case |

## 6. Category list derived from the K23 routes

V5 keeps the categories as two-level metadata (ADR-0004). The former `{entity}` part becomes the sender folder or,
for vehicles, an object reference in the metadata.

| Route key | K23 folder template | V5 main category | V5 detail category | Former folder part becomes |
|---|---|---|---|---|
| `bank` | `Finanzen/Bank/{entity}` | Finanzen | Bank | sender folder |
| `steuer` | `Finanzen/Steuern/{entity}` | Finanzen | Steuern | sender folder |
| `karte` | `Finanzen/Kreditkarten/{entity}` | Finanzen | Kreditkarten | sender folder |
| `anlage` | `Finanzen/Anlagen/{entity}` | Finanzen | Anlagen | sender folder |
| `finanz_sonst` | `Finanzen/Sonstiges/{entity}` | Finanzen | Sonstiges | sender folder |
| `auto_kauf` | `Autos/{entity}/Kauf` | Autos | Kauf | object reference (vehicle) in metadata |
| `auto_versicherung` | `Autos/{entity}/Versicherung` | Autos | Versicherung | object reference (vehicle) in metadata |
| `auto_service` | `Autos/{entity}/Service` | Autos | Service | object reference (vehicle) in metadata |
| `auto_zulassung` | `Autos/{entity}/Zulassung` | Autos | Zulassung | object reference (vehicle) in metadata |
| `auto_garantie` | `Autos/{entity}/Garantie` | Autos | Garantie | object reference (vehicle) in metadata |
| `auto_sonst` | `Autos/{entity}/Sonstiges` | Autos | Sonstiges | object reference (vehicle) in metadata |
| `vers_krank` | `Versicherungen/Krankenkasse/{entity}` | Versicherungen | Krankenkasse | sender folder |
| `vers_hausrat` | `Versicherungen/Hausrat/{entity}` | Versicherungen | Hausrat | sender folder |
| `vers_haftpflicht` | `Versicherungen/Haftpflicht/{entity}` | Versicherungen | Haftpflicht | sender folder |
| `vers_recht` | `Versicherungen/Rechtsschutz/{entity}` | Versicherungen | Rechtsschutz | sender folder |
| `vers_leben` | `Versicherungen/Lebensversicherung/{entity}` | Versicherungen | Lebensversicherung | sender folder |
| `vers_sonst` | `Versicherungen/Sonstiges/{entity}` | Versicherungen | Sonstiges | sender folder |
| `wohnen_energie` | `Wohnen/Energie/{entity}` | Wohnen | Energie | sender folder |
| `wohnen_miete` | `Wohnen/Miete/{entity}` | Wohnen | Miete | sender folder |
| `wohnen_neben` | `Wohnen/Nebenkosten/{entity}` | Wohnen | Nebenkosten | sender folder |
| `wohnen_eigentum` | `Wohnen/Eigentum/{entity}` | Wohnen | Eigentum | sender folder |
| `wohnen_telekom` | `Wohnen/Telekommunikation/{entity}` | Wohnen | Telekommunikation | sender folder |
| `gesund_arzt` | `Gesundheit/Aerzte/{entity}` | Gesundheit | Aerzte | sender folder |
| `gesund_rechnung` | `Gesundheit/Rechnungen/{entity}` | Gesundheit | Rechnungen | sender folder |
| `gesund_bericht` | `Gesundheit/Berichte/{entity}` | Gesundheit | Berichte | sender folder |
| `arbeit_vertrag` | `Arbeit/{entity}/Vertraege` | Arbeit | Vertraege | sender folder |
| `arbeit_lohn` | `Arbeit/{entity}/Lohnabrechnungen` | Arbeit | Lohnabrechnungen | sender folder |
| `arbeit_zeugnis` | `Arbeit/{entity}/Zeugnisse` | Arbeit | Zeugnisse | sender folder |
| `arbeit_sonst` | `Arbeit/{entity}/Sonstiges` | Arbeit | Sonstiges | sender folder |
| `amt_korres` | `Behoerden/{entity}/Korrespondenz` | Behoerden | Korrespondenz | sender folder |
| `amt_bescheid` | `Behoerden/{entity}/Bescheide` | Behoerden | Bescheide | sender folder |
| `amt_sonst` | `Behoerden/{entity}/Sonstiges` | Behoerden | Sonstiges | sender folder |
| `einkauf` | `Einkaeufe/{entity}` | Einkaeufe | Allgemein | sender folder |
| `sonst` | `Sonstiges` | Sonstiges | Allgemein | – |
| `wohnen_sonst` | – (new) | Wohnen | Sonstiges | – |
| `gesundheit_sonst` | – (new) | Gesundheit | Sonstiges | – |

Implemented (#6). `kategorien.json` and user subcategories in `Programm/kategorien_benutzer_v480.json` of an earlier
version are mapped the same way when they are read.

## 7. What V5 can build on

These K23 properties already meet V5 requirements and must be kept (regression tests exist):

- Original secured with exclusive create and SHA-256 before processing; inbox file removed only if byte-identical.
- Publishing never overwrites (exclusive create, same-volume rename); collision suffix `_002`.
- Batch journal and resume: hard aborts before, during and after publishing continue exactly once (K23-F11, K23-F12).
- All corrections through one journaled change path with byte-exact undo (K23-KEEP, K23-F10).
- Model returns route IDs and evidence, never paths (`archive_routing`); folder names pass `segment()`.
- AI only on `127.0.0.1`, proxy bypassed, JSON schema output, timeouts and limited retries (K22-W23).
- Sender register merges only orthographic variants; legal forms and locations never merged automatically.
- Document roles detect a "sender" that only appears as recipient (`ki_scan_rollen`).
- Learning distinguishes observation, proposal and confirmed rule; a confirmed rule is not applied against a
  contradicting heading (K23-F13).
- Settings are validated against fixed choices and ranges; invalid settings are rejected.
- SQLite schema versioning with backup before migration; backup rotation.
- Diagnostic export by positive list; regression tests fail on any access to a real installation.

## 8. End-to-end evidence (baseline)

Test `K23-F15` (`Selbsttest_K23.f15_dokumentart`) runs the full pipeline (`ki_scan.process`) on
synthetic one-page PDFs placed in `00_Eingang`, with OCR and publishing real and the AI simulated:

| Case | Result |
|---|---|
| Payslip with a clear heading "Lohnabrechnung Maerz 2026" | Filed in `01_Fertig`, metadata read back, released without review |
| Same sender, no heading ("Angaben fuer den Monat Maerz") | `02_Pruefen`, reason `DOKUMENTART_NICHT_BELEGT` |
| Contradicting content (employment contract text) | `02_Pruefen`, reason `DOKUMENTART_NICHT_BELEGT` |
| No heading, but document type confirmed by the user for this sender | Accepted via `register_bestaetigt` |

Result on Linux (`--portable`, 28 Dec 2026): passed. A run with the real local model needs the Windows PC with Ollama
(`Messlauf.py`); it is part of the #3 comparison baseline.

## 9. PDF metadata written today (basis for #8)

Written by `ki_scan.embed()` for every filed part and for review copies; later corrections change only the
affected fields through `ki_scan_archive.write_pdf()`. Both functions read the result back and fail on any
difference in page count, page fingerprint, XMP value or PDF Info value.

**Namespace:** `urn:ki-scan:index:1` (`ki_scan_base.NS`), one `rdf:Description` with one element per field.

### 9.1 XMP fields

| Group | Fields | V5 |
|---|---|---|
| Date | `documentdate` (`YYYY-MM-DD`, `YYYY-MM`, `YYYY` or empty), `documentDatePrecision`, `documentDateRole`, `documentDateStatus`, `documentDateSource`, `documentDatePage`, `documentDateOriginal` | Keep; precision rule D-02 |
| Sender | `provider` (normalised), `providerAsFound` | Keep; add confirmed identity ID and short name (#5) |
| Document type and subject | `documentType`, `documentTypeAsFound`, `documentTypeMatch`, `typeOfDocument` (title), `subject`, `subjectFull` | Keep; `documentType` from the vocabulary (#6) |
| Category and folder | `category`, `subcategory`, `archiveRoute`, `entity`, `archivePath`, `archiveStatus`, `categorySource`, `categoryModel` | `category` = main, `subcategory` = detail category; add category status; `archiveRoute`/`entity`/`archivePath` replaced by the sender folder (ADR-0004) |
| File name | `fileNameSubject`, `fileNameProvider`, `fileNameDate` (only if the name starts with the period), `fileNameProviderForm`, `fileNameShortened` | Keep |
| Identity and integrity | `sourcePartId`, `documentId` (added by `ki_scan_ids`), `originalSHA256`, `originalHashScope`, `sourcePartSHA256`, `reviewSourceSHA256`, `processingId`, `processingDate` | Keep; protected fields (`ki_scan_archive.PROTECTED`) are never changed by corrections |
| Provenance | `aiModel`, `analysisStrategy`, `escalation`, `fieldProvenance` (JSON), `ocrPerformed`, `ocrSources`, `pdfTextSources`, `programVersion`, `programBuild` | Move detail into the database decision history (ADR-0002); keep versions and a reference in XMP |
| Corrections | `manualCorrection` (correction ID), `correctionDate`, `tags` | Keep `manualCorrection`/`correctionDate`; `tags` only if still used without search |

### 9.2 PDF Info fields

| PDF Info | Value today | V5 (#8) |
|---|---|---|
| `Title` | Title from document type and subject (`ki_scan_naming.title`: subject, or "type - subject") | Subject |
| `Author` | Sender | Sender (confirmed name) |
| `Subject` | Subject | Document type |
| `Keywords` | Date, sender, document type | Main category, detail category, document type, sender, year |
| `Creator` | Program version | Program version |

Other existing Info fields (`Producer`, `CreationDate`, `ModDate`, `Trapped`) are kept as they were.

## 10. Settings that can be changed without code changes

### 10.1 Program settings

File `Programm/ki_scan_v480_einstellungen.json`, validated by `ki_scan_base.validate_settings()` against fixed
choices and ranges; an invalid value raises an error and the program does not start. Most are also editable in the settings tab of
the window.

| Setting | Default | Allowed | Effect | V5 |
|---|---|---|---|---|
| `modell_strategie` | `9b_dann_27b` | `9b_dann_27b`, `nur_27b` | Model sequence | Keep |
| `ki_frist_s` | 1800 | 60–14400 | Time limit per AI call (s) | Keep (#7) |
| `ki_wiederholungen` | 1 | 0–3 | Retries per AI call | Keep (#7) |
| `datum_zukunft_tage` | 0 | 0–92 | Days that the date of a document may lie in the future | New (#6) |
| `feld_eskalation` | `true` | on/off | Only open fields go to the 27b model | Keep |
| `datum_27b_versuche` | `unbegrenzt` | `1`, `unbegrenzt` | Date attempts with the 27b model | Keep, bounded (#7) |
| `prompt_aufbau` | `cache` | `cache`, `v473` | Prompt order for caching | Keep |
| `erste_seite_zuerst` | `false` | on/off | Analyse the first page first | Keep |
| `cpu_threads` | `auto` | `auto`, 1–64 | Threads for the model | Keep |
| `ollama_ordner` | empty | path | Ollama folder (test installations) | Keep |
| `ocr_strategie` | `immer_neu` | `immer_neu`, `nur_bei_schlechter_qualitaet` | When scans are re-OCRed | Keep |
| `ocr_sprachen` | `deu_gezielt` | `deu_gezielt`, `alle` | OCR languages | Keep |
| `ocr_modelle` | `fast` | `fast`, `best` | Tesseract model set | Keep |
| `ocr_parallel` | 4 | 1–8 | Parallel OCR pages | Keep |
| `leere_seiten_entfernen` | `false` | on/off, only with explicit consent | Drop blank pages | Keep |
| `dateiname_ziellaenge` | 60 | 40–120 | Target length of the whole file name | Keep |
| `dateiname_obergrenze` | 80 | 50–160 | Upper limit of the file name | Keep (#8) |
| `rechtsform_entfernen` | `true` | on/off | Drop legal form in the file name | Keep |
| `abkuerzungen` | `false` | on/off | Use the abbreviation register | Keep |
| `fahrzeug_im_dateinamen` | `basismodell` | `basismodell`, `vollstaendig` | Vehicle part of the name | Keep (D-07) |
| `fahrzeugvarianten` | `pruefen` | `pruefen`, `automatisch` | New vehicle variants | Keep |
| `kategorie_unsicher` | `pruefen` | `pruefen`, `absender_ordner` | Uncertain category: review or `Unsortiert` folder | **Removed**: category never blocks (D-03) |
| `kategorie_wiederverwenden` | `true` | on/off | Reuse a sender's category | Keep (#6 determination order) |
| `regeln_direkt` | `true` (K23: `false`) | on/off | Confirmed rules decide, or the AI checks them (shadow mode) | Keep (#9) |
| `unterkategorien_automatisch` | `false` | on/off | Create subcategories automatically | Keep, metadata only |
| `freigegebene_hauptkategorien` | `[]` | up to 20 names | Main categories released for automatic subcategories | Keep |
| `ki_kandidaten_max` | 45 | 20–200 | Category candidates offered to the AI | Keep |
| `abgleich_aktiv` | `true` | on/off | Explorer reconciliation | Keep |
| `abgleich_intervall` | 60 | 15–3600 | Reconciliation interval (s) | Keep |
| `betreff_ziellaenge` | 60 | 30–120 | No effect since K11 (compatibility) | **Remove** |

### 10.2 Registers and configuration files

All in `Programm/`; changed mainly through the window or the correction functions.

| File | Content | V5 |
|---|---|---|
| `kategorien.json` | 34 category routes with folder templates, aliases | Becomes the category list (section 6) |
| `kategorien_benutzer_v480.json` | User subcategories and route adjustments | Migrated into the category list (#15) |
| `namen_v472.json` | Sender register: names, confirmed variants, document types per sender | Migrated (#15) |
| `kurznamen_v480.json` | Short names for file names and folders | Migrated (#15) |
| `namensprofile_v480.json` | Name profiles (e.g. payroll) | Generalised into date and naming rules (#6, #9) |
| `abkuerzungen_v480.json` | Abbreviation register (off by default) | Keep |
| `ablageregeln_v480.json` | Filing rules, observations, legacy assignments; since K16 imported into the database (`ki_scan_db.JSON_SOURCES`) and stored there | Migrated from the database as rules (#9, #15) |
| `kategorie_lernen_v480.json` | Category memory per sender | Migrated as category rules (#9, #15) |
| `ergaenzungen_v480.json` | Supplement list (e.g. missing date) | Replaced by review and confirmation lists (#9) |
| `korrekturen_v480.jsonl` | Correction journal | Keep |

### 10.3 Not changeable without code changes today

The file name template itself (`YYYY-MM-DD_<Sender>_<DocType>-<Subject>`), the folder template logic, the document
type list (`ki_scan_rules.DOC_TYPES`), the keyword lists (`MAIN_HINTS`), the word lists for shortening, the
payroll profile rules, the year option (does not exist yet), and the tool paths for Tesseract and Ghostscript. V5
makes the first five configurable (#6, #8) and adds the year option (#8) and configurable tool paths (#14).
