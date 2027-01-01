"""Entering, confirming and changing a pattern for the subject (#9). Mixin for ki_scan_gui.App."""

from tkinter import simpledialog

import ki_scan_actions as actions
import name_pattern
import rule_changes
from rule_dialogs import confirm_rule

DOUBT = 'Passt ein Dokument nicht eindeutig, kommt es in die Pruefung.'


class NamePatternDialogs:

    def confirm_review_pattern(self, values):
        """The pattern that the user confirmed for documents like this one; None if the user cancelled."""
        sender, kind = values['absender'].strip(), values['dokumentart'].strip()
        pattern = self.ask_pattern(sender, kind, name_pattern.suggest(values['betreff']))
        if not pattern:
            return None
        values = {**values, 'betreff': name_pattern.example(pattern, values['betreff']) or kind, 'dateiname': ''}
        name = actions.preview_review(self.ROOT, self.current, values, self.config_data, self.settings)['stem']
        return pattern if self.confirm_pattern(sender, kind, pattern, f'\n\nBeispiel: {name}.pdf') else None

    def ask_pattern(self, sender, kind, pattern):
        """A usable pattern, or '' if the user cancelled."""
        problem = ''
        while True:
            pattern = simpledialog.askstring(
                'Namensmuster', (problem + '\n\n' if problem else '') + f'Betreff fuer {kind} von {sender}.\n'
                f'{name_pattern.PERIOD} = Monat und Jahr, {name_pattern.YEAR} = Jahr aus dem Dokument:',
                initialvalue=pattern, parent=self)
            if pattern is None:
                return ''
            problem = name_pattern.problem(pattern.strip())
            if not problem:
                return pattern.strip()

    def confirm_pattern(self, sender, kind, pattern, example=''):
        return confirm_rule([(sender, kind)], f'Betreff: {pattern}{example}', DOUBT)

    def change_pattern(self, rid, rule):
        """Replace a pattern after a second confirmation."""
        sender, kind = rule['aussteller'], rule['dokumentart']
        pattern = self.ask_pattern(sender, kind, rule['muster'])
        if pattern and pattern != rule['muster'] and self.confirm_pattern(sender, kind, pattern):
            self.with_reason('Regel aendern', lambda reason: rule_changes.replace(
                self.ROOT, rid, reason, lambda tx: name_pattern.create(tx, sender, kind, pattern, rid)))
