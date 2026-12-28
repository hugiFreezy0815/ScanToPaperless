"""KI-Scan V4.8.0 Oberflaeche (AP6, AP7). Lokales Windows-Fenster (Tkinter), keine Netzwerkverbindung.

Bereiche: Status und Steuerung | Pflichtpruefung (02_Pruefen) | Ergaenzungen (offene Daten im Archiv) |
Dateinamen | Aussteller und Ordner | Korrekturen (Rueckgaengig) | Einstellungen.
Die CMD-Startdateien funktionieren weiterhin; das Fenster startet und stoppt denselben Watcher.
Alle Aenderungen laufen ueber ki_scan_actions_v480 (Journal, Rueckgaengig, keine KI).
"""
import json
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import pymupdf
import archive_v4 as archive
import ki_scan_actions_v480 as actions
import ki_scan_base_v480 as base
import ki_scan_names_v472 as names
import ki_scan_rules_v480 as rules

ROOT = base.ROOT
PROGRAM = ROOT / 'Programm'
PY = sys.executable
CONTROL = PROGRAM / 'ki_scan_control_v480.py'
DIAGNOSE = PROGRAM / 'ki_scan_diagnose_v480.py'


def open_path(path):
    if os.name == 'nt':
        os.startfile(str(path))
    else:
        subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_control(*args, console=True):
    flags = subprocess.CREATE_NEW_CONSOLE if (console and os.name == 'nt') else 0
    return subprocess.Popen([PY, '-B', str(CONTROL), *args], cwd=PROGRAM, creationflags=flags)


class PagePreview(ttk.Frame):
    """Seitenvorschau eines PDFs mit Blaettern (nur Anzeige)."""

    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Label(self, background='#f2f2f2')
        self.canvas.pack(fill='both', expand=True)
        nav = ttk.Frame(self)
        nav.pack(fill='x')
        ttk.Button(nav, text='<', width=3, command=lambda: self.turn(-1)).pack(side='left')
        self.label = ttk.Label(nav, text='')
        self.label.pack(side='left', padx=6)
        ttk.Button(nav, text='>', width=3, command=lambda: self.turn(1)).pack(side='left')
        self.path, self.page, self.count, self.image = None, 0, 0, None

    def show(self, path, page=0):
        self.path, self.page = path, page
        if not path:
            self.canvas.configure(image='', text='')
            self.label.configure(text='')
            return
        with pymupdf.open(path) as doc:
            self.count = len(doc)
            self.page = max(0, min(page, self.count - 1))
            pg = doc[self.page]
            zoom = 520 / max(pg.rect.height, 1)
            pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        self.image = tk.PhotoImage(data=pix.tobytes('png'))
        self.canvas.configure(image=self.image)
        self.label.configure(text=f'Seite {self.page + 1} von {self.count}')

    def turn(self, step):
        if self.path:
            self.show(self.path, self.page + step)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f'{base.VERSION} ({base.BUILD}) - {ROOT}')
        self.geometry('1300x820')
        self.settings = base.load_settings(ROOT)
        self.config_data = archive.load(PROGRAM / 'kategorien.json')
        self.watcher = None
        nb = ttk.Notebook(self)
        nb.pack(fill='both', expand=True)
        self.tabs = {}
        for key, label in (('status', 'Status'), ('pruefen', 'Pflichtpruefung'), ('ergaenzen', 'Ergaenzungen'),
                           ('namen', 'Dateinamen'), ('aussteller', 'Aussteller und Ordner'), ('wiederholung', 'Erneute Analyse'),
                           ('journal', 'Korrekturen'),
                           ('einstellungen', 'Einstellungen')):
            frame = ttk.Frame(nb, padding=8)
            nb.add(frame, text=label)
            self.tabs[key] = frame
        self.build_status()
        self.build_review()
        self.build_supplement()
        self.build_names()
        self.build_register()
        self.build_reanalysis()
        self.build_journal()
        self.build_settings()
        nb.bind('<<NotebookTabChanged>>', lambda e: self.refresh_tab(nb.tab(nb.select(), 'text')))
        self.after(500, self.poll_status)
        self.after(200, self.startup_recover)

    def startup_recover(self):
        """R07/R08.1/R13.1: unterbrochene Korrekturen und Rueckgaengig-Vorgaenge zu Ende fuehren - unter der gemeinsamen
        Schreibsperre, daher nie eine in einem anderen Prozess aktive Korrektur. Unvollstaendige Rueckstellungen melden."""
        journal = base.CorrectionJournal(ROOT)
        try:
            if not base.install_locked(ROOT):
                done = journal.recover(timeout=5)
                if done:
                    ok = sum(1 for _, st in done if st not in base.INCOMPLETE_STATES)
                    messagebox.showwarning('Korrekturen', f'{len(done)} unterbrochene Korrektur(en) bzw. Rueckgaengig-Vorgaenge '
                                                         f'wurden zu Ende gefuehrt ({ok} vollstaendig). Details im Tab Korrekturen.')
        except base.Locked:
            pass  # anderer Vorgang schreibt gerade; Pruefung beim naechsten Start bzw. durch KI-Scan
        except Exception as exc:
            self.error(exc)
        bad = journal.incomplete()
        if bad:
            messagebox.showerror('Rueckstellung unvollstaendig',
                                 f'{len(bad)} Korrektur(en) konnten NICHT vollstaendig zurueckgesetzt werden. Der Zustand ist '
                                 'gespeichert. Bitte im Tab Korrekturen pruefen und nach Behebung "Rueckstellung wiederholen" '
                                 'waehlen.')

    # ------------------------------------------------------------ allgemein
    def error(self, exc):
        messagebox.showerror('KI-Scan', str(exc) or type(exc).__name__)

    def refresh_tab(self, label):
        {'Pflichtpruefung': self.load_reviews, 'Ergaenzungen': self.load_supplement, 'Korrekturen': self.load_journal,
         'Aussteller und Ordner': self.load_register, 'Erneute Analyse': self.load_reanalysis,
         'Dateinamen': self.load_short_names}.get(label, lambda: None)()

    # ------------------------------------------------------------ Status (AP6.01, AP6.02, AP6.11)
    def build_status(self):
        f = self.tabs['status']
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        for text, cmd in (('KI-Scan starten', self.start), ('Kontrolliert beenden', self.stop),
                          ('Eingang oeffnen', lambda: open_path(ROOT / '00_Eingang')), ('Archiv oeffnen', lambda: open_path(ROOT / '01_Fertig')),
                          ('Protokolle oeffnen', lambda: open_path(ROOT / '04_Protokolle')), ('Diagnose erstellen', self.diagnose)):
            ttk.Button(bar, text=text, command=cmd).pack(side='left', padx=3)
        self.status_text = tk.Text(f, height=16, wrap='word', font=('Consolas', 10))
        self.status_text.pack(fill='both', expand=True, pady=8)
        rec = ttk.LabelFrame(f, text='Unterbrochene Verarbeitung (F36)', padding=6)
        rec.pack(fill='x')
        self.recover_label = ttk.Label(rec, text='')
        self.recover_label.pack(side='left')
        ttk.Button(rec, text='Fortsetzen', command=lambda: self.recover('--fortsetzen')).pack(side='right', padx=3)
        ttk.Button(rec, text='Als geklaert markieren', command=lambda: self.recover('--zuruecksetzen')).pack(side='right', padx=3)

    def poll_status(self):
        try:
            data = base.read_json(PROGRAM / base.STATUS_FILE, {}) or {}
            lines = []
            running = self.watcher is not None and self.watcher.poll() is None
            lines.append('Watcher: ' + ('laeuft (aus diesem Fenster gestartet)' if running else 'Status siehe Statusdatei'))
            if base.install_locked(ROOT):
                lines.append('INSTALLATION/MIGRATION LAEUFT - Verarbeitung und Korrekturen gesperrt')
            if data:
                lines += [f"Stand: {data.get('zeit', '')}", f"Phase: {data.get('phase', '')}",
                          f"Dokument: {data.get('dokument', 0)} von {data.get('gesamt', 0)} | fertig: {data.get('fertig', 0)}",
                          f"Modell: {data.get('modell', '')} | Schritt: {data.get('schritt', '')}",
                          f"Laufzeit Stapel: {int(data.get('laufzeit_s', 0)) // 60} min"
                          + (f" | aktuelles Dokument: {int(data['dokument_s']) // 60}:{int(data['dokument_s']) % 60:02d} min"
                             if data.get('dokument_s') is not None else '')]
            reviews = len(list((ROOT / '02_Pruefen').glob('*.pdf')))
            lines.append(f'Dokumente zur Pruefung: {reviews}')
            self.status_text.delete('1.0', 'end')
            self.status_text.insert('end', '\n'.join(lines))
            opened = base.open_batches(ROOT)
            self.recover_label.configure(text=(f'{len(opened)} unterbrochene(r) Stapel: ' + ', '.join(p.stem for p in opened))
                                         if opened else 'Kein unterbrochener Stapel.')
        except Exception as exc:
            self.status_text.insert('end', f'\nStatus nicht lesbar: {type(exc).__name__}')
        self.after(2000, self.poll_status)

    def start(self):
        if base.install_locked(ROOT):
            return self.error('Installation laeuft')
        self.watcher = run_control()

    def stop(self):
        run_control('--stop', console=False)
        messagebox.showinfo('KI-Scan', 'Beenden angefordert. Der laufende Stapel wird fertig verarbeitet.')

    def recover(self, arg):
        if not base.open_batches(ROOT):
            return
        text = ('Den unterbrochenen Stapel fortsetzen? Bereits abgelegte Teile werden nicht doppelt abgelegt.' if arg == '--fortsetzen'
                else 'Stapel als manuell geklaert markieren? Abgelegte Teile, Original und Eingang bleiben unveraendert.')
        if messagebox.askyesno('KI-Scan', text):
            self.watcher = run_control(arg)

    def diagnose(self):
        days = simpledialog.askinteger('Diagnose', 'Zeitraum in Tagen (1-366):', minvalue=1, maxvalue=366, initialvalue=7, parent=self)
        if days:
            subprocess.Popen([PY, '-B', str(DIAGNOSE), '--tage', str(days), '--root', str(ROOT)], cwd=PROGRAM)

    # ------------------------------------------------------------ Pflichtpruefung (AP6.03-AP6.06, AP6.09, AP6.10)
    def build_review(self):
        f = self.tabs['pruefen']
        left = ttk.Frame(f)
        left.pack(side='left', fill='y')
        self.review_list = tk.Listbox(left, width=40, height=30, exportselection=False)
        self.review_list.pack(fill='y', expand=True)
        self.review_list.bind('<<ListboxSelect>>', lambda e: self.select_review())
        ttk.Button(left, text='Aktualisieren', command=self.load_reviews).pack(fill='x')
        mid = ttk.Frame(f, padding=(10, 0))
        mid.pack(side='left', fill='y')
        self.reason = ttk.Label(mid, text='', foreground='#a00000', wraplength=430)
        self.reason.pack(anchor='w', pady=(0, 6))
        form = ttk.Frame(mid)
        form.pack(fill='x')
        self.fields = {}
        for row, (key, label) in enumerate((('absender', 'Aussteller'), ('dokumentart', 'Dokumentart'), ('betreff', 'Betreff'),
                                             ('datum', 'Datum (JJJJ-MM-TT, unbekannt = 00)'))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w')
            var = tk.StringVar()
            ttk.Entry(form, textvariable=var, width=50).grid(row=row, column=1, sticky='we', pady=2)
            self.fields[key] = var
        self.unknown_date = tk.BooleanVar()
        ttk.Checkbutton(form, text='Datum bewusst unbekannt lassen', variable=self.unknown_date).grid(row=4, column=1, sticky='w')
        routes = actions.route_choices(self.config_data)
        self.routes = routes
        mains = sorted({r['haupt'] for r in routes})
        ttk.Label(form, text='Hauptkategorie').grid(row=5, column=0, sticky='w')
        self.main_var = tk.StringVar()
        cb = ttk.Combobox(form, textvariable=self.main_var, values=mains, state='readonly', width=47)
        cb.grid(row=5, column=1, sticky='w', pady=2)
        cb.bind('<<ComboboxSelected>>', lambda e: self.update_sub())
        ttk.Label(form, text='Unterkategorie').grid(row=6, column=0, sticky='w')
        self.sub_var = tk.StringVar()
        self.sub_box = ttk.Combobox(form, textvariable=self.sub_var, state='readonly', width=47)
        self.sub_box.grid(row=6, column=1, sticky='w', pady=2)
        ttk.Label(form, text='Fahrzeug / Ordnername').grid(row=7, column=0, sticky='w')
        self.entity_var = tk.StringVar()
        self.entity_box = ttk.Combobox(form, textvariable=self.entity_var, width=47)
        self.entity_box.grid(row=7, column=1, sticky='w', pady=2)
        ttk.Label(form, text='Zielordner').grid(row=8, column=0, sticky='w')
        self.target_label = ttk.Label(form, text='', wraplength=420)
        self.target_label.grid(row=8, column=1, sticky='w')
        ttk.Label(form, text='Dateiname (ohne .pdf)').grid(row=9, column=0, sticky='w')
        self.name_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.name_var, width=50).grid(row=9, column=1, sticky='we', pady=2)
        buttons = ttk.Frame(mid)
        buttons.pack(fill='x', pady=8)
        for text, cmd in (('Vorschau', self.preview), ('Ablegen', self.archive_review), ('Dokument oeffnen', lambda: self.current and open_path(self.current['pdf'])),
                          ('Pruefinfos', self.show_details), ('Teilen ...', self.split_review), ('Erneut analysieren', self.reanalyse)):
            ttk.Button(buttons, text=text, command=cmd).pack(side='left', padx=2)
        self.review_preview = PagePreview(f)
        self.review_preview.pack(side='left', fill='both', expand=True)
        self.reviews, self.current = [], None

    def load_reviews(self):
        self.reviews = actions.review_documents(ROOT)
        self.review_list.delete(0, 'end')
        for r in self.reviews:
            self.review_list.insert('end', f"{r['pdf'].name[:34]}  {r['grund_code']}")
        self.current = None

    def update_sub(self):
        subs = [r for r in self.routes if r['haupt'] == self.main_var.get()]
        self.sub_box.configure(values=[self.route_label(r) for r in subs])
        vehicles = sorted(set(rules.known_vehicles(self.config_data, ROOT).values()))
        self.entity_box.configure(values=vehicles)

    @staticmethod
    def route_label(r):
        who = '<Fahrzeug>' if r['entity'] == 'text' else '<Aussteller>'
        return f"{r['unter'].replace('{entity}', who) or r['haupt']}  [{r['route']}]"

    def selected_route(self):
        v = self.sub_var.get()
        return v[v.rfind('[') + 1:-1] if '[' in v else ''

    def select_review(self):
        sel = self.review_list.curselection()
        if not sel:
            return
        r = self.current = self.reviews[sel[0]]
        self.reason.configure(text=f"Grund: {r['grund']}")
        for k, var in self.fields.items():
            var.set(r['werte'].get(k, ''))
        if not self.fields['datum'].get():
            self.fields['datum'].set('0000-00-00')
        dv = r.get('datum_vorschlag') or {}
        if dv.get('wert') and self.fields['datum'].get() in ('', '0000-00-00'):
            # K13-01: erkannter, aber nicht ausreichend belegter Kandidat - zur Bestaetigung vorgeschlagen (nicht uebernommen)
            self.fields['datum'].set(dv['wert'])
            self.reason.configure(text=f"Grund: {r['grund']}  |  Datumsvorschlag {dv['wert']} (Seite {dv.get('seite', '?')}) "
                                       f"bitte am Dokument bestaetigen oder korrigieren")
        kat = r['kategorie'] or {}
        prop = r['hindernis'] or {}
        route = kat.get('route') or ''
        match = next((x for x in self.routes if x['route'] == route), None)
        self.main_var.set(match['haupt'] if match else '')
        self.update_sub()
        self.sub_var.set(self.route_label(match) if match else '')
        entity = kat.get('entity') or ''
        self.entity_var.set(entity)
        self.vehicle_in_doc = next((v.get('fahrzeug') for rnd in (prop.get('details') or []) for v in rnd.get('vorschlaege', [])
                                    if v.get('fahrzeug')), '') or ''
        self.name_var.set('')
        self.target_label.configure(text='')
        self.unknown_date.set(False)
        self.review_preview.show(r['pdf'])

    def values(self):
        return {'absender': self.fields['absender'].get(), 'dokumentart': self.fields['dokumentart'].get(),
                'betreff': self.fields['betreff'].get(), 'datum': self.fields['datum'].get().strip() or '0000-00-00',
                'route': self.selected_route(), 'entity': self.entity_var.get().strip(), 'dateiname': self.name_var.get().strip(),
                'fahrzeug_dokument': getattr(self, 'vehicle_in_doc', ''), 'datum_bewusst_unbekannt': self.unknown_date.get()}

    def preview(self):
        if not self.current:
            return
        try:
            v = dict(self.values(), dateiname='')
            pv = actions.preview_review(ROOT, self.current, v, self.config_data, self.settings)
            self.target_label.configure(text=str(pv['ordner'].relative_to(ROOT)) + ('  (Name bereits vorhanden!)' if pv['kollision'] else ''))
            self.name_var.set(pv['stem'])
        except Exception as exc:
            self.error(exc)

    def archive_review(self):
        if not self.current:
            return
        try:
            if not self.name_var.get():
                self.preview()
            v = self.values()
            if not messagebox.askyesno('Ablegen', f"Ablegen nach\n{self.target_label.cget('text')}\nals {v['dateiname']}.pdf ?"):
                return
            dest, corr = actions.finalize_review(ROOT, self.current, v, self.config_data, self.settings)
            self.config_data = archive.load(PROGRAM / 'kategorien.json')
            messagebox.showinfo('Abgelegt', f'{dest.name}\nKorrektur {corr} (rueckgaengig im Bereich Korrekturen).')
            self.load_reviews()
            self.review_preview.show(None)
        except Exception as exc:
            self.error(exc)

    def show_details(self):
        if not self.current:
            return
        d = self.current['daten']
        info = {'grund': d.get('grund'), 'eskalation': d.get('eskalation'), 'freigabe_hindernis': d.get('freigabe_hindernis'),
                'identitaet': d.get('identitaet'), 'teilergebnisse': d.get('teilergebnisse'),
                'ocr_widersprueche': (d.get('ocr') or {}).get('freigabe_widersprueche'), 'herkunft': d.get('herkunft'),
                'pruefprotokoll': d.get('pruefprotokoll')}
        win = tk.Toplevel(self)
        win.title('Pruefinformationen')
        t = tk.Text(win, width=110, height=40, wrap='word')
        t.pack(fill='both', expand=True)
        t.insert('end', json.dumps(info, ensure_ascii=False, indent=1))

    def split_review(self):
        if not self.current:
            return
        text = simpledialog.askstring('Teilen', 'Startseiten der Teile, z.B. 1,3,5 (erste Seite = 1):', parent=self)
        if not text:
            return
        try:
            parts = actions.manual_split(ROOT, self.current['pdf'], [int(x) for x in text.replace(' ', '').split(',')])
            messagebox.showinfo('Geteilt', f'{len(parts)} Teile in 02_Pruefen.')
            self.load_reviews()
        except Exception as exc:
            self.error(exc)

    def reanalyse(self):
        if self.current and messagebox.askyesno('Erneut analysieren', 'Erneute Analyse anfordern? Das Dokument bleibt unveraendert an '
                                                                    'seinem Ort. Das neue Ergebnis erscheint im Tab "Erneute Analyse" '
                                                                    'und wird erst nach Ihrer Bestaetigung uebernommen.'):
            try:
                actions.request_reanalysis(ROOT, self.current['pdf'])
                self.load_reviews()
            except Exception as exc:
                self.error(exc)

    # ------------------------------------------------------------ Erneute Analyse (AP6.09, R11)
    REQ_STATES = {'angefordert': 'wartet auf Analyse', 'ergebnis_bereit': 'Ergebnis bereit', 'uebernommen': 'uebernommen',
                  'verworfen': 'verworfen', 'quelle_geaendert': 'Dokument inzwischen veraendert'}
    REQ_FIELDS = (('absender', 'Aussteller'), ('dokumentart', 'Dokumentart'), ('betreff', 'Betreff'), ('datum', 'Datum'),
                  ('route', 'Kategorie'), ('entity', 'Unterordner'), ('archivpfad', 'Archivpfad'), ('dateiname', 'Dateiname'),
                  ('grund_code', 'Grund'))

    def build_reanalysis(self):
        f = self.tabs['wiederholung']
        top = ttk.Frame(f)
        top.pack(fill='x')
        ttk.Button(top, text='Archivdokument erneut analysieren ...', command=self.request_archive).pack(side='left')
        ttk.Label(top, text='Auftraege werden vom laufenden KI-Scan bearbeitet (Tab Status: Starten). Nichts wird abgelegt, '
                            'umbenannt oder gelernt, bevor Sie "Uebernehmen" waehlen.').pack(side='left', padx=10)
        self.req_tree = ttk.Treeview(f, columns=('zeit', 'dokument', 'bereich', 'status'), show='headings', height=8)
        for c, w in (('zeit', 160), ('dokument', 620), ('bereich', 90), ('status', 200)):
            self.req_tree.heading(c, text=c)
            self.req_tree.column(c, width=w)
        self.req_tree.pack(fill='x', pady=6)
        self.req_tree.bind('<<TreeviewSelect>>', lambda e: self.show_request())
        self.req_cmp = ttk.Treeview(f, columns=('feld', 'alt', 'neu'), show='headings', height=10)
        for c, w in (('feld', 140), ('alt', 520), ('neu', 520)):
            self.req_cmp.heading(c, text={'feld': 'Feld', 'alt': 'bisher', 'neu': 'neues Ergebnis'}[c])
            self.req_cmp.column(c, width=w)
        self.req_cmp.pack(fill='both', expand=True)
        buttons = ttk.Frame(f)
        buttons.pack(fill='x', pady=6)
        ttk.Button(buttons, text='Neues Ergebnis uebernehmen', command=self.apply_request).pack(side='left')
        ttk.Button(buttons, text='Verwerfen (bisherigen Stand behalten)', command=self.reject_request).pack(side='left', padx=8)

    def load_reanalysis(self):
        self.req_tree.delete(*self.req_tree.get_children())
        for r in reversed(actions.requests(ROOT)):
            self.req_tree.insert('', 'end', iid=r['id'], values=(r.get('zeit', '')[:19], Path(r['quelle']).name, r.get('bereich', ''),
                                                                 self.REQ_STATES.get(r.get('status'), r.get('status', ''))))
        self.req_cmp.delete(*self.req_cmp.get_children())

    def current_request(self):
        sel = self.req_tree.selection()
        return next((r for r in actions.requests(ROOT) if sel and r['id'] == sel[0]), None)

    def show_request(self):
        self.req_cmp.delete(*self.req_cmp.get_children())
        r = self.current_request()
        if not r:
            return
        alt, neu = r.get('alt') or {}, r.get('neu') or {}
        for key, label in self.REQ_FIELDS:
            a, n = str(alt.get(key, '')), str(neu.get(key, '')) if neu else ''
            changed = bool(neu) and a != n and bool(a or n) and not (key == 'entity' and not n)
            self.req_cmp.insert('', 'end', values=(label + (' *' if changed else ''), a, n or ('(wie Archivpfad)' if key == 'entity' and neu else '')))

    def request_archive(self):
        path = filedialog.askopenfilename(initialdir=str(ROOT / '01_Fertig'), filetypes=[('PDF', '*.pdf')])
        if path:
            try:
                actions.request_reanalysis(ROOT, Path(path))
                self.load_reanalysis()
            except Exception as exc:
                self.error(exc)

    def apply_request(self):
        r = self.current_request()
        if not r or r.get('status') != 'ergebnis_bereit':
            return
        if messagebox.askyesno('Uebernehmen', 'Neues Ergebnis uebernehmen? Das Dokument wird gemaess neuem Ergebnis abgelegt '
                                              '(rueckgaengig moeglich im Tab Korrekturen).'):
            try:
                base.assert_writable(ROOT)
                self.config_data = archive.load(PROGRAM / 'kategorien.json')
                dest, _ = actions.apply_reanalysis(ROOT, r["id"], self.config_data, self.settings)
                messagebox.showinfo('Uebernommen', str(dest))
            except Exception as exc:
                self.error(exc)
            self.load_reanalysis()

    def reject_request(self):
        r = self.current_request()
        if r and r.get('status') in ('angefordert', 'ergebnis_bereit'):
            try:
                actions.reject_reanalysis(ROOT, r['id'])
            except Exception as exc:
                self.error(exc)
            self.load_reanalysis()

    # ------------------------------------------------------------ Ergaenzungen (AP4.04, AP6.07)
    def build_supplement(self):
        f = self.tabs['ergaenzen']
        ttk.Label(f, text='Archivierte Dokumente mit offenem Datum oder Abweichung Dateiname/XMP (optional, blockiert nichts).').pack(anchor='w')
        body = ttk.Frame(f)
        body.pack(fill='both', expand=True)
        self.sup_list = tk.Listbox(body, width=80, height=28, exportselection=False)
        self.sup_list.pack(side='left', fill='y')
        self.sup_list.bind('<<ListboxSelect>>', lambda e: self.show_supplement())
        self.sup_preview = PagePreview(body)
        self.sup_preview.pack(side='left', fill='both', expand=True)
        cand = ttk.Frame(f)
        cand.pack(fill='x')
        ttk.Label(cand, text='Datumskandidaten im Dokument (Seite, Wert, Beschriftung) - Klick uebernimmt den Wert:').pack(anchor='w')
        self.sup_cands = tk.Listbox(cand, height=4, exportselection=False)
        self.sup_cands.pack(fill='x')
        self.sup_cands.bind('<<ListboxSelect>>', lambda e: self.pick_candidate())
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        self.sup_date = tk.StringVar(value='')
        ttk.Label(bar, text='Datum').pack(side='left')
        ttk.Entry(bar, textvariable=self.sup_date, width=14).pack(side='left', padx=4)
        ttk.Button(bar, text='Datum speichern', command=lambda: self.save_date(False)).pack(side='left')
        ttk.Button(bar, text='Bewusst unbekannt', command=lambda: self.save_date(True)).pack(side='left', padx=4)
        ttk.Button(bar, text='Oeffnen', command=lambda: self.sup_current() and open_path(self.sup_current()['pdf'])).pack(side='left')
        ttk.Button(bar, text='Aktualisieren', command=self.load_supplement).pack(side='right')
        self.sup_items = []

    DATE_REASON = {'DATUM_KEINE_KANDIDATEN': 'kein Datum gefunden', 'DATUM_NUR_ZWEITE_LESART': 'nur andere OCR-Lesart',
                   'DATUM_OCR_KONFLIKT': 'OCR-Lesarten widersprechen sich', 'DATUM_ROLLE_MEHRDEUTIG': 'mehrere moegliche Daten',
                   'DATUM_ROLLE_UNSICHER': 'Datum erkannt, bitte bestaetigen (Vorschlag zuerst)',
                   'DATUM_INVENTAR_ZU_GROSS': 'zu viele Daten', 'DATUM_IN_ZUKUNFT': 'Datum in der Zukunft',
                   'DATUM_ANTWORT_UNGUELTIG': 'ungueltige KI-Antwort', 'DATUM_TECHNISCHER_FEHLER': 'technischer Fehler',
                   'ABWEICHUNG_DATEINAME_XMP': 'Dateiname/XMP weichen ab', 'DATUM_OFFEN': 'Datum offen'}

    def show_supplement(self):
        s = self.sup_current()
        self.sup_cands.delete(0, 'end')
        if not s:
            return
        self.sup_preview.show(s['pdf'])
        for c in s.get('kandidaten') or []:
            self.sup_cands.insert('end', f"Seite {c.get('seite', '?')}: {c.get('wert', '')}"
                                  + (f" ({c['hinweis']})" if c.get('hinweis') else '') + (' - nur andere OCR-Lesart' if c.get('lesart') else ''))

    def pick_candidate(self):
        s, sel = self.sup_current(), self.sup_cands.curselection()
        if s and sel:
            self.sup_date.set(s['kandidaten'][sel[0]].get('wert', ''))

    def sup_current(self):
        sel = self.sup_list.curselection()
        return self.sup_items[sel[0]] if sel else None

    def load_supplement(self):
        self.sup_items = actions.supplement_list(ROOT)
        self.sup_list.delete(0, 'end')
        for s in self.sup_items:
            self.sup_list.insert('end', f"{self.DATE_REASON.get(s['grund'], s['grund']):<32} {s['pdf'].relative_to(ROOT / '01_Fertig')}")

    def save_date(self, unknown):
        s = self.sup_current()
        if not s:
            return
        try:
            actions.set_date(ROOT, s['pdf'], self.sup_date.get().strip(), self.settings, unknown_confirmed=unknown)
            self.load_supplement()
        except Exception as exc:
            self.error(exc)

    # ------------------------------------------------------------ Dateinamen (AP5.09)
    def build_names(self):
        f = self.tabs['namen']
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        ttk.Button(bar, text='Ordner waehlen ...', command=self.pick_rename_folder).pack(side='left')
        ttk.Button(bar, text='Ausgewaehlte umbenennen', command=self.apply_renames).pack(side='left', padx=6)
        ttk.Label(bar, text='Nur Vorschau, bis Sie bestaetigen. Keine KI.').pack(side='left')
        self.rename_tree = ttk.Treeview(f, columns=('alt', 'neu', 'hinweis'), show='headings', selectmode='extended')
        for c, w in (('alt', 520), ('neu', 520), ('hinweis', 120)):
            self.rename_tree.heading(c, text=c)
            self.rename_tree.column(c, width=w)
        self.rename_tree.pack(fill='both', expand=True)
        self.renames = {}
        # K11: Kurznamensregister (nur Dateiname; Ordner, Register und XMP behalten den vollen Namen)
        box = ttk.LabelFrame(f, text='Kurznamen fuer Absender (nur kuenftige Dateinamen; bestehende Dateien bleiben)', padding=6)
        box.pack(fill='x', pady=6)
        self.short_tree = ttk.Treeview(box, columns=('absender', 'kurzname'), show='headings', height=6, selectmode='browse')
        for c, w in (('absender', 520), ('kurzname', 260)):
            self.short_tree.heading(c, text=c)
            self.short_tree.column(c, width=w)
        self.short_tree.grid(row=0, column=0, columnspan=6, sticky='we')
        self.short_tree.bind('<<TreeviewSelect>>', self.pick_short)
        self.short_sender, self.short_value, self.short_preview = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(box, text='Absender').grid(row=1, column=0, sticky='w')
        self.short_combo = ttk.Combobox(box, textvariable=self.short_sender, width=60)
        self.short_combo.grid(row=1, column=1, sticky='w')
        ttk.Label(box, text='Kurzname').grid(row=1, column=2, sticky='w', padx=(8, 0))
        ttk.Entry(box, textvariable=self.short_value, width=28).grid(row=1, column=3, sticky='w')
        ttk.Button(box, text='Vorschau', command=self.preview_short).grid(row=1, column=4, padx=3)
        ttk.Button(box, text='Speichern', command=lambda: self.save_short(False)).grid(row=1, column=5, padx=3)
        ttk.Button(box, text='Entfernen', command=lambda: self.save_short(True)).grid(row=1, column=6, padx=3)
        ttk.Label(box, textvariable=self.short_preview).grid(row=2, column=0, columnspan=7, sticky='w', pady=(4, 0))
        self.load_short_names()

    def load_short_names(self):
        try:
            entries = actions.short_names(ROOT)
            reg = names.Registry.load(PROGRAM / base.NAMES_FILE)
            senders = sorted(set(reg.senders) | set(entries), key=str.casefold)
        except Exception as exc:
            self.error(exc)
            return
        self.short_tree.delete(*self.short_tree.get_children())
        for full, short in sorted(entries.items(), key=lambda kv: kv[0].casefold()):
            self.short_tree.insert('', 'end', values=(full, short))
        self.short_combo['values'] = senders

    def pick_short(self, _event=None):
        sel = self.short_tree.selection()
        if sel:
            full, short = self.short_tree.item(sel[0], 'values')
            self.short_sender.set(full)
            self.short_value.set(short)
            self.preview_short()

    def preview_short(self):
        sender = self.short_sender.get().strip()
        if not sender:
            return
        try:
            name, how = actions.short_name_preview(ROOT, sender, self.short_value.get(), self.settings)
            self.short_preview.set(f'Beispiel: {name}  ({len(name)} Zeichen; Absenderteil: {how})')
        except Exception as exc:
            self.short_preview.set('Ungueltig: ' + str(exc))

    def save_short(self, remove):
        sender = self.short_sender.get().strip()
        if not sender:
            return
        short = '' if remove else self.short_value.get().strip()
        question = (f'Kurzname fuer "{sender}" entfernen?' if remove or not short else
                    f'Kurzname "{short}" fuer "{sender}" speichern?\nGilt nur fuer kuenftige Dateinamen; rueckgaengig im Tab Korrekturen.')
        if not messagebox.askyesno('Kurzname', question):
            return
        try:
            actions.set_short_name(ROOT, sender, short)
            self.load_short_names()
            self.preview_short()
        except Exception as exc:
            self.error(exc)

    def pick_rename_folder(self):
        folder = filedialog.askdirectory(initialdir=ROOT / '01_Fertig')
        if not folder:
            return
        props = actions.rename_proposals(ROOT, sorted(Path(folder).glob('*.pdf')), self.settings)
        self.rename_tree.delete(*self.rename_tree.get_children())
        self.renames = {}
        for p in props:
            if p['aenderung']:
                iid = self.rename_tree.insert('', 'end', values=(p['alt'], p['neu'], 'Kollision' if p['kollision'] else ''))
                self.renames[iid] = p

    def apply_renames(self):
        chosen = [self.renames[i] for i in self.rename_tree.selection() if not self.renames[i]['kollision']]
        if not chosen or not messagebox.askyesno('Umbenennen', f'{len(chosen)} Datei(en) umbenennen?'):
            return
        for p in chosen:
            try:
                actions.apply_rename(ROOT, p['pdf'], p['neu'][:-4])
            except Exception as exc:
                self.error(exc)
        self.rename_tree.delete(*self.rename_tree.selection())

    # ------------------------------------------------------------ Aussteller und Ordner (AP7.04, AP7.05, AP7.08)
    def build_register(self):
        f = self.tabs['aussteller']
        self.register_text = tk.Text(f, height=18, wrap='none', font=('Consolas', 9))
        self.register_text.pack(fill='both', expand=True)
        form = ttk.Frame(f)
        form.pack(fill='x', pady=6)
        self.reg_a, self.reg_b = tk.StringVar(), tk.StringVar()
        ttk.Label(form, text='Name A').grid(row=0, column=0)
        ttk.Entry(form, textvariable=self.reg_a, width=50).grid(row=0, column=1)
        ttk.Label(form, text='Name B / neu').grid(row=1, column=0)
        ttk.Entry(form, textvariable=self.reg_b, width=50).grid(row=1, column=1)
        for col, (text, action) in enumerate((('A ist derselbe Aussteller wie B', 'gleich'), ('A und B sind verschieden', 'getrennt'),
                                              ('A umbenennen in B', 'umbenennen')), 2):
            ttk.Button(form, text=text, command=lambda a=action: self.register(a)).grid(row=0, column=col, padx=3)
        folders = ttk.LabelFrame(f, text='Archivordner zusammenfuehren (nur bestaetigt identische Aussteller)', padding=6)
        folders.pack(fill='x')
        self.merge_src, self.merge_dst = tk.StringVar(), tk.StringVar()
        for row, (label, var) in enumerate((('Quelle', self.merge_src), ('Ziel', self.merge_dst))):
            ttk.Label(folders, text=label).grid(row=row, column=0)
            ttk.Entry(folders, textvariable=var, width=90).grid(row=row, column=1)
            ttk.Button(folders, text='...', command=lambda v=var: v.set(filedialog.askdirectory(initialdir=ROOT / '01_Fertig') or v.get())).grid(row=row, column=2)
        ttk.Button(folders, text='Vorschau und Zusammenfuehren', command=self.merge).grid(row=0, column=3, rowspan=2, padx=6)

    def load_register(self):
        reg = names.Registry.load(PROGRAM / base.NAMES_FILE)
        self.register_text.delete('1.0', 'end')
        self.register_text.insert('end', reg.summary())

    def register(self, action):
        a, b = self.reg_a.get().strip(), self.reg_b.get().strip()
        if not a or not b:
            return
        try:
            actions.register_action(ROOT, action, a, b)
            self.load_register()
        except Exception as exc:
            self.error(exc)

    def merge(self):
        try:
            plan = actions.merge_folders(ROOT, self.merge_src.get(), self.merge_dst.get())
            text = '\n'.join(f"{p['datei'].name}: {'identisch vorhanden (nicht doppelt)' if p['identisch_vorhanden'] else ('Kollision -> Nummer' if p['kollision'] else 'verschieben')}"
                             for p in plan)
            if messagebox.askyesno('Zusammenfuehren', (text or 'Keine Dateien') + '\n\nAusfuehren? (rueckgaengig moeglich)'):
                actions.merge_folders(ROOT, self.merge_src.get(), self.merge_dst.get(), apply=True)
        except Exception as exc:
            self.error(exc)

    # ------------------------------------------------------------ Korrekturen (AP6.08)
    def build_journal(self):
        f = self.tabs['journal']
        self.journal_tree = ttk.Treeview(f, columns=('zeit', 'art', 'beschreibung', 'status'), show='headings')
        for c, w in (('zeit', 170), ('art', 160), ('beschreibung', 700), ('status', 140)):
            self.journal_tree.heading(c, text=c)
            self.journal_tree.column(c, width=w)
        self.journal_tree.pack(fill='both', expand=True)
        row = ttk.Frame(f)
        row.pack(anchor='w', pady=6)
        ttk.Button(row, text='Ausgewaehlte Korrektur rueckgaengig machen', command=self.undo).pack(side='left')
        ttk.Button(row, text='Rueckstellung wiederholen', command=self.retry).pack(side='left', padx=8)
        ttk.Button(row, text='Details', command=self.journal_details).pack(side='left')

    def load_journal(self):
        self.journal_tree.delete(*self.journal_tree.get_children())
        for e in reversed(base.CorrectionJournal(ROOT).entries()):
            self.journal_tree.insert('', 'end', iid=e['id'], values=(e['zeit'][:19], e['art'], e['beschreibung'],
                                                                     self.JOURNAL_STATES.get(e.get('status'), e.get('status', ''))))

    JOURNAL_STATES = {'abgeschlossen': 'abgeschlossen', 'rueckgaengig': 'rueckgaengig gemacht', 'laufend': 'unterbrochen',
                      'vorbereitet': 'unterbrochen', 'fehlgeschlagen_zurueckgesetzt': 'Fehler - zurueckgesetzt',
                      'abgebrochen_zurueckgesetzt': 'Abbruch - zurueckgesetzt', 'ruecknahme_laufend': 'Rueckgaengig unterbrochen',
                      'ruecknahme_unvollstaendig': 'RUECKGAENGIG UNVOLLSTAENDIG',
                      'fehlgeschlagen_rueckstellung_unvollstaendig': 'FEHLER - RUECKSTELLUNG UNVOLLSTAENDIG',
                      'abgebrochen_rueckstellung_unvollstaendig': 'ABBRUCH - RUECKSTELLUNG UNVOLLSTAENDIG'}

    def undo(self):
        for iid in self.journal_tree.selection():
            try:
                base.assert_writable(ROOT)
                base.CorrectionJournal(ROOT).undo(iid)
            except base.RollbackIncomplete as exc:
                messagebox.showerror('Rueckgaengig unvollstaendig', str(exc))
            except base.Conflict as exc:
                messagebox.showwarning('Rueckgaengig nicht moeglich', 'Diese Korrektur kann nicht zurueckgenommen werden, weil '
                                       'spaetere Aenderungen betroffen waeren. Es wurde nichts veraendert.\n\n' + str(exc) +
                                       '\n\nZuerst die spaeteren Korrekturen rueckgaengig machen.')
            except Exception as exc:
                self.error(exc)
        self.load_journal()

    def retry(self):
        for iid in self.journal_tree.selection():
            try:
                base.CorrectionJournal(ROOT).retry(iid)
                messagebox.showinfo('Rueckstellung', 'Rueckstellung jetzt vollstaendig.')
            except Exception as exc:
                self.error(exc)
        self.load_journal()

    def journal_details(self):
        for iid in self.journal_tree.selection()[:1]:
            e = base.CorrectionJournal(ROOT).get(iid)
            lines = [f"{e['art']}: {e['beschreibung']}", f"Status: {self.JOURNAL_STATES.get(e.get('status'), e.get('status'))}", '']
            for op in e['schritte']:
                mark = 'zurueckgenommen' if op.get('zurueckgenommen') else ('erledigt' if op.get('erledigt') else 'nicht erledigt')
                lines.append(f"- {op['art']} {Path(op.get('pfad') or op.get('datei') or op.get('ordner', '')).name}: {mark}"
                             + (f" - PROBLEM: {op['problem']}" if op.get('problem') else ''))
            messagebox.showinfo('Korrektur', '\n'.join(lines))

    # ------------------------------------------------------------ Einstellungen
    def build_settings(self):
        f = self.tabs['einstellungen']
        self.setting_vars = {}
        for row, key in enumerate(sorted(base.DEFAULTS)):
            ttk.Label(f, text=key).grid(row=row, column=0, sticky='w', pady=1)
            var = tk.StringVar(value=json.dumps(self.settings[key]))
            values = [json.dumps(v) for v in base.CHOICES.get(key, ())]
            if values:
                ttk.Combobox(f, textvariable=var, values=values, state='readonly', width=30).grid(row=row, column=1, sticky='w')
            else:
                ttk.Entry(f, textvariable=var, width=32).grid(row=row, column=1, sticky='w')
            self.setting_vars[key] = var
        ttk.Button(f, text='Speichern (gilt ab dem naechsten Stapel)', command=self.save_settings).grid(row=len(base.DEFAULTS), column=1, pady=8, sticky='w')

    def save_settings(self):
        try:
            base.assert_writable(ROOT)
            new = {k: json.loads(v.get()) for k, v in self.setting_vars.items()}
            path = PROGRAM / base.SETTINGS_FILE
            old = base.read_json(path, {}) or {}
            merged = {**{k: v for k, v in old.items() if k.startswith('_')}, **new}
            base.validate_settings(merged)
            with base.CorrectionJournal(ROOT).transaction('einstellungen', 'Einstellungen geaendert') as tx:
                tx.json_file(path, lambda: base.atomic_json(path, merged))
            self.settings = base.load_settings(ROOT)
            messagebox.showinfo('Einstellungen', 'Gespeichert.')
        except Exception as exc:
            self.error(exc)


def main():
    App().mainloop()


if __name__ == '__main__':
    main()
