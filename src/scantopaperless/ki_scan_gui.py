"""KI-Scan V4.8.0 Oberflaeche (AP6, AP7). Lokales Windows-Fenster (Tkinter), keine Netzwerkverbindung.

Bereiche: Status und Steuerung | Pflichtpruefung (02_Pruefen) | Ergaenzungen (offene Daten im Archiv) |
Dateinamen | Aussteller und Ordner | Korrekturen (Rueckgaengig) | Einstellungen.
Die CMD-Startdateien funktionieren weiterhin; das Fenster startet und stoppt denselben Watcher.
Alle Aenderungen laufen ueber ki_scan_actions (Journal, Rueckgaengig, keine KI).
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import pymupdf
from category_review_gui import CategoryReviewWindow
from document_types_gui import DocumentTypesTab
from sender_folders_gui import SenderFoldersBox
from set_aside_gui import SetAsideButtons
from name_template_gui import NameTemplateRow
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
import ki_scan_rules as rules
import ki_scan as scan
import pdf_check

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


class PagePreview(ttk.Frame):
    """Seitenvorschau eines PDFs mit Blaettern (nur Anzeige)."""

    def __init__(self, master):
        super().__init__(master)
        nav = ttk.Frame(self)
        nav.pack(fill='x', side='bottom')      # Blaettern bleibt sichtbar, auch in schmalen Bereichen
        self.canvas = tk.Label(self, background='#f2f2f2')
        self.canvas.pack(fill='both', expand=True)
        ttk.Button(nav, text='<', width=3, command=lambda: self.turn(-1)).pack(side='left')
        self.label = ttk.Label(nav, text='')
        self.label.pack(side='left', padx=6)
        ttk.Button(nav, text='>', width=3, command=lambda: self.turn(1)).pack(side='left')
        self.path, self.page, self.count, self.image = None, 0, 0, None
        self.pending, self.box = None, None
        self.canvas.bind('<Configure>', self.resized)

    def resized(self, event):
        """K22 (F31): Seite an die verfuegbare Flaeche anpassen (verzoegert, damit Ziehen nicht ruckelt)."""
        box = (event.width // 20, event.height // 20)
        if box == self.box:
            return
        self.box = box
        if self.pending:
            self.after_cancel(self.pending)
        self.pending = self.after(150, self.redraw)

    def redraw(self):
        self.pending = None
        if self.path and Path(self.path).is_file():
            self.show(self.path, self.page)

    def show(self, path, page=0):
        self.path, self.page = path, page
        if not path:
            self.canvas.configure(image='', text='')
            self.label.configure(text='')
            return
        try:
            if scan.unsafe_to_open(path):
                raise ValueError('Not safe to open')
            with pymupdf.open(path) as doc:
                if pdf_check.has_oversized_image(doc):
                    raise ValueError('Image too large')
                self.count = len(doc)
                self.page = max(0, min(page, self.count - 1))
                pg = doc[self.page]
                width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
                width = width - 8 if width > 60 else 370
                height = height - 8 if height > 60 else 520
                zoom = max(0.2, min(width / max(pg.rect.width, 1), height / max(pg.rect.height, 1), 1.6))
                pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        except Exception:   # encrypted, damaged, no PDF or a huge image: never keep showing the previous document
            self.image = None
            self.canvas.configure(image='', text='Keine Vorschau: Datei nicht lesbar, passwortgeschuetzt oder Bild zu gross')
            self.label.configure(text='')
            return
        self.image = tk.PhotoImage(data=pix.tobytes('png'))
        self.canvas.configure(image=self.image, text='')
        self.label.configure(text=f'Seite {self.page + 1} von {self.count}')

    def turn(self, step):
        if self.path:
            self.show(self.path, self.page + step)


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


class App(DocumentTypesTab, NameTemplateRow, SenderFoldersBox, SetAsideButtons, CategoryReviewWindow, k16.K16Mixin, k15.K15Mixin, tk.Tk):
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

    # ------------------------------------------------------------ Pflichtpruefung (AP6.03-AP6.06, AP6.09, AP6.10)
    def build_review(self):
        f = self.tabs['pruefen']
        left = ttk.Frame(f)
        left.pack(side='left', fill='y')
        self.review_list = tk.Listbox(left, width=28, height=10, exportselection=False)   # fuellt die Hoehe
        self.review_list.pack(fill='y', expand=True)
        self.review_list.bind('<<ListboxSelect>>', lambda e: self.select_review())
        self.review_list.bind('<Double-Button-1>', lambda e: self.show_document_details(self.current and self.current['pdf']))
        scroll_x(self.review_list)
        # B04: offene Daten und unklare Kategorien getrennt anzeigen
        self.review_filter = tk.StringVar(value='Alle')
        fcb = ttk.Combobox(left, textvariable=self.review_filter, state='readonly',
                           values=['Alle', 'Datum offen', 'Kategorie unklar', 'Uebrige'])
        fcb.pack(fill='x')
        fcb.bind('<<ComboboxSelected>>', lambda e: self.load_reviews())
        ttk.Button(left, text='Aktualisieren', command=self.load_reviews).pack(fill='x')
        mid = ttk.Frame(f, padding=(10, 0))
        mid.pack(side='left', fill='y')
        self.reason = ttk.Label(mid, text='', foreground='#a00000', wraplength=430)
        self.reason.pack(anchor='w', pady=(0, 6))
        self.build_set_aside(mid)
        form = ttk.Frame(mid)
        form.pack(fill='x')
        self.fields = {}
        for row, (key, label) in enumerate((('absender', 'Aussteller'), ('dokumentart', 'Dokumentart'), ('betreff', 'Betreff'),
                                             ('datum', 'Datum (JJJJ-MM-TT, unbekannt = 00)'))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w')
            var = tk.StringVar()
            if key == 'dokumentart':        # offers the list of document types if it is in use
                self.review_type_box = box = ttk.Combobox(form, textvariable=var, width=34)
            else:
                box = ttk.Entry(form, textvariable=var, width=36)
            box.grid(row=row, column=1, sticky='we', pady=2)
            self.fields[key] = var
        self.unknown_date = tk.BooleanVar()
        ttk.Checkbutton(form, text='Datum bewusst unbekannt lassen', variable=self.unknown_date).grid(row=4, column=1, sticky='w')
        routes = actions.route_choices(self.config_data)
        self.routes = routes
        mains = sorted({r['haupt'] for r in routes})
        ttk.Label(form, text='Hauptkategorie').grid(row=5, column=0, sticky='w')
        self.main_var = tk.StringVar()
        cb = ttk.Combobox(form, textvariable=self.main_var, values=mains, state='readonly', width=34)
        cb.grid(row=5, column=1, sticky='w', pady=2)
        cb.bind('<<ComboboxSelected>>', lambda e: self.update_sub())
        ttk.Label(form, text='Unterkategorie').grid(row=6, column=0, sticky='w')
        self.sub_var = tk.StringVar()
        subrow = ttk.Frame(form)                      # K22 (F31): Knopf neben der Liste statt in dritter Spalte
        subrow.grid(row=6, column=1, sticky='w', pady=2)
        self.sub_box = ttk.Combobox(subrow, textvariable=self.sub_var, state='readonly', width=18)
        self.sub_box.pack(side='left')
        ttk.Button(subrow, text='Neue Unterkategorie ...', command=self.review_new_category).pack(side='left', padx=(4, 0))
        ttk.Label(form, text='Fahrzeug / Ordnername').grid(row=7, column=0, sticky='w')
        self.entity_var = tk.StringVar()
        self.entity_box = ttk.Combobox(form, textvariable=self.entity_var, width=34)
        self.entity_box.grid(row=7, column=1, sticky='w', pady=2)
        ttk.Label(form, text='Zielordner').grid(row=8, column=0, sticky='w')
        self.target_label = ttk.Label(form, text='', wraplength=420)
        self.target_label.grid(row=8, column=1, sticky='w')
        ttk.Label(form, text='Dateiname (ohne .pdf)').grid(row=9, column=0, sticky='w')
        self.name_var = tk.StringVar()
        ttk.Entry(form, textvariable=self.name_var, width=36).grid(row=9, column=1, sticky='we', pady=2)
        # A02: Vorschlag aus der Analyse (nur Anzeige; Anlage erst nach Bestaetigung)
        self.proposal_label = ttk.Label(form, text='', foreground='#0050a0', wraplength=430)
        self.proposal_label.grid(row=10, column=0, columnspan=2, sticky='w')
        self.proposal_button = ttk.Button(form, text='Vorschlag pruefen ...', command=self.review_take_proposal, state='disabled')
        self.proposal_button.grid(row=12, column=1, sticky='w')
        # A06: Lernen - Standard nur diese Auswahl
        ttk.Label(form, text='Kuenftige Scans').grid(row=11, column=0, sticky='w')
        self.review_learn = tk.StringVar(value='keins')
        lf = ttk.Frame(form)
        lf.grid(row=11, column=1, columnspan=2, sticky='w')
        for key, lab in k15.LEARN:
            ttk.Radiobutton(lf, text=lab, value=key, variable=self.review_learn).pack(side='top', anchor='w')
        buttons = ttk.Frame(mid)
        buttons.pack(fill='x', pady=8)
        for text, cmd in (('Vorschau', self.preview), ('Ablegen', self.archive_review), ('Dokument oeffnen', lambda: self.current and open_path(self.current['pdf'])),
                          ('Pruefinfos', self.show_details), ('Teilen ...', self.split_review), ('Erneut analysieren', self.reanalyse),
                          ('Zuruecklegen ...', self.set_aside_review)):
            ttk.Button(buttons, text=text, command=cmd).pack(side='left', padx=2)
        k15.flow(buttons)
        self.review_preview = PagePreview(f)
        self.review_preview.pack(side='left', fill='both', expand=True)
        self.reviews, self.current = [], None

    def load_reviews(self):
        self.reviews = actions.review_documents(ROOT)
        flt = self.review_filter.get() if hasattr(self, 'review_filter') else 'Alle'
        if flt != 'Alle':
            def kind(r):
                code = r['grund_code'] or ''
                if code.startswith('DATUM') or 'DATE' in code:
                    return 'Datum offen'
                if code.startswith('KATEGORIE') or r.get('kategorie_vorschlag'):
                    return 'Kategorie unklar'
                return 'Uebrige'
            self.reviews = [r for r in self.reviews if kind(r) == flt]
        self.review_list.delete(0, 'end')
        for r in self.reviews:
            self.review_list.insert('end', f"{r['pdf'].name[:34]}  {r['grund_code']}")
        self.clear_review()

    def clear_review(self):
        """K23 (F09): nach Neuladen keine Werte oder Vorschau eines frueheren Dokuments stehen lassen."""
        self.current = None
        for var in (*self.fields.values(), self.main_var, self.sub_var, self.entity_var, self.name_var):
            var.set('')
        self.unknown_date.set(False)
        self.review_learn.set('keins')
        self.reason.configure(text='')
        self.show_twin_button()
        self.target_label.configure(text='')
        self.proposal_label.configure(text='')
        self.proposal_button.configure(state='disabled')
        self.vehicle_in_doc = ''
        self.review_preview.show(None)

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
        self.show_twin_button()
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
        self.review_learn.set('keins')
        p = r.get('kategorie_vorschlag') or {}
        if p.get('art') == 'neu':
            self.proposal_label.configure(text=f"Vorschlag neue Unterkategorie: {p.get('haupt') or '?'} / {p.get('name', '')} "
                                               f"-> {p.get('zielpfad', '')}. Begruendung: {k15.reasons(p)}."
                                               + (f" Aehnlich: {', '.join(a['name'] for a in p.get('aehnliche', []))}" if p.get('aehnliche') else ''))
            self.proposal_button.configure(state='normal')
        elif p.get('art') == 'bestehende':
            self.proposal_label.configure(text=f"Passende bestehende Kategorie: {cats.label(self.config_data, p.get('route', ''))}")
            self.proposal_button.configure(state='normal')
        else:
            self.proposal_label.configure(text='')
            self.proposal_button.configure(state='disabled')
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
            self.target_label.configure(text=archive_location.short_path(ROOT, pv['ordner'])
                                        + (f"  (Name vorhanden - Ablage als {pv['ablage_name']})" if pv['kollision'] else '')
                                        + (f"  [{'; '.join(pv['ausnahmen'])}]" if pv.get('ausnahmen') else ''))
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
            regel = None if self.review_learn.get() == 'keins' else self.review_learn.get()
            dest, corr = actions.finalize_review(ROOT, self.current, v, self.config_data, self.settings, regel=regel)
            self.config_data = cats.load_config(ROOT, self.settings)
            messagebox.showinfo('Abgelegt', f'{dest.name}\nKorrektur {corr} (rueckgaengig im Bereich Korrekturen).')
            self.load_reviews()
            self.review_preview.show(None)
        except Exception as exc:
            self.error(exc)

    def select_route(self, rid):
        self.routes = actions.route_choices(self.config_data)
        match = next((x for x in self.routes if x['route'] == rid), None)
        if match:
            self.main_var.set(match['haupt'])
            self.update_sub()
            self.sub_var.set(self.route_label(match))

    def review_new_category(self, haupt=None, name='', ordner=''):
        rid = self.cat_new(haupt or self.main_var.get() or None, name, ordner)
        if rid:
            self.select_route(rid)

    def review_take_proposal(self):
        """A02: Bestehende verwenden / Neu anlegen / Aendern / Zur Pruefung - Standard einmalige Bestaetigung."""
        p = (self.current or {}).get('kategorie_vorschlag') or {}
        if p.get('art') == 'bestehende':
            if messagebox.askyesno('Vorschlag', 'Bestehende Kategorie verwenden?\n' + cats.label(self.config_data, p['route'])):
                self.select_route(p['route'])
            return
        if p.get('art') != 'neu':
            return
        ans = messagebox.askyesnocancel('Vorschlag neue Unterkategorie',
                                        f"{p.get('haupt') or '?'} / {p.get('name')}\nZielpfad: {p.get('zielpfad', '')}\n"
                                        f"Begruendung: {k15.reasons(p)}\n"
                                        + (f"Aehnliche Eintraege: {', '.join(a['name'] for a in p.get('aehnliche', []))}\n" if p.get('aehnliche') else '')
                                        + '\nJa = so neu anlegen, Nein = vor dem Anlegen aendern, Abbrechen = zur Pruefung lassen')
        if ans is None:
            return
        if ans and p.get('haupt') and p.get('ordner') and not p.get('aehnliche'):
            try:
                rid, _ = cats.create(ROOT, p['haupt'], p['name'], p['ordner'])
                self.after_category_change()
                self.select_route(rid)
            except Exception as exc:
                self.error(exc)
        else:
            self.review_new_category(p.get('haupt') or None, p.get('name', ''), p.get('ordner', ''))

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
                   'DATUM_INVENTAR_ZU_GROSS': 'zu viele Daten', 'DATUM_IN_ZUKUNFT': 'Datum in der Zukunft',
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
        self.setting_form(form, [k for k, m in k15.SETTING_META.items() if m[0] == 'dateinamen'],
                          'Regeln fuer Dateinamen').pack(side='left')
        ttk.Button(form, text='Speichern', command=self.save_settings).pack(side='left', anchor='s', padx=8)
        self.build_path_limit(form)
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
        self.short_combo.grid(row=1, column=1, sticky='w')
        ttk.Label(box, text='Kurzname').grid(row=1, column=2, sticky='w', padx=(8, 0))
        ttk.Entry(box, textvariable=self.short_value, width=28).grid(row=1, column=3, sticky='w')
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
        for col, (text, action) in enumerate((('A ist derselbe Aussteller wie B', 'gleich'), ('A und B sind verschieden', 'getrennt'),
                                              ('A umbenennen in B', 'umbenennen')), 2):
            ttk.Button(form, text=text, command=lambda a=action: self.register(a)).grid(row=0, column=col, padx=3)
        folders = ttk.LabelFrame(f, text='Archivordner zusammenfuehren (nur bestaetigt identische Aussteller)', padding=6)
        folders.pack(fill='x')
        self.merge_src, self.merge_dst = tk.StringVar(), tk.StringVar()
        for row, (label, var) in enumerate((('Quelle', self.merge_src), ('Ziel', self.merge_dst))):
            ttk.Label(folders, text=label).grid(row=row, column=0)
            ttk.Entry(folders, textvariable=var, width=90).grid(row=row, column=1)
            ttk.Button(folders, text='...', command=lambda v=var: v.set(filedialog.askdirectory(initialdir=archive_location.folder(ROOT)) or v.get())).grid(row=row, column=2)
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
        """K18 (P0-01): Die angezeigte und bestaetigte Vorschau wird unveraendert ausgefuehrt."""
        try:
            preview = actions.merge_preview(ROOT, self.merge_src.get(), self.merge_dst.get())
            lines = []
            for p in preview:
                if p['identisch_vorhanden']:
                    line = 'identisch vorhanden (nicht doppelt)'
                    if p['xmp_ziel']:
                        line += '; Angaben der Zieldatei werden an die Ablage angepasst'
                elif p['ausgeschlossen']:
                    line = 'gesperrt: ' + p['ausgeschlossen']
                else:
                    line = 'Kollision -> ' + p['ziel'] if p['kollision'] else 'verschieben'
                lines.append(f"{p['datei'].name}: {line}")
            text = '\n'.join(lines) or 'Keine Dateien'
            if actions.merge_blocked(preview):
                messagebox.showwarning('Zusammenfuehren nicht moeglich', text)
                return
            if not messagebox.askyesno('Zusammenfuehren', text + '\n\nAusfuehren? (rueckgaengig moeglich)'):
                return
            r = actions.merge_execute(ROOT, preview)
            msg = (f"{r['verschoben']} verschoben, {r['duplikate']} identisch vorhanden (nicht doppelt), "
                   f"{r['xmp_korrigiert']} Zieldatei(en) angepasst.\nAbschliessende Konsistenzpruefung ohne Befund.")
            if r['weitere_abweichend']:
                msg += (f"\nHinweis: {r['weitere_abweichend']} weitere Datei(en) im Zielordner nennen im XMP einen anderen Ordner "
                        '(nicht Teil dieses Vorgangs; Archiv neu analysieren -> Konsistenzpruefung).')
            messagebox.showinfo('Zusammenfuehren', msg)
        except actions.VorschauVeraltet as exc:
            messagebox.showwarning('Vorschau veraltet', 'Der Bestand entspricht nicht mehr der angezeigten Vorschau. Das '
                                   'Zusammenfuehren wurde abgebrochen, es wurde nichts veraendert. Bitte erneut '
                                   '"Vorschau und Zusammenfuehren" waehlen.\n\n' + str(exc))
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
