"""Names of senders (#9): spellings, different senders and short names, each with a second confirmation.

Mixin for ki_scan_gui.App.
"""

import tkinter as tk
from tkinter import messagebox, ttk

import ki_scan_actions as actions
import ki_scan_gui_archive as archive_gui
import ki_scan_names as names
import sender_names

TITLES = {sender_names.SAME: 'Derselbe Aussteller', sender_names.SEPARATE: 'Verschiedene Aussteller',
          sender_names.RENAME: 'Aussteller umbenennen'}


def confirm(title, effect, later):
    """Nothing about a name is stored before the user has seen what it does."""
    return messagebox.askyesno(title, f'Dauerhaft speichern?\n\n{effect}\n\nDas gilt nur fuer kuenftige Dokumente, '
                                      f'abgelegte bleiben unveraendert. {later}')


class SenderNames:

    # ---------------------------------------------------------- tab Aussteller und Ordner
    def build_register(self):
        tab = self.tabs['aussteller']
        self.register_text = tk.Text(tab, height=18, wrap='none', font=('Consolas', 9))
        self.register_text.pack(fill='both', expand=True)
        form = ttk.Frame(tab)
        form.pack(fill='x', pady=6)
        self.reg_a, self.reg_b = tk.StringVar(), tk.StringVar()
        self.register_boxes = []
        for row, (text, var) in enumerate((('Name A', self.reg_a), ('Name B / neu', self.reg_b))):
            ttk.Label(form, text=text).grid(row=row, column=0, sticky='w')
            box = ttk.Combobox(form, textvariable=var, width=50)
            box.grid(row=row, column=1, padx=4)
            self.register_boxes.append(box)
        buttons = ttk.Frame(tab)
        buttons.pack(fill='x')
        for text, action in (('A ist derselbe Aussteller wie B ...', sender_names.SAME),
                             ('A und B sind verschieden ...', sender_names.SEPARATE),
                             ('A umbenennen in B ...', sender_names.RENAME)):
            ttk.Button(buttons, text=text, command=lambda a=action: self.change_register(a)).pack(side='left')
        archive_gui.flow(buttons)

    def load_register(self):
        registry = sender_names.register(self.ROOT)
        self.register_text.delete('1.0', 'end')
        self.register_text.insert('end', registry.summary())
        spellings = {v for entry in registry.senders.values() for v in entry['varianten']}
        open_names = {q['absender'] for q in registry.data['offene_fragen']}
        for box in self.register_boxes:
            box['values'] = sorted({*registry.senders, *spellings, *open_names}, key=names.fold)

    def change_register(self, action):
        first, second = self.reg_a.get().strip(), self.reg_b.get().strip()
        if not first or not second:
            return
        try:
            if self.confirm_names(action, first, second):
                self.with_reason(TITLES[action], lambda reason: actions.register_action(
                    self.ROOT, action, first, second, reason=reason))
                self.load_register()
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)

    def confirm_names(self, action, first, second):
        return confirm(TITLES[action], sender_names.effect(self.ROOT, action, first, second),
                       'Im Reiter "Aussteller und Ordner" koennen Sie es spaeter aendern.')

    # ---------------------------------------------------------- short names, tab Dateinamen
    def build_short_names(self, parent):
        box = ttk.LabelFrame(parent, padding=6, text='Kurznamen fuer Absender (nur kuenftige Dateinamen; bestehende '
                                                     'Dateien bleiben)')
        box.pack(fill='x', pady=6)
        self.short_tree = ttk.Treeview(box, columns=('absender', 'kurzname'), show='headings', height=3,
                                       selectmode='browse')
        for column, width in (('absender', 520), ('kurzname', 260)):
            self.short_tree.heading(column, text=column)
            self.short_tree.column(column, width=width)
        self.short_tree.grid(row=0, column=0, columnspan=6, sticky='we')
        self.short_tree.bind('<<TreeviewSelect>>', self.pick_short)
        self.short_sender, self.short_value = tk.StringVar(), tk.StringVar()
        self.short_preview = tk.StringVar()
        ttk.Label(box, text='Absender').grid(row=1, column=0, sticky='w')
        self.short_combo = ttk.Combobox(box, textvariable=self.short_sender, width=60)
        self.short_combo.grid(row=1, column=1, sticky='we')
        ttk.Label(box, text='Kurzname').grid(row=1, column=2, sticky='w', padx=(8, 0))
        ttk.Entry(box, textvariable=self.short_value, width=28).grid(row=1, column=3, sticky='we')
        box.columnconfigure((1, 3), weight=1)       # in a narrow window the fields shrink, not the buttons
        for column, (text, command) in enumerate((('Vorschau', self.preview_short),
                                                  ('Speichern', lambda: self.save_short(False)),
                                                  ('Entfernen', lambda: self.save_short(True))), 4):
            ttk.Button(box, text=text, command=command).grid(row=1, column=column, padx=3)
        ttk.Label(box, textvariable=self.short_preview).grid(row=2, column=0, columnspan=7, sticky='w', pady=(4, 0))

    def load_short_names(self):
        try:
            entries = actions.short_names(self.ROOT)
            senders = sorted({*sender_names.register(self.ROOT).senders, *entries}, key=str.casefold)
        except Exception as exc:  # noqa: BLE001
            self.error(exc)
            return
        self.short_tree.delete(*self.short_tree.get_children())
        for full, short in sorted(entries.items(), key=lambda entry: entry[0].casefold()):
            self.short_tree.insert('', 'end', values=(full, short))
        self.short_combo['values'] = senders

    def pick_short(self, _event=None):
        chosen = self.short_tree.selection()
        if chosen:
            full, short = self.short_tree.item(chosen[0], 'values')
            self.short_sender.set(full)
            self.short_value.set(short)
            self.preview_short()

    def preview_short(self):
        sender = self.short_sender.get().strip()
        if not sender:
            return
        try:
            name, how = actions.short_name_preview(self.ROOT, sender, self.short_value.get(), self.settings)
            self.short_preview.set(f'Beispiel: {name}  ({len(name)} Zeichen; Absenderteil: {how})')
        except Exception as exc:  # noqa: BLE001
            self.short_preview.set('Ungueltig: ' + str(exc))

    def save_short(self, remove):
        """A new short name needs the confirmation, a change or removal also a reason."""
        sender, short = self.short_sender.get().strip(), '' if remove else self.short_value.get().strip()
        if not sender:
            return
        try:
            old = sender_names.stored_short(self.ROOT, sender)
            if short == old:
                return
            effect = sender_names.short_effect(self.ROOT, sender, short, self.settings)
            if not confirm('Kurzname', effect, 'Der Kurzname kann jederzeit geaendert oder entfernt werden.'):
                return

            def store(reason=''):
                actions.set_short_name(self.ROOT, sender, short, reason)
            if old:
                self.with_reason('Kurzname aendern', store)
            else:
                store()
            self.load_short_names()
            self.preview_short()
        except Exception as exc:  # noqa: BLE001
            self.error(exc)

    # ---------------------------------------------------------- sender of a document in review
    def build_sender_choice(self, form, row):
        """Buttons below the sender, only shown if the name in the document is not assigned yet."""
        self.spelling_button = ttk.Button(form, command=self.remember_spelling)
        self.separate_button = ttk.Button(form, command=self.separate_sender)
        for button in (self.spelling_button, self.separate_button):
            button.grid(row=row, column=1, sticky='w', pady=2)
            button.grid_remove()
        self.review_register = None

    def load_sender_choice(self):
        """Offer the known senders in the field, similar ones first."""
        self.review_register = registry = sender_names.register(self.ROOT)
        similar = registry.match_sender(sender_names.recognised(self.current))[2]
        rest = sorted((n for n in registry.senders if n not in similar), key=names.fold)
        self.review_sender_box['values'] = [*similar, *rest]

    def show_sender_choice(self):
        known, similar = self.sender_choices() if self.current else (None, [])
        self.spelling_button.configure(text='Schreibweise fuer diesen Aussteller merken ...')
        self.separate_button.configure(text=f'Ist nicht {" / ".join(similar)[:40]} ...')
        for button, visible in ((self.spelling_button, known), (self.separate_button, similar)):
            if visible:
                button.grid()
            else:
                button.grid_remove()

    def sender_choices(self):
        return sender_names.choices(self.review_register, self.current, self.fields['absender'].get().strip())

    def remember_spelling(self):
        self.decide_sender(sender_names.SAME)

    def separate_sender(self):
        self.decide_sender(sender_names.SEPARATE)

    def decide_sender(self, action):
        """Store the decision at once; the document itself stays in review."""
        try:
            raw = sender_names.recognised(self.current)
            known, similar = self.sender_choices()
            for other in similar if action == sender_names.SEPARATE else [known] if known else []:
                if not self.confirm_names(action, raw, other):
                    break
                actions.register_action(self.ROOT, action, raw, other)
            self.load_sender_choice()
            self.show_sender_choice()
        except Exception as exc:  # noqa: BLE001
            self.error(exc)
