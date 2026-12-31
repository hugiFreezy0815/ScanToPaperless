"""Tab for the list of document types (#6): add, change, rename, merge and turn off types. Mixin for ki_scan_gui.App."""

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import document_types

PERIOD_LABELS = {'none': 'keiner', 'add_to_subject': 'an den Betreff anfuegen',
                 'replace_subject': 'ersetzt den Betreff (Dokumentart Monat Jahr)'}


class DocumentTypesTab:

    def build_document_types(self):
        f = self.tabs['dokumentarten']
        self.types_enabled = tk.BooleanVar()
        ttk.Checkbutton(f, text='Nur Dokumentarten aus dieser Liste in Dateinamen verwenden. Alles andere geht zur '
                                'Pruefung.', variable=self.types_enabled, command=self.types_toggle).pack(anchor='w')
        ttk.Label(f, text='Gilt ab dem naechsten Stapel, bestehende Dateien bleiben. Die Liste ersetzt dann die '
                          'Einstellung fuer Lohnabrechnungen im Tab Dateinamen.').pack(anchor='w', pady=(0, 6))
        ttk.Label(f, text='Ist die Liste eingeschaltet, beginnt der Name mit Monat oder Jahr (2026-03_...), wenn das '
                          'Dokument kein genaues Datum nennt. Ohne Datum geht es zur Pruefung. Steht der Zeitraum '
                          'vorne, nennt der Name ihn statt des Datums.').pack(anchor='w', pady=(0, 6))
        form = ttk.Frame(f)
        form.pack(side='bottom', fill='x', pady=(6, 0))
        self.types_tree = ttk.Treeview(f, columns=('name', 'synonyms', 'period', 'active'), show='headings', height=8,
                                       selectmode='browse')
        for column, label, width in (('name', 'Dokumentart', 200), ('synonyms', 'Synonyme', 620),
                                     ('period', 'Zeitraum', 320), ('active', 'Aktiv', 60)):
            self.types_tree.heading(column, text=label)
            self.types_tree.column(column, width=width)
        self.types_tree.pack(fill='both', expand=True)
        self.types_tree.bind('<<TreeviewSelect>>', self.types_pick)
        self.type_name, self.type_synonyms, self.type_period = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.type_active, self.type_in_front = tk.BooleanVar(value=True), tk.BooleanVar()
        ttk.Label(form, text='Dokumentart').grid(row=0, column=0, sticky='w')
        ttk.Entry(form, textvariable=self.type_name, width=40).grid(row=0, column=1, sticky='w')
        ttk.Checkbutton(form, text='aktiv', variable=self.type_active).grid(row=0, column=2, sticky='w', padx=8)
        ttk.Label(form, text='Synonyme (mit ; getrennt)').grid(row=1, column=0, sticky='w')
        ttk.Entry(form, textvariable=self.type_synonyms, width=90).grid(row=1, column=1, columnspan=4, sticky='w',
                                                                       pady=2)
        ttk.Label(form, text='Zeitraum im Betreff').grid(row=2, column=0, sticky='w')
        ttk.Combobox(form, textvariable=self.type_period, values=list(PERIOD_LABELS.values()), state='readonly',
                     width=44).grid(row=2, column=1, sticky='w')
        ttk.Checkbutton(form, text='Name beginnt mit dem Zeitraum (2026-03_...) statt mit dem Datum',
                        variable=self.type_in_front).grid(row=3, column=1, columnspan=4, sticky='w')
        for column, (label, command) in enumerate((('Speichern', self.types_put), ('Umbenennen ...', self.types_rename),
                                                   ('Zusammenfuehren ...', self.types_merge)), 2):
            ttk.Button(form, text=label, command=command).grid(row=2, column=column, padx=3)
        self.load_document_types()

    def load_document_types(self):
        try:
            types = document_types.read(self.ROOT)
        except document_types.DocumentTypesError as exc:
            self.error(exc)
            return
        self.types_enabled.set(types.data['enabled'])
        self.review_type_box['values'] = types.names if types.data['enabled'] else ()
        self.types_tree.delete(*self.types_tree.get_children())
        for e in types.entries:
            self.types_tree.insert('', 'end', iid=e['name'], values=(
                e['name'], '; '.join(e['synonyms']),
                'vorne im Namen' if e.get('period_in_front') else PERIOD_LABELS[e['period']],
                'ja' if e['active'] else 'nein'))
        self.type_name.set('')
        self.type_synonyms.set('')
        self.type_period.set(PERIOD_LABELS['none'])
        self.type_active.set(True)
        self.type_in_front.set(False)

    def types_pick(self, _event=None):
        for name in self.types_tree.selection():
            entry = document_types.read(self.ROOT).entry(name)
            self.type_name.set(entry['name'])
            self.type_synonyms.set('; '.join(entry['synonyms']))
            self.type_period.set(PERIOD_LABELS[entry['period']])
            self.type_active.set(entry['active'])
            self.type_in_front.set(entry.get('period_in_front', False))

    def types_change(self, change, description):
        """Apply `change` to the stored list. After an error the list is as before."""
        try:
            types = document_types.read(self.ROOT)
            change(types)
            document_types.save(self.ROOT, types, description)
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)
        self.load_document_types()

    def types_toggle(self):
        enabled = self.types_enabled.get()
        self.types_change(lambda types: types.data.update(enabled=enabled),
                          'Liste der Dokumentarten ' + ('eingeschaltet' if enabled else 'ausgeschaltet'))

    def types_put(self):
        name, synonyms = self.type_name.get(), self.type_synonyms.get().split(';')
        period = next(key for key, label in PERIOD_LABELS.items() if label == self.type_period.get())
        self.types_change(lambda types: types.put(name, synonyms, period, self.type_active.get(),
                                                  self.type_in_front.get()),
                          f'Dokumentart gespeichert: {name}')

    def types_selected(self):
        return next(iter(self.types_tree.selection()), '')

    def types_rename(self):
        name = self.types_selected()
        new = name and simpledialog.askstring('Umbenennen', f'Neuer Name fuer "{name}" (nur kuenftige Dokumente):',
                                              initialvalue=name, parent=self)
        if new:
            self.types_change(lambda types: types.rename(name, new), f'Dokumentart umbenannt: {name} -> {new}')

    def types_merge(self):
        name = self.types_selected()
        target = name and simpledialog.askstring('Zusammenfuehren', f'"{name}" gehoert kuenftig zu:',
                                                 parent=self)
        if target and messagebox.askyesno('Zusammenfuehren',
                                          f'"{name}" entfaellt und wird Synonym von "{target}". Fortfahren?'):
            self.types_change(lambda types: types.merge(name, target),
                              f'Dokumentart zusammengefuehrt: {name} -> {target}')
