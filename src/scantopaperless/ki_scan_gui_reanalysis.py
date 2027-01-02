"""KI-Scan V4.8.0 K16 - Oberflaeche "Archiv neu analysieren" (P0 Bestandsmigration und kontrollierte Neuanalyse) und
Datenbankpflege (Sicherung, Integritaet, Wiederherstellung). Mixin fuer ki_scan_gui.App."""
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

import ki_scan_base as base
import ki_scan_archive as arc
import ki_scan_bestand as best
import ki_scan_betrieb as betrieb
import ki_scan_categories as cats
from ki_scan_gui_archive import flow
import ki_scan_db as kdb

STATUS_DE = best.STATE_DE
GRUND_DE = {'gesperrt': 'Datei ist gerade geoeffnet oder gesperrt', 'keine_auswahl': 'keine Felder ausgewaehlt',
            'quelle_geaendert': 'Dokument wurde inzwischen geaendert', 'kein_ergebnis': 'kein Ergebnis vorhanden',
            'dokumentart_unbekannt': 'Dokumentart steht nicht in der Liste (Tab Dokumentarten)',
            'angabe_unbrauchbar': 'eine Angabe enthaelt keinen verwertbaren Text'}


def fmt_duration(s):
    s = int(s or 0)
    return f'{s // 3600} h {s % 3600 // 60:02d} min' if s >= 3600 else f'{max(1, s // 60)} min'


class K16Mixin:
    def build_bestand(self):
        f = self.tabs['bestand']
        self.bst_job = None
        top = ttk.Frame(f)
        top.pack(fill='x')
        spalte = ttk.Frame(top)                       # K22 (F31): untereinander statt nebeneinander (schmale Fenster)
        spalte.pack(side='left', fill='y')
        depth = ttk.LabelFrame(spalte, text='Verarbeitungstiefe', padding=6)
        depth.pack(side='top', fill='x')
        ttk.Button(depth, text='1. Archiv indexieren (ohne KI)', command=lambda: self.bst_run('index')).grid(row=0, column=0, sticky='we')
        ttk.Button(depth, text='Index vollstaendig neu', command=lambda: self.bst_run('index_voll')).grid(row=0, column=1, sticky='we', padx=4)
        ttk.Button(depth, text='2. Konsistenzpruefung (ohne KI)', command=lambda: self.bst_run('konsistenz')).grid(row=1, column=0, sticky='we')
        ttk.Label(depth, text='3. Fachliche Neuanalyse (KI, nur Auswahl) - rechts').grid(row=2, column=0, columnspan=2, sticky='w')
        self.bst_info = ttk.Label(depth, text='', wraplength=330)
        self.bst_info.grid(row=3, column=0, columnspan=2, sticky='w')
        dbf = ttk.LabelFrame(spalte, text='Datenbank (SQLite)', padding=6)
        dbf.pack(side='top', fill='x', pady=(4, 0))
        self.db_info = ttk.Label(dbf, text='', wraplength=320, justify='left')
        self.db_info.grid(row=0, column=0, columnspan=3, sticky='w')
        ttk.Button(dbf, text='Jetzt sichern', command=self.db_backup).grid(row=1, column=0, sticky='we')
        ttk.Button(dbf, text='Integritaet pruefen', command=self.db_check).grid(row=1, column=1, sticky='we', padx=4)
        ttk.Button(dbf, text='Wiederherstellen ...', command=self.db_recover).grid(row=1, column=2, sticky='we')
        sel = ttk.LabelFrame(top, text='Auswahl fuer die fachliche Neuanalyse', padding=6)
        sel.pack(side='left', fill='both', expand=True, padx=(6, 0))
        self.bst_art = tk.StringVar(value=best.SELECTIONS['befund'])
        ttk.Label(sel, text='Dokumente').grid(row=0, column=0, sticky='w')
        cb = ttk.Combobox(sel, textvariable=self.bst_art, values=list(best.SELECTIONS.values()), state='readonly', width=34)
        cb.grid(row=0, column=1, columnspan=3, sticky='w')
        cb.bind('<<ComboboxSelected>>', lambda e: self.bst_values())
        ttk.Label(sel, text='Wert').grid(row=1, column=0, sticky='w')
        self.bst_wert = tk.StringVar()
        self.bst_wert_box = ttk.Combobox(sel, textvariable=self.bst_wert, width=34)
        self.bst_wert_box.grid(row=1, column=1, columnspan=3, sticky='w')
        self.bst_wert_box.bind('<<ComboboxSelected>>', lambda e: self.bst_suggest_scope())
        # K17: durchsuchbare Auswahl aller aktiven Kategorien (statt Texteingabe/Liste)
        ttk.Label(sel, text='Scanzeitraum von/bis').grid(row=2, column=0, sticky='w')
        self.bst_von, self.bst_bis = tk.StringVar(), tk.StringVar()
        ttk.Entry(sel, textvariable=self.bst_von, width=12).grid(row=2, column=1, sticky='w')
        ttk.Entry(sel, textvariable=self.bst_bis, width=12).grid(row=2, column=2, sticky='w')
        self.bst_checked = tk.BooleanVar(value=False)
        self.bst_ocr = tk.BooleanVar(value=False)
        self.bst_protect = tk.BooleanVar(value=True)
        ttk.Checkbutton(sel, text='auch als geprueft markierte', variable=self.bst_checked).grid(row=3, column=0, columnspan=2, sticky='w')
        ttk.Checkbutton(sel, text='Texterkennung neu (sonst vorhandenen Text verwenden)', variable=self.bst_ocr).grid(
            row=4, column=0, columnspan=4, sticky='w')
        ttk.Checkbutton(sel, text='Manuell bestaetigte Werte schuetzen (empfohlen)', variable=self.bst_protect).grid(
            row=5, column=0, columnspan=4, sticky='w')
        self.bst_date_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(sel, text='nur das Datum neu beurteilen (schneller)', variable=self.bst_date_only,
                        command=lambda: self.bst_sel_info.configure(text='')).grid(row=3, column=2, columnspan=2, sticky='w')
        bar = ttk.Frame(sel)
        bar.grid(row=6, column=0, columnspan=4, sticky='we', pady=4)
        ttk.Button(bar, text='Kategorie waehlen ...', command=self.bst_pick_category).pack(side='left', padx=(0, 4))
        ttk.Button(bar, text='Auswahl pruefen', command=self.bst_preview).pack(side='left')
        ttk.Button(bar, text='Neuanalyse anfordern ...', command=self.bst_request).pack(side='left', padx=4)
        flow(bar)
        self.bst_sel_info = ttk.Label(sel, text='', wraplength=360)
        self.bst_sel_info.grid(row=7, column=0, columnspan=4, sticky='w')
        mid = ttk.Panedwindow(f, orient='horizontal')
        mid.pack(fill='both', expand=True, pady=4)
        left = ttk.Frame(mid)
        mid.add(left, weight=1)
        oben = ttk.Label(left, text='Befunde der Konsistenzpruefung')
        oben.pack(anchor='w')
        self.bst_codes = ttk.Treeview(left, columns=('stufe', 'text', 'anzahl'), show='headings', height=4)
        for c, w, t in (('stufe', 60, 'Stufe'), ('text', 220, 'Befund'), ('anzahl', 60, 'Anzahl')):
            self.bst_codes.heading(c, text=t)
            self.bst_codes.column(c, width=w)
        self.bst_codes.pack(fill='both', expand=True)
        self.bst_codes.bind('<Double-1>', lambda e: self.bst_pick_code())
        titel = ttk.Label(left, text='Auftraege (Gruppen)')
        titel.pack(anchor='w', pady=(6, 0))
        self.bst_wait = ttk.Frame(left)        # K22: sichtbar, solange Auftraege warten und KI-Scan nicht laeuft
        self.bst_wait.pack(fill='x')
        self.bst_wait_label = ttk.Label(self.bst_wait, text='', foreground='#a04000', wraplength=330)
        self.bst_wait_button = ttk.Button(self.bst_wait, text='KI-Scan starten', command=self.bst_start_watcher)
        self.bst_groups = ttk.Treeview(left, columns=('zeit', 'stand'), show='headings', height=5)
        for c, w, t in (('zeit', 110, 'Angefordert'), ('stand', 230, 'Stand')):
            self.bst_groups.heading(c, text=t)
            self.bst_groups.column(c, width=w)
        self.bst_groups.pack(fill='x')
        self.bst_groups.bind('<<TreeviewSelect>>', lambda e: self.bst_load_results())
        gb = ttk.Frame(left)
        gb.pack(fill='x')
        for text, act in (('Pausieren', 'pausieren'), ('Fortsetzen', 'fortsetzen'), ('Abbrechen', 'abbrechen')):
            ttk.Button(gb, text=text, command=lambda a=act: self.bst_group_action(a)).pack(side='left', padx=2)
        for w in (gb, self.bst_groups, self.bst_wait, titel):     # K22 (F31): unten reserviert; die Befundliste
            w.pack_configure(side='bottom', before=oben)          # darueber gibt bei niedrigem Fenster Hoehe ab
        right = ttk.Frame(mid)
        mid.add(right, weight=2)
        ttk.Label(right, text='Ergebnisse (Vorschau - nichts wird ohne Bestaetigung geaendert)').pack(anchor='w')
        head = ttk.Frame(right)
        head.pack(fill='x')
        self.bst_history = tk.BooleanVar(value=False)
        ttk.Checkbutton(head, text='auch erledigte (Historie)', variable=self.bst_history, command=self.bst_load_results).pack(side='right')
        self.bst_summary = ttk.Label(head, text='', wraplength=700, justify='left', font=('Segoe UI', 9, 'bold'))
        self.bst_summary.pack(side='left', fill='x', expand=True)
        self.bst_summary.bind('<Configure>', lambda e: e.widget.configure(wraplength=max(200, e.width - 4)))
        self.bst_results = ttk.Treeview(right, columns=('dokument', 'status', 'abweichungen'), show='headings', height=5,
                                        selectmode='extended')
        for c, w, t in (('dokument', 280, 'Dokument'), ('status', 120, 'Status'), ('abweichungen', 160, 'Vorschlaege')):
            self.bst_results.heading(c, text=t)
            self.bst_results.column(c, width=w)
        self.bst_results.pack(fill='x')
        rx = ttk.Scrollbar(right, orient='horizontal', command=self.bst_results.xview)     # lange Pfade ganz lesbar
        self.bst_results.configure(xscrollcommand=rx.set)
        rx.pack(fill='x')
        self.bst_results.bind('<<TreeviewSelect>>', lambda e: self.bst_show())
        # K17: Hinweis bei aelteren Dokumenten, deren manuelle Korrektur nicht eindeutig erkennbar ist
        self.bst_hint = ttk.Label(right, text='', foreground='#9a4b00', wraplength=900, justify='left')
        self.bst_hint.pack(fill='x', pady=(4, 0))
        self.bst_hint.bind('<Configure>', lambda e: e.widget.configure(wraplength=max(200, e.width - 4)))
        self.bst_fields = ttk.Treeview(right, columns=('feld', 'bisher', 'neu', 'nehmen', 'schutz'), show='headings', height=5)
        for c, w, t in (('feld', 90, 'Feld'), ('bisher', 150, 'Bisher'), ('neu', 150, 'Neuer Vorschlag'), ('nehmen', 70, 'Uebernehmen'),
                        ('schutz', 120, 'Schutz')):
            self.bst_fields.heading(c, text=t)
            self.bst_fields.column(c, width=w)
        self.bst_fields.pack(fill='x', pady=4)
        self.bst_fields.bind('<Double-1>', lambda e: self.bst_toggle())
        self.bst_preview_pages = self.PagePreviewClass(mid)      # K22 (F20): Dokument ansehen und blaettern
        mid.add(self.bst_preview_pages, weight=1)
        getattr(self, 'split_panes', lambda *a: None)(mid, (0.22, 0.54, 0.24), (260, 500, 250))
        fb = ttk.Frame(right)
        fb.pack(fill='x', side='bottom', before=head)    # Schaltflaechen erhalten immer Platz (K22, F31)
        for text, cmd in (('Feld an/aus', self.bst_toggle), ('Wert manuell korrigieren ...', self.bst_edit),
                          ('Ausgewaehlte Felder uebernehmen', self.bst_accept_selected),
                          ('Alle Aenderungen uebernehmen (markierte Dokumente)', self.bst_accept_all),
                          ('Vorschlag ablehnen', self.bst_reject), ('Als geprueft ohne Aenderung markieren', self.bst_mark)):
            ttk.Button(fb, text=text, command=cmd).pack(side='left', padx=3)
        flow(fb)
        self.bst_choice = {}       # Auftrag -> {'felder': set, 'werte': {}}
        self.bst_recs = {}

    # ------------------------------------------------------------ Laden
    def load_bestand(self):
        self.db_status()
        self.bst_load_codes()
        self.bst_values()
        self.bst_load_groups()

    def db_status(self):
        try:
            m = kdb.meta(self.ROOT)
            last = (m.get('letzte_sicherung') or 'noch keine')[:16].replace('T', ' ')
            self.db_info.configure(text=f"Datei: Programm\\{kdb.DB_FILE}\nVolltext (FTS5): {'ja' if m.get('fts5') == '1' else 'nein (Ersatzsuche)'}"
                                        f"\nLetzte Sicherung: {last}\nIndex: {(m.get('index_zeit') or '-')[:16].replace('T', ' ')}"
                                        f"\nKonsistenz: {(m.get('konsistenz_zeit') or '-')[:16].replace('T', ' ')}")
        except Exception as exc:
            self.db_info.configure(text='Datenbank nicht lesbar: ' + type(exc).__name__)

    def bst_load_codes(self):
        t = self.bst_codes
        t.delete(*t.get_children())
        try:
            counts = {}
            for b in kdb.befunde(self.ROOT):
                counts[b['code']] = counts.get(b['code'], 0) + 1
        except Exception:
            counts = {}
        for code, n in sorted(counts.items(), key=lambda kv: (best.CODES.get(kv[0], ('z',))[0], -kv[1])):
            stufe, text, _m = best.CODES.get(code, ('?', code, False))
            t.insert('', 'end', iid=code, values=(stufe, text, n))

    def bst_kind(self):
        return next((k for k, v in best.SELECTIONS.items() if v == self.bst_art.get()), 'befund')

    def bst_values(self):
        kind = self.bst_kind()
        values = []
        try:
            if kind == 'kategorie':
                values = ['haupt:' + m for m in cats.main_categories(self.config_data)] + \
                         [f'{cats.label(self.config_data, k)} [{k}]' for k in cats.active_routes(self.config_data)]
            elif kind == 'aussteller':
                values = sorted({e['xmp'].get('provider', '') for e in kdb.documents(self.ROOT, with_text=False).values()} - {''})
            elif kind == 'version':
                values = [''] + [f'{v} ({n})' for v, n in best.versions(self.ROOT).most_common()]
            elif kind == 'befund':
                values = [''] + [f"{c} - {v[1]}" for c, v in best.CODES.items() if v[2] or c in best.PICK_ONLY]
        except Exception:
            values = []
        self.bst_wert_box.configure(values=values)
        if self.bst_wert.get() not in values:
            self.bst_wert.set('')

    def bst_suggest_scope(self):
        """K22-11: Bei einer Auswahl nach Datumsbefund ist 'nur Datum' vorgewaehlt (aenderbar)."""
        code = self.bst_wert.get().split(' - ')[0]
        self.bst_date_only.set(self.bst_kind() == 'befund' and code in best.DATE_FINDINGS)
        self.bst_sel_info.configure(text='')

    def bst_felder(self):
        return ['datum'] if self.bst_date_only.get() else None

    def bst_selection(self):
        kind = self.bst_kind()
        raw = self.bst_wert.get().strip()
        wert = raw
        if kind == 'kategorie' and raw.endswith(']') and '[' in raw:
            wert = raw[raw.rindex('[') + 1:-1]
        elif kind == 'version' and raw.endswith(')'):
            wert = raw[:raw.rindex(' (')]
        elif kind == 'befund':
            wert = raw.split(' - ')[0] if raw else ''
        rels = None
        if kind == 'manuell':
            rels = list(self.arc_tree.selection()) if hasattr(self, 'arc_tree') else []
        return best.select(self.ROOT, self.config_data, kind, wert, self.bst_von.get().strip(), self.bst_bis.get().strip(),
                           rels, self.arc_registry() if hasattr(self, 'arc_registry') else None, self.bst_checked.get())

    def bst_preview(self):
        try:
            s = self.bst_selection()
            secs, basis, per = best.estimate(self.ROOT, len(s['rels']), self.bst_felder())
            self.bst_sel_info.configure(text=f"{len(s['rels'])} Dokument(e); ausgelassen: {s['ausgelassen_geprueft']} als geprueft "
                                             f"markiert, {s['ausgelassen_beauftragt']} bereits beauftragt. Geschaetzte Dauer: "
                                             f"{fmt_duration(secs)} ({fmt_duration(per)} je Dokument, {basis}).")
            return s
        except Exception as exc:
            self.error(exc)
            return None

    def bst_request(self):
        s = self.bst_preview()
        if not s or not s['rels']:
            return
        secs, basis, _p = best.estimate(self.ROOT, len(s['rels']), self.bst_felder())
        umfang = 'nur Datum' if self.bst_felder() else 'alle Felder'
        ocrtext = 'neue Texterkennung' if self.bst_ocr.get() else 'vorhandener Text'
        schutz = 'bestaetigte Werte geschuetzt' if self.bst_protect.get() else 'OHNE Schutz bestaetigter Werte'
        if not messagebox.askyesno('Neuanalyse anfordern',
                                   f"{len(s['rels'])} Dokument(e) neu analysieren?\nUmfang: {umfang}; {ocrtext}; {schutz}.\n"
                                   f"Geschaetzte Dauer: {fmt_duration(secs)} ({basis}).\n\n"
                                   'KI-Scan bearbeitet die Auftraege, wenn er laeuft - neue Scans haben Vorrang, Unterbrechen '
                                   'und Fortsetzen sind jederzeit moeglich. Am Archiv wird nichts geaendert, bis Sie Ergebnisse '
                                   'uebernehmen.'):
            return
        try:
            group, made = best.request(self.ROOT, s['rels'], 'neu' if self.bst_ocr.get() else 'wiederverwenden', self.bst_protect.get(),
                                       self.bst_felder())
            self.bst_load_groups()
            text = f'{len(made)} Auftrag/Auftraege angelegt (Gruppe {group}).'
            if made and not self.watcher_active():
                if messagebox.askyesno('Neuanalyse - wartet auf Verarbeitung', text + '\n\nKI-Scan ist nicht gestartet; die Auftraege '
                                       'warten.\n\nJetzt fuer diesen Bestand starten?\n' + str(self.ROOT)):
                    self.bst_start_watcher()
            else:
                messagebox.showinfo('Neuanalyse', text)
        except Exception as exc:
            self.error(exc)

    def bst_start_watcher(self):
        self.start()
        self.bst_update_wait()

    def bst_update_wait(self):
        try:
            offen = sum(1 for r in best.records(self.ROOT) if r.get('status') == 'angefordert')
        except Exception:
            return
        if offen and not self.watcher_active():
            self.bst_wait_label.configure(text=f'Wartet auf Verarbeitung: {offen} Auftrag/Auftraege, KI-Scan ist nicht gestartet.')
            self.bst_wait_label.pack(side='left')
            self.bst_wait_button.pack(side='right')
        else:
            self.bst_wait_label.pack_forget()
            self.bst_wait_button.pack_forget()

    # ------------------------------------------------------------ Fehler und offene Punkte (K22, W25)
    def build_errors(self):
        f = self.tabs['fehler']
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        ttk.Label(bar, text='Anzeigen').pack(side='left')
        self.err_filter = tk.StringVar(value='offen und blockiert')
        cb = ttk.Combobox(bar, textvariable=self.err_filter, state='readonly', width=22,
                          values=['offen und blockiert', 'blockiert', 'offen', 'erledigt', 'alle'])
        cb.pack(side='left', padx=4)
        cb.bind('<<ComboboxSelected>>', lambda e: self.err_load())
        for text, cmd in (('Aktualisieren', self.err_load), ('PDF oeffnen', self.err_open), ('Erneut versuchen', self.err_retry),
                          ('Wiederherstellung pruefen ...', self.arc_restore),
                          ('Lokalen Detailbericht erstellen', self.err_report)):
            ttk.Button(bar, text=text, command=cmd).pack(side='left', padx=3)
        flow(bar)
        self.err_info = ttk.Label(f, text='')
        self.err_info.pack(anchor='w', padx=4)
        cols = (('zeit', 130, 'Zeit'), ('status', 70, 'Status'), ('prio', 60, 'Prioritaet'), ('gruppe', 120, 'Bereich'),
                ('ursache', 340, 'Ursache'), ('datei', 260, 'Dokument'))
        box = ttk.Frame(f)
        box.pack(fill='both', expand=True, pady=4)
        self.err_tree = ttk.Treeview(box, columns=[c for c, _, _ in cols], show='headings', selectmode='browse')
        for c, w, t in cols:
            self.err_tree.heading(c, text=t)
            self.err_tree.column(c, width=w, stretch=c in ('ursache', 'datei'))
        sy = ttk.Scrollbar(box, orient='vertical', command=self.err_tree.yview)
        sx = ttk.Scrollbar(box, orient='horizontal', command=self.err_tree.xview)
        self.err_tree.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        sy.pack(side='right', fill='y')
        sx.pack(side='bottom', fill='x')
        self.err_tree.pack(side='left', fill='both', expand=True)
        self.err_tree.bind('<<TreeviewSelect>>', lambda e: self.err_show())
        self.err_detail = tk.Text(f, height=6, wrap='word', font=('Consolas', 10))
        self.err_detail.pack(fill='x')
        self.err_rows = []

    def err_report(self):
        try:
            path = betrieb.detailbericht(self.ROOT)
            self.err_info.configure(text=f'Lokaler Bericht geschrieben (nicht weitergeben): {path}')
            self.open_path(path)
        except Exception as exc:
            self.error(exc)

    def err_load(self):
        try:
            rows = betrieb.fehleruebersicht(self.ROOT)
        except Exception as exc:
            return self.error(exc)
        want = self.err_filter.get()
        keep = {'offen und blockiert': ('offen', 'blockiert'), 'alle': ('offen', 'blockiert', 'erledigt')}.get(want, (want,))
        sel = self.err_tree.selection()
        self.err_tree.delete(*self.err_tree.get_children())
        self.err_rows = {f"{r['gruppe']}|{r['kennung']}|{i}": r for i, r in enumerate(rows) if r['status'] in keep}
        for iid, r in self.err_rows.items():
            self.err_tree.insert('', 'end', iid=iid, values=(r['zeit'][:16].replace('T', ' '), r['status'], r['prio'], r['gruppe'],
                                                            r['ursache'], r['datei']))
        n = sum(1 for r in rows if r['status'] != 'erledigt')
        self.err_info.configure(text=f'{n} offen/blockiert, {len(rows) - n} erledigt (Historie)')
        self.err_tree.selection_set([i for i in sel if self.err_tree.exists(i)])
        self.err_show()

    def err_current(self):
        sel = self.err_tree.selection()
        return self.err_rows.get(sel[0]) if sel else None

    def err_show(self):
        r = self.err_current()
        self.err_detail.delete('1.0', 'end')
        if r:
            self.err_detail.insert('end', f"Ursache: {r['ursache']}\nLetzte sichere Aktion: {r['aktion']}\nLoesung: {r['loesung']}\n"
                                          f"Dokument: {r['datei'] or '-'}")

    def err_open(self):
        r = self.err_current()
        if not r or not r['datei']:
            return
        rel = r['datei']
        p = self.ROOT / rel if rel.startswith('02_Pruefen/') else arc.fertig(self.ROOT) / rel
        if p.is_file() and base.gehoert_zu(self.ROOT, p):
            self.open_path(p)
        else:
            messagebox.showinfo('Fehler und offene Punkte', 'Das Dokument liegt nicht mehr an diesem Ort.')

    def err_retry(self):
        r = self.err_current()
        if not r:
            return
        try:
            kind = r['wiederholen']
            if kind == 'index':
                rest = arc.index_retry(self.ROOT)
                messagebox.showinfo('Index', 'Abgeglichen.' if not rest else f'{len(rest)} weiterhin ausstehend.')
            elif kind == 'neuanalyse':
                _g, made = best.retry(self.ROOT, r['kennung'])
                messagebox.showinfo('Neuanalyse', f'{len(made)} Auftrag neu angelegt.')
                self.bst_load_groups()
            elif kind == 'fortsetzen':
                self.recover('--fortsetzen')
            elif kind == 'wiederherstellen':
                self.arc_restore()
            else:
                messagebox.showinfo('Fehler und offene Punkte', r['loesung'])
        except Exception as exc:
            self.error(exc)
        self.err_load()

    def bst_pick_code(self):
        sel = self.bst_codes.selection()
        if sel and (best.CODES.get(sel[0], (0, 0, False))[2] or sel[0] in best.PICK_ONLY):
            self.bst_art.set(best.SELECTIONS['befund'])
            self.bst_values()
            self.bst_wert.set(f'{sel[0]} - {best.CODES[sel[0]][1]}')
            self.bst_preview()

    # ------------------------------------------------------------ Indexieren / Konsistenz (Hintergrund)
    def bst_run(self, what):
        if self.bst_job and self.bst_job.is_alive():
            return
        root, cfg, settings = self.ROOT, self.config_data, self.settings
        self.bst_result = None
        self.bst_info.configure(text='laeuft ...')

        def progress(n, total):
            self.bst_progress = f'{n} von {total} gelesen'

        def work():
            try:
                if what.startswith('index'):
                    r = best.index_archive(root, progress, full=what == 'index_voll')
                    self.bst_result = f"Index: {r['dokumente']} Dokument(e), Volltext {'FTS5' if r['fts5'] else 'Ersatzsuche'}."
                else:
                    best.index_archive(root, progress)
                    r = best.consistency(root, cfg, settings)
                    n_err = sum(v for c, v in r['befunde'].items() if best.CODES[c][0] == 'fehler')
                    self.bst_result = f"Konsistenz: {r['dokumente']} Dokument(e), {n_err} Fehler, " \
                                      f"{sum(r['befunde'].values()) - n_err} Hinweise. Nichts geaendert."
            except Exception as exc:
                self.bst_result = 'Fehler: ' + type(exc).__name__ + ': ' + str(exc)[:200]
        self.bst_progress = ''
        self.bst_job = threading.Thread(target=work, daemon=True)
        self.bst_job.start()
        self.after(300, self.bst_poll)

    def bst_poll(self):
        if self.bst_job and self.bst_job.is_alive():
            self.bst_info.configure(text='laeuft ... ' + getattr(self, 'bst_progress', ''))
            self.after(500, self.bst_poll)
            return
        self.bst_info.configure(text=self.bst_result or '')
        self.load_bestand()

    # ------------------------------------------------------------ Auftraege und Ergebnisse
    def bst_load_groups(self):
        t = self.bst_groups
        keep = list(t.selection())
        t.delete(*t.get_children())
        alle = best.records(self.ROOT)
        for g in best.groups(self.ROOT):
            stand = best.group_counts([r for r in alle if r['gruppe'] == g['gruppe']], self.config_data)
            t.insert('', 'end', iid=g['gruppe'], values=(g['zeit'][:16].replace('T', ' '), stand))
        t.selection_set([i for i in keep if t.exists(i)])

    def bst_fingerprint(self):
        """K22: Stand der Auftraege und des Archivs; aendert er sich, wird die Anzeige erneuert (ohne Modellaufrufe)."""
        prog = self.ROOT / 'Programm'
        out = []
        folder = prog / best.actions.REQ_DIR
        for p in [*sorted(folder.glob('*.json')), prog / kdb.path(self.ROOT).name, prog / 'Korrekturen'] if folder.is_dir() else []:
            try:
                st = p.stat()
                out.append((p.name, st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        return tuple(out)

    def bst_auto_refresh(self):
        now = self.bst_fingerprint()
        if now != getattr(self, 'bst_seen', now):
            self.bst_sel_info.configure(text='Bestand hat sich geaendert - "Auswahl pruefen" erneut ausfuehren.'
                                        if self.bst_sel_info.cget('text') else '')
            self.bst_load_groups()
            self.bst_load_results()
        self.bst_seen = now

    def bst_group_action(self, action):
        sel = self.bst_groups.selection()
        if sel:
            n = best.set_group_status(self.ROOT, sel[0], action)
            messagebox.showinfo('Neuanalyse', f'{n} Auftrag/Auftraege: {action}.')
            self.bst_load_groups()

    def bst_load_results(self):
        """K22-04: Auswahl und Eingaben bleiben beim Neuladen erhalten."""
        sel = self.bst_groups.selection()
        t = self.bst_results
        keep = [i for i in t.selection()]
        t.delete(*t.get_children())
        self.bst_recs = {r['id']: r for r in best.records(self.ROOT, sel[0] if sel else None)}
        self.bst_summary.configure(text=best.summary_text(best.group_summary(list(self.bst_recs.values()), self.config_data))
                                   if sel else '')
        try:
            by_id = {e['id']: rel for rel, e in kdb.documents(self.ROOT, with_text=False).items() if e.get('id')}
        except Exception:
            by_id = {}
        for rid, r in sorted(self.bst_recs.items(), key=lambda kv: kv[1].get('rel', '')):
            zustand = best.state(r, self.config_data)
            erledigt = zustand in best.DONE
            if erledigt and not self.bst_history.get():
                continue
            aktuell = best.current_rel(r, by_id)
            rows = best.compare(r, self.config_data) if r['status'] == 'ergebnis_bereit' else []
            props = [x['bezeichnung'] for x in rows if x['vorschlag']]
            mark = ' (moeglicherweise manuell - einzeln pruefen)' if any(x['moeglich_manuell'] for x in rows) else ''
            if rid in self.bst_choice and self.bst_choice[rid].get('werte'):
                mark += ' [eigene Eingaben noch nicht gespeichert]'
            text = STATUS_DE.get(zustand, zustand)
            if zustand == 'blockiert' and r.get('blockiert'):
                text += ': ' + GRUND_DE.get(r['blockiert'], r['blockiert'])
            ort = r.get('rel', '') if aktuell == r.get('rel') else f"{aktuell}  (beim Auftrag: {r.get('rel', '')})"
            if erledigt:
                text = 'Historie: ' + text
            t.insert('', 'end', iid=rid, values=(ort, text, (', '.join(props) or '-') + mark))
        keep = [i for i in keep if t.exists(i)]
        if keep:
            t.selection_set(keep)
        else:
            self.bst_fields.delete(*self.bst_fields.get_children())

    def bst_draft(self, rec, rows=None):
        """Entwurf je Auftrag. Hat sich der Vorschlag oder das Dokument geaendert, bleiben eigene Werte erhalten, die
        Bestaetigung geschuetzter Felder muss aber erneut erfolgen."""
        rows = rows or best.compare(rec, self.config_data)
        stand = (rec.get('quelle_sha'), rec.get('analysiert'))
        ch = self.bst_choice.get(rec['id'])
        if ch is None:
            ch = self.bst_choice[rec['id']] = {'felder': {x['feld'] for x in rows if x['vorausgewaehlt']}, 'werte': {},
                                               'bestaetigt': set(), 'stand': stand}
        elif ch.get('stand') != stand:
            ch.update(stand=stand, bestaetigt=set(), neu_vergleichen=True)
            ch['felder'] -= {x['feld'] for x in rows if x['geschuetzt'] or x['moeglich_manuell']}
        return ch

    def bst_current(self):
        sel = self.bst_results.selection()
        return self.bst_recs.get(sel[0]) if sel else None

    def bst_show(self):
        rec = self.bst_current()
        t = self.bst_fields
        t.delete(*t.get_children())
        self.bst_hint.configure(text='')
        if not rec:
            return
        rows = best.compare(rec, self.config_data)
        ch = self.bst_draft(rec, rows)
        grund = best.result_reason(rec, self.config_data)
        if ch.get('neu_vergleichen'):
            self.bst_hint.configure(text='Vorschlag oder Dokument hat sich geaendert: eigene Eingaben sind erhalten, bitte erneut vergleichen.')
        why = best.uncertain(rec)
        if why:
            self.bst_hint.configure(text='Hinweis: Bei diesem aelteren Dokument ist nicht eindeutig erkennbar, ob Werte frueher manuell '
                                         'korrigiert wurden (' + '; '.join(best.UNCERTAIN_DE.get(w, w) for w in why) + '). '
                                         'Abweichende Vorschlaege sind deshalb nicht vorausgewaehlt und werden bei "Alle Aenderungen '
                                         'uebernehmen" zurueckgehalten - bitte einzeln pruefen.')
        if grund:
            self.bst_hint.configure(text=(grund + '  ' + self.bst_hint.cget('text')).strip())
        for x in rows:
            neu = ch['werte'].get(x['feld'], '(nicht neu beurteilt)' if x.get('nicht_geprueft') else x['neu'])
            if isinstance(neu, (tuple, list)):
                neu = cats.label(self.config_data, neu[0]) + (f' / {neu[1]}' if neu[1] else '')
            take = 'ja' if x['feld'] in ch['felder'] else ('-' if not (x['vorschlag'] or x['feld'] in ch['werte']) else 'nein')
            t.insert('', 'end', iid=x['feld'], values=(x['bezeichnung'], x['bisher'], neu, take, self.bst_protect_text(x)))
        try:
            pdf = Path(rec['quelle'])
            self.bst_preview_pages.show(pdf if pdf.is_file() and base.gehoert_zu(self.ROOT, pdf) else None)
        except Exception:
            self.bst_preview_pages.show(None)

    def bst_toggle(self):
        rec = self.bst_current()
        sel = self.bst_fields.selection()
        if not rec or not sel:
            return
        ch = self.bst_choice[rec['id']]
        f = sel[0]
        row = next(x for x in best.compare(rec, self.config_data) if x['feld'] == f)
        if f in ch['felder']:
            ch['felder'].discard(f)
            ch['bearbeitet'] = True
        elif row['vorschlag'] or f in ch['werte']:
            if not self.bst_confirm(ch, row):
                return
            ch['felder'].add(f)
            ch['bearbeitet'] = True
        self.bst_show()
        self.bst_fields.selection_set(f)

    @staticmethod
    def bst_protect_text(row):
        if row['geschuetzt']:
            return 'manuell bestaetigt'
        if row['moeglich_manuell']:
            return 'moeglicherweise manuell (aelterer Stand)'
        if row['unplausibel']:
            return 'passt nicht zum Zeitraum' if row['feld'] == 'datum' else 'unsicherer Vorschlag'
        return ''

    def bst_confirm(self, ch, row):
        """K17: Geschuetzte und moeglicherweise manuell korrigierte Werte nur nach ausdruecklicher Bestaetigung ersetzen."""
        if not (row['geschuetzt'] or row['moeglich_manuell']) or row['feld'] in ch.setdefault('bestaetigt', set()):
            return True
        if row['geschuetzt']:
            ok = messagebox.askyesno('Geschuetzter Wert', f"{row['bezeichnung']} wurde manuell bestaetigt. "
                                     'Trotzdem durch den Vorschlag ersetzen?')
        else:
            ok = messagebox.askyesno('Moeglicherweise manuell korrigiert',
                                     f"{row['bezeichnung']}: Bei diesem aelteren Dokument ist nicht eindeutig erkennbar, ob der "
                                     f"bisherige Wert \"{row['bisher']}\" frueher manuell korrigiert wurde.\n\n"
                                     'Bisherigen Wert wirklich ersetzen?')
        if ok:
            ch['bestaetigt'].add(row['feld'])
        return ok

    def bst_pick_category(self):
        from ki_scan_gui_archive import choose_category
        v = choose_category(self, self.config_data, 'Kategorie fuer die Auswahl', mode='beide')
        if not v:
            return
        kind, value = v.split(':', 1)
        self.bst_art.set(best.SELECTIONS['kategorie'])
        self.bst_values()
        self.bst_wert.set('haupt:' + value if kind == 'haupt' else f'{cats.label(self.config_data, value)} [{value}]')

    def bst_edit(self):
        rec = self.bst_current()
        sel = self.bst_fields.selection()
        if not rec or not sel:
            return
        f = sel[0]
        row = next(x for x in best.compare(rec, self.config_data) if x['feld'] == f)
        ch = self.bst_choice[rec['id']]
        if not self.bst_confirm(ch, row):
            return
        if f == 'kategorie':
            from ki_scan_gui_archive import choose_category
            cur = (rec.get('neu') or {}).get('route') or None
            picked = choose_category(self, self.config_data, 'Kategorie waehlen', with_entity=True, initial=cur)
            if not picked or not picked[0]:
                return
            value = (picked[0], picked[1])
        else:
            value = simpledialog.askstring('Wert manuell korrigieren', best.FIELD_LABELS[f] + ':', parent=self,
                                           initialvalue=(rec.get('neu') or {}).get(f, ''))
            if value is None:
                return
        ch['werte'][f] = value
        ch['felder'].add(f)
        ch['bearbeitet'] = True
        self.bst_show()

    def bst_apply(self, decisions):
        """K22-04: Ein Entwurf wird nur nach nachgewiesener Speicherung (oder bewusstem Verwerfen) entfernt."""
        if not decisions:
            return
        n = len(decisions)
        if not messagebox.askyesno('Uebernehmen', f'Vorschlaege fuer {n} Dokument(e) uebernehmen? XMP, Dateiname, Archivpfad und '
                                                  'Datenbank werden gemeinsam aktualisiert (eine Korrektur, ruecknehmbar).'):
            return
        while decisions:
            try:
                r = best.accept(self.ROOT, self.config_data, self.settings, decisions)
            except base.Locked as exc:
                if messagebox.askretrycancel('Neuanalyse', f'{exc}\n\nNichts wurde geaendert, Ihre Eingaben bleiben erhalten. '
                                                           'Erneut versuchen?'):
                    continue
                break
            except Exception as exc:
                self.error(exc)
                break
            for rid in r['angewendet']:
                self.bst_choice.pop(rid, None)
            blocked = {rid: g for rid, g in r['ausgeschlossen'].items() if g not in ('keine_auswahl', 'kein_ergebnis')}
            try:
                best.mark_blocked(self.ROOT, blocked)
            except Exception:  # noqa: S110 - only marks for the next run
                pass
            msg = f"{r['geaendert']} geaendert."
            if r['ohne_unterschied']:
                msg += (f" {len(r['ohne_unterschied'])} ohne Unterschied zum gespeicherten Stand: nicht als uebernommen markiert. "
                        "Falls gewollt: 'Als geprueft ohne Aenderung markieren'.")
            if r['ausgeschlossen']:
                gruende = sorted({GRUND_DE.get(g, g) for g in r['ausgeschlossen'].values()})
                msg += f" Nicht uebernommen: {len(r['ausgeschlossen'])} ({', '.join(gruende)}). Eingaben bleiben erhalten."
            if r.get('zurueckgehalten'):
                msg += (f" Zurueckgehalten (geschuetzt, moeglicherweise manuell korrigiert, Datum unplausibel oder Kategorie unsicher, "
                        "bitte einzeln pruefen): "
                        f"{len(r['zurueckgehalten'])} Dokument(e).")
            if r['korrektur']:
                msg += f" Korrektur {r['korrektur']}."
            self.bst_load_results()
            if any(g == 'gesperrt' for g in blocked.values()):
                if messagebox.askretrycancel('Neuanalyse', msg + '\n\nDie gesperrte Datei schliessen und erneut versuchen?'):
                    decisions = {rid: decisions[rid] for rid, g in blocked.items() if g == 'gesperrt'}
                    continue
            else:
                messagebox.showinfo('Neuanalyse', msg)
            break
        self.bst_load_groups()
        self.bst_load_results()

    def bst_decision(self, rec):
        """Genau die sichtbar ausgewaehlten und bestaetigten Werte dieses Auftrags."""
        rows = best.compare(rec, self.config_data)
        ch = self.bst_draft(rec, rows)
        sensitive = {x['feld'] for x in rows if x['geschuetzt'] or x['moeglich_manuell']}
        ok = all(f in ch.get('bestaetigt', ()) for f in ch['felder'] & sensitive)
        return {'felder': sorted(ch['felder']), 'werte': dict(ch['werte']), 'ueberschreiben_bestaetigt': ok}

    def bst_accept_selected(self):
        rec = self.bst_current()
        if rec:
            self.bst_apply({rec['id']: self.bst_decision(rec)})

    def bst_accept_all(self):
        decisions = {}
        for rid in self.bst_results.selection():
            rec = self.bst_recs.get(rid)
            if not rec or rec.get('status') != 'ergebnis_bereit':
                continue
            # eigener Entwurf (Feld umgeschaltet oder Wert eingegeben): exakt die sichtbaren Werte; blosses Ansehen ist
            # kein Entwurf - dann gilt die Vorauswahl und Geschuetztes wird mit Begruendung zurueckgehalten
            entwurf = self.bst_choice.get(rid, {}).get('bearbeitet')
            decisions[rid] = self.bst_decision(rec) if entwurf else {'felder': None}
        self.bst_apply(decisions)

    def bst_reject(self):
        sel = list(self.bst_results.selection())
        if sel and messagebox.askyesno('Ablehnen', f'{len(sel)} Vorschlag/Vorschlaege ablehnen? Das Archiv bleibt unveraendert.'):
            try:
                best.reject(self.ROOT, sel)
                for rid in sel:
                    self.bst_choice.pop(rid, None)      # bewusst verworfen
                self.bst_load_groups()
                self.bst_load_results()
            except Exception as exc:
                self.error(exc)

    def bst_mark(self):
        rels = [self.bst_recs[r]['rel'] for r in self.bst_results.selection() if r in self.bst_recs]
        if rels and messagebox.askyesno('Als geprueft markieren', f'{len(rels)} Dokument(e) dauerhaft als geprueft markieren? '
                                                                  'Kuenftige Auswahlen lassen sie aus (ruecknehmbar).'):
            try:
                best.mark_checked(self.ROOT, rels)
                self.bst_load_groups()
                self.bst_load_results()
            except Exception as exc:
                self.error(exc)

    # ------------------------------------------------------------ Datenbankpflege
    def db_backup(self):
        try:
            p = kdb.backup(self.ROOT, 'manuell')
            messagebox.showinfo('Datenbank', f'Gesichert und geprueft: Sicherungen\\Datenbank\\{p.name}' if p else 'Keine Datenbank vorhanden.')
            self.db_status()
        except Exception as exc:
            self.error(exc)

    def db_check(self):
        problems = kdb.check(self.ROOT, full=True)
        if problems:
            if messagebox.askyesno('Datenbank', 'Befunde:\n' + '\n'.join(problems[:10]) + '\n\nJetzt wiederherstellen?'):
                self.db_recover(ask=False)
        else:
            messagebox.showinfo('Datenbank', 'Integritaetspruefung ohne Befund.')

    def db_recover(self, ask=True):
        if ask and not messagebox.askyesno('Datenbank wiederherstellen',
                                           'Die aktuelle Datenbank wird beiseitegelegt (nicht geloescht), die juengste gepruefte '
                                           'Sicherung zurueckgespielt und die seither bestaetigten Entscheidungen aus dem '
                                           'Korrekturjournal nachgetragen. Fortfahren?'):
            return
        try:
            r = kdb.recover(self.ROOT)
            messagebox.showinfo('Datenbank', f"Wiederhergestellt aus {r['sicherung'] or 'Neuaufbau (keine Sicherung)'}; "
                                             f"{r['journal_schritte']} Entscheidung(en) aus dem Journal nachgetragen. Defekte Datei: "
                                             f"{r['defekt_nach'] or '-'}. Index und Befunde bitte neu aufbauen (Archiv indexieren).")
            self.load_bestand()
        except Exception as exc:
            self.error(exc)

    def db_startup(self):
        """Beim Start: Integritaet (kurz), taegliche Sicherung; bei Befund Wiederherstellung anbieten."""
        try:
            st = kdb.startup(self.ROOT)
        except Exception as exc:
            st = {'probleme': [f'{type(exc).__name__}: {exc}'], 'sicherung': None, 'kopiert': False}
        if st['probleme']:
            if messagebox.askyesno('Datenbank fehlerhaft', 'Die lokale Datenbank meldet:\n' + '\n'.join(st['probleme'][:5])
                                   + '\n\nJetzt aus der letzten Sicherung wiederherstellen?'):
                self.db_recover(ask=False)
        return st
