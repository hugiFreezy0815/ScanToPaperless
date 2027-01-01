"""Entering, confirming and changing a pattern for the subject (#9). Mixin for ki_scan_gui.App."""

from tkinter import messagebox, simpledialog

import ki_scan_actions as actions
import ki_scan_base as base
import ki_scan_learning as learning
import name_pattern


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
        return messagebox.askyesno(
            'Namensmuster bestaetigen', f'Dauerhafte Regel speichern?\n\nAussteller: {sender}\nDokumentart: {kind}\n'
            f'Betreff: {pattern}{example}\n\nSie gilt nur fuer kuenftige Dokumente. Ordner und abgelegte Dokumente '
            'bleiben unveraendert. Passt ein Dokument nicht eindeutig, kommt es in die Pruefung. Die Regel kann im Tab '
            'Kategorien geaendert und widerrufen werden.')

    def change_pattern(self, rid, rule):
        """Replace a pattern after a second confirmation; the old rule stays in the list as inactive."""
        pattern = self.ask_pattern(rule['aussteller'], rule['dokumentart'], rule['muster'])
        if not pattern or pattern == rule['muster'] or \
                not self.confirm_pattern(rule['aussteller'], rule['dokumentart'], pattern):
            return
        base.assert_writable(self.ROOT)
        with base.CorrectionJournal(self.ROOT).transaction('regel_geaendert', f'{rid} -> {pattern}') as tx:
            if not (learning.load(self.ROOT)['regeln'].get(rid) or {}).get('aktiv'):
                raise ValueError('Diese Regel gilt nicht mehr. Bitte die Liste neu laden.')
            name_pattern.create(tx, rule['aussteller'], rule['dokumentart'], pattern, rid)
