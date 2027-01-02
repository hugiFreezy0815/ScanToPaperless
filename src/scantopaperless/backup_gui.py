"""State of the backups, and the window for their drives (#11). Mixin for ki_scan_gui.App."""

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import backup
import backup_plan

CHECK_MS = 5000
COLUMNS = (('name', 'Name', 160), ('folder', 'Ordner', 330), ('days', 'Warnen nach Tagen', 130),
           ('off_site', 'ausser Haus', 90))
HELP = ('Gesichert wird einmal am Tag auf jedes angeschlossene Laufwerk. Fruehere Staende bleiben erhalten. '
        'Mindestens ein Laufwerk nur zum Sichern anschliessen und ausser Haus aufbewahren. Die Sicherung ist nicht '
        'verschluesselt, deshalb BitLocker fuer das Laufwerk einschalten.')


class BackupBox:

    def build_backup(self, parent):
        box = ttk.LabelFrame(parent, text='Sicherung', padding=6)
        box.pack(side='bottom', fill='x', pady=(6, 0))
        for text, command in (('Einrichten', self.edit_backup_targets), ('Jetzt sichern', self.back_up_now)):
            ttk.Button(box, text=text, command=command).pack(side='right', padx=3)
        self.confirm_backup_button = ttk.Button(box, text='Hinweis gelesen', command=self.confirm_backup)
        self.backup_label = ttk.Label(box, wraplength=620, justify='left')
        self.backup_label.pack(side='left')
        self.backup_process, self.next_backup_ms, self.backup_warned = None, 0, False
        self.show_backup()

    def show_backup(self):
        running = self.backup_process is not None
        text = backup_plan.summary(self.ROOT)
        self.backup_label.configure(text='Sicherung laeuft ...\n' + text if running else text)
        if backup_plan.notes(self.ROOT):
            self.confirm_backup_button.pack(side='right', padx=3)
        else:
            self.confirm_backup_button.pack_forget()

    def poll_backup(self):
        self.after(CHECK_MS, self.poll_backup)      # first, so that the open message does not stop it
        if self.backup_process is not None and self.backup_process.poll() is not None:
            self.backup_process = None
            self.warn_about_backup()
        self.next_backup_ms -= CHECK_MS
        if self.next_backup_ms <= 0 and self.backup_process is None:
            self.next_backup_ms = backup_plan.INTERVAL_S * 1000
            self.backup_process = backup_plan.launch(self.ROOT)
        self.show_backup()

    def warn_about_backup(self):
        """Once per window, and only after it had the chance to make the backup itself."""
        problems = backup_plan.problems(self.ROOT)
        if problems and not self.backup_warned:
            self.backup_warned = True
            self.show_backup()
            messagebox.showwarning('Sicherung', '\n\n'.join(problems))

    def back_up_now(self):
        if self.backup_process is not None:
            return
        try:
            found = backup_plan.targets(self.ROOT)
        except backup_plan.PlanError as exc:
            return self.error(exc)
        if not found:
            return self.edit_backup_targets()
        if not any(Path(target['folder']).is_dir() for target in found):
            return self.error('Kein Sicherungslaufwerk ist angeschlossen.')
        self.backup_warned = False
        self.backup_process = backup_plan.launch(self.ROOT, now=True)
        self.show_backup()

    def confirm_backup(self):
        try:
            backup_plan.confirm(self.ROOT)
        except OSError as exc:
            self.error(exc)
        self.show_backup()

    # ------------------------------------------------------------ drives
    def edit_backup_targets(self):
        try:
            backup_plan.targets(self.ROOT)
        except backup_plan.PlanError as exc:
            return self.error(exc)
        window = self.backup_window = tk.Toplevel(self)
        window.title('Sicherungslaufwerke')
        window.transient(self)
        ttk.Label(window, text=HELP, wraplength=720, justify='left').pack(fill='x', padx=8, pady=8)
        self.backup_list = ttk.Treeview(window, columns=[key for key, _, _ in COLUMNS], show='headings', height=5)
        for key, title, width in COLUMNS:
            self.backup_list.heading(key, text=title)
            self.backup_list.column(key, width=width)
        self.backup_list.pack(fill='both', expand=True, padx=8)
        row = ttk.Frame(window, padding=8)
        row.pack(fill='x')
        self.backup_name, self.backup_days = tk.StringVar(), tk.StringVar(value='2')
        self.backup_off_site = tk.BooleanVar()
        ttk.Label(row, text='Name').pack(side='left')
        ttk.Entry(row, textvariable=self.backup_name, width=20).pack(side='left', padx=6)
        ttk.Label(row, text='Warnen nach Tagen').pack(side='left')
        ttk.Entry(row, textvariable=self.backup_days, width=5).pack(side='left', padx=6)
        ttk.Checkbutton(row, text='ausser Haus', variable=self.backup_off_site).pack(side='left', padx=6)
        ttk.Button(row, text='Entfernen', command=self.remove_backup_target).pack(side='right', padx=3)
        ttk.Button(row, text='Ordner waehlen und hinzufuegen',
                   command=self.add_backup_target).pack(side='right', padx=3)
        self.show_backup_targets()

    def show_backup_targets(self):
        self.backup_list.delete(*self.backup_list.get_children())
        for target in backup_plan.targets(self.ROOT):
            self.backup_list.insert('', 'end', values=(target['name'], target['folder'], target['max_age_days'],
                                                       'ja' if target['off_site'] else 'nein'))
        self.show_backup()

    def add_backup_target(self):
        name, days = self.backup_name.get().strip(), self.backup_days.get().strip()
        if not name or not days.isdecimal():
            return self.error('Bitte zuerst einen Namen und die Tage angeben.')
        folder = filedialog.askdirectory(parent=self.backup_window, mustexist=True,
                                         title='Ordner auf dem Sicherungslaufwerk')
        if not folder:
            return
        new = {'name': name, 'folder': str(Path(folder)), 'max_age_days': int(days),
               'off_site': self.backup_off_site.get()}
        try:
            if text := backup.target_problem(self.ROOT, folder):
                raise backup_plan.PlanError(text)
            backup_plan.save(self.ROOT, [*backup_plan.targets(self.ROOT), new])
        except (ValueError, OSError, RuntimeError) as exc:
            return self.error(exc)
        self.backup_name.set('')
        self.next_backup_ms = 0         # the first backup starts at once
        self.show_backup_targets()

    def remove_backup_target(self):
        """Only the entry. The backup on the drive stays."""
        chosen = {self.backup_list.index(item) for item in self.backup_list.selection()}
        try:
            left = [t for number, t in enumerate(backup_plan.targets(self.ROOT)) if number not in chosen]
            backup_plan.save(self.ROOT, left)
        except (ValueError, OSError, RuntimeError) as exc:
            return self.error(exc)
        self.show_backup_targets()
