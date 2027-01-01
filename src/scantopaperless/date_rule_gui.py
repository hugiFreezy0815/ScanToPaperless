"""Entering, confirming and changing the label in front of the date (#9). Mixin for ki_scan_gui.App."""

from tkinter import simpledialog

import date_rule
import ki_scan_actions as actions
import rule_changes
from rule_dialogs import confirm_rule

DOUBT = 'Steht dort kein eindeutiges Datum, kommt das Dokument in die Pruefung.'


class DateRuleDialogs:

    def confirm_review_date(self, values):
        """The label that the user confirmed for documents like this one; None if the user cancelled."""
        sender, kind, date = values['absender'].strip(), values['dokumentart'].strip(), values['datum']
        if date.startswith('0000'):
            raise ValueError('Bitte zuerst das Datum eintragen.')
        pages = actions.document_text(self.current['pdf'])

        def problem(label):
            found = date_rule.values(label, pages)
            return '' if found == [date] else \
                f'Hinter "{label}" steht in diesem Dokument {" und ".join(found) or "kein Datum"}, nicht {date}.'
        label = self.ask_label(sender, kind, date_rule.suggest(pages, date), problem)
        return label if label and self.confirm_label(sender, kind, label, f' (hier {date})') else None

    def ask_label(self, sender, kind, label, more=lambda label: ''):
        """A usable label, or '' if the user cancelled. `more` names further problems."""
        problem = ''
        while True:
            label = simpledialog.askstring(
                'Datumsregel', (problem + '\n\n' if problem else '') + f'Datum fuer {kind} von {sender}.\n'
                'Beschriftung, die direkt vor oder ueber dem Datum steht:', initialvalue=label, parent=self)
            if label is None:
                return ''
            label = label.strip()
            problem = date_rule.problem(label) or more(label)
            if not problem:
                return label

    def confirm_label(self, sender, kind, label, example=''):
        return confirm_rule([(sender, kind)], f'Datum: steht bei "{label}"{example}', DOUBT)

    def change_label(self, rid, rule):
        """Replace a date rule after a second confirmation."""
        sender, kind = rule['aussteller'], rule['dokumentart']
        label = self.ask_label(sender, kind, rule['beschriftung'])
        if label and label != rule['beschriftung'] and self.confirm_label(sender, kind, label):
            self.with_reason('Regel aendern', lambda reason: rule_changes.replace(
                self.ROOT, rid, reason, lambda tx: date_rule.create(tx, sender, kind, label, rid)))
