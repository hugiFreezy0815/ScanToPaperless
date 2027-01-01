"""What a decision about the name of a sender means for later documents, to show before it is stored (#9).

Nothing here writes: `ki_scan_actions` stores the decision as a correction, in the register of `ki_scan_names`.
"""

import ki_scan_actions as actions
import ki_scan_base as base
import ki_scan_names as names
import sender_folders

SAME, SEPARATE, RENAME = 'gleich', 'getrennt', 'umbenennen'      # as in `ki_scan_actions.register_action`


def register(root):
    return names.Registry.load(root / 'Programm' / base.NAMES_FILE)


def effect(root, action, first, second):
    """Tries the decision on a copy of the register. Raises `NamesError` if it is not possible."""
    before = register(root)
    after = before.copy()
    {SAME: after.confirm_same, SEPARATE: after.confirm_separate, RENAME: after.rename_sender}[action](first, second)
    if action == SEPARATE:
        taken_back = before.entry_of(first) is not None and before.entry_of(first) == before.entry_of(second)
        return (f'"{first}" und "{second}" sind verschiedene Aussteller.\n\nDokumente von "{first}" erhalten einen '
                'eigenen Ordner und eigene Regeln.'
                + (' Die bisherige Zuordnung wird aufgehoben.' if taken_back else ''))
    name = after.entry_of(second)
    folder = sender_folders.recorded(root, name, after)
    folder = f'Ordner: {folder}' if folder else 'Der Ordner wird mit dem ersten Dokument angelegt.'
    if action == RENAME:
        return f'"{first}" heisst kuenftig "{name}". Der bisherige Name bleibt als Schreibweise bekannt.\n\n{folder}'
    own = before.entry_of(first)
    merged = (f'ACHTUNG: "{own}" ist bisher ein eigener Aussteller und geht ganz in "{name}" auf.\n\n'
              if own not in (None, before.entry_of(second)) else '')
    return (f'"{first}" ist derselbe Aussteller wie "{name}".\n\n{merged}Aussteller: {name}\n{folder}\n'
            'Die Regeln beider Namen gelten dann gemeinsam. Widersprechen sie sich, entscheiden Sie.')


def short_effect(root, sender, short, settings):
    """`short`: the new short name, or '' to remove it."""
    old = actions.short_name_preview(root, sender, stored_short(root, sender), settings)[0]
    new = actions.short_name_preview(root, sender, short, settings)[0]
    folder = sender_folders.recorded(root, sender)
    return (f'Aussteller: {sender}\nKurzname: {short or "keiner"}\n\nBeispiel bisher: {old}\nBeispiel neu: {new}\n'
            + (f'Der Ordner "{folder}" bleibt, bis Sie ihn unten anpassen.' if folder else
               'Der Ordner wird mit dem ersten Dokument unter diesem Namen angelegt.'))


def stored_short(root, sender):
    key = names.fold(sender)
    return next((short for full, short in actions.short_names(root).items() if names.fold(full) == key), '')


def recognised(item):
    """The name of the sender as the analysis read it in a document in review."""
    stored = (item['daten'].get('felder') or {}).get('absender') or {}
    return (stored.get('original') or stored.get('wert') or '').strip()


def choices(registry, item, typed):
    """(known sender that the recognised name may be remembered for, similar senders that it may be separated from).

    A name that already belongs to a sender is not offered: two known senders are only merged on their own tab."""
    raw, known = recognised(item), registry.entry_of(typed) if typed else None
    if not raw:
        return None, []
    match, _, similar = registry.match_sender(raw)
    if known and match is None and not registry.separated(raw, known):
        return known, []
    return None, similar if names.fold(typed) == names.fold(raw) else []
