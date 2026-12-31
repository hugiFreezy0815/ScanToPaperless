"""Buttons on the review tab: set a document aside and open the document that it probably repeats (#9)."""

from tkinter import messagebox, simpledialog, ttk

import archive_location
import set_aside


class SetAsideButtons:
    """Part of the main window, which gives ROOT, current, reason, open_path, load_reviews and error."""

    def build_set_aside(self, parent):
        self.twin_button = ttk.Button(parent, text='Vorhandenes Dokument oeffnen', command=self.open_twin)

    def show_twin_button(self):
        """Only a possible duplicate has a second document to compare."""
        if self.current and set_aside.duplicate_of(self.ROOT, self.current):
            self.twin_button.pack(anchor='w', pady=(0, 6), after=self.reason)
        else:
            self.twin_button.pack_forget()

    def open_twin(self):
        twin = set_aside.duplicate_of(self.ROOT, self.current)
        if twin:
            self.open_path(twin)
        else:       # moved or deleted while the review was open
            self.show_twin_button()
            messagebox.showinfo('Vorhandenes Dokument', 'Das abgelegte Dokument liegt nicht mehr an seinem Ort.')

    def set_aside_review(self):
        if not self.current:
            return
        try:
            twin = set_aside.duplicate_of(self.ROOT, self.current)
            proposal = 'Duplikat von ' + archive_location.short_path(self.ROOT, twin) if twin else ''
            reason = simpledialog.askstring(
                'Zuruecklegen',
                'Das Dokument wird nicht abgelegt und verschwindet aus der Pruefung.\n'
                'Der Originalscan bleibt in 03_Originale. Grund:',
                initialvalue=proposal,
                parent=self,
            )
            if reason is None:
                return
            correction = set_aside.run(self.ROOT, self.current, reason)
            messagebox.showinfo('Zurueckgelegt', f'Korrektur {correction} (rueckgaengig im Bereich Korrekturen).')
            self.load_reviews()
        except Exception as exc:
            self.error(exc)
