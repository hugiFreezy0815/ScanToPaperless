"""Which documents a confirmed rule is for, and storing one (#9).

A rule names a sender and, unless it is for all documents of the sender, a document type. It keeps applying after the
user renamed the sender or the type: the old name stays a spelling or a synonym of the new one.
"""

from pathlib import Path

import document_types
import ki_scan_base as base
import ki_scan_names as names
import ki_scan_rules as rules


class Scope:

    def __init__(self, registry=None, types=None):
        self.registry, self.types = registry, types

    @classmethod
    def load(cls, root):
        return cls(names.Registry.load(Path(root) / 'Programm' / base.NAMES_FILE), document_types.load(root))

    def covers(self, rule, sender, kind):
        """`rule` is for documents of this sender and type. One without a type is for all types."""
        return self._same_sender(rule['aussteller'], sender) and \
            (not rule.get('dokumentart') or self._same_kind(rule['dokumentart'], kind))

    def _same_sender(self, one, other):
        if rules.tokens(one) == rules.tokens(other):
            return True
        found = [self.registry.entry_of(name) for name in (one, other)] if self.registry else [None]
        return None not in found and found[0] == found[1]

    def _same_kind(self, one, other):
        if rules.tokens(one) == rules.tokens(other):
            return True
        found = [self.types.match(kind) for kind in (one, other)] if self.types else [None]
        return None not in found and found[0]['name'] == found[1]['name']
