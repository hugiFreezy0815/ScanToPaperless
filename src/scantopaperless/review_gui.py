"""The review tab (#9): proposed name and folder first, then the open fields with reason and place in the PDF.

Mixin for ki_scan_gui.App. Every input updates name and folder at once; "Ablegen" files exactly what is shown.
"""

import json
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import archive_location
import category_review
import ki_scan_actions as actions
import ki_scan_categories as cats
import ki_scan_gui_archive as archive_gui
import ki_scan_learning as learning
import ki_scan_rules as rules
import review_fields
from page_preview import PagePreview
from rule_dialogs import ask_vehicle_spelling, confirm_category_rule

DELAY_MS = 300      # after the last key
ROWS = 3            # of the form for each field: input, reason, and below the sender the buttons for its name
RED, BLUE, GREY = '#a00000', '#0050a0', '#606060'
LEARN = (('keins', 'Kategorie nur fuer dieses Dokument'), *archive_gui.LEARN[1:])
DATE_LABEL = 'Datum JJJJ-MM-TT\n(unbekannt = 00)'
FILTERS = ('Alle', 'Datum offen', 'Kategorie unklar', 'Uebrige')


class ReviewTab:

    def build_review(self):
        tab = self.tabs['pruefen']
        self.reviews, self.current, self.routes = [], None, actions.route_choices(self.config_data)
        self.shown, self.name_proposal, self.preview_job, self.vehicle_in_doc = None, '', None, ''
        self.build_review_list(tab)
        mid = ttk.Frame(tab, padding=(10, 0))
        mid.pack(side='left', fill='y')
        self.build_proposal(mid)
        buttons = ttk.Frame(mid)
        buttons.pack(fill='x', pady=8)
        for text, command in (
            ('Ablegen', self.archive_review), ('Dokument oeffnen', self.open_review), ('Pruefinfos', self.show_details),
            ('Teilen ...', self.split_review), ('Erneut analysieren', self.reanalyse),
            ('Zuruecklegen ...', self.set_aside_review),
        ):
            ttk.Button(buttons, text=text, command=command).pack(side='left', padx=2)
        archive_gui.flow(buttons)
        self.reason = ttk.Label(mid, foreground=RED, wraplength=430)
        self.reason.pack(anchor='w', pady=4)
        self.build_set_aside(mid)
        form = ttk.Frame(mid)
        form.pack(fill='x')
        self.build_review_fields(form)
        self.build_review_category(form)
        self.build_learning(mid)
        right = ttk.Frame(tab)
        right.pack(side='left', fill='both', expand=True)
        self.place_label = ttk.Label(right, foreground=BLUE)
        self.place_label.pack(anchor='w')
        self.review_preview = PagePreview(right)
        self.review_preview.pack(fill='both', expand=True)
        for var in (*self.fields.values(), self.main_var, self.sub_var, self.entity_var, self.name_var):
            var.trace_add('write', self.schedule_preview)
        self.clear_review()

    # ---------------------------------------------------------- parts of the tab
    def build_review_list(self, tab):
        left = ttk.Frame(tab)
        left.pack(side='left', fill='y')
        self.review_list = tk.Listbox(left, width=28, height=10, exportselection=False)
        self.review_list.pack(fill='y', expand=True)
        self.review_list.bind('<<ListboxSelect>>', lambda _: self.select_review())
        self.review_list.bind('<Double-Button-1>',
                              lambda _: self.show_document_details(self.current and self.current['pdf']))
        self.scroll_x_fn(self.review_list)
        self.review_filter = tk.StringVar(value='Alle')
        box = ttk.Combobox(left, textvariable=self.review_filter, state='readonly', values=FILTERS)
        box.pack(fill='x')
        box.bind('<<ComboboxSelected>>', lambda _: self.load_reviews())
        ttk.Button(left, text='Aktualisieren', command=self.load_reviews).pack(fill='x')

    def build_proposal(self, parent):
        """Name and folder that "Ablegen" uses."""
        box = ttk.LabelFrame(parent, text='Ablage', padding=4)
        box.pack(fill='x')
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text='Dateiname').grid(row=0, column=0, sticky='w', padx=(0, 6))
        self.name_var = tk.StringVar()
        self.name_box = ttk.Entry(box, textvariable=self.name_var, width=46)
        self.name_box.grid(row=0, column=1, sticky='we')
        self.name_box.bind('<FocusOut>', self.schedule_preview)
        ttk.Label(box, text='Ordner').grid(row=1, column=0, sticky='w')
        self.target_label = ttk.Label(box, wraplength=350)
        self.target_label.grid(row=1, column=1, sticky='w')
        self.name_hint = ttk.Label(box, foreground=RED, wraplength=420)
        self.name_hint.grid(row=2, column=0, columnspan=2, sticky='w')

    def build_review_fields(self, form):
        """One input for each field, hidden while the analysis is sure of it."""
        self.fields, self.field_rows = {}, {}
        for index, name in enumerate(review_fields.NAMES):
            label = ttk.Label(form, text=DATE_LABEL if name == 'datum' else review_fields.NAMES[name])
            label.grid(row=ROWS * index, column=0, sticky='w')
            var = self.fields[name] = tk.StringVar()
            if name in ('absender', 'dokumentart'):     # offer the known senders, and the list of types if it is in use
                box = ttk.Combobox(form, textvariable=var, width=34)
            else:
                box = ttk.Entry(form, textvariable=var, width=36)
            box.grid(row=ROWS * index, column=1, sticky='we', pady=2)
            box.bind('<FocusIn>', lambda _, name=name: self.show_place(name))
            hint = ttk.Label(form, foreground=RED, wraplength=345)
            hint.grid(row=ROWS * index + 1, column=1, sticky='w')
            self.field_rows[name] = (label, box, hint)
        self.review_sender_box, self.review_type_box = (self.field_rows[n][1] for n in ('absender', 'dokumentart'))
        self.build_sender_choice(form, 2)
        row = ROWS * len(self.fields)
        self.unknown_date = tk.BooleanVar()
        self.unknown_box = ttk.Checkbutton(form, text='Datum bewusst unbekannt lassen', variable=self.unknown_date)
        self.unknown_box.grid(row=row, column=1, sticky='w')
        self.all_fields = tk.BooleanVar()
        self.all_box = ttk.Checkbutton(form, text='Auch die erkannten Angaben zeigen', variable=self.all_fields,
                                       command=self.show_fields)
        self.all_box.grid(row=row + 1, column=1, sticky='w')

    def build_review_category(self, form):
        first = form.grid_size()[1]
        ttk.Label(form, text='Hauptkategorie').grid(row=first, column=0, sticky='w')
        self.main_var, self.sub_var, self.entity_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        box = ttk.Combobox(form, textvariable=self.main_var, values=sorted({r['haupt'] for r in self.routes}),
                           state='readonly', width=34)
        box.grid(row=first, column=1, sticky='w', pady=2)
        box.bind('<<ComboboxSelected>>', lambda _: self.change_main())
        ttk.Label(form, text='Unterkategorie').grid(row=first + 1, column=0, sticky='w')
        line = ttk.Frame(form)
        line.grid(row=first + 1, column=1, sticky='w', pady=2)
        self.sub_box = ttk.Combobox(line, textvariable=self.sub_var, state='readonly', width=18)
        self.sub_box.pack(side='left')
        new = ttk.Button(line, text='Neue Unterkategorie ...', command=self.review_new_category)
        new.pack(side='left', padx=(4, 0))
        label = ttk.Label(form, text='Fahrzeug')
        label.grid(row=first + 2, column=0, sticky='w')
        self.entity_box = ttk.Combobox(form, textvariable=self.entity_var, width=34)
        self.entity_box.grid(row=first + 2, column=1, sticky='w', pady=2)
        self.vehicle_row = (label, self.entity_box)
        self.proposal_label = ttk.Label(form, foreground=BLUE, wraplength=430)
        self.proposal_label.grid(row=first + 3, column=0, columnspan=2, sticky='w')
        self.proposal_button = ttk.Button(form, text='Vorschlag pruefen ...', command=self.review_take_proposal)
        self.proposal_button.grid(row=first + 4, column=1, sticky='w')

    def build_learning(self, parent):
        """What to remember for later documents. Nothing by default; each rule asks a second time."""
        self.review_learn, self.review_pattern = tk.StringVar(value='keins'), tk.BooleanVar()
        self.review_date = tk.BooleanVar()
        button = ttk.Menubutton(parent)
        button.pack(anchor='w', pady=(4, 0))
        menu = button['menu'] = tk.Menu(button, tearoff=False)
        for key, label in LEARN:
            menu.add_radiobutton(label=label, value=key, variable=self.review_learn)
        menu.add_separator()
        menu.add_checkbutton(label='Betreff als Namensmuster merken ...', variable=self.review_pattern)
        menu.add_checkbutton(label='Stelle des Datums merken ...', variable=self.review_date)

        def describe(*_):
            chosen = [text for on, text in ((self.review_learn.get() != 'keins', 'Kategorie'),
                                            (self.review_pattern.get(), 'Namensmuster'),
                                            (self.review_date.get(), 'Datum')) if on]
            button.configure(text='Fuer kuenftige Dokumente merken: ' + (', '.join(chosen) or 'nichts'))
        for var in (self.review_learn, self.review_pattern, self.review_date):
            var.trace_add('write', describe)
        describe()

    # ---------------------------------------------------------- choosing a document
    def load_reviews(self):
        self.reviews = actions.review_documents(self.ROOT)
        if self.review_filter.get() != 'Alle':
            self.reviews = [r for r in self.reviews if filter_of(r) == self.review_filter.get()]
        self.review_list.delete(0, 'end')
        for r in self.reviews:
            self.review_list.insert('end', f"{r['pdf'].name[:34]}  {r['grund_code']}")
        self.clear_review()

    def clear_review(self):
        """Never keep values or the preview of an earlier document."""
        self.current, self.vehicle_in_doc = None, ''
        for var in (*self.fields.values(), self.main_var, self.sub_var, self.entity_var, self.name_var):
            var.set('')
        self.reset_choices()
        self.reason.configure(text='')
        self.show_twin_button()
        self.show_category_proposal({})
        self.show_vehicle()
        self.show_fields()
        self.refresh_preview()
        self.place_label.configure(text='')
        self.review_preview.show(None)

    def reset_choices(self):
        self.unknown_date.set(False)
        self.all_fields.set(False)
        self.review_learn.set('keins')
        self.review_pattern.set(False)
        self.review_date.set(False)

    def select_review(self):
        chosen = self.review_list.curselection()
        if not chosen:
            return
        item = self.current = self.reviews[chosen[0]]
        self.reset_choices()
        try:
            self.load_sender_choice()
            conflict = category_review.RuleConflicts(self.ROOT, self.config_data).text(
                item['werte']['absender'], item['werte']['dokumentart'])
        except Exception as exc:  # noqa: BLE001 - a damaged register: show it, and no values of the document before
            self.clear_review()
            self.error(exc)
            return
        self.show_twin_button()
        for name, var in self.fields.items():
            var.set(item['werte'].get(name) or '')
        if self.fields['datum'].get() in ('', review_fields.NO_DATE):    # a proposal that the user still has to check
            self.fields['datum'].set(item['datum_vorschlag'].get('wert') or review_fields.NO_DATE)
        category = item['kategorie']
        self.main_var.set('')
        self.sub_var.set('')
        self.entity_var.set(category.get('entity') or '')
        self.select_route(category.get('route') or '')
        details = (item['hindernis'] or {}).get('details') or []
        self.vehicle_in_doc = next((v['fahrzeug'] for part in details for v in part.get('vorschlaege', [])
                                    if v.get('fahrzeug')), '')
        self.show_category_proposal(item['kategorie_vorschlag'])
        self.reason.configure(text='; '.join(filter(None, (*review_fields.general_reasons(item), conflict))))
        self.show_fields()
        self.name_var.set('')
        self.refresh_preview()
        self.place_label.configure(text='')
        self.review_preview.show(item['pdf'])
        for name in review_fields.open_fields(item):
            if self.show_place(name):
                break

    def show_fields(self):
        """Hide what the analysis is sure of, unless the user wants to see it."""
        needed = review_fields.open_fields(self.current) if self.current else {}
        for name, widgets in self.field_rows.items():
            widgets[-1].configure(text=needed.get(name, ''))
            visible = name in needed or self.all_fields.get() or not self.current
            for widget in widgets if visible else ():
                widget.grid()
            for widget in widgets if not visible else widgets[-1:] if name not in needed else ():
                widget.grid_remove()
        show(self.unknown_box, bool(self.field_rows['datum'][1].winfo_manager()))
        show(self.all_box, bool(self.current) and len(needed) < len(self.field_rows))

    def show_place(self, name):
        """Mark in the PDF where a value stands."""
        if not self.current:
            return False
        page, texts = review_fields.evidence(self.current, name)
        found = bool(texts) and self.review_preview.show_text(self.current['pdf'], texts, page)
        label = review_fields.NAMES[name]
        text = f'Markiert: {label}' if found else f'{label}: Stelle im Dokument nicht gefunden'
        self.place_label.configure(text=text)
        return found

    # ---------------------------------------------------------- category
    def change_main(self):
        self.sub_var.set('')
        self.update_sub()

    def update_sub(self):
        main = self.main_var.get()
        self.sub_box.configure(values=[self.route_label(r) for r in self.routes if r['haupt'] == main])
        self.entity_box.configure(values=sorted(set(rules.known_vehicles(self.config_data, self.ROOT).values())))

    @staticmethod
    def route_label(route):
        who = '<Fahrzeug>' if route['entity'] == 'text' else '<Aussteller>'
        return f"{route['unter'].replace('{entity}', who) or route['haupt']}  [{route['route']}]"

    def selected_route(self):
        label = self.sub_var.get()
        return label[label.rfind('[') + 1:-1] if '[' in label else ''

    def select_route(self, number):
        self.routes = actions.route_choices(self.config_data)
        match = next((r for r in self.routes if r['route'] == number), None)
        if match:
            self.main_var.set(match['haupt'])
            self.sub_var.set(self.route_label(match))
        self.update_sub()

    def show_vehicle(self):
        route = self.config_data['routes'].get(self.selected_route(), {})
        for widget in self.vehicle_row:
            show(widget, route.get('entity') == 'text')

    def show_category_proposal(self, proposal):
        text = ''
        if proposal.get('art') == 'neu':
            similar = ', '.join(a['name'] for a in proposal.get('aehnliche', []))
            text = (f"Vorschlag neue Unterkategorie: {proposal.get('haupt') or '?'} / {proposal.get('name', '')}. "
                    f"Begruendung: {archive_gui.reasons(proposal)}." + (f' Aehnlich: {similar}' if similar else ''))
        elif proposal.get('art') == 'bestehende':
            text = f"Passende bestehende Kategorie: {cats.label(self.config_data, proposal.get('route', ''))}"
        self.proposal_label.configure(text=text)
        for widget in (self.proposal_label, self.proposal_button):
            show(widget, bool(text))

    def review_new_category(self, main=None, name='', folder=''):
        number = self.cat_new(main or self.main_var.get() or None, name, folder)
        if number:
            self.select_route(number)

    def review_take_proposal(self):
        """Use, create or change the proposed category. Nothing is created without a confirmation."""
        p = (self.current or {}).get('kategorie_vorschlag') or {}
        if p.get('art') == 'bestehende':
            if messagebox.askyesno('Vorschlag', 'Bestehende Kategorie verwenden?\n'
                                                + cats.label(self.config_data, p['route'])):
                self.select_route(p['route'])
            return
        if p.get('art') != 'neu':
            return
        similar = ', '.join(a['name'] for a in p.get('aehnliche', []))
        answer = messagebox.askyesnocancel(
            'Vorschlag neue Unterkategorie',
            f"{p.get('haupt') or '?'} / {p.get('name')}\nBegruendung: {archive_gui.reasons(p)}\n"
            + (f'Aehnliche Eintraege: {similar}\n' if similar else '')
            + '\nJa = so neu anlegen, Nein = vor dem Anlegen aendern, Abbrechen = zur Pruefung lassen')
        if answer is None:
            return
        if not (answer and p.get('haupt') and p.get('ordner') and not similar):
            self.review_new_category(p.get('haupt') or None, p.get('name', ''), p.get('ordner', ''))
            return
        try:
            number, _ = cats.create(self.ROOT, p['haupt'], p['name'], p['ordner'])
            self.after_category_change()
            self.select_route(number)
        except Exception as exc:
            self.error(exc)

    # ---------------------------------------------------------- name and folder
    def values(self):
        return {**{name: self.fields[name].get() for name in review_fields.IDENTITY},
                'datum': self.fields['datum'].get().strip() or review_fields.NO_DATE,
                'route': self.selected_route(), 'entity': self.entity_var.get().strip(),
                'dateiname': self.name_var.get().strip(), 'fahrzeug_dokument': self.vehicle_in_doc,
                'datum_bewusst_unbekannt': self.unknown_date.get()}

    def schedule_preview(self, *_):
        if self.preview_job:
            self.after_cancel(self.preview_job)
        self.preview_job = self.after(DELAY_MS, self.refresh_preview)

    def refresh_preview(self):
        """Show name and folder for the current input. Returns the problem if the document cannot be filed like this."""
        if self.preview_job:
            self.after_cancel(self.preview_job)
        self.preview_job, self.shown = None, None
        self.show_sender_choice()
        if not self.current:
            self.show_proposal('', '', '')
            return None
        self.show_vehicle()
        values = self.values()
        typed = values['dateiname']
        own = typed not in ('', self.name_proposal)
        try:
            result = self.preview_of({**values, 'dateiname': typed if own else ''})
            comparison = self.compare_names(values, typed) if own else ''
        except Exception as exc:
            self.show_proposal('', typed if own else '', str(exc) or type(exc).__name__)
            return exc
        hints = [f"Name vorhanden - Ablage als {result['ablage_name']}"] if result['kollision'] else []
        hints += ['Hinweis zum Namen: ' + text for text in result['ausnahmen']]
        hints.append(comparison)
        folder = archive_location.short_path(self.ROOT, result['ordner'])
        self.show_proposal(folder, result['stem'], '; '.join(h for h in hints if h))
        self.shown = folder, result['stem'], result['ablage_name']
        return None

    def preview_of(self, values):
        return actions.preview_review(self.ROOT, self.current, values, self.config_data, self.settings)

    def compare_names(self, values, typed):
        """A name that the user typed stays, even if it no longer fits the other fields."""
        try:
            proposal = self.preview_of({**values, 'dateiname': ''})['stem']
        except ValueError:      # for example too long; that is why the user typed another one
            return 'Eigener Dateiname'
        return '' if proposal == typed else f'Eigener Dateiname. Vorschlag: {proposal} (Feld leeren)'

    def show_proposal(self, folder, name, hint):
        self.target_label.configure(text=folder)
        self.name_hint.configure(text=hint, foreground=GREY if folder else RED)
        show(self.name_hint, bool(hint))
        typed = self.name_var.get().strip()
        if typed != name and not (not typed and self.focus_get() is self.name_box):     # about to type another name
            self.name_var.set(name)
        if typed in ('', self.name_proposal):
            self.name_proposal = name

    def archive_review(self):
        """File the document under the name and in the folder that are shown."""
        if not self.current:
            return
        before = self.shown
        try:
            problem = self.refresh_preview()
            if problem:
                raise problem
            name = self.shown[1]
            if self.shown != before or self.name_var.get().strip() != name:     # the user emptied the field
                self.name_var.set(name)
                messagebox.showinfo('Ablegen', 'Dateiname oder Ordner haben sich gerade geaendert. Bitte pruefen und '
                                               'danach erneut ablegen.')
                return
            v = self.values()
            if v['datum'] == review_fields.NO_DATE and not v['datum_bewusst_unbekannt']:
                raise ValueError('Bitte das Datum eintragen oder "Datum bewusst unbekannt lassen" ankreuzen.')
            rule = None if self.review_learn.get() == 'keins' else self.review_learn.get()
            if rule and not v['route']:
                raise ValueError('Fuer diese Regel bitte zuerst eine Kategorie waehlen.')
            if rule and not confirm_category_rule(self.config_data, [(
                    v['absender'].strip(), v['dokumentart'].strip() if rule == learning.SPECIFIC else '', v['route'])]):
                return
            pattern = self.confirm_review_pattern(v) if self.review_pattern.get() else ''
            label = self.confirm_review_date(v) if pattern is not None and self.review_date.get() else ''
            if pattern is None or label is None:
                return
            spelling = actions.new_vehicle_spelling(v, self.config_data)
            v['fahrzeug_merken'] = ask_vehicle_spelling(spelling, v['entity'], name) if spelling else False
            if v['fahrzeug_merken'] is None:
                return
            filed, correction = actions.finalize_review(self.ROOT, self.current, v, self.config_data, self.settings,
                                                        regel=rule, muster=pattern, beschriftung=label)
            self.config_data = cats.load_config(self.ROOT, self.settings)
            self.load_reviews()
            self.place_label.configure(text=f'Abgelegt: {filed.name} (Korrektur {correction}, dort auch rueckgaengig)')
        except Exception as exc:
            self.error(exc)

    # ---------------------------------------------------------- other actions
    def open_review(self):
        if self.current:
            self.open_path(self.current['pdf'])

    def show_details(self):
        if not self.current:
            return
        data = self.current['daten']
        info = {k: data.get(k) for k in ('grund', 'eskalation', 'freigabe_hindernis', 'identitaet', 'teilergebnisse',
                                         'herkunft', 'pruefprotokoll')}
        info['ocr_widersprueche'] = (data.get('ocr') or {}).get('freigabe_widersprueche')
        window = tk.Toplevel(self)
        window.title('Pruefinformationen')
        text = tk.Text(window, width=110, height=40, wrap='word')
        text.pack(fill='both', expand=True)
        text.insert('end', json.dumps(info, ensure_ascii=False, indent=1))

    def split_review(self):
        if not self.current:
            return
        text = simpledialog.askstring('Teilen', 'Startseiten der Teile, z.B. 1,3,5 (erste Seite = 1):', parent=self)
        if not text:
            return
        try:
            starts = [int(x) for x in text.replace(' ', '').split(',')]
            parts = actions.manual_split(self.ROOT, self.current['pdf'], starts)
            messagebox.showinfo('Geteilt', f'{len(parts)} Teile in 02_Pruefen.')
            self.load_reviews()
        except Exception as exc:
            self.error(exc)

    def reanalyse(self):
        if self.current and messagebox.askyesno(
                'Erneut analysieren',
                'Erneute Analyse anfordern? Das Dokument bleibt unveraendert an seinem Ort. Das neue Ergebnis '
                'erscheint im Tab "Erneute Analyse" und wird erst nach Ihrer Bestaetigung uebernommen.'):
            try:
                actions.request_reanalysis(self.ROOT, self.current['pdf'])
                self.load_reviews()
            except Exception as exc:
                self.error(exc)


def filter_of(item):
    code = item['grund_code'] or ''
    if code.startswith('DATUM') or 'DATE' in code:
        return 'Datum offen'
    return 'Kategorie unklar' if code.startswith('KATEGORIE') or item['kategorie_vorschlag'] else 'Uebrige'


def show(widget, visible):
    """Show or hide a widget in its place in the grid."""
    if visible:
        widget.grid()
    else:
        widget.grid_remove()
