"""Template for file names with a preview while typing, and the longest path (#8). Mixin for ki_scan_gui.App."""

import tkinter as tk
from tkinter import ttk

import name_template

EXAMPLE = (['Rechnung'], ['Strom', '2026'])


class NameTemplateRow:

    def build_name_template(self, parent):
        row = ttk.Frame(parent)
        row.pack(fill='x', pady=(4, 0))
        self.name_template, self.template_preview = tk.StringVar(), tk.StringVar()
        ttk.Label(row, text='Vorlage: Datum_Absender_').pack(side='left')
        ttk.Entry(row, textvariable=self.name_template, width=34).pack(side='left')
        ttk.Button(row, text='Speichern', command=self.save_name_template).pack(side='left', padx=6)
        ttk.Button(row, text='Standard',
                   command=lambda: self.name_template.set(name_template.DEFAULT)).pack(side='left')
        ttk.Label(row, textvariable=self.template_preview).pack(side='left', padx=8)
        self.name_template.trace_add('write', self.preview_name_template)
        self.name_template.set(name_template.load(self.ROOT))

    def build_path_limit(self, parent):
        box = ttk.LabelFrame(parent, text='Pfad (nur neue Ablagen)', padding=6)
        box.pack(side='right', anchor='n', padx=8)
        self.path_limit = tk.StringVar(value=str(name_template.path_limit(self.ROOT)))
        ttk.Label(box, text='Hoechstlaenge').grid(row=0, column=0, sticky='w')
        ttk.Entry(box, textvariable=self.path_limit, width=6).grid(row=0, column=1, padx=6)
        ttk.Button(box, text='Speichern', command=self.save_path_limit).grid(row=1, column=0, columnspan=2, pady=(6, 0))

    def save_path_limit(self):
        try:
            name_template.save_path_limit(self.ROOT, self.path_limit.get().strip())
        except Exception as exc:  # noqa: BLE001
            self.error(exc)
        self.path_limit.set(str(name_template.path_limit(self.ROOT)))

    def preview_name_template(self, *_event):
        template = self.name_template.get().strip()
        words = '-'.join(name_template.arrange(template, *EXAMPLE))
        self.template_preview.set(name_template.problem(template)
                                  or f'2026-01-31_Muster_{words}.pdf (nur kuenftige Namen)')

    def save_name_template(self):
        try:
            name_template.save(self.ROOT, self.name_template.get().strip())
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)
