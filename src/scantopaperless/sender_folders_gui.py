"""Buttons for the folders per sender (#8), shown only for a separate archive. Mixin for ki_scan_gui.App."""

import tkinter as tk
from tkinter import messagebox, ttk

import sender_folder_move
import sender_folders


class SenderFoldersBox:

    def build_sender_folders(self, parent):
        if not sender_folders.active(self.ROOT):
            return
        try:
            self.year_folder = tk.BooleanVar(value=sender_folders.year_folder(self.ROOT))
        except sender_folders.SenderFolderError as exc:
            self.error(exc)
            return
        box = ttk.LabelFrame(parent, padding=6, text='Ordner je Absender (bestehende Dokumente bleiben, bis sie hier '
                                                     'verschoben werden)')
        box.pack(fill='x', pady=6)
        ttk.Checkbutton(box, text='Darunter ein Ordner je Jahr (nur neue Dokumente)', variable=self.year_folder,
                        command=self.save_year_folder).pack(side='left')
        ttk.Button(box, text='Jahresordner auch fuer bestehende Dokumente ...',
                   command=self.apply_year_folders).pack(side='left', padx=6)
        ttk.Button(box, text='Ordner des Absenders an den Kurznamen anpassen ...',
                   command=self.apply_sender_folder).pack(side='left')

    def save_year_folder(self):
        try:
            sender_folders.set_year_folder(self.ROOT, self.year_folder.get())
        except Exception as exc:  # noqa: BLE001 - shown to the user, like in the other tabs
            self.error(exc)
        self.year_folder.set(sender_folders.year_folder(self.ROOT))

    def apply_year_folders(self):
        try:
            items = sender_folder_move.plan_years(self.ROOT, self.config_data, self.settings)
            self.show_move(items, 'Jahresordner', '', '')
        except Exception as exc:  # noqa: BLE001
            self.error(exc)

    def apply_sender_folder(self):
        sender = self.short_sender.get().strip()
        if not sender:
            messagebox.showinfo('Ordner', 'Bitte oben einen Absender waehlen.')
            return
        try:
            folder, items = sender_folder_move.plan_sender(self.ROOT, sender, self.config_data, self.settings)
            self.show_move(items, f'Ordner "{folder}" fuer {sender}', sender, folder)
        except Exception as exc:  # noqa: BLE001
            self.error(exc)

    def show_move(self, items, title, sender, folder):
        """Preview of every file; nothing is written before the user confirms it."""
        moved = [i for i in items if not i['ausgeschlossen'] and not i['unveraendert']]
        kept = [i for i in items if i['ausgeschlossen']]
        if not moved and not kept and (not sender or sender_folders.recorded(self.ROOT, sender) == folder):
            messagebox.showinfo('Ordner', 'Alle Dokumente liegen schon richtig.')
            return
        win = tk.Toplevel(self)
        win.title(f'{title}: Vorschau')
        tree = ttk.Treeview(win, columns=('old', 'new'), show='headings', height=14)
        for column, label in (('old', 'Bisher'), ('new', 'Neu')):
            tree.heading(column, text=label)
            tree.column(column, width=520)
        for i in moved:
            tree.insert('', 'end', values=(i['rel'], f"{i['ziel_rel']}/{i['ziel_name_vorschau']}"))
        for i in kept:
            tree.insert('', 'end', values=(i['rel'], f"bleibt: {i.get('grund') or i['ausgeschlossen']}"))
        tree.pack(fill='both', expand=True)
        ttk.Label(win, text=f'{len(moved)} Dokument(e) werden verschoben, {len(kept)} bleiben. '
                            'Kuenftige Dokumente folgen. Die Dateinamen bleiben. '
                            'Rueckgaengig im Reiter Korrekturen.').pack(anchor='w', padx=6)

        def run():
            try:
                _results, correction = sender_folder_move.run(self.ROOT, items, title, sender, folder)
                win.destroy()
                messagebox.showinfo('Ordner', f'Erledigt. Korrektur {correction}.')
                self.arc_load()
            except Exception as exc:  # noqa: BLE001
                self.error(exc)
        ttk.Button(win, text=f'Verschieben ({len(moved)} Dokumente)', command=run).pack(side='right', padx=6, pady=6)
        ttk.Button(win, text='Abbrechen', command=win.destroy).pack(side='right')
        self.last_move = run
