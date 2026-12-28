# 0001. The application owns a plain folder archive

- Status: Accepted (product owner, 2026-12-28)
- Date: 2026-12-28
- Issues: #1, #2, #8

## Context

The project name refers to Paperless-ngx, which was only an example of a document management system. The product
owner does not want to use it. The K23 code has no link to any external system: it files PDFs into a folder tree
under `01_Fertig` and writes metadata into the PDF and a local SQLite database.

## Decision

ScanToPaperless (KI-Scan) is the only owner of its archive. The archive is a plain folder structure on the local disk.
The application alone decides every file name and folder, from confirmed fields only. There is no external document
management system, no import into or export to one, and no second copy managed by another program.

## Consequences

- #8 compares the preview directly with the file on disk; there is no name or path to read back from another system.
- Findability without the application rests on the folder (sender), the file name and the PDF metadata.
- Built-in search is not needed (D-05).
- The repository name stays for now; renaming it is optional (GitHub redirects the old URL).
