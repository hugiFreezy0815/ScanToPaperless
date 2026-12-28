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

Entry point `ki_scan_v480.process()` (one batch) and `process_group()` (up to 20 waiting files, K23):

| Step | What happens | Module(s) |
|---|---|---|
| 1. Secure original | Copy the inbox file to `03_Originale/<token>_Original` with exclusive create, compare SHA-256 of source and copy, open a batch journal | `ki_scan_v480`, `ki_scan_v45.publish`, `ki_scan_base_v480.BatchJournal` |
| 2. Split | Split at QR separator sheets (exact QR content). **Every** part, also a PDF without separator, is rebuilt page by page into a new PDF (`insert_pdf`) | `ki_scan_v480.split`, `ki_scan_v473` |
| 3. OCR stage | Classify each page (blank, digital, scan); OCR scans with Tesseract (TSV, 300 dpi, parallel) before the first AI call | `ki_scan_ocr_v480`, `ki_scan_ocr_v46`, `ki_scan_ocr_repair_v46` |
| 4. Pre-analysis without AI | Known senders from the register, headings, document type hints, date candidates, vehicle names. Hints only; never confirm a field | `ki_scan_rules_v480`, `ki_scan_rollen_v480` |
| 5. AI phase A / B | `qwen3.5:9b` for all documents, `qwen3.5:27b` only for open fields; cross-check with four verdicts (confirmed, neutral, uncertain, contradiction) | `ki_scan_core_v480`, `ki_scan_core_v473`, `ki_scan_model_v480`, `ki_scan_identity_v46_r26`, `ki_scan_final_v46` |
| 6. Sender identity | Register match; only orthographic variants are merged automatically, legal forms never | `ki_scan_names_v472` |
| 7. Category and folder | Category route chosen from `kategorien.json` (34 routes); folder = route template with `{entity}` | `ki_scan_categories_v480`, `archive_v4`, `ki_scan_v480.destination`, `ki_scan_v46.destination` |
| 8. File name | Rule-based, no AI: `YYYY-MM-DD_<Sender>_<DocType>-<Subject>.pdf`, short-name register, length budget 60/80, collision suffix `_002` | `ki_scan_naming_v480` |
| 9. Metadata | XMP (own namespace `legacy.NS`) plus PDF Info fields; full rewrite with `save(garbage=3)`; read-back check | `ki_scan_v480.embed` |
| 10. Publish or review | Exclusive create in the target folder (`01_Fertig/...`) or `02_Pruefen` with a review sidecar; journal entry; inbox file removed only if byte-identical to the secured original | `ki_scan_v480`, `ki_scan_v45.publish` |
| 11. Learning | Automatic observation per document ID; rules only after confirmation | `ki_scan_learning_v480`, `ki_scan_names_v472` |

Resume after a crash: the batch journal plus the `sourcePartId` stored in XMP (`published_index`) detect parts that
were already published (`ki_scan_v480.complete_part`).

### Where "file automatically or review" is decided today

The decision is spread over several places (motivation for #13):

- `row['status']` not in `core.VALID` (AI/cross-check result) → review (`ki_scan_v480.analyse_steps`, line ≈527).
- `category_status == 'PENDING'` or `archiveStatus == 'pending'` → review with code `KATEGORIE_OFFEN`
  (`ki_scan_v480.destination`); alternative setting `kategorie_unsicher = 'absender_ordner'` files into
  `01_Fertig/Unsortiert/<Sender>`.
- `row['freigabe']` set by later checks, e.g. `DOKUMENTART_NICHT_BELEGT`, `PFAD_ZU_LANG` → review.
- A missing date does **not** block: the document is filed without a date prefix and added to the supplement list
  (`DATUM_OFFEN`, `supplement_add`).

## 3. Module inventory

Reachability was computed from the import graph (static `import` statements) starting at the product entry points
`ki_scan_v480`, `ki_scan_gui_v480`, `ki_scan_control_v480`, `ki_scan_diagnose_v480`, `ki_scan_benchmark_v480`,
`ki_scan_ursache_v480` and `Install_KI_Scan_V480`.

**Correction to the earlier review:** the version suffixes do not mean parallel copies. V4.8 is built in layers on
top of the V4.7.3, V4.6 and V4.5 modules and imports them. Only six modules are unused (section 3.8). Replacing the
older layers is step 3 of the [K24 refactoring plan](../refactoring-plan.md).

Decision values: **Reuse** (keep behaviour, adapt only interfaces), **Change** (V5 changes behaviour), **Replace**
(fold into a V5 module, then delete), **Remove** (delete), **Tool** (keep as developer tool).

### 3.1 Orchestration and control

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_v480` | 1303 | Batch pipeline (section 2), group processing, re-analysis, evaluation | **Change:** extract the filing decision into one function; sender-folder destination; non-blocking category; no page rebuild for single-part PDFs | #4, #8, #13 |
| `ki_scan_v473` | 641 | V4.7.3 pipeline; helpers still used by `ki_scan_v480` | **Replace** | K24-3 |
| `ki_scan_v46` | 210 | `destination()`, `date_value()`, `atomic_json()`, title helper | **Replace**; destination logic superseded by #8 | #8 |
| `ki_scan_v45` | 269 | `publish()` (exclusive create, same-volume rename, never overwrite; Windows only), XMP namespace, digests | **Reuse** semantics, move into the V5 archive module | #4 |
| `ki_scan_control_v480` | 503 | Manual Windows starter: watcher, stop, status, resume, reset | **Reuse** | – |
| `ki_scan_progress_v473` | 175 | Progress display, AI call measurement | **Reuse** (rename in K24) | #3 |

### 3.2 Recognition

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_ocr_v480` | 955 | Page classification, Tesseract OCR, OCR conflict check, **writing a text layer** (`embed_text_layer`) | **Change:** keep recognition; remove or disable text-layer writing (out of scope) | #7 |
| `ki_scan_ocr_v46` | 97 | OCR quality triage | **Replace** (fold into OCR module) | K24-3 |
| `ki_scan_ocr_repair_v46` | 122 | Targeted OCR for analysis only | **Replace** (fold) | K24-3 |
| `ki_scan_rules_v480` | 837 | Rule-based pre-analysis: register hits, headings, `DOC_TYPES` tuple, date candidates, vehicle codes | **Change:** document types from the configurable vocabulary; vehicle becomes an object reference | #6, #7 |
| `ki_scan_rollen_v480` | 195 | Document roles (letterhead, address field, salutation, signature); flags a "sender" that only appears as recipient | **Reuse** – matches #7 "sender from context" | #7 |
| `ki_scan_model_v480` | 265 | Ollama client on `127.0.0.1:11434`, proxy bypass, JSON schema output, timeouts, retries, prompt caching | **Reuse**; add model digest pinning and start check | #7, #14 |
| `ki_scan_core_v480` | 1666 | Analysis core: field escalation 9b → 27b, cross-check verdicts, date roles | **Reuse**; return explicit field statuses for #13 | #5, #13 |
| `ki_scan_core_v473` | 715 | V4.7.3 analysis core (base of the verdict rules) | **Replace** | K24-3 |
| `ki_scan_identity_v46_r26` | 342 | Identity-first analysis; date failure never discards a verified identity | **Replace** (fold into core) | K24-3 |
| `ki_scan_final_v46` | 180 | Verified category, conservative date fallback | **Replace** | K24-3 |
| `ki_scan_quality_v46_r24` | 291 | Shared API helpers used by core, model and control | **Replace** | K24-3 |
| `ki_scan_text_v46` | 81 | Text windows | **Replace** | K24-3 |
| `ki_scan_date_v46` | 91 | Date evidence recognition | **Reuse** (rename) | #6 |

### 3.3 Identity, categories, learning, naming

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_names_v472` | 731 | Sender register: confirmed vs. automatic variants; legal forms and location suffixes never merged | **Reuse** – core of #9 | #9 |
| `ki_scan_learning_v480` | 270 | Three learning states (observation, proposal, confirmed rule) stored in SQLite | **Reuse**; add rule types (naming pattern, date rule, category per sender and type) | #9 |
| `ki_scan_categories_v480` | 536 | Category routes, user subcategories, `MAIN_HINTS` keyword lists, Swiss pension templates | **Change:** becomes the category list for metadata (main/detail); no folder paths; keywords never decide | #6 |
| `archive_v4` | 166 | Route validation, model returns route IDs not paths, `segment()` folder-name sanitiser, reserved names | **Change:** keep the sanitiser, drop route paths | #8 |
| `ki_scan_naming_v480` | 583 | Rule-based file names, short names, length budget, legal-form removal, payroll profile, vehicle part, free name with `_002` | **Reuse**; vocabulary and profiles configurable; per-sender naming pattern | #6, #8, #9 |

### 3.4 Archive, storage, journals

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_archive_v480` | 1744 | One change path for all corrections (`plan()`/`apply()` as journaled transactions), archive index, bulk correction, Explorer reconciliation, `write_check()` (refuses signed, encrypted, damaged PDFs), `write_pdf()`, post-OCR job, **search** | **Change:** keep the change path; remove search and post-OCR; sender-folder logic | #8, #9 |
| `ki_scan_base_v480` | 1242 | Root path, settings with validation (`DEFAULTS`, `CHOICES`, `RANGES`), write lock, install lock, batch and correction journals | **Reuse** | #4 |
| `ki_scan_db_v480` | 737 | SQLite (WAL, `synchronous=FULL`, `busy_timeout`), schema version via `PRAGMA user_version` with backup before migration, backup rotation, **FTS5 full-text index** | **Reuse**; drop FTS5 and stored full text | #5, #11 |
| `ki_scan_temp_v480` | 133 | Job folders under `05_Temp`; deletes only what it created itself | **Reuse** | #4 |
| `ki_scan_ids_v480` | 129 | Adds missing document IDs (inventory → preview → confirmation) | **Reuse** for #15 | #15 |
| `ki_scan_betrieb_v480` | 468 | Start checks: unreachable or unexpectedly empty archive never treated as empty; external moves detected | **Reuse** | #4 |
| `ki_scan_bestand_v480` | 761 | Legacy indexing, consistency check, controlled re-analysis | **Reuse** as input for #15 | #15 |
| `ki_scan_bestandspruefung_v480` | 234 | Read-only check that a migration loses nothing | **Reuse** for #15 | #15 |

### 3.5 User interface and corrections

| Module | Lines | Responsibility | V5 decision | Issue |
|---|---:|---|---|---|
| `ki_scan_gui_v480` | 1250 | Tkinter window: status, review, supplements, names, senders and folders, undo, settings | **Change:** review screen per #9, category confirmation list | #9 |
| `ki_scan_gui_k15_v480` | 1213 | Archive view **with search**, categories, settings forms | **Change:** remove search view; category list editing | #6, #9 |
| `ki_scan_gui_k16_v480` | 794 | Archive re-analysis, database maintenance | **Reuse** | #11, #15 |
| `ki_scan_actions_v480` | 922 | Correction transactions, review processing, undo with conflict detection | **Reuse** | #9 |

### 3.6 Diagnostics, measurement, tools

| Module | Lines | Responsibility | V5 decision |
|---|---:|---|---|
| `ki_scan_diagnose_v480` | 1101 | Diagnostic export by positive list (no document content) | **Reuse** |
| `ki_scan_scoring_v480` | 167 | Comparison with confirmed reference values | **Reuse** for #3 |
| `ki_scan_scoring_v473` | 203 | V4.7.3 re-scoring | **Replace** |
| `ki_scan_benchmark_v480` | 250 | OCR benchmark, text-layer probe | **Tool** (drop text-layer probe) |
| `ki_scan_ursache_v480` | 1003 | Root-cause analysis of real runs (uses `ki_scan_core_v473`) | **Tool**; retire with the V4.7.3 core |

### 3.7 Installer and tests

| File | Role | V5 decision |
|---|---|---|
| `Install_KI_Scan_V480.py` (1287) | Install, migrate (`M480-01` … `M480-14`), backup, staging, rollback; ships `NEW_FILES` + `BASE_FILES` | **Change:** V5 migration (#15), hash manifest (#14) |
| `KI-Scan-K23.ps1` | Package check, test install, backup, rollback, measurement | **Change** for V5 |
| `Selbsttest_KI_Scan_V480.py`, `Selbsttest_K22_V480.py`, `Selbsttest_K23_V480.py`, `Selbsttest_Pruefbericht_V480.py`, `Selbsttest_Diagnose_V480.py`, `Selbsttest_Kategorien_V480.json` | Regression tests with isolation guard (fails on any access to a real installation) | **Reuse**; extend for V5 |
| `Pruefskript_K23.py`, `Messlauf_K23.py`, `Dauerlauf_W26.py`, `Testdaten_K23.py`, `Test_*.py`, `Negativtests_R21_R22.py`, `Reproduktion_K6_K7.py` | Windows check, measurement against the real model, long-run, test data, focused regressions | **Reuse**; `Messlauf` is the basis of the #3 comparison |

### 3.8 Unused code

| Module | Finding | V5 decision |
|---|---|---|
| `ki_scan_analysis_v46` | Not imported anywhere | **Remove** |
| `ki_scan_category_v46` | Not imported anywhere | **Remove** |
| `ki_scan_retry_v46` | Not imported anywhere | **Remove** |
| `ki_scan_control_v473` | Not imported anywhere (replaced by `ki_scan_control_v480`) | **Remove** |
| `Install_KI_Scan_V473.py`, `Install_KI_Scan_V4732.py` | Old installers | **Remove** |
| `ki_scan_review_v46` | Imported only by `Selbsttest_KI_Scan_V473.py`; still shipped in `BASE_FILES` and hash-checked in `Selbsttest_K22_V480.py` | **Remove** together with its test, installer list and hash entry |
| `ki_scan_diagnose_v4732` | Imported only by its own test `Selbsttest_Diagnose_V4732.py` | **Remove** together with its test |
| `Selbsttest_KI_Scan_V473.py` | V4.7.3 tests, run only by the old installer | **Remove** |

## 4. Hard-coded content

| What | Where | Effect | V5 action |
|---|---|---|---|
| Category folder templates (34 routes, e.g. `Finanzen/Bank/{entity}`, `Autos/{entity}/Kauf`) | `kategorien.json`, validated in `archive_v4.load` | Folder = category path + sender or vehicle | Folder from sender only (ADR-0004); routes become the category list (section 6) |
| Keyword lists per main category (`MAIN_HINTS`, e.g. `'Behoerden': ('gemeinde', 'amt', …)`) | `ki_scan_categories_v480.py` | Keyword hints for category routing | Hints only, never deciding; configurable (#6) |
| Swiss pension and finance templates (`saeule_3a`, `ahv_iv`, `freizuegigkeit` …) | `ki_scan_categories_v480.TEMPLATES` | Optional subcategories | Move into the configurable category list |
| Default sender aliases (UBS, Raiffeisen, PostFinance) and vehicle aliases | `kategorien.json` (`aliases`, `shared_auto_aliases`) | Folder short names | Move to the short-name register as proposals; ship empty |
| Document type tuple `DOC_TYPES` (`rechnung`, `police`, `kontoauszug` …) | `ki_scan_rules_v480.py` | Pre-analysis hints | Configurable vocabulary (#6) |
| Language word lists (fillers, salutations, noun endings, low-information words) | `ki_scan_naming_v480.py`, `ki_scan_rules_v480.py` | File-name shortening | Acceptable (linguistic, not sender-specific); move to configuration |
| Payroll profile ("Lohnabrechnung <Monat> <Jahr>") | `ki_scan_naming_v480.payroll_profile`, `ki_scan_v480.apply_payroll_profile` | Special case per document type | Generalise into date rules per document type (#6) |
| Vehicle special case (register, base model in file name) | `ki_scan_rules_v480`, `ki_scan_naming_v480`, `ki_scan_core_v480`, `ki_scan_v480` (≈160 references) | Vehicle folders and name part | Object reference in metadata; name part is an open decision (D-07) |
| Tesseract path `C:\Program Files\Tesseract-OCR\tesseract.exe`; Ghostscript `D:\Program Files\gs\gs10.08.0\bin` | `ki_scan_ocr_v480.py`, `ki_scan_ocr_repair_v46.py`, `ki_scan_control_v480.py` | Fixed tool paths | Configurable with a start check (#14) |
| Root `H:\KI-Scan` | `KI-Scan-K23.ps1` defaults, `ki_scan_diagnose_v4732.py` | Default paths | Root is already derived from the program folder or `KI_SCAN_ROOT`; keep script defaults as parameters |
| Organisation and place names (Steueramt Zürich, AXA, Mobiliar, Swisscom, UBS, Sanitas, Bern) | Built-in `selftest()` functions inside `ki_scan_naming_v480`, `ki_scan_names_v472`, `ki_scan_core_v480`, `ki_scan_core_v473` | Test fixtures only, **no effect on processing** | Move into the test package during K24-2 |

No hard-coded sender list, month or layout drives processing logic.

## 5. Out of scope for V5.0

| Feature | Where | Action |
|---|---|---|
| Full-text search and filters | `ki_scan_archive_v480.search_db/search`, `ki_scan_db_v480` FTS5 table `dokumente_fts`, archive view in `ki_scan_gui_k15_v480` | Remove from UI and database (also removes the stored full text from the database) |
| Writing an OCR text layer into archived PDFs | `ki_scan_ocr_v480.embed_text_layer`, post-OCR job in `ki_scan_archive_v480` (≈line 1650), `ki_scan_benchmark_v480.textlayer_probe` | Remove or disable |
| Category-based folder routing | `kategorien.json` paths, `archive_v4`, `ki_scan_v46.destination`, `_folder_for()` in `ki_scan_archive_v480` | Replace by sender folders (#8) |
| `01_Fertig/Unsortiert/<Sender>` fallback | `ki_scan_v480.destination` (`kategorie_unsicher = 'absender_ordner'`) | Obsolete; sender folder is the normal case |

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
| `einkauf` | `Einkaeufe/{entity}` | Einkaeufe | – (proposal: Allgemein) | sender folder |
| `sonst` | `Sonstiges` | Sonstiges | – (proposal: Allgemein) | – |

User subcategories in `Programm/kategorien_benutzer_v480.json` are mapped the same way during migration (#15).

## 7. What V5 can build on

These K23 properties already meet V5 requirements and must be kept (regression tests exist):

- Original secured with exclusive create and SHA-256 before processing; inbox file removed only if byte-identical.
- Publishing never overwrites (exclusive create, same-volume rename); collision suffix `_002`.
- Batch journal and resume: hard aborts before, during and after publishing continue exactly once (K23-F11, K23-F12).
- All corrections through one journaled change path with byte-exact undo (K23-KEEP, K23-F10).
- Model returns route IDs and evidence, never paths (`archive_v4`); folder names pass `segment()`.
- AI only on `127.0.0.1`, proxy bypassed, JSON schema output, timeouts and limited retries (K22-W23).
- Sender register merges only orthographic variants; legal forms and locations never merged automatically.
- Document roles detect a "sender" that only appears as recipient (`ki_scan_rollen_v480`).
- Learning distinguishes observation, proposal and confirmed rule; a confirmed rule is not applied against a
  contradicting heading (K23-F13).
- Settings are validated against fixed choices and ranges; invalid settings are rejected.
- SQLite schema versioning with backup before migration; backup rotation.
- Diagnostic export by positive list; regression tests fail on any access to a real installation.

## 8. End-to-end evidence (baseline)

Test `K23-F15` (`Selbsttest_K23_V480.f15_dokumentart`) runs the full pipeline (`ki_scan_v480.process`) on
synthetic one-page PDFs placed in `00_Eingang`, with OCR and publishing real and the AI simulated:

| Case | Result |
|---|---|
| Payslip with a clear heading "Lohnabrechnung Maerz 2026" | Filed in `01_Fertig`, metadata read back, released without review |
| Same sender, no heading ("Angaben fuer den Monat Maerz") | `02_Pruefen`, reason `DOKUMENTART_NICHT_BELEGT` |
| Contradicting content (employment contract text) | `02_Pruefen`, reason `DOKUMENTART_NICHT_BELEGT` |
| No heading, but document type confirmed by the user for this sender | Accepted via `register_bestaetigt` |

Result on Linux (`--portable`, 28 Dec 2026): passed. A run with the real local model needs the Windows PC with Ollama
(`Messlauf_K23.py`); it is part of the #3 comparison baseline.
