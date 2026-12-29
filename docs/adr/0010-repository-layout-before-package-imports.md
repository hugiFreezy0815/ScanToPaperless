# 0010. Repository layout before package imports

- Status: Accepted (product owner, 2026-12-29)
- Date: 2026-12-29
- Issues: #3; [refactoring plan](../refactoring-plan.md) step 2

## Context

Step 2 of the refactoring plan asks for a package structure with tests separated from product code, and an adapted
installer. In K23 all 70 files live in one flat folder, and this flatness is relied on in four places:

- the modules import each other by file name (`import ki_scan_v480 as scan`);
- the installer copies a fixed set of files into `Programm\` and runs shipped self-tests from there;
- several regression tests read product files next to themselves (`HIER / name`) or pass their own folder to the
  measurement script as "the package";
- the root of an installation is derived as the folder above `Programm\`.

A full package (`from scantopaperless import …`, installed as `Programm\scantopaperless\`) changes all four at once,
including an in-place layout migration for existing installations. V5.0 is installed fresh in new roots
(`H:\ScanToPaperless`, ADR-0008), and the software is not in productive use, so that migration would only serve
installations that are about to be replaced.

## Decision

Step 2 is done in two parts.

**2a: repository layout (now).**

| Folder | Content |
|---|---|
| `src/scantopaperless/` | 47 product modules and the default configuration |
| `tests/regression/` | 15 self-tests and test data files of the build |
| `tools/measurement/` | `Messlauf_K23.py`, `Dauerlauf_W26.py`, `Pruefskript_K23.py` |
| `installer/` | Installer (V4.8.0 and the two older ones) and the Windows control script |

`tools/assemble_package.py` copies these folders into one flat program folder. CI (`ci/materialize_versions.py`) and
the golden results use it. Files are moved with `git mv`, without content changes, so their history is kept and the
assembled folder is byte-identical to the flat `src/` folder of K23 R2.

**2b: package imports and installed layout (with V5.0).** Real package imports, an installed package folder, and the
installation root taken from configuration instead of the folder position are built together with the V5.0 installer
in the new roots (refactoring step 5, #15).

## Consequences

- The release package, the installer and the Windows acceptance test stay exactly as they are; CI proves it.
- Regression tests run in the assembled folder, as on an installation, not directly from `tests/regression/`.
- Files from before the refactoring stay excluded from lint; `pyproject.toml` lists them one by one, so new files in
  the same folders are linted.
- `tests/unit/` checks the assembly, and that every product file is in the installer's file lists or deliberately
  left out. A new module must therefore be added to the installer.
- This refines point 2 of [ADR-0009](0009-order-of-v5-and-k24-refactoring.md): the package imports of K24 step 2 move
  from before the V5 features to the V5.0 installer.
- Step 3 (replacing the V4.6–V4.7.3 modules) can start on this layout.
- The final package layout is decided with the V5.0 installer; until then, new V5 modules use flat imports too
  and are converted in step 2b.
