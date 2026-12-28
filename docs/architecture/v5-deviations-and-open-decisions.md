# V5.0 deviations and open decisions (issue #2)

Status: for decision by the product owner · 28 Dec 2026

Issue #2 requires every deviation between the K23 code, the specification (#1) and other agreed plans to be decided
before implementation. Each item names the options and a recommendation. Items marked **decided** only record a
decision already taken, so that the implementation follows it.

## Summary

| ID | Topic | Status | Recommendation |
|---|---|---|---|
| D-01 | Folder and sender names: readable or ASCII with hyphens | open | Readable folder names; keep ASCII-hyphen style inside file names |
| D-02 | Document without a date | open | Allow year or month precision; review only if no date at all |
| D-03 | Uncertain category | decided | Non-blocking (K23 default blocks) |
| D-04 | Single-part PDFs are rebuilt on intake | open | Keep the bytes; add metadata by incremental save |
| D-05 | Search and text layer removed | decided | Remove; the archive view stays for browsing and corrections |
| D-06 | Where the V5 archive lives (legacy archive untouched) | open | Separate V5 archive root |
| D-07 | Vehicle in the file name | open | Keep as optional part of the subject |
| D-08 | Date in the name of recurring documents | open | Keep K23: issue date in front, period in the subject |
| D-09 | Order of V5 and the K24 refactoring | open | K24 steps 1–3, then V5, then one combined migration |
| D-10 | K24 plan keeps German category folders | open | Update the K24 plan: no new category folders |
| D-11 | Collision suffix | decided | Keep K23 `_002`, `_003` … |

---

## D-01 · Folder and sender names

**Finding.** K23 builds folder names and the sender part of file names with `archive_v4.segment()`: ASCII only,
umlauts transliterated, `&` → `und`, spaces → hyphens, max 65 characters. Examples:
`Sparkasse Freiburg` → `Sparkasse-Freiburg`, `Müller & Söhne AG` → `Mueller-und-Soehne-AG`.
#1 shows readable folders (`Sparkasse Freiburg/`).

| Option | Pro | Con |
|---|---|---|
| A. Keep K23 (ASCII, hyphens) everywhere | Robust in scripts, sync and backup tools; no change | Less readable in Explorer; differs from #1 |
| B. Readable folder names (spaces, umlauts, NFC), K23 style inside file names | Folders read like the sender; file names stay compact and script-friendly | Two rules to maintain |
| C. Readable everywhere | Most readable | File names with spaces are harder to type and quote |

**Recommendation: B.** All Windows checks from #8 still apply (invalid characters, reserved names, trailing dots and
spaces, length, case-insensitive collisions).

## D-02 · Document without a date

**Finding.** K23 files a document without a detected date automatically: the name has no date prefix
(`ki_scan_v46.date_value` returns `''`) and the document goes to the supplement list (`DATUM_OFFEN`). A date with
year or month precision is written as `YYYY` or `YYYY-MM`. #1 requires review if the template needs a date.

| Option | Effect |
|---|---|
| A. Keep K23 | Higher automation; undated names sort apart from dated ones |
| B. Follow #1 strictly (full date required) | Every partial or missing date goes to review |
| C. Accept year or month precision when the document gives no more; review only if no date at all | Names stay sortable; no invented days |

**Recommendation: C.** It matches "never invent a date" and keeps the automation rate.

## D-03 · Uncertain category (decided)

**Finding.** K23 setting `kategorie_unsicher` defaults to `pruefen`: an uncertain category sends the document to
review (`KATEGORIE_OFFEN`). The alternative `absender_ordner` files into `01_Fertig/Unsortiert/<Sender>`.

**Decision (product owner, 28 Dec 2026):** the category never blocks filing. The document is filed in its sender
folder with the category marked unconfirmed and listed for later confirmation (#9, #13). Both K23 options and the
`Unsortiert` folder become obsolete.

## D-04 · Single-part PDFs are rebuilt on intake

**Finding.** `ki_scan_v480.split()` copies every page into a new PDF (`insert_pdf`), also when a file has no
separator sheet, and `embed()` saves with `garbage=3`. A digitally signed portal PDF therefore loses its signature in
the archive copy; only the copy in `03_Originale` keeps it. Later corrections already refuse signed and encrypted PDFs
(`ki_scan_archive_v480.write_check`).

**Recommendation.** Files without separator sheets are not rebuilt: copy the bytes, then add metadata with an
incremental save. Batch scans with separator sheets are still split (they are own scans, not signed). Encrypted PDFs
stay unchanged and go to review.

**To verify in #4:** whether a standard viewer still shows the signature as valid after the incremental metadata
update. If not, signed PDFs are archived unchanged and their metadata (including the category) is kept in the
database only. This is the only case where goal 3 of #1 cannot be met, and it needs your agreement.

## D-05 · Search and text layer (decided)

**Decision (product owner, 28 Dec 2026):** built-in full-text search and writing an OCR text layer are not required.

**Consequence.** Remove the search view in `ki_scan_gui_k15_v480`, `search_db()`/`search()`, the FTS5 table and the
stored full text in the database, and the post-OCR job. The archive view stays for browsing and corrections
(rename, move to another sender, category change, undo). Removing the stored full text also reduces what a backup
of the database contains.

## D-06 · Where the V5 archive lives

**Finding.** #1 says the legacy archive is never changed and legacy documents enter V5 only as copies through the
inbox. Today the K14 archive is `H:\KI-Scan\01_Fertig` with category folders. If V5 wrote sender folders into the
same `01_Fertig`, the top level would mix `Finanzen/`, `Versicherungen/` … with `Sparkasse Freiburg/` …, and the K23
reconciliation and bulk-correction tools would work on both.

| Option | Effect |
|---|---|
| A. Same root, mixed structure | Simple install; confusing archive; legacy files can be changed by V5 tools |
| B. Separate V5 root (e.g. `H:\KI-Scan-V5`), K14 archive read-only | Clean structure; rollback to K14 = keep using the old root; legacy copies fed in controlled batches (#12) |

**Recommendation: B.** It also simplifies #15: the migration copies registers and rules into the new root and never
writes to the old one.

## D-07 · Vehicle in the file name

**Finding.** K12 puts make and base model into the file name (`fahrzeug_im_dateinamen = 'basismodell'`) and files
vehicle documents in `Autos/<Vehicle>/<Topic>`. V5 forbids object folders but does not forbid object words in names.

**Recommendation.** Keep the vehicle (base model) as an optional part of the subject, because it helps finding
documents; store the full designation as an object reference in the metadata. Folders follow the sender only.

## D-08 · Date in the name of recurring documents

**Finding.** The K23 payroll profile names payslips `<issue date>_<Sender>_Lohnabrechnung-<Monat>-<Jahr>`: the issue
date stays in front and the period goes into the subject. #1 leaves the rule open.

**Recommendation.** Keep the K23 pattern as the default for all recurring document types (payslips, statements):
names sort by issue date and still show the period. A document type can switch to "period in front" in the
configuration (#6).

## D-09 · Order of V5 and the K24 refactoring

**Finding.** The [K24 refactoring plan](../refactoring-plan.md) (product owner, 28 Dec 2026) renames the code base to
English, creates a package structure, replaces the V4.6–V4.7.3 modules, and renames persisted names including
top-level folders such as `01_Fertig`, which "moves every archived PDF". V5 changes the same modules (pipeline,
destination, naming, categories, GUI) and its issues refer to `01_Fertig`.

| Option | Effect |
|---|---|
| A. Full K24 first, then V5 | Cleanest base; V5 starts late; two archive migrations (folder rename, then V5) |
| B. V5 first on the K23 code, K24 afterwards | V5 sooner; V5 changes land in modules that K24 then rewrites |
| C. K24 steps 1–3 (golden results, package structure, replace old modules) → V5 features → one combined migration of persisted names and the V5 archive root | One migration, one rollback; V5 builds on the cleaned modules |

**Recommendation: C.** With D-06 (separate V5 root), the folder rename in K24 step 5 no longer needs to move legacy
files at all: the new root is created with the new names.

## D-10 · K24 plan keeps German category folders

**Finding.** The K24 plan assumes "category folders created from the user's configuration (for example
`Finanzen/Steuern`) are user content and stay German". In V5 there are no category folders; categories are metadata.

**Recommendation.** Update the K24 plan: no new category folders in V5; existing category folders exist only in the
read-only K14 archive. Category names stay German as user content in the metadata.

## D-11 · Collision suffix (decided)

**Decision.** Keep the K23 behaviour (`naming.free_name`): `_002`, `_003` … appended to the stem, never overwrite.
Same content (same SHA-256) is a duplicate and gets no second file.
