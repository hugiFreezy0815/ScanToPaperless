"""KI-Scan V4.8.0 K15 - Oberflaechenteile: Archiv (A04, A05, A06, A08, B03), Kategorien (A01, A02, A03, A06),
Einstellungsformulare mit deutschen Beschriftungen (B01). Wird von ki_scan_gui.App eingebunden (Mixin).
Alle Aenderungen laufen ueber die gemeinsame Aenderungslogik (ki_scan_archive) bzw. Transaktionen."""
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import ki_scan_archive as arc
import ki_scan_base as base
import ki_scan_categories as cats
import ki_scan_ids as ids
import ki_scan_betrieb as betrieb
import ki_scan_learning as learning
import ki_scan_names as names
import ki_scan_naming as naming
import date_rule
import name_pattern
from rule_dialogs import confirm_rule

# ---------------------------------------------------------------- B01: Einstellungen, verstaendlich beschriftet
# key: (Bereich, Beschriftung, Hilfetext, Einheit, {Wert: Anzeige})
SETTING_META = {
    'modell_strategie': ('ki', 'Modellstrategie', 'Wie die lokalen Sprachmodelle eingesetzt werden.', '',
                         {'9b_dann_27b': '9b zuerst, 27b nur fuer offene Punkte', 'nur_27b': 'Nur 27b (langsam)'}),
    'prompt_aufbau': ('ki', 'Anfrageaufbau', 'Wiederverwendung gleichbleibender Anfrageteile beschleunigt die KI.', '',
                      {'cache': 'Mit Wiederverwendung (empfohlen)', 'v473': 'Wie V4.7.3'}),
    'feld_eskalation': ('ki', 'Nur offene Felder an 27b', 'Das grosse Modell prueft nur Felder, die offen geblieben sind.', '',
                        {True: 'Ja', False: 'Nein, ganzes Dokument'}),
    'erste_seite_zuerst': ('ki', 'Erste Seite zuerst', 'Zuerst nur Seite 1 analysieren, weitere Seiten bei Bedarf.', '',
                           {True: 'Ja', False: 'Nein'}),
    'datum_27b_versuche': ('ki', 'Datumsversuche mit 27b', 'Begrenzt die Versuche des grossen Modells beim Datum.', '',
                           {1: 'Einer', 'unbegrenzt': 'Unbegrenzt'}),
    'ki_frist_s': ('ki', 'Frist je KI-Anfrage', 'Danach gilt die lokale KI als haengend; der Stapel bleibt offen.', 'Sekunden', None),
    'ki_wiederholungen': ('ki', 'Wiederholungen bei Stoerung', 'Erneute Versuche, bevor angehalten wird.', 'Anzahl', None),
    'ollama_ordner': ('system', 'Ollama-Ordner', 'Leer = Standardordner der portablen Installation.', 'Pfad', None),
    'cpu_threads': ('parallel', 'CPU-Threads', 'auto = alle verfuegbaren Kerne.', 'Anzahl', None),
    'ocr_parallel': ('parallel', 'OCR parallel', 'Gleichzeitig erkannte Seiten.', 'Seiten', None),
    'ocr_strategie': ('ocr', 'OCR-Strategie', 'Neue Texterkennung fuer jede Seite oder nur bei schlechter Qualitaet.', '',
                      {'immer_neu': 'Immer neu erkennen', 'nur_bei_schlechter_qualitaet': 'Nur bei schlechter Qualitaet'}),
    'ocr_sprachen': ('ocr', 'OCR-Sprachen', 'Gezielte deutsche Erkennung oder alle installierten Sprachen.', '',
                     {'deu_gezielt': 'Deutsch gezielt', 'alle': 'Alle installierten'}),
    'ocr_modelle': ('ocr', 'OCR-Modelle', 'BEST ist genauer und langsamer als FAST.', '', {'fast': 'FAST', 'best': 'BEST'}),
    'leere_seiten_entfernen': ('scan', 'Leere Seiten entfernen', 'Nur mit ausdruecklicher Freigabe wirksam.', '',
                               {True: 'Ja', False: 'Nein'}),
    'abgleich_aktiv': ('system', 'Explorer-Abgleich', 'Aenderungen im Archivordner bei offener Oberflaeche erkennen.', '',
                       {True: 'Ein', False: 'Aus'}),
    'abgleich_intervall': ('system', 'Abgleich alle', 'Pruefabstand bei offener Oberflaeche.', 'Sekunden', None),
    # Dateinamen (Reiter Dateinamen)
    'dateiname_ziellaenge': ('dateinamen', 'Ziellaenge Dateiname', 'Ganzer Name inklusive .pdf.', 'Zeichen', None),
    'dateiname_obergrenze': ('dateinamen', 'Obergrenze Dateiname', 'Darueber entfallen Betreffwoerter nach Regel.', 'Zeichen', None),
    'rechtsform_entfernen': ('dateinamen', 'Rechtsform weglassen', 'AG, GmbH, SA ... am Ende des Ausstellers.', '',
                             {True: 'Ja', False: 'Nein'}),
    'fahrzeug_im_dateinamen': ('dateinamen', 'Fahrzeug im Dateinamen', 'Variante bleibt immer im XMP.', '',
                               {'basismodell': 'Basismodell (z.B. Marke-Modell)', 'vollstaendig': 'Vollstaendige Bezeichnung'}),
    'abkuerzungen': ('dateinamen', 'Abkuerzungen verwenden', 'Abkuerzungsregister fuer Betreffwoerter.', '',
                     {True: 'Ja', False: 'Nein'}),
    # Kategorien (Reiter Kategorien)
    'kategorie_wiederverwenden': ('kategorien', 'Lernen verwenden', 'Bestaetigte Regeln und Hinweise vor der KI pruefen.', '',
                                  {True: 'Ja', False: 'Nein'}),
    'regeln_direkt': ('kategorien', 'Freigegebene Regeln direkt anwenden',
                      'Aus = Schattenbetrieb: Regel wird vom 9b gegengeprueft, Entscheidung nur protokolliert.', '',
                      {False: 'Aus (Schattenbetrieb)', True: 'Ein (ohne Kategorie-KI bei klarer Regel)'}),
    'unterkategorien_automatisch': ('kategorien', 'Unterkategorien automatisch anlegen',
                                    'Nur bei eindeutigem, konfliktfreiem Vorschlag in freigegebenen Hauptkategorien.', '',
                                    {False: 'Nein (einmal bestaetigen)', True: 'Ja'}),
    'ki_kandidaten_max': ('kategorien', 'KI-Kandidaten hoechstens', 'Ab dieser Kataloggroesse lokale Vorauswahl mit Rueckfall.',
                          'Kategorien', None),
    'fahrzeugvarianten': ('autos', 'Neue Fahrzeugvarianten', 'Variante eines bekannten Fahrzeugs.', '',
                          {'pruefen': 'Einmal bestaetigen', 'automatisch': 'Automatisch uebernehmen'}),
}
HIDDEN = {'betreff_ziellaenge', 'freigegebene_hauptkategorien'}   # wirkungslose Altoption; Liste eigener Dialog
AREA_LABELS = {'system': 'System', 'ki': 'Lokale KI', 'ocr': 'Texterkennung (OCR)', 'parallel': 'Parallelitaet',
               'scan': 'Scanverarbeitung'}
JOURNAL_HELP = {'ruecknahme_unvollstaendig': 'Betroffene Datei unter "Details" pruefen (geoeffnet? gesperrt?), dann "Rueckstellung wiederholen".',
                'fehlgeschlagen_rueckstellung_unvollstaendig': 'Datei schliessen bzw. Sperre aufheben, dann "Rueckstellung wiederholen". '
                                                                'Sicherung liegt unter Programm\\Korrektur-Sicherungen.',
                'abgebrochen_rueckstellung_unvollstaendig': '"Rueckstellung wiederholen"; bleibt ein Konflikt, betroffene Datei unter "Details" pruefen.',
                'ruecknahme_laufend': 'Wird beim naechsten Start automatisch zu Ende gefuehrt (oder "Rueckstellung wiederholen").',
                'laufend': 'Wird beim naechsten Start automatisch zurueckgesetzt.'}
REASONS = {'keine_passende_route': 'keine bestehende Kategorie passt', 'synonym_oder_name': 'Name oder Synonym stimmt ueberein',
           'dokumentart_als_ueberschrift_belegt': 'Dokumentart als Ueberschrift belegt', 'hauptkategorie_offen': 'Hauptkategorie offen',
           'name_ungueltig': 'Name als Ordner ungueltig', 'automatisch_angelegt': 'automatisch angelegt (ruecknehmbar unter Korrekturen)'}


def reasons(p):
    r = p.get('begruendung') or []
    return ', '.join(REASONS.get(x, x) for x in (r if isinstance(r, list) else [r]))


SCOPES = (('dieses', 'Nur dieses Dokument'), ('markierte', 'Markierte'), ('gefiltert', 'Alle gefilterten'),
          ('aussteller', 'Alle Dokumente dieses Ausstellers'))
LEARN = (('keins', 'Nur Auswahl aendern'), (learning.SPECIFIC, 'Regel: Aussteller + Dokumentart'),
         (learning.GENERAL, 'Regel: gesamter Aussteller'))

RULE_KINDS = {learning.SPECIFIC: 'Aussteller + Dokumentart', learning.GENERAL: 'Gesamter Aussteller',
              name_pattern.KIND: 'Namensmuster', date_rule.KIND: 'Datumsregel'}


def confirm_category_rule(config, entries, parent=None):
    """Second confirmation for category rules; entries: (sender, type or '', route)."""
    by_route = {}
    for sender, kind, route in dict.fromkeys(entries):
        by_route.setdefault(route, []).append((sender, kind))
    return all(confirm_rule(scopes, 'Kategorie: ' + cats.label(config, route),
                            'Ordner und Dateiname haengen nicht davon ab. Eine Regel fuer eine einzelne Dokumentart geht vor.',
                            parent) for route, scopes in by_route.items())


def flow(frame):
    """K22 (F31): Schaltflaechenzeile bricht bei schmalem Fenster bzw. grosser Windows-Skalierung um, statt Knoepfe
    abzuschneiden. frame muss sich in der Breite mitstrecken (fill='x' bzw. sticky='we')."""
    widgets, rows, layout_of = list(frame.winfo_children()), [], []
    for w in widgets:
        w.pack_forget()

    def layout(event=None):
        width = frame.winfo_width()
        if width <= 1:
            return
        groups, x = [[]], 0
        for w in widgets:
            need = w.winfo_reqwidth() + 6
            if groups[-1] and x + need > width:
                groups.append([])
                x = 0
            groups[-1].append(w)
            x += need
        shape = [len(g) for g in groups]
        if shape == layout_of:
            return
        layout_of[:] = shape
        for w in widgets:
            w.pack_forget()
        for r in rows:
            r.destroy()
        rows.clear()
        for g in groups:
            row = ttk.Frame(frame)
            row.pack(side='top', anchor='w')
            rows.append(row)
            for w in g:
                w.pack(in_=row, side='left', padx=3, pady=1)
                w.lift()
    # Mindestgroesse, damit das erste <Configure> ausgeloest wird
    frame.configure(height=30)
    frame.bind('<Configure>', layout, add='+')


class K15Mixin:
    # ------------------------------------------------------------ Einstellungsformulare (B01)
    def setting_form(self, parent, area_keys, title=None):
        frame = ttk.LabelFrame(parent, text=title, padding=6) if title else ttk.Frame(parent)
        for row, key in enumerate(area_keys):
            meta = SETTING_META[key]
            _area, label, help_, unit, choices = meta
            ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=1)
            current = self.settings.get(key, base.DEFAULTS[key])
            if choices:
                var = tk.StringVar(value=choices.get(current, str(current)))
                ttk.Combobox(frame, textvariable=var, values=list(choices.values()), state='readonly', width=40).grid(
                    row=row, column=1, sticky='w')
            else:
                var = tk.StringVar(value=str(current))
                ttk.Entry(frame, textvariable=var, width=42).grid(row=row, column=1, sticky='w')
            ttk.Label(frame, text=(unit + ' - ' if unit else '') + help_, foreground='#555').grid(row=row, column=2, sticky='w', padx=6)
            self.setting_vars[key] = var
        return frame

    def setting_values(self):
        out = {}
        for key, var in self.setting_vars.items():
            choices = SETTING_META[key][4]
            raw = var.get()
            if choices:
                out[key] = next((k for k, v in choices.items() if v == raw), self.settings.get(key))
            elif key in base.RANGES:
                out[key] = 'auto' if key == 'cpu_threads' and raw.strip() == 'auto' else int(raw)
            else:
                out[key] = raw
        return out

    # ------------------------------------------------------------ Archiv (A04, A05, A06, A08, B03)
    def build_archive(self):
        f = self.tabs['archiv']
        self.arc_index = None
        self.arc_hits = []
        flt = ttk.Frame(f)
        flt.pack(fill='x')
        self.arc_vars = {k: tk.StringVar() for k in ('text', 'aussteller', 'haupt', 'route', 'dokumentart', 'von', 'bis', 'tag')}
        specs = (('text', 'Suche', 22, None), ('aussteller', 'Aussteller', 22, 'cb'), ('haupt', 'Hauptkategorie', 14, 'cb'),
                 ('route', 'Kategorie', 22, 'cb'), ('dokumentart', 'Dokumentart', 18, 'cb'), ('von', 'Datum von', 10, None),
                 ('bis', 'bis', 10, None), ('tag', 'Schlagwort', 12, None))
        self.arc_boxes = {}
        for col, (key, label, width, kind) in enumerate(specs):
            ttk.Label(flt, text=label).grid(row=0, column=col, sticky='w')
            w = ttk.Combobox(flt, textvariable=self.arc_vars[key], width=width) if kind else \
                ttk.Entry(flt, textvariable=self.arc_vars[key], width=width)
            w.grid(row=1, column=col, sticky='w', padx=2)
            self.arc_boxes[key] = w
        fb = ttk.Frame(flt)
        fb.grid(row=2, column=0, columnspan=len(specs), sticky='w', pady=2)
        ttk.Button(fb, text='Suchen', command=self.arc_search).pack(side='left')
        ttk.Button(fb, text='Filter leeren', command=lambda: ([v.set('') for v in self.arc_vars.values()], self.arc_search())).pack(side='left', padx=4)
        ttk.Button(fb, text='Index neu aufbauen', command=lambda: self.arc_load(rebuild=True)).pack(side='left')
        body = ttk.Panedwindow(f, orient='horizontal')
        body.pack(fill='both', expand=True, pady=4)
        left = ttk.Frame(body)
        body.add(left, weight=3)
        cols = ('datum', 'aussteller', 'dokumentart', 'betreff', 'kategorie', 'datei', 'treffer')
        self.arc_tree = ttk.Treeview(left, columns=cols, show='headings', selectmode='extended', height=9)
        for c, w in zip(cols, (80, 130, 100, 170, 150, 200, 160)):
            self.arc_tree.heading(c, text={'datum': 'Datum', 'aussteller': 'Aussteller', 'dokumentart': 'Dokumentart',
                                           'betreff': 'Betreff', 'kategorie': 'Kategorie', 'datei': 'Ordner/Datei',
                                           'treffer': 'Treffer durch'}[c])
            self.arc_tree.column(c, width=w)
        self.arc_tree.pack(fill='both', expand=True)
        self.arc_tree.bind('<<TreeviewSelect>>', lambda e: self.arc_select())
        self.arc_tree.bind('<Double-Button-1>', lambda e: self.arc_details())
        getattr(self, 'scroll_x_fn', lambda _w: None)(self.arc_tree)
        self.arc_tree.bind('<ButtonPress-1>', self.arc_drag_start, add='+')
        self.arc_tree.bind('<ButtonRelease-1>', self.arc_drag_end, add='+')
        self.arc_count = ttk.Label(left, text='')
        self.arc_count.pack(anchor='w')
        mid = ttk.Frame(body)
        body.add(mid, weight=1)
        ttk.Label(mid, text='Kategorien (Dokumente hierher ziehen)').pack(anchor='w')
        self.arc_cats = ttk.Treeview(mid, show='tree', height=9)
        self.arc_cats.column('#0', width=180)
        self.arc_cats.pack(fill='both', expand=True)
        self.arc_preview = self.PagePreviewClass(body)
        body.add(self.arc_preview, weight=3)
        getattr(self, 'split_panes', lambda *a: None)(body, (0.55, 0.20, 0.25), (500, 200, 250))
        edit = ttk.LabelFrame(f, text='Bearbeiten (ohne KI-Analyse und ohne erneutes Scannen)', padding=6)
        edit.pack(fill='x', side='bottom', before=body)   # Bearbeiten und Abgleich behalten ihren Platz
        self.arc_edit = {k: tk.StringVar() for k in ('absender', 'dokumentart', 'datum', 'betreff', 'kategorie', 'entity',
                                                      'dateiname', 'tags')}
        labels = (('absender', 'Aussteller'), ('dokumentart', 'Dokumentart'), ('datum', 'Datum'), ('betreff', 'Betreff'),
                  ('kategorie', 'Kategorie'), ('entity', 'Unterordner'), ('dateiname', 'Dateiname'), ('tags', 'Schlagwoerter'))
        for i, (k, lab) in enumerate(labels):
            ttk.Label(edit, text=lab).grid(row=i // 4 * 2, column=i % 4, sticky='w')
            if k == 'kategorie':
                self.arc_cat_box = ttk.Combobox(edit, textvariable=self.arc_edit[k], width=32, state='readonly')
                self.arc_cat_box.grid(row=i // 4 * 2 + 1, column=i % 4, sticky='we', padx=2)
            else:
                ttk.Entry(edit, textvariable=self.arc_edit[k], width=34).grid(row=i // 4 * 2 + 1, column=i % 4, sticky='we', padx=2)
        for col in range(4):
            edit.columnconfigure(col, weight=1)
        opt = ttk.Frame(edit)
        opt.grid(row=4, column=0, columnspan=4, sticky='w', pady=(4, 0))
        self.arc_scope = tk.StringVar(value='markierte')
        ttk.Label(opt, text='Bereich:', width=16).pack(side='left')
        for key, lab in SCOPES:
            ttk.Radiobutton(opt, text=lab, value=key, variable=self.arc_scope).pack(side='left', padx=3)
        opt2 = ttk.Frame(edit)
        opt2.grid(row=5, column=0, columnspan=4, sticky='w', pady=(0, 4))
        self.arc_learn = tk.StringVar(value='keins')
        ttk.Label(opt2, text='Kuenftige Scans:', width=16).pack(side='left')
        for key, lab in LEARN:
            ttk.Radiobutton(opt2, text=lab, value=key, variable=self.arc_learn).pack(side='left', padx=3)
        btn = ttk.Frame(edit)
        btn.grid(row=6, column=0, columnspan=4, sticky='we')
        for text, cmd in (('Vorschau und Ausfuehren ...', lambda: self.arc_correct()),
                          ('Getrennt je Dokumentart ...', lambda: self.arc_correct(per_type=True)),
                          ('Aussteller rueckwirkend aendern ...', self.arc_retro_sender),
                          ('Nachtraegliche OCR ...', self.arc_reocr), ('XMP an Ordner anpassen ...', self.arc_align),
                          ('Dokument-IDs ergaenzen ...', self.arc_ids),
                          ('Fehlende Dateien ...', self.arc_restore),
                          ('Dokument oeffnen', self.arc_open), ('Details ...', self.arc_details)):
            ttk.Button(btn, text=text, command=cmd).pack(side='left', padx=3)
        flow(btn)
        sync = ttk.LabelFrame(f, text='Explorer-Abgleich (Aenderungen im Archivordner ausserhalb von KI-Scan)', padding=6)
        sync.pack(fill='x', pady=4, side='bottom', before=edit)
        self.sync_tree = ttk.Treeview(sync, columns=('art', 'pfad', 'zeit'), show='headings', height=3)
        for c, w in (('art', 200), ('pfad', 640), ('zeit', 150)):
            self.sync_tree.heading(c, text={'art': 'Befund', 'pfad': 'Datei', 'zeit': 'Zeit'}[c])
            self.sync_tree.column(c, width=w)
        sb = ttk.Frame(sync)
        sb.pack(side='right', padx=6)       # zuerst: in einem schmalen Fenster wird nur die Liste schmaler
        self.sync_tree.pack(side='left', fill='x', expand=True)
        self.sync_label = ttk.Label(sb, text='')
        self.sync_label.pack()
        ttk.Button(sb, text='Jetzt abgleichen', command=lambda: self.start_reconcile(force=True)).pack(fill='x')
        ttk.Button(sb, text='XMP nachfuehren ...', command=lambda: self.sync_resolve('nachfuehren')).pack(fill='x')
        ttk.Button(sb, text='Ignorieren', command=lambda: self.sync_resolve('ignorieren')).pack(fill='x')
        self.sync_history = tk.BooleanVar(value=False)
        ttk.Checkbutton(sb, text='Historie', variable=self.sync_history, command=self.load_sync).pack(anchor='w')
        self.reconcile_running = False
        self.reconcile_result = None

    def arc_registry(self):
        try:
            return names.Registry.load(self.PROGRAM / base.NAMES_FILE)
        except Exception:
            return None

    def arc_load(self, rebuild=False):
        try:
            idx = arc.ArchiveIndex(self.ROOT, with_text=False)
            idx.refresh(full=rebuild)
            self.arc_index = idx
            reg = self.arc_registry()
            senders = sorted({arc.canonical_sender(reg, (e.get('xmp') or {}).get('provider', '')) for e in idx.entries.values()} - {''})
            self.arc_boxes['aussteller'].configure(values=[''] + senders)
            self.arc_boxes['haupt'].configure(values=[''] + cats.main_categories(self.config_data))
            routes = [(cats.label(self.config_data, k), k) for k in self.config_data['routes']]
            self.arc_route_map = dict(routes)
            self.arc_boxes['route'].configure(values=[''] + [lab for lab, _k in routes])
            self.arc_cat_box.configure(values=[''] + [cats.label(self.config_data, k) for k in cats.active_routes(self.config_data)])
            self.arc_boxes['dokumentart'].configure(values=[''] + sorted({(e.get('xmp') or {}).get('documentType', '')
                                                                         for e in idx.entries.values()} - {''}))
            self.arc_fill_categories()
            self.arc_search()
            self.load_sync()
        except Exception as exc:
            self.error(exc)

    def arc_fill_categories(self):
        t = self.arc_cats
        t.delete(*t.get_children())
        for main in cats.main_categories(self.config_data):
            node = t.insert('', 'end', iid='haupt:' + main, text=main, open=False)
            for rid in cats.active_routes(self.config_data):
                m = self.config_data['_meta'][rid]
                if m['haupt'] == main:
                    t.insert(node, 'end', iid='route:' + rid, text=m['name'])

    def arc_search(self):
        if self.arc_index is None:
            return self.arc_load()
        v = {k: x.get().strip() for k, x in self.arc_vars.items()}
        self.arc_hits = arc.search_db(self.ROOT, self.config_data, self.arc_registry(), text=v['text'],
                                   aussteller=v['aussteller'], haupt=v['haupt'], route=self.arc_route_map.get(v['route'], ''),
                                   dokumentart=v['dokumentart'], von=v['von'], bis=v['bis'], tag=v['tag'])
        t = self.arc_tree
        keep = list(t.selection())
        t.delete(*t.get_children())
        for e in self.arc_hits:
            x = e.get('xmp') or {}
            t.insert('', 'end', iid=e['rel'], values=((x.get('documentdate') or naming.name_date(Path(e['rel']).name)), x.get('provider', ''),
                                                      x.get('documentType', ''), x.get('subjectFull') or x.get('subject', ''),
                                                      cats.label(self.config_data, x.get('archiveRoute', '')) if x.get('archiveRoute') else '',
                                                      e['rel'], arc.hit_reason(e, self.arc_registry(), v['text'], v['aussteller'])))
        self.arc_count.configure(text=f'{len(self.arc_hits)} Dokument(e)')
        keep = [i for i in keep if t.exists(i)]
        t.selection_set(keep)
        self.arc_select()

    def arc_details(self):
        sel = self.arc_selected()
        self.show_document_details(arc.fertig(self.ROOT) / sel[0] if sel else None)

    def arc_selected(self):
        return list(self.arc_tree.selection())

    def arc_select(self):
        sel = self.arc_selected()
        if not sel:                                  # K22 (F26): ohne Auswahl keine alten Werte stehen lassen
            for var in self.arc_edit.values():
                var.set('')
            self.arc_loaded = None
            self.arc_preview.show(None)
            return
        e = self.arc_index.entries.get(sel[0]) or {}
        x = e.get('xmp') or {}
        values = (('absender', x.get('provider', '')), ('dokumentart', x.get('documentType', '')),
                  ('datum', arc.full_date(x.get('documentdate'))), ('betreff', x.get('subjectFull') or x.get('subject', '')),
                  ('kategorie', cats.label(self.config_data, x.get('archiveRoute', '')) if x.get('archiveRoute') else ''),
                  ('entity', x.get('entity', '')), ('dateiname', Path(sel[0]).stem), ('tags', x.get('tags', '')))
        if getattr(self, 'arc_loaded', None) != (sel[0], values):    # gleicher Stand: ungespeicherte Eingaben behalten
            for k, v in values:
                self.arc_edit[k].set(v)
            self.arc_loaded = (sel[0], values)
        try:
            self.arc_preview.show(arc.fertig(self.ROOT) / sel[0])
        except Exception:
            self.arc_preview.show(None)

    def arc_scope_rels(self):
        scope = self.arc_scope.get()
        sel = self.arc_selected()
        if scope == 'dieses':
            return sel[:1]
        if scope == 'markierte':
            return sel
        if scope == 'gefiltert':
            return [e['rel'] for e in self.arc_hits]
        if not sel:
            return []
        reg = self.arc_registry()
        who = arc.canonical_sender(reg, (self.arc_index.entries[sel[0]].get('xmp') or {}).get('provider', ''))
        return [e['rel'] for e in arc.search(self.arc_index.entries, self.config_data, reg, aussteller=who)]

    def arc_changes(self, rels):
        """Nur Felder, die gegenueber dem ersten markierten Dokument geaendert wurden (fuer Sammelkorrekturen)."""
        first = (self.arc_index.entries.get(self.arc_selected()[0]) or {}).get('xmp') or {} if self.arc_selected() else {}
        current = {'absender': first.get('provider', ''), 'dokumentart': first.get('documentType', ''),
                   'datum': arc.full_date(first.get('documentdate')), 'betreff': first.get('subjectFull') or first.get('subject', ''),
                   'kategorie': cats.label(self.config_data, first.get('archiveRoute', '')) if first.get('archiveRoute') else '',
                   'entity': first.get('entity', ''), 'dateiname': Path(self.arc_selected()[0]).stem if self.arc_selected() else '',
                   'tags': first.get('tags', '')}
        out = {}
        for k, var in self.arc_edit.items():
            if var.get().strip() != current.get(k, '').strip():
                if k == 'kategorie':
                    rid = self.arc_route_map.get(var.get().strip())
                    if rid:
                        out['route'] = rid
                elif k == 'dateiname' and len(rels) > 1:
                    continue   # Dateiname nur einzeln
                else:
                    out[k] = var.get().strip()
        return out

    def arc_correct(self, per_type=False, changes=None, rels=None, title='Sammelkorrektur'):
        try:
            rels = rels if rels is not None else self.arc_scope_rels()
            if not rels:
                return messagebox.showinfo('Archiv', 'Keine Dokumente ausgewaehlt.')
            changes = changes if changes is not None else self.arc_changes(rels)
            mapping = None
            types = sorted({(self.arc_index.entries.get(r, {}).get('xmp') or {}).get('documentType', '') for r in rels})
            if self.arc_scope.get() == 'aussteller' and len(types) > 1 and 'route' in changes and not per_type:
                messagebox.showinfo('Archiv', 'Mehrere Dokumentarten dieses Ausstellers: bitte "Getrennt je Dokumentart" '
                                    'verwenden. Keine pauschale Aenderung aller Arten.')
                return
            if per_type:
                mapping = self.arc_type_dialog(types)
                if mapping is None:
                    return
            settings = self.settings
            items = arc.plan(self.ROOT, rels, changes, self.config_data, settings, per_type=mapping)
            self.arc_preview_dialog(items, title)
        except Exception as exc:
            self.error(exc)

    def arc_type_dialog(self, types):
        win = tk.Toplevel(self)
        win.title('Zielzuordnung je Dokumentart')
        labels = [''] + [cats.label(self.config_data, k) for k in cats.active_routes(self.config_data)]
        vars_ = {}
        for i, t in enumerate(types):
            ttk.Label(win, text=t or '(ohne)').grid(row=i, column=0, sticky='w', padx=6, pady=2)
            v = tk.StringVar(value='')
            ttk.Combobox(win, textvariable=v, values=labels, state='readonly', width=48).grid(row=i, column=1, padx=6)
            vars_[t] = v
        ttk.Label(win, text='Leer = Dokumentart unveraendert lassen').grid(row=len(types), column=0, columnspan=2, sticky='w', padx=6)
        result = {}

        def ok():
            for t, v in vars_.items():
                rid = self.arc_route_map.get(v.get())
                if rid:
                    result[t] = {'route': rid}
            win.destroy()
        ttk.Button(win, text='Weiter zur Vorschau', command=ok).grid(row=len(types) + 1, column=1, sticky='e', pady=6)
        win.transient(self)
        win.grab_set()
        self.wait_window(win)
        return result or None

    def arc_preview_dialog(self, items, title):
        s = arc.summary(items)
        win = tk.Toplevel(self)
        win.title(f'{title}: Vorschau')
        cols = ('alt', 'neu', 'felder', 'hinweis')
        tree = ttk.Treeview(win, columns=cols, show='headings', height=14)
        for c, w in zip(cols, (380, 380, 200, 220)):
            tree.heading(c, text={'alt': 'Bisher (Ordner/Datei)', 'neu': 'Neu (Ordner/Datei)', 'felder': 'Geaenderte Felder',
                                  'hinweis': 'Konflikte / ausgeschlossen'}[c])
            tree.column(c, width=w)
        for it in items:
            neu = (it.get('ziel_rel', '') + '/' + it.get('ziel_name_vorschau', '')) if not it['ausgeschlossen'] else '-'
            hint = ': '.join(filter(None, (it['ausgeschlossen'], it.get('grund')))) or \
                ('unveraendert' if it['unveraendert'] else ', '.join(it['konflikte']))
            tree.insert('', 'end', values=(it['rel'], neu, ', '.join(arc.FIELD_LABELS.get(f, f) for f in it['felder']), hint))
        tree.pack(fill='both', expand=True)
        learn = dict(LEARN)[self.arc_learn.get()]
        ttk.Label(win, text=(f"{s['aenderungen']} von {s['gesamt']} Dokument(en) werden geaendert ({s['verschoben']} verschoben), "
                             f"{s['unveraendert']} unveraendert, {s['ausgeschlossen']} ausgeschlossen, {s['konflikte']} mit Konflikt "
                             f"(Kollision erhaelt eine Nummer). Kuenftige Scans: {learn}. Rueckgaengig im Reiter Korrekturen.")).pack(anchor='w', padx=6)
        bar = ttk.Frame(win)
        bar.pack(fill='x', pady=6)

        def run():
            if not messagebox.askyesno('Bestaetigen', f"{s['aenderungen']} Dokument(e) aendern?", parent=win):
                return
            entries = learning.rule_entries(items, self.arc_learn.get())
            if not confirm_category_rule(self.config_data, entries, win):
                return
            try:
                res, corr = arc.apply(self.ROOT, items, 'sammelkorrektur' if s['aenderungen'] > 1 else 'archivkorrektur',
                                      f"{title}: {s['aenderungen']} Dokument(e)", learn=self.arc_learn_callback())
                win.destroy()
                messagebox.showinfo('Archiv', f'{len(res)} Dokument(e) geaendert. Korrektur {corr}.' if corr else 'Keine Aenderung noetig.')
                self.arc_index.update([r['rel_alt'] for r in res], [r['pfad'] for r in res if r['pfad']])
                self.arc_search()
            except Exception as exc:
                self.error(exc)
        ttk.Button(bar, text=f"Ausfuehren ({s['aenderungen']} Dokumente)", command=run,
                   state='normal' if s['aenderungen'] else 'disabled').pack(side='right', padx=6)
        ttk.Button(bar, text='Abbrechen', command=win.destroy).pack(side='right')
        self.last_preview = (win, items)
        return win

    def arc_learn_callback(self):
        return learning.correction_learner(self.ROOT, self.arc_learn.get())

    def arc_retro_sender(self):
        """A05: Registeraenderung, Kurzname und rueckwirkende Aenderung getrennt - hier nur die rueckwirkende Korrektur
        des Ausstellers in bestehenden PDFs (Register und Kurznamen in den jeweiligen Reitern)."""
        sel = self.arc_selected()
        if not sel:
            return
        old = (self.arc_index.entries[sel[0]].get('xmp') or {}).get('provider', '')
        new = simpledialog.askstring('Aussteller rueckwirkend aendern',
                                     f'Neuer Aussteller fuer alle Dokumente von "{old}" (nur PDFs; Register bleibt):', parent=self)
        if new and new.strip() != old:
            reg = self.arc_registry()
            rels = [e['rel'] for e in arc.search(self.arc_index.entries, self.config_data, reg, aussteller=old)]
            self.arc_correct(changes={'absender': new.strip()}, rels=rels, title='Aussteller rueckwirkend')

    def arc_open(self):
        sel = self.arc_selected()
        if sel:
            self.open_path(arc.fertig(self.ROOT) / sel[0])

    def arc_reocr(self):
        """K22-01: Die Oberflaeche erhaelt nur eine Vorschau-ID; sie loescht nie eine Datei."""
        sel = self.arc_selected()
        if len(sel) != 1:
            return messagebox.showinfo('Nachtraegliche OCR', 'Genau ein Dokument markieren.')
        try:
            pv = arc.reocr_preview(self.ROOT, sel[0], self.settings)
        except Exception as exc:
            return self.error(exc)
        try:
            if self.reocr_dialog(pv) and pv['uebernehmbar']:
                corr = arc.reocr_apply(self.ROOT, pv['id'])
                if corr:
                    offen = arc.index_pending(self.ROOT)
                    messagebox.showinfo('Nachtraegliche OCR', f'Uebernommen (Korrektur {corr}).'
                                        + ('\nIndexabgleich ausstehend; er wird automatisch wiederholt.' if pv['rel'] in offen else ''))
        except Exception as exc:
            self.error(exc)
        finally:
            arc.reocr_discard(self.ROOT, pv['id'])

    def reocr_dialog(self, pv, on_open=None):
        """Seitenweises Ergebnis. True nur nach ausdruecklichem Klick auf 'Uebernehmen'; Fenster-X und Escape = False."""
        win = tk.Toplevel(self)
        win.title('Nachtraegliche OCR - ' + pv['rel'])
        win.geometry('1000x420')
        result = {'ok': False}

        def close(ok=False):
            result['ok'] = bool(ok and pv['uebernehmbar'])
            win.destroy()

        head = (f"{len(pv['geaendert'])} Seite(n) mit geprueftem neuem Text." if pv['uebernehmbar']
                else 'Keine Seite kann uebernommen werden. Das Dokument bleibt unveraendert.')
        if pv['modelle_fehlen']:
            head += '  OCR-Modelle unvollstaendig: ' + ', '.join(pv['modelle_fehlen'])
        ttk.Label(win, text=head, wraplength=960, padding=8).pack(anchor='w')
        buttons = ttk.Frame(win, padding=8)
        buttons.pack(side='bottom', fill='x')
        frame = ttk.Frame(win)
        frame.pack(fill='both', expand=True, padx=8)
        cols = (('seite', 'Seite', 50), ('vorher', 'Woerter im PDF', 100), ('erkannt', 'erkannt', 70),
                ('nachher', 'nach Uebernahme', 110), ('quelle', 'Quelle', 80), ('status', 'Status', 100), ('stufe', 'Stufe', 80),
                ('grund', 'Grund', 520))
        tree = ttk.Treeview(frame, columns=[c for c, _t, _w in cols], show='headings')
        for c, t, w in cols:
            tree.heading(c, text=t)
            tree.column(c, width=w, stretch=(c == 'grund'), anchor='w')
        for row in pv['seiten']:
            tree.insert('', 'end', values=[row[c] for c, _t, _w in cols])
        sx = ttk.Scrollbar(frame, orient='horizontal', command=tree.xview)
        sy = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        tree.configure(xscrollcommand=sx.set, yscrollcommand=sy.set)
        sy.pack(side='right', fill='y')
        sx.pack(side='bottom', fill='x')
        tree.pack(fill='both', expand=True)
        close_btn = ttk.Button(buttons, text='Schliessen', command=close)
        close_btn.pack(side='right')
        if pv['uebernehmbar']:
            ttk.Button(buttons, text='Uebernehmen (rueckgaengig moeglich)', command=lambda: close(True)).pack(side='right', padx=8)
        win.protocol('WM_DELETE_WINDOW', close)
        win.bind('<Escape>', lambda _e: close())
        win.transient(self)
        close_btn.focus_set()
        try:
            win.grab_set()
        except tk.TclError:
            pass
        if on_open:
            win.after(50, lambda: on_open(win))
        self.wait_window(win)
        return result['ok']

    # Drag-and-drop innerhalb von KI-Scan: Dokumentliste -> Kategorie
    def arc_drag_start(self, event):
        self._drag = self.arc_tree.identify_row(event.y)

    def arc_drag_end(self, event):
        src = getattr(self, '_drag', None)
        self._drag = None
        if not src:
            return
        x = self.arc_tree.winfo_pointerx() - self.arc_cats.winfo_rootx()
        y = self.arc_tree.winfo_pointery() - self.arc_cats.winfo_rooty()
        if not (0 <= x <= self.arc_cats.winfo_width() and 0 <= y <= self.arc_cats.winfo_height()):
            return
        self.arc_drop(self.arc_cats.identify_row(y))

    def arc_drop(self, node):
        if not node or not node.startswith('route:'):
            return
        rels = self.arc_selected()
        if rels:
            self.arc_correct(changes={'route': node[6:]}, rels=rels, title='Verschieben')

    # ------------------------------------------------------------ Explorer-Abgleich (A08)
    def start_reconcile(self, force=False):
        if self.reconcile_running or (not force and not self.settings.get('abgleich_aktiv', True)):
            self.schedule_reconcile()
            return
        self.reconcile_running = True
        root, cfg = self.ROOT, self.config_data

        def work():
            try:
                offen = arc.index_retry(root)
                self.reconcile_result = dict(arc.reconcile(root, cfg), index_offen=len(offen))
            except Exception as exc:
                self.reconcile_result = {'fehler': type(exc).__name__}
            finally:
                self.reconcile_running = False
        threading.Thread(target=work, daemon=True).start()
        self.after(500, self.finish_reconcile)

    def finish_reconcile(self):
        if self.reconcile_running:
            self.after(500, self.finish_reconcile)
            return
        r = self.reconcile_result or {}
        if 'fehler' in r:
            self.sync_label.configure(text='Abgleich nicht moeglich: ' + r['fehler'])
        else:
            self.sync_label.configure(text=('Erste Bestandsaufnahme: nur Abweichungen gemeldet' if r.get('erstlauf') else
                                            f"Nachgefuehrt: {len(r.get('nachgefuehrt', []))}, zur Pruefung: "
                                            f"{len(r.get('zur_pruefung', []))}, wartend: {len(r.get('wartend', []))}")
                                      + (f"   |   Indexabgleich ausstehend: {r['index_offen']}" if r.get('index_offen') else ''))
        self.load_sync()
        self.schedule_reconcile()

    def schedule_reconcile(self):
        if getattr(self, '_reconcile_job', None):
            try:
                self.after_cancel(self._reconcile_job)
            except Exception:
                pass
        self._reconcile_job = self.after(int(self.settings.get('abgleich_intervall', 60)) * 1000, self.start_reconcile)

    def load_sync(self):
        t = self.sync_tree
        t.delete(*t.get_children())
        history = getattr(self, 'sync_history', None)
        history = bool(history and history.get())
        for key, e in sorted(arc.load_queue(self.ROOT).items(), key=lambda kv: kv[1].get('zeit', ''), reverse=True):
            if e.get('status') == 'offen' or history:
                label = ARC_LABELS.get(e['art'], e['art'])
                if e.get('status') != 'offen':          # K23 (F08): erledigte Meldungen als Historie kennzeichnen
                    label = f"{e.get('status', '')}: {label}"
                t.insert('', 'end', iid=key, values=(label, e['pfad'], e.get('zeit', '')[:19]))

    def sync_resolve(self, action):
        """K22-05: alle markierten Eintraege; vor dem Nachfuehren Vorschau, erledigt nur bei nachgewiesenem Erfolg."""
        offen = {k for k, e in arc.load_queue(self.ROOT).items() if e.get('status') == 'offen'}
        keys = [k for k in self.sync_tree.selection() if k in offen]     # Historie wird nie erneut bearbeitet
        if not keys:
            return
        try:
            if action != 'nachfuehren':
                arc.resolve_many(self.ROOT, keys, action)
            else:
                queue = arc.load_queue(self.ROOT)
                rels = list(dict.fromkeys(queue[k]['pfad'] for k in keys if k in queue))
                items = arc.align_plan(self.ROOT, rels)
                if not self.align_dialog(items):
                    return
                arc.resolve_many(self.ROOT, keys, action, items)
            self.load_sync()
        except Exception as exc:
            self.error(exc)

    def arc_align(self):
        sel = list(self.arc_selected())
        if not sel:
            return messagebox.showinfo('XMP anpassen', 'Dokumente markieren.')
        try:
            items = arc.align_plan(self.ROOT, sel)
            if self.align_dialog(items):
                _res, corr = arc.align_apply(self.ROOT, items)
                if corr:
                    messagebox.showinfo('XMP anpassen', f'Angepasst und geprueft (Korrektur {corr}).')
                self.arc_load()
        except Exception as exc:
            self.error(exc)

    def arc_restore(self):
        """K22 (W22): extern fehlende Archivdateien anzeigen; Wiederherstellung je Datei nach Zielvorschau."""
        try:
            a = betrieb.bestandsabweichungen(self.ROOT)
        except Exception as exc:
            return self.error(exc)
        if not a['fehlt']:
            extra = f"\n{len(a['verschoben'])} Datei(en) wurden verschoben (Explorer-Abgleich)." if a['verschoben'] else ''
            return messagebox.showinfo('Fehlende Dateien', 'Keine Archivdatei fehlt.' + extra)
        dlg = tk.Toplevel(self)
        dlg.title('Fehlende Dateien')
        dlg.geometry('900x360')
        dlg.transient(self)
        tree = ttk.Treeview(dlg, columns=('datei', 'sicherung'), show='headings', selectmode='browse')
        tree.heading('datei', text='Fehlende Datei')
        tree.heading('sicherung', text='Passende Sicherung')
        tree.column('datei', width=600)
        tree.column('sicherung', width=260)
        rels, zusatz = {}, []

        def fill():
            tree.delete(*tree.get_children())
            rels.clear()
            for e in betrieb.bestandsabweichungen(self.ROOT)['fehlt']:
                found = betrieb.quellen(self.ROOT, e['sha'], e['groesse'], zusatz[-1] if zusatz else None)
                iid = tree.insert('', 'end', values=(e['rel'], 'ja (identischer Inhalt)' if found else 'nein - manuell klaeren'))
                rels[iid] = e['rel']

        def choose():
            folder = filedialog.askdirectory(parent=dlg, title='Eigene Sicherung waehlen')
            if folder:
                zusatz.append(folder)
                fill()
        tree.pack(fill='both', expand=True, padx=8, pady=8)
        fill()

        def restore():
            sel = tree.selection()
            if not sel:
                return
            try:
                pv = betrieb.wiederherstellen_vorschau(self.ROOT, rels[sel[0]], zusatz[-1] if zusatz else None)
                quelle = pv['quelle']
                if messagebox.askyesno('Wiederherstellen', f"Ziel: {pv['ziel']}\nAus Sicherung: {quelle}\n"
                                                           f"SHA-256 identisch: {pv['sha'][:16]}...\n\nJetzt wiederherstellen?",
                                       parent=dlg):
                    betrieb.wiederherstellen(self.ROOT, pv)
                    tree.delete(sel[0])
                    self.arc_load()
            except Exception as exc:
                messagebox.showerror('Wiederherstellen', str(exc), parent=dlg)
        bar = ttk.Frame(dlg)
        bar.pack(fill='x', padx=8, pady=(0, 8))
        ttk.Button(bar, text='Ausgewaehlte wiederherstellen ...', command=restore).pack(side='left')
        ttk.Button(bar, text='Sicherungsordner waehlen ...', command=choose).pack(side='left', padx=6)
        ttk.Button(bar, text='Schliessen', command=dlg.destroy).pack(side='right')
        return dlg

    def arc_ids(self):
        """K22-06: Inventar anzeigen, erst nach Bestaetigung IDs ergaenzen (ganzer Archivbestand)."""
        try:
            inv = ids.inventory(self.ROOT)
            items = ids.plan(self.ROOT, inv)
            zeilen = [f"{n:5d}  {ids.GRUPPEN[g]}" for g, n in inv['anzahl'].items()]
            zeilen.append(f"{inv['gesamt']:5d}  Dokumente gesamt")
            probleme = [f"{r['rel']}: {ids.GRUND.get(r['grund'], r['grund'] or ids.GRUPPEN[r['gruppe']])}"
                        for r in inv['dokumente'] if r['gruppe'] in ('doppelt', 'ausgenommen')]
            text = '\n'.join(zeilen) + ('\n\n' + '\n'.join(probleme[:15]) + (' ...' if len(probleme) > 15 else '') if probleme else '')
            if not items:
                return messagebox.showinfo('Dokument-IDs', text + '\n\nKeine ID zu ergaenzen.')
            if not messagebox.askyesno('Dokument-IDs ergaenzen', text + f'\n\n{len(items)} Dokument(en) jetzt eine ID geben? '
                                       'Seiten, Namen und Ordner bleiben; eine Korrektur, ruecknehmbar.'):
                return
            n, corr = ids.apply(self.ROOT, items)
            messagebox.showinfo('Dokument-IDs', f'{n} ID(s) ergaenzt (Korrektur {corr}).')
            self.arc_load()
        except Exception as exc:
            self.error(exc)

    def align_dialog(self, items):
        """Vorschau je Dokument; True nur nach ausdruecklicher Bestaetigung und wenn etwas zu schreiben ist."""
        lines = []
        n = 0
        for it in items:
            if it['ausgeschlossen']:
                lines.append(f"NICHT  {it['rel']}: {arc.ALIGN_GRUND.get(it['ausgeschlossen'], it['ausgeschlossen'])}")
            elif it['unveraendert']:
                lines.append(f"passt  {it['rel']}")
            else:
                n += 1
                x = it['xmp']
                lines.append(f"aendern {it['rel']}\n        " + ', '.join(f'{k} = {v}' for k, v in sorted(x.items())))
        if not n:
            messagebox.showinfo('XMP anpassen', 'Nichts zu schreiben.\n\n' + '\n'.join(lines[:25]))
            return any(it['unveraendert'] and not it['ausgeschlossen'] for it in items)
        win = tk.Toplevel(self)
        win.title('XMP an den Ordner anpassen')
        win.geometry('900x420')
        result = {'ok': False}
        ttk.Label(win, padding=8, wraplength=870,
                  text=f'{n} Datei(en) werden angepasst, {sum(bool(i["ausgeschlossen"]) for i in items)} nicht. Ordner, '
                       'Dateiname, Aussteller und Seiten bleiben unveraendert; eine Korrektur, ruecknehmbar.').pack(anchor='w')
        bar = ttk.Frame(win, padding=8)
        bar.pack(side='bottom', fill='x')
        text = tk.Text(win, wrap='none')
        text.insert('1.0', '\n'.join(lines))
        text.configure(state='disabled')
        text.pack(fill='both', expand=True, padx=8)

        def close(ok=False):
            result['ok'] = ok
            win.destroy()
        ttk.Button(bar, text='Abbrechen', command=close).pack(side='right')
        ttk.Button(bar, text='Anpassen', command=lambda: close(True)).pack(side='right', padx=8)
        win.protocol('WM_DELETE_WINDOW', close)
        win.bind('<Escape>', lambda _e: close())
        win.transient(self)
        try:
            win.grab_set()
        except tk.TclError:
            pass
        self.wait_window(win)
        return result['ok']

    # ------------------------------------------------------------ Kategorien (A01, A02, A03, A06)
    def build_categories(self):
        f = self.tabs['kategorien']
        forms = ttk.Frame(f)
        forms.pack(side='bottom', fill='x', pady=4)     # zuerst: in einem kleinen Fenster werden nur die Listen kuerzer
        top = ttk.Panedwindow(f, orient='horizontal')
        top.pack(fill='both', expand=True)
        left = ttk.Frame(top)
        top.add(left, weight=2)
        self.cat_tree = ttk.Treeview(left, columns=('ordner', 'status', 'quelle', 'id'), show='tree headings', height=12)
        self.cat_tree.heading('#0', text='Kategorie')
        self.cat_tree.column('#0', width=170)
        for c, w, t in (('ordner', 250, 'Zielordner'), ('status', 70, 'Status'), ('quelle', 75, 'Herkunft'), ('id', 90, 'ID')):
            self.cat_tree.heading(c, text=t)
            self.cat_tree.column(c, width=w)
        tpl = ttk.Frame(left)
        tpl.pack(side='bottom', fill='x')
        bar = ttk.Frame(left)
        bar.pack(side='bottom', fill='x', pady=4)
        self.cat_tree.pack(fill='both', expand=True)
        for text, cmd in (('Neu ...', self.cat_new), ('Umbenennen ...', self.cat_rename), ('Zusammenfuehren ...', self.cat_merge),
                          ('Deaktivieren/Aktivieren', self.cat_toggle), ('Synonyme ...', self.cat_synonyms)):
            ttk.Button(bar, text=text, command=cmd).pack(side='left', padx=1)
        flow(bar)
        ttk.Label(tpl, text='Vorlage anlegen:').pack(side='left')
        self.cat_tpl = tk.StringVar()
        ttk.Combobox(tpl, textvariable=self.cat_tpl, state='readonly', width=40,
                     values=[f"{v[1]} ({v[0]})" for v in cats.TEMPLATES.values()]).pack(side='left', padx=4)
        ttk.Button(tpl, text='Anlegen', command=self.cat_template).pack(side='left')
        flow(tpl)
        right = ttk.Frame(top)
        top.add(right, weight=2)
        right.columnconfigure(0, weight=1)
        right.rowconfigure((0, 1), weight=1)
        proposals, rules = ttk.Frame(right), ttk.Frame(right)
        proposals.grid(row=0, column=0, sticky='nswe')
        rules.grid(row=1, column=0, sticky='nswe')
        ttk.Label(proposals, text='Vorschlaege aus der Analyse (offene Pruefdokumente)').pack(anchor='w')
        self.prop_tree = ttk.Treeview(proposals, columns=('art', 'haupt', 'name', 'ziel', 'aehnlich', 'anzahl'), show='headings', height=5)
        for c, w, t in (('art', 80, 'Art'), ('haupt', 100, 'Hauptkategorie'), ('name', 170, 'Name'), ('ziel', 220, 'Zielpfad'),
                        ('aehnlich', 170, 'Aehnliche'), ('anzahl', 60, 'Anzahl')):
            self.prop_tree.heading(c, text=t)
            self.prop_tree.column(c, width=w)
        pb = ttk.Frame(proposals)
        pb.pack(side='bottom', fill='x', pady=2)
        self.prop_tree.pack(fill='both', expand=True)
        for text, cmd in (('Neu anlegen', lambda: self.prop_create(False)), ('Aendern und anlegen ...', lambda: self.prop_create(True)),
                          ('Bestehende verwenden', self.prop_existing), ('Zur Pruefung lassen', self.prop_leave)):
            ttk.Button(pb, text=text, command=cmd).pack(side='left', padx=2)
        flow(pb)
        ttk.Label(rules, text='Ablageregeln (nur ausdruecklich freigegebene wirken)').pack(anchor='w', pady=(8, 0))
        self.rule_tree = ttk.Treeview(rules, columns=('art', 'aussteller', 'dokumentart', 'kategorie', 'aktiv', 'erstellt'),
                                      show='headings', height=5)
        for c, w, t in (('art', 150, 'Art'), ('aussteller', 150, 'Aussteller'), ('dokumentart', 120, 'Dokumentart'),
                        ('kategorie', 180, 'Kategorie / Namensmuster'), ('aktiv', 60, 'Aktiv'), ('erstellt', 140, 'Erstellt')):
            self.rule_tree.heading(c, text=t)
            self.rule_tree.column(c, width=w)
        rb = ttk.Frame(rules)
        rb.pack(side='bottom', fill='x', pady=2)
        self.rule_tree.pack(fill='both', expand=True)
        ttk.Button(rb, text='Widerrufen', command=self.rule_revoke).pack(side='left', padx=2)
        ttk.Button(rb, text='Aendern ...', command=self.rule_change).pack(side='left', padx=2)
        self.setting_form(forms, [k for k, m in SETTING_META.items() if m[0] == 'kategorien'], 'Regeln und Lernen').pack(fill='x')
        row2 = ttk.Frame(forms)
        row2.pack(fill='x', pady=4)
        self.setting_form(row2, [k for k, m in SETTING_META.items() if m[0] == 'autos'], 'Autos').pack(side='left', anchor='n')
        mains = ttk.LabelFrame(row2, text='Automatische Anlage nur in diesen Hauptkategorien', padding=6)
        mains.pack(side='left', anchor='n', padx=8)
        self.main_allowed = {}
        for n, m in enumerate(cats.main_categories(self.config_data)):
            v = tk.BooleanVar(value=m in (self.settings.get('freigegebene_hauptkategorien') or []))
            ttk.Checkbutton(mains, text=m, variable=v).grid(row=n // 5, column=n % 5, sticky='w', padx=3)
            self.main_allowed[m] = v
        ttk.Button(forms, text='Einstellungen speichern', command=self.save_settings).pack(anchor='w')

    def load_categories(self):
        self.config_data = cats.load_config(self.ROOT, self.settings)
        t = self.cat_tree
        t.delete(*t.get_children())
        cfg = self.config_data
        for main in cats.main_categories(cfg):
            node = t.insert('', 'end', iid='haupt:' + main, text=main, open=True)
            for rid, m in cfg['_meta'].items():
                if m['haupt'] != main:
                    continue
                status = 'inaktiv' if rid in cfg['_inaktiv'] else 'aktiv'
                if rid in cfg['_ersetzt']:
                    status = '-> ' + cfg['_meta'].get(cfg['_ersetzt'][rid], {}).get('name', cfg['_ersetzt'][rid])
                t.insert(node, 'end', iid='route:' + rid, text=m['name'],
                         values=('/'.join(m['pfad']).replace('{entity}', '<Aussteller>' if cfg['routes'][rid]['entity'] == 'provider'
                                                            else '<Fahrzeug>'), status, m['quelle'], rid))
        self.load_proposals()
        self.load_rules()

    def cat_selected(self):
        sel = self.cat_tree.selection()
        return sel[0][6:] if sel and sel[0].startswith('route:') else None

    def cat_new(self, haupt=None, name='', ordner=''):
        haupt = haupt or choose_category(self, self.config_data, 'Neue Unterkategorie: Hauptkategorie waehlen', mode='haupt')
        if not haupt:
            return None
        name = simpledialog.askstring('Neue Unterkategorie', 'Anzeigename:', initialvalue=name, parent=self)
        if not name:
            return None
        ordner = simpledialog.askstring('Neue Unterkategorie', 'Name in den Metadaten (leer = aus dem Namen):', initialvalue=ordner, parent=self) or None
        try:
            rid, _tx = cats.create(self.ROOT, haupt.strip(), name, ordner)
        except cats.CategoryError as exc:
            if 'Aehnliche' in str(exc) and messagebox.askyesno('Aehnliche Unterkategorie', str(exc) + '\n\nTrotzdem anlegen?'):
                rid, _tx = cats.create(self.ROOT, haupt.strip(), name, ordner, aehnliche_bestaetigt=True)
            else:
                self.error(exc)
                return None
        self.after_category_change()
        return rid

    def cat_rename(self):
        rid = self.cat_selected()
        if not rid:
            return
        m = self.config_data['_meta'][rid]
        name = simpledialog.askstring('Umbenennen', 'Anzeigename:', initialvalue=m['name'], parent=self)
        ordner = simpledialog.askstring('Umbenennen', 'Name in den Metadaten (bestehende Dokumente behalten ihre Angaben):',
                                        initialvalue=m['unter'], parent=self)
        try:
            cats.rename(self.ROOT, rid, name if name != m['name'] else None, ordner if ordner and ordner != m['unter'] else None)
            self.after_category_change()
        except Exception as exc:
            self.error(exc)

    def cat_merge(self):
        rid = self.cat_selected()
        if not rid:
            return
        target = choose_category(self, self.config_data, 'Zusammenfuehren: Ziel waehlen', exclude=(rid,))
        if target:
            try:
                cats.merge(self.ROOT, rid, target, learning)
                self.after_category_change()
                messagebox.showinfo('Zusammenfuehren', 'Kategorie zusammengefuehrt; Regeln umgestellt. Bestehende Dokumente '
                                    'behalten ihre Angaben - Aendern bei Bedarf im Reiter Archiv.')
            except Exception as exc:
                self.error(exc)

    def cat_toggle(self):
        rid = self.cat_selected()
        if rid:
            try:
                cats.set_active(self.ROOT, rid, rid in self.config_data['_inaktiv'])
                self.after_category_change()
            except Exception as exc:
                self.error(exc)

    def cat_synonyms(self):
        rid = self.cat_selected()
        if rid:
            cur = ', '.join(self.config_data['_meta'][rid]['synonyme'])
            val = simpledialog.askstring('Synonyme', 'Synonyme (durch Komma getrennt):', initialvalue=cur, parent=self)
            if val is not None:
                try:
                    cats.set_synonyms(self.ROOT, rid, val.split(','))
                    self.after_category_change()
                except Exception as exc:
                    self.error(exc)

    def cat_template(self):
        label = self.cat_tpl.get()
        key = next((k for k, v in cats.TEMPLATES.items() if f"{v[1]} ({v[0]})" == label), None)
        if key:
            try:
                cats.create_from_template(self.ROOT, key)
                self.after_category_change()
            except Exception as exc:
                self.error(exc)

    def after_category_change(self):
        self.config_data = cats.load_config(self.ROOT, self.settings)
        self.routes = self.route_choices_fn(self.config_data)
        if hasattr(self, 'cat_tree'):
            self.load_categories()
        if getattr(self, 'arc_index', None) is not None:
            self.arc_load()

    def proposals(self):
        out = {}
        for r in self.review_docs_fn(self.ROOT):
            p = r.get('kategorie_vorschlag') or {}
            if p.get('art') == 'neu' and p.get('name'):
                key = cats.fold(p.get('haupt', '') + '-' + p['name'])
                e = out.setdefault(key, dict(p, anzahl=0, dokumente=[]))
                e['anzahl'] += 1
                e['dokumente'].append(r['pdf'])
        return out

    def load_proposals(self):
        t = self.prop_tree
        t.delete(*t.get_children())
        self.prop_data = self.proposals()
        for key, p in self.prop_data.items():
            t.insert('', 'end', iid=key, values=(p['art'], p.get('haupt') or '?', p['name'], p.get('zielpfad', ''),
                                                 ', '.join(a['name'] for a in p.get('aehnliche', [])), p['anzahl']))

    def prop_create(self, edit):
        sel = self.prop_tree.selection()
        if not sel:
            return
        p = self.prop_data[sel[0]]
        if edit or not p.get('haupt') or not p.get('ordner'):
            self.cat_new(p.get('haupt') or None, p['name'], p.get('ordner', ''))
        else:
            try:
                cats.create(self.ROOT, p['haupt'], p['name'], p['ordner'], aehnliche_bestaetigt=bool(p.get('aehnliche')) and
                            messagebox.askyesno('Aehnliche vorhanden', 'Aehnliche Eintraege: ' +
                                                ', '.join(a['name'] for a in p['aehnliche']) + '\nTrotzdem neu anlegen?'))
                self.after_category_change()
            except Exception as exc:
                self.error(exc)
        messagebox.showinfo('Vorschlag', 'Die betroffenen Dokumente bleiben in der Pflichtpruefung; dort die neue Kategorie waehlen und ablegen.')

    def prop_existing(self):
        messagebox.showinfo('Bestehende verwenden', 'Im Reiter Pflichtpruefung beim Dokument die bestehende Kategorie waehlen und ablegen.')

    def prop_leave(self):
        pass

    def load_rules(self):
        t = self.rule_tree
        t.delete(*t.get_children())
        for rid, r in sorted(learning.load(self.ROOT)['regeln'].items(), key=lambda kv: kv[1].get('erstellt', '') if isinstance(kv[1], dict) else '', reverse=True):
            if not isinstance(r, dict):
                continue
            effect = r.get('muster') or r.get('beschriftung') or (cats.label(self.config_data, r['route']) if r['route'] in self.config_data['routes']
                                         else r['route'])
            t.insert('', 'end', iid=rid, values=(RULE_KINDS.get(r['art'], r['art']), r['aussteller'], r.get('dokumentart', ''), effect,
                                                 'ja' if r.get('aktiv') else 'nein', r.get('erstellt', '')[:19]))

    def rule_revoke(self):
        sel = self.rule_tree.selection()
        if sel and messagebox.askyesno('Regel widerrufen', 'Regel widerrufen? Bereits abgelegte Dokumente bleiben unveraendert.'):
            try:
                learning.revoke_rule(self.ROOT, sel[0])
                self.load_rules()
            except Exception as exc:
                self.error(exc)

    def rule_change(self):
        sel = self.rule_tree.selection()
        if not sel:
            return
        rule = learning.load(self.ROOT)['regeln'][sel[0]]
        if rule['art'] not in RULE_KINDS:       # after a rollback
            self.error(ValueError('Diese Regel stammt von einer neueren Version und kann hier nur widerrufen werden.'))
            return
        change = {name_pattern.KIND: self.change_pattern, date_rule.KIND: self.change_label}.get(rule['art'])
        if change:
            try:
                change(sel[0], rule)
                self.load_rules()
            except Exception as exc:
                self.error(exc)
            return
        target = choose_category(self, self.config_data, 'Regel aendern: neue Kategorie waehlen')
        if target and confirm_category_rule(self.config_data, [(rule['aussteller'], rule['dokumentart'], target)]):
            try:
                learning.change_rule(self.ROOT, sel[0], target)
                self.load_rules()
            except Exception as exc:
                self.error(exc)


class CategoryChooser(tk.Toplevel):
    """K17: Durchsuchbare Auswahl ALLER aktiven Kategorien, gegliedert nach Hauptkategorie (Baum). Die Suche filtert
    nach Haupt-/Unterkategorie, Ordner und Synonymen (Gross-/Kleinschreibung und Umlaute egal). mode='route' waehlt eine
    Unterkategorie, mode='haupt' eine Hauptkategorie, mode='beide' liefert 'haupt:<Name>' oder 'route:<ID>'. Fuer Fahrzeug-/Unterordner-Kategorien optional Unterordnerfeld.
    Ergebnis in .result (Route-ID bzw. Hauptkategorie) und .entity; None bei Abbruch."""

    def __init__(self, parent, cfg, title='Kategorie waehlen', mode='route', exclude=(), with_entity=False, initial=None):
        super().__init__(parent)
        self.title(title)
        self.cfg, self.mode, self.exclude, self.with_entity = cfg, mode, set(exclude), with_entity
        self.result, self.entity = None, ''
        top = ttk.Frame(self, padding=6)
        top.pack(fill='x')
        ttk.Label(top, text='Suchen:').pack(side='left')
        self.filter_var = tk.StringVar()
        entry = ttk.Entry(top, textvariable=self.filter_var, width=40)
        entry.pack(side='left', padx=4)
        self.count = ttk.Label(top, text='')
        self.count.pack(side='left', padx=6)
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True, padx=6)
        self.tree = ttk.Treeview(body, columns=('ordner', 'id'), show='tree headings', height=18, selectmode='browse')
        sb = ttk.Scrollbar(body, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        self.tree.heading('#0', text='Kategorie')
        self.tree.heading('ordner', text='Zielordner')
        self.tree.heading('id', text='ID')
        self.tree.column('#0', width=260)
        self.tree.column('ordner', width=320)
        self.tree.column('id', width=110)
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<Double-1>', lambda e: self.ok())
        self.tree.bind('<Return>', lambda e: self.ok())
        entry_down = lambda e: (self.tree.focus_set(), self._first()) and None
        self.bind('<Escape>', lambda e: self.destroy())
        self.ent_var = tk.StringVar()
        if with_entity:
            ef = ttk.Frame(self, padding=6)
            ef.pack(fill='x')
            ttk.Label(ef, text='Fahrzeug/Unterordner (nur Fahrzeugkategorien; leer = aus Aussteller):').pack(side='left')
            ttk.Entry(ef, textvariable=self.ent_var, width=30).pack(side='left', padx=4)
        bar = ttk.Frame(self, padding=6)
        bar.pack(fill='x')
        ttk.Button(bar, text='Uebernehmen', command=self.ok).pack(side='right')
        ttk.Button(bar, text='Abbrechen', command=self.destroy).pack(side='right', padx=4)
        self.filter_var.trace_add('write', lambda *a: self.fill())
        entry.bind('<Down>', entry_down)
        entry.bind('<Return>', lambda e: (self._first(), self.ok()))
        self.fill()
        if initial:
            node = ('route:' + initial) if mode == 'route' else ('haupt:' + initial)
            if self.tree.exists(node):
                self.tree.selection_set(node)
                self.tree.see(node)
        entry.focus_set()

    def _items(self):
        cfg = self.cfg
        meta = cfg.get('_meta') or {}
        for rid in cats.active_routes(cfg):
            if rid in self.exclude:
                continue
            m = meta.get(rid) or {}
            path = '/'.join(cfg['routes'][rid]['path']).replace('{entity}', '<Fahrzeug>' if cfg['routes'][rid].get('entity') == 'text'
                                                                 else '<Aussteller>')
            hay = cats.fold(' '.join([m.get('haupt', ''), m.get('name', rid), path, rid, *m.get('synonyme', [])]))
            yield rid, m.get('haupt', cfg['routes'][rid]['path'][0]), m.get('name', rid), path, hay

    def fill(self):
        t = self.tree
        t.delete(*t.get_children())
        want = [w for w in cats.fold(self.filter_var.get()).split('-') if w]
        n = 0
        for main in cats.main_categories(self.cfg):
            rows = [(rid, name, path) for rid, haupt, name, path, hay in self._items()
                    if haupt == main and all(w in hay or w in cats.fold(main) for w in want)]
            if not rows and not (self.mode != 'route' and all(w in cats.fold(main) for w in want)):
                continue
            node = t.insert('', 'end', iid='haupt:' + main, text=main, open=bool(want) or self.mode != 'haupt')
            for rid, name, path in sorted(rows, key=lambda r: cats.fold(r[1])):
                if self.mode != 'haupt':
                    t.insert(node, 'end', iid='route:' + rid, text=name, values=(path, rid))
                    n += 1
            n += self.mode in ('haupt', 'beide')
        self.count.configure(text=f'{n} Treffer')

    def _first(self):
        """Ersten waehlbaren Treffer markieren (Tastatur: Pfeil nach unten / Eingabe im Suchfeld)."""
        for main in self.tree.get_children():
            node = (self.tree.get_children(main) or (main,))[0] if self.mode != 'haupt' else main
            self.tree.selection_set(node)
            self.tree.focus(node)
            self.tree.see(node)
            return True
        return False

    def ok(self):
        sel = self.tree.selection()
        if not sel:
            return
        kind, value = sel[0].split(':', 1)
        if self.mode == 'route' and kind != 'route':
            self.tree.item(sel[0], open=True)
            return
        if self.mode == 'haupt' and kind != 'haupt':
            return
        self.result = sel[0] if self.mode == 'beide' else value
        self.entity = self.ent_var.get().strip()
        self.destroy()


def choose_category(parent, cfg, title='Kategorie waehlen', mode='route', exclude=(), with_entity=False, initial=None):
    dlg = CategoryChooser(parent, cfg, title, mode, exclude, with_entity, initial)
    dlg.transient(parent)
    dlg.grab_set()
    parent.wait_window(dlg)
    return (dlg.result, dlg.entity) if with_entity else dlg.result


ARC_LABELS = {'kopie': 'Kopie (gleiche Dokument-ID)', 'geloescht': 'Geloescht oder verschoben ausserhalb',
              'unbekannte_datei': 'Unbekannte Datei', 'mehrdeutig': 'Mehrdeutig',
              'anderer_aussteller': 'Ordner eines anderen Ausstellers', 'umbenennung_unklar': 'Umbenennung unklar',
              'extern_geaendert': 'Ausserhalb geaendert', 'nachfuehren_fehlgeschlagen': 'Nachfuehren fehlgeschlagen',
              'bericht_ohne_id': 'Bestand: ohne Dokument-ID', 'bericht_pfad_abweichend': 'Bestand: XMP-Pfad abweichend',
              'bericht_route_fehlt': 'Bestand: Kategorie fehlt', 'bericht_doppelte_id': 'Bestand: doppelte Dokument-ID'}
