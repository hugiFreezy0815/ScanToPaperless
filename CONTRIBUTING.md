# Coding standards

These rules apply to all new code now and to the whole code base after the refactoring
(see [docs/refactoring-plan.md](docs/refactoring-plan.md)).

## Language

- Identifiers, comments, docstrings, commit messages and developer documentation: **English**.
- Texts the user sees (windows, messages, user guides): **German**.

## Python

- PEP 8 naming, maximum line length 120, one statement per line.
- `ruff check` passes with the rules in `pyproject.toml`, and the security analysis with those in
  `ci/security_rules.toml` (the command is in that file).
- Type hints on public functions; a docstring on every module, class and public function.
- No wildcard imports, no unused code, no bare `except`.
- Comments explain why, not what.

## PowerShell

- Must run under Windows PowerShell 5.1. Approved verbs (`Get-`, `Invoke-`, ...), `Set-StrictMode`, ASCII source.

## Safety rules of the product

- Never overwrite a file; originals stay unchanged.
- All processing is local. No document content in logs or diagnostic exports.
- Tests use synthetic data and never touch a productive installation.
