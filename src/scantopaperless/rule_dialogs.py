"""What the dialogs for all kinds of rules share: the second confirmation (#9)."""

from tkinter import messagebox

import ki_scan_categories as cats

ALL_KINDS = 'alle Dokumentarten'


def confirm_rule(scopes, effect, doubt, parent=None):
    """Ask before a rule is stored. `scopes`: (sender, type) pairs, `effect`: what it does, `doubt`: its limits."""
    shown = '\n\n'.join(f'Aussteller: {sender}\nDokumentart: {kind or ALL_KINDS}' for sender, kind in scopes)
    return messagebox.askyesno(
        'Regel bestaetigen', f'Dauerhafte Regel speichern?\n\n{shown}\n{effect}\n\nSie gilt nur fuer kuenftige '
        f'Dokumente, abgelegte bleiben unveraendert. {doubt} Die Regel kann im Tab Kategorien geaendert und widerrufen '
        'werden.', **({'parent': parent} if parent else {}))


def ask_vehicle_spelling(spelling, vehicle, name):
    """Whether to remember the spelling for later documents; None if the user cancelled. `name`: an example."""
    return messagebox.askyesnocancel(
        'Fahrzeug merken', f'Im Dokument steht "{spelling}", gewaehlt ist "{vehicle}".\n\nAuch fuer kuenftige '
        f'Dokumente merken?\n\nJa = Dokumente mit "{spelling}" erhalten kuenftig das Fahrzeug "{vehicle}". '
        f'Beispiel: {name}.pdf\nNein = nur fuer dieses Dokument\nAbbrechen = noch nicht ablegen\n\n'
        'Der Ordner haengt nicht davon ab, abgelegte Dokumente bleiben unveraendert.', default='no')


def confirm_category_rule(config, entries, parent=None):
    """Second confirmation for category rules; entries: (sender, type or '', route)."""
    by_route = {}
    for sender, kind, route in dict.fromkeys(entries):
        by_route.setdefault(route, []).append((sender, kind))
    return all(confirm_rule(scopes, 'Kategorie: ' + cats.label(config, route),
                            'Ordner und Dateiname haengen nicht davon ab. Eine Regel fuer eine einzelne '
                            'Dokumentart geht vor.', parent) for route, scopes in by_route.items())
