"""The list of confirmed rules on the tab Kategorien (#9). Mixin for ki_scan_gui.App."""

from tkinter import messagebox, simpledialog, ttk

import date_rule
import ki_scan_categories as categories
import ki_scan_gui_archive as archive_gui
import ki_scan_learning as learning
import name_pattern
import rule_changes
from rule_dialogs import confirm_category_rule

KINDS = {learning.SPECIFIC: 'Kategorie', learning.GENERAL: 'Kategorie, alle Arten',
         name_pattern.KIND: 'Namensmuster', date_rule.KIND: 'Datumsregel'}
COLUMNS = (('kind', 140, 'Regel fuer'), ('sender', 150, 'Aussteller'), ('type', 120, 'Dokumentart'),
           ('effect', 180, 'Wirkung'), ('state', 90, 'Status'), ('since', 130, 'Erstellt'))


class RuleList:

    def build_rule_list(self, parent):
        ttk.Label(parent, text='Regeln (nur ausdruecklich bestaetigte)').pack(anchor='w', pady=(8, 0))
        self.rule_tree = ttk.Treeview(parent, columns=[c for c, _, _ in COLUMNS], show='headings', height=5)
        for column, width, text in COLUMNS:
            self.rule_tree.heading(column, text=text)
            self.rule_tree.column(column, width=width)
        bar = ttk.Frame(parent)
        bar.pack(side='bottom', fill='x', pady=2)
        self.rule_tree.pack(fill='both', expand=True)
        for text, command in (('Aendern ...', self.rule_change), ('Aus-/Einschalten ...', self.rule_switch),
                              ('Widerrufen ...', self.rule_revoke), ('Verlauf ...', self.rule_history)):
            ttk.Button(bar, text=text, command=command).pack(side='left', padx=2)
        archive_gui.flow(bar)

    def load_rules(self):
        self.rule_tree.delete(*self.rule_tree.get_children())
        rules = {rid: r for rid, r in learning.load(self.ROOT)['regeln'].items() if isinstance(r, dict)}
        for rid, rule in sorted(rules.items(), key=lambda entry: entry[1].get('erstellt', ''), reverse=True):
            self.rule_tree.insert('', 'end', iid=rid, values=(
                KINDS.get(rule['art'], rule['art']), rule['aussteller'], rule.get('dokumentart', ''),
                self.rule_effect(rule),
                rule_changes.state(rule), rule.get('erstellt', '')[:16].replace('T', ' ')))

    def rule_effect(self, rule):
        route = rule['route']
        return rule.get('muster') or rule.get('beschriftung') or \
            (categories.label(self.config_data, route) if route in self.config_data['routes'] else route)

    def selected_rule(self):
        """Number and content of the selected rule; (None, None) if none is selected."""
        [rid] = self.rule_tree.selection()[:1] or [None]
        return rid, learning.load(self.ROOT)['regeln'].get(rid)

    def changeable_rule(self):
        """Like `selected_rule`, but not a kind of rule that this version does not know, as after a rollback."""
        rid, rule = self.selected_rule()
        if rule and rule['art'] not in KINDS:
            self.error(ValueError('Diese Regel stammt von einer neueren Version und kann hier nur widerrufen werden.'))
            return None, None
        return rid, rule

    def rule_change(self):
        rid, rule = self.changeable_rule()
        if rule:
            change = {name_pattern.KIND: self.change_pattern, date_rule.KIND: self.change_label}
            self.run_rule_step(rule, 'regel_geaendert',
                               lambda: change.get(rule['art'], self.change_category_rule)(rid, rule))

    def rule_switch(self):
        rid, rule = self.changeable_rule()
        if rule:
            on = rule_changes.state(rule) != rule_changes.ACTIVE
            step = rule_changes.switch_on if on else rule_changes.switch_off
            self.run_rule_step(rule, 'regel_eingeschaltet' if on else 'regel_ausgeschaltet', lambda: self.with_reason(
                'Regel einschalten' if on else 'Regel ausschalten', lambda reason: step(self.ROOT, rid, reason)))

    def rule_revoke(self):
        rid, rule = self.selected_rule()
        if rule:
            self.run_rule_step(rule, 'regel_widerrufen', lambda: self.with_reason(
                'Regel endgueltig widerrufen', lambda reason: rule_changes.revoke(self.ROOT, rid, reason)))

    def rule_history(self):
        rid, rule = self.selected_rule()
        if rule:
            steps = rule_changes.history(learning.load(self.ROOT), rid)
            messagebox.showinfo('Verlauf der Regel', '\n'.join(
                f'{time[:16].replace("T", " ")}  {what}' + (f': {reason}' if reason else '')
                for time, what, reason in steps))

    def change_category_rule(self, rid, rule):
        route = archive_gui.choose_category(self, self.config_data, 'Regel aendern: neue Kategorie waehlen')
        if route and route != rule['route'] and \
                confirm_category_rule(self.config_data, [(rule['aussteller'], rule['dokumentart'], route)]):
            self.with_reason('Regel aendern',
                             lambda reason: rule_changes.set_category(self.ROOT, rid, route, reason))

    def with_reason(self, title, step):
        """Ask for the reason, then do `step(reason)`. Nothing happens if the user cancels."""
        text, reason = '', ''
        while True:
            reason = simpledialog.askstring(title, (text + '\n\n' if text else '') + 'Die Aenderung gilt nur fuer '
                                            'kuenftige Dokumente.\nGrund:', initialvalue=reason, parent=self)
            if reason is None:
                return
            text = rule_changes.problem(reason)
            if not text:
                step(reason)
                return

    def run_rule_step(self, rule, kind, step):
        """Do a step of this kind. One that is not possible is refused before its first dialog."""
        try:
            rule_changes.check(rule, kind)
            step()
            self.load_rules()
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)
