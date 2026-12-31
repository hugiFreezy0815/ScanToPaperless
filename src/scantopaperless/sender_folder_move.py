"""Move documents that are already filed after a change of a sender's short name or of the year option (#8).

Nothing moves by itself. The user asks for a plan, sees every file in the preview and confirms it; the move is one
correction that can be undone.
"""

import contextlib
from pathlib import Path

import ki_scan_archive as arc
import ki_scan_base as base
import ki_scan_names as names
import sender_folders

KIND = 'ordner_je_aussteller'


def plan_sender(root, sender, config, settings):
    """The folder for the present short name of a sender, and the planned move of all its documents into it."""
    folder = sender_folders.present_name(root, sender)
    registry = names.Registry.load(Path(root) / 'Programm' / base.NAMES_FILE)
    found = arc.search(_index(root), registry=registry, aussteller=sender)
    rels = sorted(e['rel'] for e in found)
    return folder, arc.plan(root, rels, {}, config, settings, registry=registry, refile=folder)


def plan_years(root, config, settings):
    """The planned move of all documents into or out of the folders per year, as the option says now."""
    return arc.plan(root, sorted(_index(root)), {}, config, settings, refile='')


def run(root, items, description, sender='', folder=''):
    """Carry out a confirmed plan. `sender` keeps `folder` from now on, also if it has no documents yet."""
    def unchanged():
        for item in items:
            if item['ausgeschlossen'] or item['unveraendert']:
                continue
            if item['ziel_rel'] != sender_folders.target(root, item['neu']['absender'], item['ziel_stem'], folder):
                raise arc.PlanOutdated('Die Einstellung fuer Jahresordner hat sich geaendert - bitte neue Vorschau')

    results, correction = arc.apply(root, items, KIND, description, precheck=unchanged)
    if correction is None and sender and sender_folders.recorded(root, sender) != folder:
        base.assert_writable(root)
        if sender_folders.present_name(root, sender) != folder:
            raise sender_folders.SenderFolderError('Der Kurzname hat sich geaendert - bitte Vorschau neu oeffnen')
        with base.CorrectionJournal(root).transaction(KIND, description) as tx:
            sender_folders.record(root, sender, folder, tx)
            correction = tx.id
    archive = arc.fertig(root)
    for left in {archive / Path(r['rel_alt']).parent for r in results}:
        while left != archive:
            with contextlib.suppress(OSError):      # not empty, or in use: the folder stays
                left.rmdir()
            left = left.parent  # noqa: PLW2901 - up to the archive
    return results, correction


def _index(root):
    index = arc.ArchiveIndex(root, with_text=False)
    index.refresh()
    return index.entries
