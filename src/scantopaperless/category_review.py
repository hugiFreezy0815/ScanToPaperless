"""Confirm or change the category of filed documents in a separate archive (#9, D-03).

The category never keeps a document from being filed, so this list blocks nothing. Only the metadata of a document
changes; its name and folder stay. All documents of one call are one correction.
"""

import ki_scan as scan
import ki_scan_archive as arc
import ki_scan_categories as categories
import ki_scan_ids as ids
import ki_scan_learning as learning

KIND = 'archivkorrektur'


def unconfirmed(root):
    """The index entries of the filed documents whose category nobody has confirmed, sorted by sender and name."""
    index = arc.ArchiveIndex(root, with_text=False)
    index.refresh()
    found = [e for e in index.entries.values() if (e.get('xmp') or {}).get('categoryStatus') == 'unconfirmed']
    return sorted(found, key=lambda e: e['rel'].casefold())


class RuleConflicts:
    """Finds confirmed category rules that contradict each other now, whatever the analysis of a document found."""

    def __init__(self, root, config):
        self.config, self.data, self.scope = config, learning.load(root), learning.Scope.load(root)

    def text(self, sender, kind):
        """The conflict for documents of this sender and type, or ''."""
        found = learning.rules_for(self.data, sender, kind, self.scope)
        if not learning.disagree(self.config, found):
            return ''
        names = dict.fromkeys(categories.label(self.config, rule['route']) for _, rule in found)
        return f'Regeln widersprechen sich: {" oder ".join(names)}. Bitte im Tab Kategorien eine ausschalten.'


def confirm(root, choices, config, settings):
    """Set the category of each document in `choices`, {path in the archive: (route, vehicle)}, as confirmed.

    Returns the paths that changed, the ID of the correction (None without a change) and {path: reason} of the others.
    A document whose category was confirmed in the meantime keeps it.
    """
    try:
        return _confirm(root, choices, config, settings)
    except arc.ArchiveOpError:      # a file changed after it was planned: nothing was written, so plan again once
        return _confirm(root, choices, config, settings)


def _confirm(root, choices, config, settings):
    items, left = [], {}
    for rel, (chosen, vehicle) in choices.items():
        route = categories.resolve(config, chosen) if chosen else None
        if not route:
            left[rel] = 'Kategorie gibt es nicht mehr' if chosen else 'keine Kategorie gewaehlt oder vorgeschlagen'
            continue
        if config['routes'][route].get('entity') == 'text' and not vehicle:
            left[rel] = 'Fahrzeug fehlt'
            continue
        [item] = arc.plan(root, [rel], {'route': route, 'entity': vehicle}, config, settings)
        if item['ausgeschlossen']:
            code = item['ausgeschlossen']
            left[rel] = item.get('grund') or ids.GRUND.get(code, code)
        elif scan.read_xmp(item['pdf']).get('categoryStatus') != 'unconfirmed':
            left[rel] = 'Kategorie wurde inzwischen schon bestaetigt'
        else:
            items.append(item)

    def learn(tx, results):
        """Remember the decision for this document, as when a review is finished. This never creates a rule."""
        for result in results:
            new = result['neu']
            if result.get('id'):
                learning.observe(root, result['id'], new['absender'], new['dokumentart'], new['route'],
                                 new.get('entity') or None, 'manuell', tx=tx, correction=tx.id)

    results, correction = arc.apply(root, items, KIND, f'Kategorie bestaetigt: {len(items)} Dokument(e)', learn=learn)
    return [r['rel_alt'] for r in results], correction, left
