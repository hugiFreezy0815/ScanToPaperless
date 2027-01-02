# V5.0 deviations and open decisions (issue #2)

Status: all items decided by the product owner · 28 Dec 2026

Issue #2 requires every deviation between the K23 code, the specification (#1) and other agreed plans to be decided
before implementation. Each item names the options and a recommendation. Items marked **decided** only record a
decision already taken, so that the implementation follows it.

## Summary

| ID | Topic | Status | Decision |
|---|---|---|---|
| D-01 | Folder and sender names: readable or ASCII with hyphens | decided | Readable folder names; K23 style inside file names |
| D-02 | Document without a date | decided | Year or month precision allowed; review only if no date at all |
| D-03 | Uncertain category | decided | Non-blocking (K23 default blocks) |
| D-04 | Single-part PDFs are rebuilt on intake | decided | Keep the bytes; incremental metadata; signature wins if a viewer rejects it |
| D-05 | Search and text layer removed | decided | Remove; the archive view stays for browsing and corrections |
| D-06 | Where the V5 archive lives (legacy archive untouched) | decided | Program in `H:\ScanToPaperless`, documents in `H:\DigitalDocuments` |
| D-07 | Vehicle in the file name | decided | Keep make and base model in the subject |
| D-08 | Date in the name of recurring documents | decided | Issue date in front, period in the subject |
| D-09 | Order of V5 and the K24 refactoring | decided | K24 steps 1–3, then V5, then one combined migration |
| D-10 | K24 plan keeps German category folders | decided | Update the K24 plan: no new category folders |
| D-11 | Collision suffix | decided | Keep K23 `_002`, `_003` … |
| D-12 | Freedom of the file name template | decided | Order and fixed words after date and sender; date and sender stay in front |
| D-13 | Filing decision | decided | One set of rules for every document |
| D-14 | Relation to the old releases | decided | V5 stands on its own; all documents are archived newly with it |

---

## D-01 · Folder and sender names

**Finding.** K23 builds folder names and the sender part of file names with `archive_routing.segment()`: ASCII only,
umlauts transliterated, `&` → `und`, spaces → hyphens, max 65 characters. Examples:
`Sparkasse Freiburg` → `Sparkasse-Freiburg`, `Müller & Söhne AG` → `Mueller-und-Soehne-AG`.
#1 shows readable folders (`Sparkasse Freiburg/`).

| Option | Pro | Con |
|---|---|---|
| A. Keep K23 (ASCII, hyphens) everywhere | Robust in scripts, sync and backup tools; no change | Less readable in Explorer; differs from #1 |
| B. Readable folder names (spaces, umlauts, NFC), K23 style inside file names | Folders read like the sender; file names stay compact and script-friendly | Two rules to maintain |
| C. Readable everywhere | Most readable | File names with spaces are harder to type and quote |

**Decision (product owner, 28 Dec 2026): B.** All Windows checks from #8 still apply (invalid characters, reserved names, trailing dots and
spaces, length, case-insensitive collisions).

**Implemented (#8):** the folder is the short name, or the sender without its legal
form. `Programm\sender_folders.json` holds the folder of each sender and the option `year_folder`:

```json
{"version": 1, "year_folder": false, "folders": {"Müller & Söhne AG": "Müller & Söhne"}}
```

A sender keeps its folder when its short name changes. If the folder also stands for another sender, the document goes to
review; the user then merges the two spellings or sets another short name. This is checked again when the folder is
created. The program does not start if the file is damaged. A document moves only when its sender is corrected or, with
year folders, its year. After a new short name, or a change of the year option, the user can move the existing documents
on the tab for file names: preview of every file, one correction, can be undone. The file names stay. Signed documents
cannot be changed and stay where they are; the consistency check lists them as a hint. A folder that still holds
documents of a sender is not given to another one, and a move cannot be undone once another sender has the
old folder. Not available: merging the folders of two senders; correct the sender of the documents instead.

## D-02 · Document without a date

**Finding.** K23 files a document without a detected date automatically: the file name starts with the
placeholder `0000-00-00_`, the XMP date stays empty (`DATE_PENDING`) and the document goes to the supplement list
(reason: the date code, e.g. `DATUM_KEINE_KANDIDATEN`, else `DATUM_OFFEN`). Golden cases C09 and C14 in `tests/characterisation/` record this. (Corrected 29 Dec 2026: an
earlier version of this finding said the name had no date prefix.) A date with
year or month precision is written as `YYYY` or `YYYY-MM`. #1 requires review if the template needs a date.

| Option | Effect |
|---|---|
| A. Keep K23 | Higher automation; undated names sort apart from dated ones |
| B. Follow #1 strictly (full date required) | Every partial or missing date goes to review |
| C. Accept year or month precision when the document gives no more; review only if no date at all | Names stay sortable; no invented days |

**Decision (product owner, 28 Dec 2026): C.** It matches "never invent a date" and keeps the automation rate.

**Implemented (#6)** together with the list of document types, so only while that list is on: a name starts with
`2026-03_` or `2026_` if the document gives no more, and a document without a usable date goes to review. K23 writes
`2026-03-00_`; both forms are read. K23 itself does not know the short form: after a rollback it lists such documents
as "file name and date differ".

**Checks, implemented (#6).** A date only counts if it passes these checks; otherwise the document goes to review:

- It lies at most `datum_zukunft_tage` days in the future (default 0, at most 92).
- It does not only stand behind a label for a due date, a birth date, or the start or end of a contract or its validity.
- No date with a label such as `Rechnungsdatum` has a year of two digits. The date with the likely century is shown as a
  proposal. If the document also gives this date with the full year, the year is clear. If the chosen date itself has a
  label and the full year, other short dates do not matter. Only dates in digits are seen
  (`05.04.26`), and headings of table columns do not count as labels.
- The stated period does not end before it starts, and the date is not more than one month before the period. A later date
  is normal for a copy. These two apply to the document types that use a period.

For a date behind a label that the user confirmed (#9), only the first check and those for the period apply.

## D-03 · Uncertain category (decided)

**Finding.** The K23 setting `kategorie_unsicher` defaulted to `pruefen`: an uncertain category sends the document to
review (`KATEGORIE_OFFEN`). The alternative `absender_ordner` filed into `01_Fertig/Unsortiert/<Sender>`.

**Decision (product owner, 28 Dec 2026):** the category never blocks filing. The document is filed in its sender
folder with the category marked unconfirmed and listed for later confirmation (#9, #13). The K23 setting and the
`Unsortiert` folder are removed.

**Implemented (#8):** the metadata field `categoryStatus` says `confirmed` or
`unconfirmed`; the consistency check lists the unconfirmed ones. The window "Kategorien bestaetigen" (#9)
confirms the proposal or sets another category, also for several documents at once. A correction of the category changes
the metadata only and never moves the file. Accepting all results of a re-analysis holds back a document whose new
category is only a proposal; the user can choose it for the single document. A document type without proof still sends
the document to review. A vehicle is metadata, but no folder; the program knows the vehicle names from
`kategorien.json` and the vehicles of the filed documents whose category is confirmed.

The standard PDF fields show the same values in every PDF reader: title = subject, author = sender,
subject = document type, keywords = main category, detail category, document type, sender and year. Every correction
keeps them in step.

**Two levels, implemented (#6).** Every category has exactly a main and a detail category. They stand in the metadata
only, so the former folder templates with `{entity}` are gone. A `kategorien.json` and own categories of an earlier
version are still read: the place for the sender or vehicle is dropped, and a category without a detail gets `Allgemein`.
The file is checked against a JSON schema; an invalid one is refused as a whole. In version 2 every category needs exactly
two levels and occurs once. Each main category has a fallback (`Sonstiges` or `Allgemein`). If a list has none, for
example one of an earlier version, `Sonstiges` is added when it is read, without changing the file. An uncertain category stays unconfirmed and never becomes the fallback.

## D-04 · Single-part PDFs are rebuilt on intake

**Finding.** `ki_scan.split()` copies every page into a new PDF (`insert_pdf`), also when a file has no
separator sheet, and `embed()` saves with `garbage=3`. A digitally signed portal PDF therefore loses its signature in
the archive copy; only the copy in `03_Originale` keeps it. Later corrections already refuse signed and encrypted PDFs
(`ki_scan_archive.write_check`).

**Recommendation.** Files without separator sheets are not rebuilt: copy the bytes, then add metadata with an
incremental save. Batch scans with separator sheets are still split (they are own scans, not signed). Encrypted PDFs
stay unchanged and go to review.

**To verify in #4:** whether a standard viewer still shows the signature as valid after the incremental metadata
update. If not, signed PDFs are archived unchanged and their metadata (including the category) is kept in the
database only. This is the only case where goal 3 of #1 cannot be met.

**Decision (product owner, 28 Dec 2026):** as recommended. If the test shows a signature reported as invalid, the
signature wins: the archive copy stays unchanged and its metadata is kept in the database only.

**Status (30 Dec 2026):** implemented with `pdf_update`. pyHanko and Poppler (`pdfsig`) report the signature as valid
after the metadata update and after a later correction. Still open: the check of a real signed document in the usual
viewer on the Windows PC. A signed file gets no text layer and keeps its blank pages. If its author certified it
as "no changes allowed", or its signature field is locked that way, it goes to review unchanged (`PDF_SIGNATUR_SPERRT`);
filing it with metadata only in the database comes with the V5 database. The same applies to a signed file with internal
faults, because nothing can be appended to it. A copied file also keeps its scripts and attachments, which the rebuild used to drop; they are never executed or
extracted (accepted risk in ADR-0007).

The signature status is recorded as `signatureStatus` in the metadata and as `signatur` in the review file: `present`,
`locked` (no change allowed), `broken` (for example after splitting at separator sheets) or `unknown` (not readable).
Without a signature the metadata field is absent. KI-Scan does not verify the certificate, so `present` is no proof that
a signature is valid.

Every encrypted PDF goes to review unchanged before any analysis (`PDF_VERSCHLUESSELT`), also one that opens without a
password and only restricts printing or copying. To file it, save it without protection and put it into the inbox again.

## D-05 · Search and text layer (decided)

**Decision (product owner, 28 Dec 2026):** built-in full-text search and writing an OCR text layer are not required.

**Consequence.** Remove the search view in `ki_scan_gui_archive`, `search_db()`/`search()`, the FTS5 table and the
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

**Decision (product owner, 28 Dec 2026): B, with the archive separated from the program:**

| Purpose | Location |
|---|---|
| Program, inbox `00_Eingang`, review `02_Pruefen`, originals `03_Originale`, logs `04_Protokolle`, temp `05_Temp`, database | `H:\ScanToPaperless` |
| Filed documents (sender folders, optional year level) | `H:\DigitalDocuments\<Sender>\[<Year>\]` |
| K14 legacy installation and archive | `H:\KI-Scan` (read-only for V5) |

Both roots are on the same volume, so publishing by same-volume rename from `05_Temp` stays atomic. The K23
code assumes the archive at `<root>\01_Fertig` (`ki_scan_archive.fertig()`, `base.gehoert_zu()`); V5 needs a
separate, configurable archive root with the same inside-root checks (ADR-0008).

**Implemented (#8), the location only:** `Programm\archive_location.json` names the archive folder and the installation
it belongs to:

```json
{"version": 1, "installation": "H:\\ScanToPaperless", "archive": "H:\\DigitalDocuments"}
```

Without the file, everything stays at `<root>\01_Fertig`. The installer writes the file for a new
installation, which cannot be made without an archive folder. The folder must exist and be empty, and `--ollama` uses the
AI models that are already there. The file `ScanToPaperless.txt` in the archive folder names the installation, so that no
second one is set up with the same folder. `--zuruecksetzen` does not go back to the state before the first installation:

```
python Install_KI_Scan.py --installieren --ziel H:\ScanToPaperless --archiv H:\DigitalDocuments --ollama H:\KI-Scan\Ollama
```

The file must only be created while the archive is empty, because existing documents are not moved. The program does not
start if the file is damaged, belongs to another installation (a copied test installation never writes into the real
archive), or names a folder that is missing, inside the installation or on another drive. It does not start either while
PDFs are still in `01_Fertig` of the installation, for example after a rollback to K23: no backup or check would see
them. In logs, the history and full backups the documents still appear under `01_Fertig`. The documents are
filed by sender (D-01, D-03).

A full backup contains the file and the documents as `01_Fertig`. To restore an installation, copy the backup to the
folder where the installation was, and move the content of its `01_Fertig` to the archive folder (`archivordner` in
`manifest.json`). Until then the program does not start and says so. Corrections from before the backup can be undone.
A copy in another folder never starts with the real archive. The restore check uses a temporary archive folder.

## D-07 · Vehicle in the file name

**Finding.** K12 puts make and base model into the file name (`fahrzeug_im_dateinamen = 'basismodell'`) and files
vehicle documents in `Autos/<Vehicle>/<Topic>`. V5 forbids object folders but does not forbid object words in names.

**Decision (product owner, 28 Dec 2026):** keep the vehicle (base model) as an optional part of the subject, because it helps finding
documents; store the full designation as an object reference in the metadata. Folders follow the sender only.

## D-08 · Date in the name of recurring documents

**Finding.** The K23 payroll profile names payslips `<issue date>_<Sender>_Lohnabrechnung-<Monat>-<Jahr>`: the issue
date stays in front and the period goes into the subject. #1 leaves the rule open.

**Decision (product owner, 28 Dec 2026):** keep the K23 pattern as the default for all recurring document types (payslips, statements):
names sort by issue date and still show the period. A document type can switch to "period in front" in the
configuration (#6).

**Implemented (#6)** as an option of a document type in the list, off for every type: the name starts with the period
(`2026-03_Firma_Lohnabrechnung`), which is then not repeated in the subject. The document date stays as it is; the
metadata field `fileNameDate` holds the period, so that no check reports the name as wrong and later corrections keep
it. Such a document is filed without a date and listed under open dates. If it states no period, its name starts with
the document date; if it states several, it goes to review. The period only counts directly after the document type or
a label such as "Zeitraum". After a later change to another type, the name starts with the document date. Accepting a
re-analysis takes over the period with the proposed type or subject. A document filed before the option was turned on is
still recognised as a possible duplicate. K23 does not
know the field: after a rollback it lists these documents as "file name and date differ".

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

**Decision (product owner, 28 Dec 2026): C.** With D-06 (separate V5 root), the folder rename in K24 step 5 no longer needs to move legacy
files at all: the new root is created with the new names.

## D-10 · K24 plan keeps German category folders

**Finding.** The K24 plan assumes "category folders created from the user's configuration (for example
`Finanzen/Steuern`) are user content and stay German". In V5 there are no category folders; categories are metadata.

**Decision (follows from ADR-0004, accepted 28 Dec 2026):** update the K24 plan: no new category folders in V5; existing category folders exist only in the
read-only K14 archive. Category names stay German as user content in the metadata.

## D-11 · Collision suffix (decided)

**Decision.** Keep the K23 behaviour (`naming.free_name`): `_002`, `_003` … appended to the stem, never overwrite.
Same content (same SHA-256) is a duplicate and gets no second file.

## D-12 · Freedom of the file name template (decided)

**Finding.** #8 asks for a configurable template. The program reads date and sender from the first two parts of a name:
to find duplicates, to check names against the metadata, and for manual renames. K23 does the same after a rollback.

**Decision, implemented (#8).** `YYYY-MM-DD_<sender>_` stays fixed. The rest is free: the order of `{Art}` and
`{Betreff}`, and up to 20 characters of fixed words, for example `{Betreff}-{Art}` or `Privat-{Art}-{Betreff}`. Both
placeholders are required, because a name must never lose the document type and names without a subject would collide.
The template is stored as `name_template` in `namensprofile_v480.json`; K23 ignores it. It applies to future names only.

**Mandatory fields, implemented (#6).** The template and the document type decide which fields a document needs before it
is filed. The sender (also for the folder) and the document type are always needed, the other two with one exception each:

- Date: not needed if the name starts with the period and the document states exactly one period.
- Subject: not needed if the period replaces the subject of the type and the document states exactly one period.

The large model is not asked again for a field that is not needed. The category is never needed for filing. An uncertain
one is still checked once by the large model, because it is a result of its own in the metadata.

**Naming patterns, implemented (#9).** When finishing a review, the user can store a pattern for the subject of this
sender and document type, for example `Hausrat {Jahr}` or `Kreditkarte {Zeitraum}`. It needs a second confirmation that
shows its scope and an example, and applies to future documents only. It is a rule like those for categories: it can be
changed, revoked and undone.

- It applies if its words are in the recognised subject, or in the document while the recognised subject names nothing
  else. A word also stands for a longer one with a general ending, such as `Hausrat` for `Hausratversicherung`, but
  `Kredit` does not stand for `Kreditkarte`.
- If the recognised subject names something else and the words of the pattern are in the document, too, the document
  goes to review (`NAMENSMUSTER_PRUEFEN`). The same happens if two patterns fit and none is more specific, if the subject
  has further words of its own (`Hausrat Storno`), or if only the document has the words of the pattern and it also names
  another product, such as `Autoversicherung`. Products are recognised by common endings only.
- Month and year are only taken from the document. If it does not state exactly one, it goes to review.
- The history keeps the recognised subject and the number of the rule.

**Date rules, implemented (#9).** In the same way, the user can store the label in front of the date of this sender and
document type, for example `Abrechnung per`. The label must give the confirmed date of the document in review.

- If exactly one date stands behind the label, or below it, this is the date of the document. The AI is not asked.
- If there is none or more than one, if the two OCR readings disagree, if the year has only two digits, or if the date
  is in the future, the document goes to review. The date that the AI finds is then shown as a proposal.
- The text of a PDF can list all heads of a table first and then all values. They are only assigned to each other if
  there are as many heads as values.

**Category rules, changed (#9).** A confirmed rule for a sender, or for a sender and document type, decides the category;
the AI is not asked. K23 let the AI reject it unless the setting `regeln_direkt` was on; this is now the default. If the
document contradicts the rule, the AI decides, and the category stays open if it finds another one. Creating or changing
such a rule needs a second confirmation that shows its scope.

All rules keep applying after their sender or document type was renamed. If two rules contradict each other, for example
after two senders were merged, none of them decides: the category stays open (`KATEGORIE_REGELN_UNEINIG`).
The window "Kategorien bestaetigen" and the review screen name the contradicting categories, as the rules are now.

**Changing rules, implemented (#9).** The list on the tab Kategorien holds all rules for categories, names and dates. Each
can be changed, switched off and on, or revoked; a revoked rule only returns by undoing that correction. Every change needs
a reason and is stored with its time. A changed rule is a new rule, and the old one names its successor, so the list can
show the whole history. Two active rules of the same kind for the same documents are refused.

**Review screen, implemented (#9).** The tab Pflichtpruefung starts with the proposed name and folder, which follow every
input. Below it only the fields that the analysis could not confirm are shown, each with its reason; the place in the PDF
is marked if the text is found there. The other fields are shown on request. "Ablegen" files exactly the name and folder
shown, without a further question; the correction can be undone. If they changed just before the click, nothing is filed.
A document without any date is only filed if the user ticks that the date stays unknown.

**Names of senders, implemented (#9).** Every decision about a name (same sender, different sender, rename, short name)
shows its effect on name and folder and asks before it is stored; a change in the tabs also asks for a reason. In the
review, the spelling found in a document can be remembered for a known sender, or separated from a similar one. A
confirmed spelling is taken back by separating the two names. A confirmed separation is never merged.

**Another analysis, changed (#9).** It now follows confirmed category rules, like the first analysis.

**Category of a single document, changed (#9).** K24 used a category that the user had set for one document as a hint for
the next ones of the same sender and type: the AI was only asked whether it fits, and the result counted as confirmed. Now
it applies to that document only. For later documents a confirmed rule decides, otherwise the AI compares the categories.

**Vehicle of a single document, changed (#9).** K24 remembered a name of a vehicle in the document for the vehicle that the
user chose, without a question. Now "Ablegen" asks if it is new, and shows the effect. Without a yes it applies to that
document only, and the next document with this name asks again. Taking over another analysis never remembers it.

The longest path (`path_limit`, 120 to 240 characters, default 240) is stored in the same file. More than 240 is not
possible: many Windows programs fail above 260, and a backup adds its own folder. It also holds for names that the user
types and for moves to another folder; such a document is left out of the correction with a message.

**Configuration files, implemented (#6).** Before a batch or a new analysis starts, all configuration files are checked:
categories, own categories, document types, name template, short names, abbreviations, year folder and settings. A file
that is not valid is refused as a whole; nothing is processed, the scans stay in the inbox, and the message names the file
and the place. The check at the start of the program shows it, too. K23 used the default or skipped the entry. Files only
hold data; nothing in them is executed.

The files for the names (name template, short names, abbreviations, year folder) are read again for each document, so a
change during a run applies to the next one. They are checked again at that point: with an invalid file, the document goes
to review, and the history records the version that the name was really made with.

Each analysis records the version of the configuration in the history (`history_run.configuration`). The version is a
checksum, so the same settings always have the same one. `history_configuration` keeps the content of each version. The
registers of senders and their folders and the rules are not part of it: they change with the documents, and the history
already names the rule behind a value. After the database is rebuilt from the journals, only the checksums are left.

**AI models, implemented (#7).** Ollama finds a model by its name, and the model behind a name can be replaced. The first
run stores the checksum of each model in `models.json`. If one differs later, nothing is processed until the user agrees
in the window; the comparison (`--vergleichstest`) is possible before. This is not a correction that can be undone. The checksums are part of the version of the
configuration, so the history shows which model an analysis used. The program starts its own Ollama with the folder that
it checks, and refuses to start if another one is running.

**Local environment, implemented (#14).** The start check and the installer accept only an archive folder on a built-in NTFS
drive, the same one as the installation. Windows reports an external hard disk as built-in, so this is not noticed. The
program starts its own Ollama for this PC only, and ends if Ollama can be reached through an address of the PC in the
network. If a firewall blocks such connections, they fail for the check, too. The reason why a run does not start or ends
by itself is now shown in the window; before, it only stood in the console, which closes with the run.

**Time limit and logs, implemented (#14).** The time for text recognition now counts towards the limit of two hours per
document. Over the limit, the remaining pages are not recognised and the document goes to review. The logs of the last
90 days are kept, at most 50 MB per day; the log that Ollama writes itself only has the limit for its age. A test makes
sure that no names, words or amounts of a document get into the logs.

**Backup, first part implemented (#11).** `Install_KI_Scan.py --sichern DRIVE` adds the present state of the installation
and of the archive folder to a backup on another drive:

- Every content is stored once under its SHA-256, and one JSON file per backup names the content of each path. So a
  backup stores only what is new, and it never changes an earlier state. A document that was damaged or encrypted on the
  computer does not replace the good copy.
- Every copy is read again before it counts. The program can be used during the copying; only the last step, with the
  database, holds the write lock.
- `--zurueckholen DRIVE --ziel FOLDER --archiv FOLDER` brings the newest state back into two empty folders, or an older
  one with `--stand`. It checks every file, the database, and that database and documents agree, and lists what is
  missing or damaged. The program can start there at once. It cannot start after an interrupted restore.
- Other users of the computer cannot open the folder, if the drive knows access rights (NTFS).
- The folder can be read without the program; `LIESMICH.txt` in it explains how.

The drives are in `Programm\backup_targets.json`, which the box "Sicherung" in the window edits (`max_age_days`: after how
many days to warn, `off_site`: kept outside the home):

```json
{"version": 1, "targets": [
  {"name": "Disk A", "folder": "E:\\Sicherung-A", "max_age_days": 2, "off_site": false},
  {"name": "Disk B", "folder": "E:\\Sicherung-B", "max_age_days": 30, "off_site": true}]}
```

- While the window is open or documents are processed, each connected drive gets one backup a day, in a process of its
  own. A failed one is tried again after an hour. The window shows the last backup and the reason of a failure, and
  warns if a backup is too old.
- Two disks can get the same drive letter. So each target needs a folder of its own, which tells the disks apart.
- All states of the last 30 days are kept, and the last one of each month before. Contents that no state needs are
  removed. Nothing is removed if a state is damaged, or if 10 % of the documents (at least 20) changed since the last
  backup. That can be an encryption by malware, so the window tells it, and the old states stay until the user confirms.
- The installer and a backup exclude each other.

Still open: the regular check of all files, a readable export, and replacing the older full backup (`--vollsicherung`).

**Access to the folders, implemented (#14).** A new installation takes the access to its folder and to the archive folder
from all groups of users, before the first document is there. The user who installs, Windows and administrators keep it,
and so does a single user who already had it. An update only tells that a folder is open, because that may be wanted.
A full backup holds all documents, too, so each new one is closed in the same way.
Another user who shall file documents needs access by hand. Files on a disk that is taken out of the PC are not protected;
that needs BitLocker (#11).

**Package, checked (#14).** `KI-Scan.ps1` compares the checksum of the ZIP with the one that the build wrote into it, and
with the `.sha256` file, before it unpacks anything. So the installer has no second list of checksums.

## D-13 · Filing decision (decided)

**Finding.** #13 wants one function that decides between filing and review, and the first document of a new sender
always in review. K23 filed new senders automatically.

**Decision, implemented (#13).** `filing_decision.decide` decides for every document. A document is filed if the analysis found no problem, the PDF has no hidden text, the user has confirmed
the sender once, the heading does not contradict the document type, the name has a date (day, month, year or period),
and a folder and name are possible. The category never blocks. Every decision is stored in the history with its facts,
reasons and the number of the rules.

- Finishing a review confirms the sender. Undoing it takes the confirmation back, unless another finished review
  confirmed the sender, too, or the sender was renamed or merged since. A sender that is similar to a known one is not
  confirmed this way; the user first decides whether both are the same.
- If the search for hidden text fails, only that document goes to review, as a technical error.
- A document type that the user confirmed for a sender no longer hides another heading in the document (#3 R3). K23
  files such a document.
- A PDF with text that nobody can see goes to review, even if the text is harmless, such as control codes of a
  printing service. On a picture, for example in the text layer of a scan, it goes to review only if the hidden text
  gives a value that is used for the filing and that nobody can see in the document (#7). With the setting
  `nur_bei_schlechter_qualitaet` such pages are not compared, because their picture is not read.
  Text in the colour of its background is found over other text, too. Not found is text under an area without a
  picture, for example a white box, if other text stands on that area. A scan that is shown sideways or upside down
  can go to review without need, because the text recognition cannot read it.
- The reason codes are German like all other codes of the review file: `ABSENDER_NEU` (`SENDER_NEW`),
  `ABSENDER_BESTAETIGEN` (`SENDER_AMBIGUOUS`), `DATUM_OFFEN` (`DATE_MISSING`), `DOKUMENTART_NICHT_BELEGT`
  (`DOCTYPE_UNCERTAIN`), `MOEGLICHES_DUPLIKAT` (`POSSIBLE_DUPLICATE`),
  `PDF_VERSCHLUESSELT` (`ENCRYPTED`), `TEXT_VERBORGEN` (`TEXT_LAYER_MISMATCH`), `KATEGORIE_UNBESTAETIGT`
  (`CATEGORY_UNCONFIRMED`).
- A signature that allows no change and a possible duplicate are facts of the decision like all others. They are also
  shown if the document is in review for another reason. The search for duplicates needs the sender and a date; it
  compares with filed documents and with those in review that were processed before. For a file in review that has no
  final name yet, the recognised values count. Another analysis of a document in review searches again.
- A file that cannot be split, for example an encrypted one, has no such facts. It always goes to review with its reason.

## D-14 · Relation to the old releases

**Decision (product owner, 31 Dec 2026):** the old releases are only examples. V5 must be better and stable, and all
documents are archived newly with it.

- No filed document is taken over. The old installation stays unchanged.
- The behaviour of K23 is no longer a goal in itself. Tests compare with the correct result of a document (#3).
- The checks that protect originals and prevent the loss of data stay.

**Carried out so far:** a new installation always has its own archive folder, with sender folders, the filing rules
of #13 and the list of document types turned on. `ci/new_installation.py` tests its whole life on Windows. The installer no longer updates V4.6 to K23: it refuses such a
folder without writing to it, and an installation without its own archive folder. All tests work in such an
installation. The category folders in `01_Fertig` are removed with everything that only served them: choosing and
creating such a folder, merging two folders (`K17-P0`, `K18`), the confirmed short form of a folder name (`K23-F04`)
and the setting `kategorie_unsicher`. Logs, messages and backups still name the archive folder `01_Fertig`.
