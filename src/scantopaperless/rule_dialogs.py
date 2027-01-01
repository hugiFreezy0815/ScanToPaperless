"""Steps that the dialogs for all kinds of rules share: second confirmation and replacing a rule (#9)."""

from tkinter import messagebox

import ki_scan_base as base
import ki_scan_learning as learning

ALL_KINDS = 'alle Dokumentarten'


def confirm_rule(scopes, effect, doubt, parent=None):
    """Ask before a rule is stored. `scopes`: (sender, type) pairs, `effect`: what it does, `doubt`: its limits."""
    shown = '\n\n'.join(f'Aussteller: {sender}\nDokumentart: {kind or ALL_KINDS}' for sender, kind in scopes)
    return messagebox.askyesno(
        'Regel bestaetigen', f'Dauerhafte Regel speichern?\n\n{shown}\n{effect}\n\nSie gilt nur fuer kuenftige '
        f'Dokumente, abgelegte bleiben unveraendert. {doubt} Die Regel kann im Tab Kategorien geaendert und widerrufen '
        'werden.', **({'parent': parent} if parent else {}))


def replace_rule(root, rid, text, create):
    """Let `create(tx)` store the new version of a rule; the old one stays in the list as inactive."""
    base.assert_writable(root)
    with base.CorrectionJournal(root).transaction('regel_geaendert', f'{rid} -> {text}') as tx:
        if not (learning.load(root)['regeln'].get(rid) or {}).get('aktiv'):
            raise ValueError('Diese Regel gilt nicht mehr. Bitte die Liste neu laden.')
        create(tx)
