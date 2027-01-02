"""Window "Kategorien bestaetigen" for filed documents (#9). Mixin for ki_scan_gui.App."""

import tkinter as tk
from tkinter import messagebox, ttk

import archive_location
import category_review
import ki_scan_actions as actions
import ki_scan_categories as categories
import ki_scan_rules as rules

MAX_REASONS = 20


class CategoryReviewWindow:
    category_window = None

    def build_category_review(self, parent):
        ttk.Button(parent, text='Kategorien bestaetigen ...', command=self.open_category_review).pack(side='left')

    def open_category_review(self):
        if self.category_window and self.category_window.winfo_exists():
            self.category_window.lift()
            self.load_unconfirmed()
            return
        window = self.category_window = tk.Toplevel(self)
        window.title('Kategorien bestaetigen')
        ttk.Label(window, text='Abgelegte Dokumente mit unbestaetigter Kategorie. Name und Ordner bleiben unveraendert.'
                  ).pack(anchor='w', padx=6, pady=4)
        note = ttk.Label(window, text='')
        note.pack(side='bottom', anchor='w', padx=6, pady=4)
        bar = ttk.Frame(window, padding=6)
        bar.pack(side='bottom', fill='x')
        tree = ttk.Treeview(window, columns=('file', 'proposal', 'conflict'), show='headings', height=14)
        for column, label, width in (('file', 'Dokument', 520), ('proposal', 'Vorschlag', 240),
                                     ('conflict', 'Hinweis', 520)):
            tree.heading(column, text=label)
            tree.column(column, width=width)
        tree.pack(fill='both', expand=True, padx=6)
        self.category_tree, self.category_note = tree, note

        names = [r['route'] for r in actions.route_choices(self.config_data)]
        routes = {categories.label(self.config_data, name): name for name in names}
        self.category_choice, self.category_vehicle = tk.StringVar(window), tk.StringVar(window)
        ttk.Button(bar, text='Vorschlag bestaetigen', command=self.confirm_proposals).pack(side='left')
        ttk.Label(bar, text='oder').pack(side='left', padx=6)
        ttk.Combobox(bar, textvariable=self.category_choice, values=sorted(routes), state='readonly',
                     width=30).pack(side='left')
        ttk.Label(bar, text='Fahrzeug').pack(side='left', padx=(6, 2))
        vehicles = sorted(set(rules.known_vehicles(self.config_data, self.ROOT).values()))
        ttk.Combobox(bar, textvariable=self.category_vehicle, values=vehicles, width=16).pack(side='left')
        ttk.Button(bar, text='Diese Kategorie setzen',
                   command=lambda: self.set_chosen_category(routes)).pack(side='left', padx=6)
        ttk.Button(bar, text='Oeffnen', command=self.open_unconfirmed).pack(side='right')
        self.load_unconfirmed()

    def load_unconfirmed(self):
        try:
            entries = category_review.unconfirmed(self.ROOT)
            conflicts = category_review.RuleConflicts(self.ROOT, self.config_data)
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)
            return
        self.unconfirmed = {e['rel']: (e['xmp'].get('archiveRoute', ''), e['xmp'].get('entity', '')) for e in entries}
        hints = {e['rel']: conflicts.text(e['xmp'].get('provider', ''), e['xmp'].get('documentType', ''))
                 for e in entries}
        self.category_tree.delete(*self.category_tree.get_children())
        for rel, (route, vehicle) in self.unconfirmed.items():
            proposal = ' - '.join(filter(None, (categories.label(self.config_data, route) if route else '', vehicle)))
            self.category_tree.insert('', 'end', iid=rel, values=(rel, proposal or '(kein Vorschlag)', hints[rel]))

    def confirm_proposals(self):
        self.confirm_categories({rel: self.unconfirmed[rel] for rel in self.category_tree.selection()})

    def set_chosen_category(self, routes):
        chosen = routes.get(self.category_choice.get(), ''), self.category_vehicle.get().strip()
        self.confirm_categories(dict.fromkeys(self.category_tree.selection(), chosen))

    def confirm_categories(self, choices):
        if not choices:
            self.category_note.configure(text='Bitte oben ein oder mehrere Dokumente markieren.')
            return
        try:
            changed, correction, left = category_review.confirm(self.ROOT, choices, self.config_data, self.settings)
        except Exception as exc:  # noqa: BLE001
            self.error(exc)
            self.load_unconfirmed()
            return
        self.load_unconfirmed()
        done = f'{len(changed)} Dokument(e) bestaetigt.'
        if changed:
            done += f' Korrektur {correction} (rueckgaengig im Reiter Korrekturen).'
        self.category_note.configure(text=done)
        if left:
            reasons = '\n'.join(f'{rel}: {reason}' for rel, reason in list(left.items())[:MAX_REASONS])
            if len(left) > MAX_REASONS:
                reasons += f'\n... und {len(left) - MAX_REASONS} weitere'
            messagebox.showwarning('Nicht geaendert', reasons, parent=self.category_tree)

    def open_unconfirmed(self):
        for rel in self.category_tree.selection()[:1]:
            self.open_path(archive_location.folder(self.ROOT) / rel)
