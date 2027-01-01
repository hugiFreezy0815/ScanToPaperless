"""KI-Scan V4.8.0 Oberflaeche (AP6, AP7). Lokales Windows-Fenster (Tkinter), keine Netzwerkverbindung.

Bereiche: Status und Steuerung | Pflichtpruefung (02_Pruefen) | Ergaenzungen (offene Daten im Archiv) |
Dateinamen | Aussteller und Ordner | Korrekturen (Rueckgaengig) | Einstellungen.
Die CMD-Startdateien funktionieren weiterhin; das Fenster startet und stoppt denselben Watcher.
Alle Aenderungen laufen ueber ki_scan_actions (Journal, Rueckgaengig, keine KI).
"""
import datetime as dt
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from category_review_gui import CategoryReviewWindow
from document_types_gui import DocumentTypesTab
from sender_folders_gui import SenderFoldersBox
from set_aside_gui import SetAsideButtons
from date_rule_gui import DateRuleDialogs
from name_pattern_gui import NamePatternDialogs
from rule_list_gui import RuleList
from name_template_gui import NameTemplateRow
from page_preview import PagePreview
from review_gui import ReviewTab
import name_template
import archive_location
import ki_scan_actions as actions
import ki_scan_archive as arc
import ki_scan_base as base
import ki_scan_betrieb as betrieb
import ki_scan_categories as cats
import ki_scan_gui_archive as k15
import ki_scan_gui_reanalysis as k16
import ki_scan_bestand as bestand
import ki_scan_names as names
import ki_scan_naming as naming
import ki_scan_ocr as ocr

ROOT = base.ROOT
PROGRAM = ROOT / 'Programm'
PY = sys.executable
CONTROL = PROGRAM / 'ki_scan_control.py'
DIAGNOSE = PROGRAM / 'ki_scan_diagnose.py'


def open_path(path):
    if os.name == 'nt':
        os.startfile(str(path))
    else:
        subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_control(*args, console=True):
    flags = subprocess.CREATE_NEW_CONSOLE if (console and os.name == 'nt') else 0
    return subprocess.Popen([PY, '-B', str(CONTROL), *args], cwd=PROGRAM, creationflags=flags)


def split(paned, shares, minimum):
    """K22 (F31): Spalten eines Panedwindow anteilig aufteilen, damit die Vorschau auch bei 1366x768 nutzbar bleibt."""
    def place(event=None):
        width = paned.winfo_width()
        if width < 600 or width == getattr(paned, 'split_width', None):
            return
        paned.split_width = width
        sizes = [max(m, int(width * s)) for s, m in zip(shares, minimum)]
        sizes[1] = width - sum(x for i, x in enumerate(sizes) if i != 1)     # zweite Spalte erhaelt den Rest
        pos = 0
        for index, size in enumerate(sizes[:-1]):
            pos += size
            paned.sashpos(index, pos)
    paned.bind('<Configure>', lambda e: paned.after_idle(place), add='+')


STATUS_ALT_S = 180      # aelterer Stand bei laufendem Programm ohne offenen Stapel = letzter Lauf


def _alter(zeit, jetzt):
    try:
        return max(0, int((jetzt - dt.datetime.fromisoformat(zeit)).total_seconds()))
    except (TypeError, ValueError):
        return None


def _dauer(sekunden):
    return f'{sekunden // 60}:{sekunden % 60:02d} min' if sekunden >= 60 else f'{sekunden} s'


def status_frisch(data, jetzt=None):
    alter = _alter(data.get('zeit'), jetzt or dt.datetime.now().astimezone())
    return bool(data.get('anfrage_seit')) or (alter is not None and alter <= STATUS_ALT_S)


def status_zeilen(data, aktiv, eingang, jetzt=None):
    """K23 (F01/F06/F07): Anzeige des Verarbeitungsstands. Steht nichts an, werden alte Werte ausdruecklich als letzter
    Lauf bezeichnet (ohne Restzeit, Modell und Schritt). Bei mehreren Dateien Gesamtfortschritt und aktuelle Datei
    getrennt; bei einer laufenden KI-Anfrage Modell, Schritt, Wartezeit und letzte Antwort."""
    jetzt = jetzt or dt.datetime.now().astimezone()
    lines = []
    if not data:
        return lines + ([f'Im Eingang warten: {eingang} Datei(en)'] if eingang else [])
    z = data.get('zaehler') or {}
    counts = (f"Analysiert: {z.get('analysiert', 0)} | abgelegt: {z.get('abgelegt', 0)} | Pflichtpruefung: "
              f"{z.get('pruefung', 0)} | Fehler: {z.get('fehler', 0)}")
    if not aktiv:
        lines += [f"LETZTER LAUF (Stand {data.get('zeit', '')[:19].replace('T', ' ')}) - zurzeit wird nichts verarbeitet",
                  '  ' + counts]
        if eingang:
            lines.append(f'Im Eingang warten: {eingang} Datei(en)')
        return lines
    g = data.get('gruppe') or {}
    if g.get('gesamt', 0) > 1:
        lines.append(f"Gesamt: {g['gesamt']} Dateien | fertig {g.get('fertig', 0)} | in Arbeit {g.get('aktiv', 0)} | "
                     f"warten auf 9b {g.get('wartet', 0)} | warten auf 27b {g.get('wartet_27b', 0)}")
    elif eingang > 1:
        lines.append(f'Im Eingang: {eingang} Datei(en), davon 1 in Arbeit')
    lines += [f"Aktuelle Datei: {data.get('phase', '')} | Teil {data.get('dokument', 0)} von {data.get('gesamt', 0)} | "
              f"fertig: {data.get('fertig', 0)}", '  ' + counts]
    seit, antwort = _alter(data.get('anfrage_seit'), jetzt), _alter(data.get('letzte_antwort'), jetzt)
    if seit is not None:
        lines.append(f"KI-Anfrage laeuft: Modell {data.get('modell', '')}, Schritt {data.get('schritt', '') or 'Analyse'}, "
                     f"wartet seit {_dauer(seit)}")
    else:
        lines.append(f"Modell: {data.get('modell', '') or '-'} | Schritt: {data.get('schritt', '') or '-'}")
    if antwort is not None:
        lines.append(f'Letzte KI-Antwort vor {_dauer(antwort)}')
    rest = data.get('rest_s')
    lines.append(('Restzeit dieser Phase: ca. ' + (f'{rest // 60} min (+/- {max(1, data.get("rest_unsicherheit_s") or 0) // 60 or 1} min, '
                  'Schaetzung)' if rest >= 60 else f'{rest} s (Schaetzung)')) if isinstance(rest, int)
                 else 'Restzeit: noch keine Schaetzung (zu wenige fertige Dokumente)')
    lines.append(f"Laufzeit Stapel: {int(data.get('laufzeit_s', 0)) // 60} min"
                 + (f" | aktuelles Dokument: {_dauer(int(data['dokument_s']))}" if data.get('dokument_s') is not None else ''))
    return lines


def undo_summary(previews, limit=15):
    """K23 (F10): Text der Sicherheitsabfrage - Anzahl Korrekturen und Dateien, Folgen, spaetere Aenderungen."""
    files = [f for p in previews for f in p['dateien']]
    lines = [f"{len(previews)} Korrektur(en) zuruecknehmen: {len({f for f, _ in files})} Datei(en), "
             f"{sum(p['eintraege'] for p in previews)} Register-/Einstellungsaenderung(en)."]
    lines += [f'  {path}: {folge}' for path, folge in files[:limit]]
    if len(files) > limit:
        lines.append(f'  ... und {len(files) - limit} weitere')
    blocked = [p for p in previews if p['probleme']]
    if blocked:
        lines.append('')
        lines.append(f'{len(blocked)} Korrektur(en) wurden seither veraendert und werden NICHT zurueckgenommen, solange '
                     'spaetere Aenderungen bestehen (nichts wird ueberschrieben):')
        lines += [f"  {p['beschreibung'][:60]}: {p['probleme'][0]}" for p in blocked[:5]]
    lines.append('')
    lines.append('Jetzt rueckgaengig machen?')
    return '\n'.join(lines)


def scroll_x(widget):
    """K23 (F09): waagrechter Rollbalken unter einer Liste; lange Pfade und Betreffs bleiben erreichbar."""
    bar = ttk.Scrollbar(widget.master, orient='horizontal', command=widget.xview)
    widget.configure(xscrollcommand=bar.set)
    bar.pack(side='bottom', fill='x', before=widget)
    if isinstance(widget, ttk.Treeview):
        for c in widget['columns']:
            widget.column(c, stretch=False)


class App(DocumentTypesTab, DateRuleDialogs, NamePatternDialogs, NameTemplateRow, SenderFoldersBox, SetAsideButtons,
          CategoryReviewWindow, ReviewTab, RuleList, k16.K16Mixin, k15.K15Mixin, tk.Tk):
    ROOT, PROGRAM = ROOT, PROGRAM
    PagePreviewClass = PagePreview
    split_panes = staticmethod(split)
    scroll_x_fn = staticmethod(scroll_x)
    open_path = staticmethod(open_path)
    route_choices_fn = staticmethod(actions.route_choices)
    review_docs_fn = staticmethod(actions.review_documents)

    def __init__(self):
        super().__init__()
        art = 'PRODUKTION' if base.installation_art(ROOT) == 'produktion' else 'TESTINSTALLATION'
        self.title(f'KI-Scan {art} - {ROOT} - {base.VERSION} ({base.BUILD})')
        # K22 (F31): nie groesser als der Bildschirm (Taskleiste, 125/150 % Windows-Skalierung)
        self.geometry(f'{min(1380, self.winfo_screenwidth())}x{min(880, self.winfo_screenheight() - 80)}')
        self.settings = base.load_settings(ROOT)
        self.config_data = cats.load_config(ROOT, self.settings)   # K15: inkl. eigener Unterkategorien
        self.watcher = None
        self.setting_vars = {}
        nb = ttk.Notebook(self)
        nb.pack(fill='both', expand=True)
        self.tabs = {}
        for key, label in (('status', 'Status'), ('pruefen', 'Pflichtpruefung'), ('ergaenzen', 'Ergaenzungen'),
                           ('archiv', 'Archiv'), ('bestand', 'Archiv neu analysieren'), ('kategorien', 'Kategorien'),
                           ('namen', 'Dateinamen'), ('dokumentarten', 'Dokumentarten'), ('aussteller', 'Aussteller und Ordner'), ('wiederholung', 'Erneute Analyse'),
                           ('journal', 'Korrekturen (Historie und Ruecknahme)'),
                           ('fehler', 'Fehler und offene Punkte'),
                           ('einstellungen', 'Einstellungen')):
            frame = ttk.Frame(nb, padding=8)
            nb.add(frame, text=label)
            self.tabs[key] = frame
        self.build_status()
        self.build_review()
        self.build_supplement()
        self.build_names()
        self.build_document_types()
        self.build_register()
        self.build_reanalysis()
        self.build_journal()
        self.build_settings()
        self.build_archive()
        self.build_categories()
        self.build_bestand()
        self.build_errors()
        nb.bind('<<NotebookTabChanged>>', lambda e: self.refresh_tab(nb.tab(nb.select(), 'text')))
        self.after(500, self.poll_status)
        self.after(200, self.startup_recover)
        self.after(3000, self.start_reconcile)   # A08: Explorer-Abgleich bei offener Oberflaeche (nachholen beim Start)

    def startup_check(self):
        """K22 (W20): Speicherziel, Datenbank, offene Vorgaenge und fehlende Archivdateien beim Start melden."""
        try:
            pr = betrieb.startpruefung(ROOT)
        except Exception as exc:
            return self.error(exc)
        texte = [f"- {b['text']}" + (f" ({b['anzahl']})" if b['anzahl'] > 1 else '') for b in pr['befunde']
                 if b['code'] not in ('OFFENE_STAPEL', 'DATENBANK')]   # dafuer gibt es eigene Dialoge
        if texte:
            show = messagebox.showerror if pr['blockiert'] else messagebox.showwarning
            show('Start-Pruefung', '\n'.join(texte))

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
        self.db_startup()
        self.startup_check()
        try:
            arc.index_retry(ROOT)   # K22-03 (nach der Datenbankpruefung)
        except Exception:
            pass   # bleibt als 'Indexabgleich ausstehend' sichtbar   # K16: Datenbank pruefen, taeglich sichern, bei Befund Wiederherstellung anbieten
        bad = journal.incomplete()
        if bad:
            messagebox.showerror('Rueckstellung unvollstaendig',
                                 f'{len(bad)} Korrektur(en) konnten NICHT vollstaendig zurueckgesetzt werden. Der Zustand ist '
                                 'gespeichert. Bitte im Tab Korrekturen pruefen und nach Behebung "Rueckstellung wiederholen" '
                                 'waehlen.')

    # ------------------------------------------------------------ allgemein
    def error(self, exc):
        messagebox.showerror('KI-Scan', str(exc) or type(exc).__name__)

    def show_document_details(self, pdf):
        """K23 (F09): Detailfenster mit vollstaendigem Pfad, Datum, Betreff, Schutz und Aenderungen (nur Anzeige)."""
        if not pdf:
            return messagebox.showinfo('Details', 'Zuerst ein Dokument markieren.')
        try:
            rows = bestand.document_details(ROOT, pdf)
        except Exception as exc:
            return self.error(exc)
        win = tk.Toplevel(self)
        win.title('Details: ' + Path(pdf).name)
        win.geometry(f'{min(900, self.winfo_screenwidth() - 40)}x{min(520, self.winfo_screenheight() - 100)}')
        text = tk.Text(win, wrap='word', font=('Segoe UI', 10))
        sb = ttk.Scrollbar(win, orient='vertical', command=text.yview)
        text.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        text.pack(fill='both', expand=True, padx=8, pady=8)
        text.tag_configure('k', font=('Segoe UI', 10, 'bold'))
        for label, value in rows:
            text.insert('end', label + ': ', 'k')
            text.insert('end', value + '\n')
        text.configure(state='disabled')
        ttk.Button(win, text='Schliessen', command=win.destroy).pack(pady=(0, 8))
        win.bind('<Escape>', lambda _e: win.destroy())
        return win

    def refresh_tab(self, label):
        {'Pflichtpruefung': self.load_reviews, 'Ergaenzungen': self.load_supplement,
         'Korrekturen (Historie und Ruecknahme)': self.load_journal, 'Archiv': self.arc_load, 'Kategorien': self.load_categories,
         'Archiv neu analysieren': self.load_bestand,
         'Aussteller und Ordner': self.load_register, 'Erneute Analyse': self.load_reanalysis,
         'Dateinamen': self.load_short_names, 'Dokumentarten': self.load_document_types,
         'Fehler und offene Punkte': self.err_load}.get(label, lambda: None)()

    # ------------------------------------------------------------ Status (AP6.01, AP6.02, AP6.11)
    def build_status(self):
        f = self.tabs['status']
        bar = ttk.Frame(f)
        bar.pack(fill='x')
        for text, cmd in (('KI-Scan starten', self.start), ('Kontrolliert beenden', self.stop), ('KI-Anfrage abbrechen', self.abort_model),
                          ('Eingang oeffnen', lambda: open_path(ROOT / '00_Eingang')), ('Archiv oeffnen', lambda: open_path(archive_location.folder(ROOT))),
                          ('Protokolle oeffnen', lambda: open_path(ROOT / '04_Protokolle')), ('Diagnose erstellen', self.diagnose)):
            ttk.Button(bar, text=text, command=cmd).pack(side='left', padx=3)
        self.status_text = tk.Text(f, height=16, wrap='word', font=('Consolas', 10))
        self.status_text.pack(fill='both', expand=True, pady=8)
        rec = ttk.LabelFrame(f, text='Unterbrochene Verarbeitung (F36)', padding=6)
        rec.pack(fill='x')
        self.recover_label = ttk.Label(rec, text='', wraplength=620, justify='left')
        self.recover_resume = ttk.Button(rec, text='Fortsetzen', command=lambda: self.recover('--fortsetzen'))
        self.recover_resume.pack(side='right', padx=3)
        self.recover_reset = ttk.Button(rec, text='Als geklaert markieren', command=lambda: self.recover('--zuruecksetzen'))
        self.recover_reset.pack(side='right', padx=3)
        self.recover_label.pack(side='left')              # nach den Schaltflaechen: diese bleiben immer sichtbar

    def poll_status(self):
        try:
            data = base.read_json(PROGRAM / base.STATUS_FILE, {}) or {}
            lines = []
            running = self.watcher_active()
            lines.append('KI-Scan: ' + ('laeuft' if running else 'NICHT GESTARTET - Scans und Auftraege warten auf Verarbeitung'))
            if hasattr(self, 'bst_wait'):
                self.bst_update_wait()
                self.bst_auto_refresh()
            if base.install_locked(ROOT):
                lines.append('INSTALLATION/MIGRATION LAEUFT - Verarbeitung und Korrekturen gesperrt')
            eingang = len([p for p in (ROOT / '00_Eingang').glob('*.pdf') if not p.name.startswith(('.', '~'))])
            # ein gesperrter Stapel arbeitet immer - auch eine Fortsetzung ohne laufenden Watcher
            aktiv = bool(data) and (bool(base.stapel_lage(ROOT)['aktiv']) or running and status_frisch(data))
            lines += status_zeilen(data, aktiv, eingang)
            if self.settings.get('ocr_modelle') == 'best':   # K15 (B03): fehlende BEST-Modelle/TSV-Konfiguration sichtbar
                best = ROOT / 'Software' / 'tessdata_best'
                missing = ocr.tessdata_problems(best, ('deu', 'eng', 'fra', 'ita')) if best.is_dir() else ['Software/tessdata_best']
                if missing:
                    lines.append('OCR WARNUNG: BEST-Modelle unvollstaendig (' + ', '.join(missing) + ') - es wird mit den '
                                 'Standardmodellen erkannt.')
            try:   # K16: Stand der Archiv-Neuanalyse
                nb = bestand.progress(ROOT)
                if nb['status'].get('ergebnis_bereit') and not nb['offen']:       # K23 (F06): Abschluss sichtbar melden
                    lines.insert(1, f"ARCHIV-NEUANALYSE ABGESCHLOSSEN - {nb['status']['ergebnis_bereit']} Ergebnis(se) warten "
                                    "auf Ihre Pruefung (Reiter 'Archiv neu analysieren')")
                fertig = sum(1 for r in actions.requests(ROOT) if r.get('art') != 'neuanalyse' and r.get('status') == 'ergebnis_bereit')
                if fertig:
                    lines.insert(1, f"ERNEUTE ANALYSE ABGESCHLOSSEN - {fertig} Ergebnis(se) warten auf Ihre Pruefung "
                                    "(Reiter 'Erneute Analyse')")
                if nb['status']:
                    lines.append(f"Archiv-Neuanalyse: {nb['status'].get('angefordert', 0)} wartend, "
                                 f"{nb['status'].get('pausiert', 0)} pausiert, {nb['status'].get('ergebnis_bereit', 0)} Ergebnis(se) "
                                 f"zur Pruefung" + (f", Restzeit ca. {k16.fmt_duration(nb['restzeit_s'])} ({nb['basis']})"
                                                    if nb['offen'] else ''))
            except Exception:
                pass
            reviews = len(list((ROOT / '02_Pruefen').glob('*.pdf')))
            lines.append(f'Dokumente zur Pruefung: {reviews}')
            self.status_text.delete('1.0', 'end')
            self.status_text.insert('end', '\n'.join(lines))
            self.show_recovery(running)
        except Exception as exc:
            self.status_text.insert('end', f'\nStatus nicht lesbar: {type(exc).__name__}')
        self.after(2000, self.poll_status)

    def watcher_active(self):
        if self.watcher is not None and self.watcher.poll() is None:
            return True
        return base.watcher_running(ROOT) is True

    def start(self):
        if base.install_locked(ROOT):
            return self.error('Installation laeuft')
        self.watcher = run_control()

    def stop(self):
        run_control('--stop', console=False)
        messagebox.showinfo('KI-Scan', 'Beenden angefordert. Der laufende Stapel wird fertig verarbeitet.')

    def abort_model(self):
        if messagebox.askyesno('KI-Anfrage abbrechen', 'Die laufende KI-Anfrage abbrechen und die Verarbeitung anhalten?\n\n'
                               'Der Scan bleibt erhalten und kann mit "Fortsetzen" erneut verarbeitet werden.'):
            (PROGRAM / 'ki_abbruch.request').write_text('abbruch', encoding='utf-8')

    def recovery_state(self, running):
        """K23 (F11): (Text, fortsetzen moeglich, als geklaert markieren moeglich). Schreibend nur fuer eindeutig
        verwaiste Stapel und nur, wenn KI-Scan nicht laeuft."""
        lage = base.stapel_lage(ROOT)
        marker = (PROGRAM / 'processing.pending.json').exists()
        teile = []
        if lage['aktiv']:
            teile.append(f"{len(lage['aktiv'])} Stapel wird gerade verarbeitet (keine Aktion noetig).")
        if lage['verwaist']:
            teile.append(f"{len(lage['verwaist'])} unterbrochene(r) Stapel: " + ', '.join(p.stem for p in lage['verwaist']) +
                         (' - Aktionen sind moeglich, sobald KI-Scan beendet ist.' if running else ''))
        if lage['unklar']:
            teile.append(f"{len(lage['unklar'])} Stapel mit unklarem Zustand: keine Aktion moeglich. KI-Scan beenden und "
                         'erneut pruefen.')
        nur_marker = marker and not any(lage.values()) and not running
        if nur_marker:
            teile.append('Ein Stapel wurde abgebrochen, ohne etwas abzulegen; die Datei liegt noch im Eingang.')
        frei = not running and not lage['aktiv'] and not lage['unklar']
        return ('\n'.join(teile) or 'Kein unterbrochener Stapel.',
                frei and bool(lage['verwaist']), frei and (bool(lage['verwaist']) or nur_marker))

    def show_recovery(self, running):
        text, fortsetzen, klaeren = self.recovery_state(running)
        self.recover_label.configure(text=text)
        self.recover_resume.state(['!disabled'] if fortsetzen else ['disabled'])
        self.recover_reset.state(['!disabled'] if klaeren else ['disabled'])

    def recover(self, arg):
        def moeglich():
            _text, fortsetzen, klaeren = self.recovery_state(self.watcher_active())
            return fortsetzen if arg == '--fortsetzen' else klaeren
        if not moeglich():
            self.show_recovery(self.watcher_active())
            messagebox.showinfo('KI-Scan', 'Derzeit ist kein unterbrochener Stapel zur Bearbeitung frei:\n\n'
                                + self.recovery_state(self.watcher_active())[0])
            return
        text = ('Den unterbrochenen Stapel fortsetzen? Bereits abgelegte Teile werden nicht doppelt abgelegt.' if arg == '--fortsetzen'
                else 'Stapel als manuell geklaert markieren? Abgelegte Teile, Original und Eingang bleiben unveraendert.')
        if messagebox.askyesno('KI-Scan', text):
            if not moeglich():                            # K23 (F11): vor der Aktion erneut pruefen
                messagebox.showinfo('KI-Scan', 'Der Zustand hat sich geaendert; es wurde nichts gestartet.')
                return
            self.watcher = run_control(arg)

    def diagnose(self):
        days = simpledialog.askinteger('Diagnose', 'Zeitraum in Tagen (1-366):', minvalue=1, maxvalue=366, initialvalue=7, parent=self)
        if days:
            subprocess.Popen([PY, '-B', str(DIAGNOSE), '--tage', str(days), '--root', str(ROOT)], cwd=PROGRAM)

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
        for r in reversed([r for r in actions.requests(ROOT) if r.get('art') != 'neuanalyse']):   # K16: Neuanalyse eigener Reiter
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
        path = filedialog.askopenfilename(initialdir=str(archive_location.folder(ROOT)), filetypes=[('PDF', '*.pdf')])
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
                self.config_data = cats.load_config(ROOT, self.settings)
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
        bar = ttk.Frame(f)                            # K22 (F31): unten reserviert, die Liste gibt Hoehe ab
        bar.pack(side='bottom', fill='x')
        cand = ttk.Frame(f)
        cand.pack(side='bottom', fill='x')
        body = ttk.Frame(f)
        body.pack(fill='both', expand=True)
        self.sup_list = tk.Listbox(body, width=70, height=8, exportselection=False)
        self.sup_list.pack(side='left', fill='y')
        self.sup_list.bind('<<ListboxSelect>>', lambda e: self.show_supplement())
        self.sup_preview = PagePreview(body)
        self.sup_preview.pack(side='left', fill='both', expand=True)
        ttk.Label(cand, text='Datumskandidaten im Dokument (Seite, Wert, Beschriftung) - Klick uebernimmt den Wert:').pack(anchor='w')
        self.sup_cands = tk.Listbox(cand, height=4, exportselection=False)
        self.sup_cands.pack(fill='x')
        self.sup_cands.bind('<<ListboxSelect>>', lambda e: self.pick_candidate())
        self.sup_date = tk.StringVar(value='')
        ttk.Label(bar, text='Datum').pack(side='left')
        ttk.Entry(bar, textvariable=self.sup_date, width=14).pack(side='left', padx=4)
        ttk.Button(bar, text='Datum speichern', command=lambda: self.save_date(False)).pack(side='left')
        ttk.Button(bar, text='Bewusst unbekannt', command=lambda: self.save_date(True)).pack(side='left', padx=4)
        ttk.Button(bar, text='Entscheidung widerrufen', command=self.revoke_date).pack(side='left')
        self.sup_unknown = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text='bewusst unbekannte anzeigen', variable=self.sup_unknown,
                        command=self.load_supplement).pack(side='left', padx=8)
        ttk.Button(bar, text='Oeffnen', command=lambda: self.sup_current() and open_path(self.sup_current()['pdf'])).pack(side='left')
        ttk.Button(bar, text='Aktualisieren', command=self.load_supplement).pack(side='left', padx=4)
        self.build_category_review(bar)
        k15.flow(bar)
        self.sup_note = ttk.Label(f, text='')
        self.sup_note.pack(side='bottom', anchor='w')
        self.sup_items = []

    DATE_REASON = {'DATUM_KEINE_KANDIDATEN': 'kein Datum gefunden', 'DATUM_NUR_ZWEITE_LESART': 'nur andere OCR-Lesart',
                   'DATUM_OCR_KONFLIKT': 'OCR-Lesarten widersprechen sich', 'DATUM_ROLLE_MEHRDEUTIG': 'mehrere moegliche Daten',
                   'DATUM_ROLLE_UNSICHER': 'Datum erkannt, bitte bestaetigen (Vorschlag zuerst)',
                   'DATUM_INVENTAR_ZU_GROSS': 'zu viele Daten', 'DATUM_REGEL_UNKLAR': 'Datumsregel passt nicht eindeutig',
                   'DATUM_IN_ZUKUNFT': 'Datum in der Zukunft',
                   'DATUM_ANTWORT_UNGUELTIG': 'ungueltige KI-Antwort', 'DATUM_TECHNISCHER_FEHLER': 'technischer Fehler',
                   'BEWUSST_UNBEKANNT': 'bewusst unbekannt',
                   'ALTE_ENTSCHEIDUNG_BESTAETIGEN': 'alt "unbekannt": bestaetigen',
                   'ABWEICHUNG_DATEINAME_XMP': 'Dateiname/XMP weichen ab', 'DATUM_OFFEN': 'Datum offen'}

    def show_supplement(self):
        s = self.sup_current()
        self.sup_cands.delete(0, 'end')
        self.sup_date.set('')                       # K23 (F09): kein Datum des vorherigen Dokuments uebernehmen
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
        self.sup_items = actions.supplement_list(ROOT, include_unknown=self.sup_unknown.get())
        self.sup_list.delete(0, 'end')
        self.sup_date.set('')
        self.sup_cands.delete(0, 'end')
        self.sup_preview.show(None)
        for s in self.sup_items:
            self.sup_list.insert('end', f"{self.DATE_REASON.get(s['grund'], s['grund']):<32} {s['pdf'].relative_to(archive_location.folder(ROOT))}")
        n = actions.supplement_unknown_count(ROOT)
        self.sup_note.configure(text=f'Hinweis: {n} Dokument(e) mit bestaetigt unbekanntem Datum (Anzeige ueber "bewusst '
                                     'unbekannte anzeigen")' if n else '')

    def revoke_date(self):
        s = self.sup_current()
        if not s or s['grund'] != 'BEWUSST_UNBEKANNT':
            return messagebox.showinfo('Datum', 'Ein als bewusst unbekannt gefuehrtes Dokument markieren.')
        try:
            actions.revoke_unknown(ROOT, s['pdf'])
            self.load_supplement()
        except Exception as exc:
            self.error(exc)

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
        self.rename_tree = ttk.Treeview(f, columns=('alt', 'neu', 'hinweis'), show='headings', selectmode='extended',
                                        height=3)   # grows with the window; everything below must fit in 1280x640
        for c, w in (('alt', 440), ('neu', 470), ('hinweis', 330)):
            self.rename_tree.heading(c, text={'alt': 'Bisher', 'neu': 'Neu (Zeichen inkl. .pdf)', 'hinweis': 'Ausnahmen / Kollision'}[c])
            self.rename_tree.column(c, width=w)
        self.rename_tree.pack(fill='both', expand=True)
        self.renames = {}
        form = ttk.Frame(f)
        form.pack(fill='x', pady=4)
        self.build_path_limit(form)     # zuerst: in einem schmalen Fenster werden nur die Erklaerungen gekuerzt
        ttk.Button(form, text='Speichern', command=self.save_settings).pack(side='right', anchor='s', padx=8)
        self.setting_form(form, [k for k, m in k15.SETTING_META.items() if m[0] == 'dateinamen'],
                          'Regeln fuer Dateinamen').pack(side='left', fill='x', expand=True)
        self.payroll_profile = tk.BooleanVar(value=naming.load_profiles(ROOT)['lohnabrechnung'])
        ttk.Checkbutton(f, text='Einheitliche Namen fuer Lohnabrechnungen: "Lohnabrechnung <Monat> <Jahr>" ohne Empfaengername '
                                '(nur neue Dokumente; Monat nur, wenn er im Dokument steht)',
                        variable=self.payroll_profile, command=self.save_payroll_profile).pack(anchor='w', pady=(4, 0))
        self.build_name_template(f)
        # K11: Kurznamensregister (nur Dateiname; Ordner, Register und XMP behalten den vollen Namen)
        box = ttk.LabelFrame(f, text='Kurznamen fuer Absender (nur kuenftige Dateinamen; bestehende Dateien bleiben)', padding=6)
        box.pack(fill='x', pady=6)
        self.short_tree = ttk.Treeview(box, columns=('absender', 'kurzname'), show='headings', height=3, selectmode='browse')
        for c, w in (('absender', 520), ('kurzname', 260)):
            self.short_tree.heading(c, text=c)
            self.short_tree.column(c, width=w)
        self.short_tree.grid(row=0, column=0, columnspan=6, sticky='we')
        self.short_tree.bind('<<TreeviewSelect>>', self.pick_short)
        self.short_sender, self.short_value, self.short_preview = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(box, text='Absender').grid(row=1, column=0, sticky='w')
        self.short_combo = ttk.Combobox(box, textvariable=self.short_sender, width=60)
        self.short_combo.grid(row=1, column=1, sticky='we')
        ttk.Label(box, text='Kurzname').grid(row=1, column=2, sticky='w', padx=(8, 0))
        ttk.Entry(box, textvariable=self.short_value, width=28).grid(row=1, column=3, sticky='we')
        box.columnconfigure((1, 3), weight=1)     # in einem schmalen Fenster werden die Felder schmaler, nicht die Schaltflaechen
        ttk.Button(box, text='Vorschau', command=self.preview_short).grid(row=1, column=4, padx=3)
        ttk.Button(box, text='Speichern', command=lambda: self.save_short(False)).grid(row=1, column=5, padx=3)
        ttk.Button(box, text='Entfernen', command=lambda: self.save_short(True)).grid(row=1, column=6, padx=3)
        ttk.Label(box, textvariable=self.short_preview).grid(row=2, column=0, columnspan=7, sticky='w', pady=(4, 0))
        self.build_sender_folders(f)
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
        folder = filedialog.askdirectory(initialdir=archive_location.folder(ROOT))
        if not folder:
            return
        props = actions.rename_proposals(ROOT, sorted(Path(folder).glob('*.pdf')), self.settings)
        self.rename_tree.delete(*self.rename_tree.get_children())
        self.renames = {}
        for p in props:
            if p['aenderung']:
                hint = ([f"Kollision (wuerde {p['kollision_name']}) - nicht umbenannt"] if p['kollision'] else []) + p.get('ausnahmen', [])
                iid = self.rename_tree.insert('', 'end', values=(p['alt'], f"{p['neu']} ({p.get('laenge', '')} Z.)", '; '.join(hint)))
                self.renames[iid] = p

    def apply_renames(self):
        chosen = [self.renames[i] for i in self.rename_tree.selection() if not self.renames[i]['kollision']]
        if not chosen or not messagebox.askyesno('Umbenennen', f'{len(chosen)} Datei(en) umbenennen?'):
            return
        try:   # K22: eine gesicherte Gruppe - bei einem Fehler wird nichts umbenannt
            actions.apply_renames(ROOT, [(p['pdf'], p['neu'][:-4]) for p in chosen])
        except Exception as exc:
            return self.error(exc)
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
        buttons = ttk.Frame(f)
        buttons.pack(fill='x')
        for text, action in (('A ist derselbe Aussteller wie B', 'gleich'), ('A und B sind verschieden', 'getrennt'),
                             ('A umbenennen in B', 'umbenennen')):
            ttk.Button(buttons, text=text, command=lambda a=action: self.register(a)).pack(side='left')
        k15.flow(buttons)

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

    # ------------------------------------------------------------ Korrekturen (AP6.08)
    def build_journal(self):
        f = self.tabs['journal']
        self.journal_tree = ttk.Treeview(f, columns=('zeit', 'art', 'beschreibung', 'status', 'gruppe', 'aktion'), show='headings')
        for c, w, t in (('zeit', 150, 'Zeit'), ('art', 140, 'Art'), ('beschreibung', 470, 'Beschreibung'), ('status', 180, 'Status'),
                        ('gruppe', 70, 'Dokumente'), ('aktion', 380, 'Was tun?')):
            self.journal_tree.heading(c, text=t)
            self.journal_tree.column(c, width=w)
        self.journal_tree.pack(fill='both', expand=True)
        scroll_x(self.journal_tree)
        row = ttk.Frame(f)
        row.pack(anchor='w', pady=6)
        ttk.Button(row, text='Ausgewaehlte Korrektur rueckgaengig machen', command=self.undo).pack(side='left')
        ttk.Button(row, text='Rueckstellung wiederholen', command=self.retry).pack(side='left', padx=8)
        ttk.Button(row, text='Details', command=self.journal_details).pack(side='left')

    def load_journal(self):
        self.journal_tree.delete(*self.journal_tree.get_children())
        in_arbeit = base.write_lock_busy(ROOT)
        for e in reversed(base.CorrectionJournal(ROOT).entries()):
            status = e.get('status')
            laeuft = in_arbeit and status in ('vorbereitet', 'laufend', 'ruecknahme_laufend')   # K23 (F11)
            self.journal_tree.insert('', 'end', iid=e['id'], values=(e['zeit'][:19], e['art'], e['beschreibung'],
                                                                     'in Arbeit' if laeuft else
                                                                     self.JOURNAL_STATES.get(status, e.get('status', '')),
                                                                     e.get('gruppe', ''),
                                                                     '' if laeuft else k15.JOURNAL_HELP.get(status, '')))

    JOURNAL_STATES = {'abgeschlossen': 'abgeschlossen', 'rueckgaengig': 'rueckgaengig gemacht', 'laufend': 'unterbrochen',
                      'vorbereitet': 'unterbrochen', 'fehlgeschlagen_zurueckgesetzt': 'Fehler - zurueckgesetzt',
                      'abgebrochen_zurueckgesetzt': 'Abbruch - zurueckgesetzt', 'ruecknahme_laufend': 'Rueckgaengig unterbrochen',
                      'ruecknahme_unvollstaendig': 'RUECKGAENGIG UNVOLLSTAENDIG',
                      'fehlgeschlagen_rueckstellung_unvollstaendig': 'FEHLER - RUECKSTELLUNG UNVOLLSTAENDIG',
                      'abgebrochen_rueckstellung_unvollstaendig': 'ABBRUCH - RUECKSTELLUNG UNVOLLSTAENDIG'}

    def undo(self):
        ids = list(self.journal_tree.selection())
        if not ids:
            return
        try:   # K23 (F10): erst zeigen, was passiert; Abbrechen aendert nichts
            journal = base.CorrectionJournal(ROOT)
            previews = [journal.preview_undo(i) for i in ids]
        except Exception as exc:
            return self.error(exc)
        if not messagebox.askokcancel('Rueckgaengig', undo_summary(previews)):
            return
        for iid in ids:                     # neueste zuerst (Reihenfolge der Liste)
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
        """B01: nur System, lokale KI, OCR, Parallelitaet und Scanverarbeitung - deutsch beschriftet, mit Einheit und
        Hilfetext. Fachliche Regeln stehen in den Reitern Kategorien, Dateinamen und Aussteller und Ordner.
        Wirkungslose Altoptionen (betreff_ziellaenge) sind ausgeblendet; ihre Werte bleiben erhalten."""
        f = self.tabs['einstellungen']
        for area, title in k15.AREA_LABELS.items():
            keys = [k for k, m in k15.SETTING_META.items() if m[0] == area]
            if keys:
                self.setting_form(f, keys, title).pack(fill='x', pady=3)
        ttk.Button(f, text='Speichern (gilt ab dem naechsten Stapel)', command=self.save_settings).pack(anchor='w', pady=8)

    def save_payroll_profile(self):
        """K23 (F18/F20): eigene Datei mit Ruecknahme ueber den Reiter Korrekturen."""
        try:
            name_template.update(ROOT, {'lohnabrechnung': bool(self.payroll_profile.get())},
                                 'Namensprofil Lohnabrechnung geaendert')
        except Exception as exc:
            self.payroll_profile.set(naming.load_profiles(ROOT)['lohnabrechnung'])
            self.error(exc)

    def save_settings(self):
        try:
            base.assert_writable(ROOT)
            new = self.setting_values()
            if getattr(self, 'main_allowed', None):
                new['freigegebene_hauptkategorien'] = [m for m, v in self.main_allowed.items() if v.get()]
            path = PROGRAM / base.SETTINGS_FILE
            old = base.read_json(path, {}) or {}
            # ausgeblendete und nicht angezeigte Werte bleiben unveraendert erhalten
            merged = {**old, **new}
            base.validate_settings(merged)
            with base.CorrectionJournal(ROOT).transaction('einstellungen', 'Einstellungen geaendert') as tx:
                tx.json_file(path, lambda: base.atomic_json(path, merged))
            self.settings = base.load_settings(ROOT)
            self.config_data = cats.load_config(ROOT, self.settings)
            messagebox.showinfo('Einstellungen', 'Gespeichert.')
        except Exception as exc:
            self.error(exc)


def main():
    App().mainloop()


if __name__ == '__main__':
    main()
