"""KI-Scan V4.8.0 Betriebssicherheit (K22: W20, W22): Startpruefung und Einzelwiederherstellung.

- Ein nicht erreichbarer, nicht lesbarer oder unerwartet leerer Archivordner wird nie als leeres Archiv uebernommen.
- Extern fehlende Dateien werden erkannt (Vergleich mit dem bekannten Stand aus Index, Abgleichbestand und dem
  Vermerk 'vermisst'). Verschobene Dateien (gleicher Inhalt an anderem Ort) werden nicht dupliziert, veraenderte
  Fremdfassungen nie ueberschrieben.
- Wiederhergestellt wird nur eine Datei, deren Sicherung denselben SHA-256 hat, nur an den freien bisherigen Ort,
  als eigene ruecknehmbare Transaktion. Ohne passende Sicherung: manuelle Klaerung.
Keine Dokumentinhalte in Protokollen."""
import datetime as dt
import os
import re
import shutil
import subprocess
from pathlib import Path
import archive_location
import folder_access
import sender_folders
import ki_scan_base as base
import ki_scan_db as kdb
import ki_scan_naming as naming
import configuration
import ki_scan_archive as arc


class BetriebError(RuntimeError):
    pass


def bekannter_stand(root):
    """{rel: {'sha', 'groesse'}} - zuletzt bekannte Archivdateien (ohne Datenbank: leer)."""
    out = {}
    if not kdb.path(root).is_file():
        return out
    for rel, v in kdb.kv_all(root, 'vermisst').items():
        out[rel] = {'sha': v.get('sha', ''), 'groesse': v.get('groesse')}
    for rel, v in (kdb.load_bestand(root) or {}).items():
        out[rel] = {'sha': v.get('sha', ''), 'groesse': v.get('groesse')}
    with kdb.connect(root) as con:
        for r in con.execute('SELECT rel, sha, groesse FROM dokumente'):
            out[r['rel']] = {'sha': r['sha'] or '', 'groesse': r['groesse']}
    return out


def _vorhanden(root):
    folder = arc.fertig(root)
    return {arc.rel_of(root, p): p for p in base.walk_pdfs(folder) if not arc.is_temp(p)}


def bestandsabweichungen(root, stand=None):
    """Extern entfernte, verschobene oder veraenderte Archivdateien (nur lesend)."""
    root = Path(root)
    stand = bekannter_stand(root) if stand is None else stand
    da = _vorhanden(root)
    fehlt = [r for r in sorted(stand) if r not in da]
    hashes, groessen = {}, {stand[r]['groesse'] for r in fehlt}

    def sha_von(rel):
        if rel not in hashes:
            try:
                hashes[rel] = base.sha256(da[rel])
            except OSError:
                hashes[rel] = ''
        return hashes[rel]
    belegt = {stand[r]['sha'] for r in da if r in stand}
    out = {'fehlt': [], 'verschoben': [], 'veraendert': []}
    for r in fehlt:
        sha, groesse = stand[r]['sha'], stand[r]['groesse']
        ziel = next((x for x in da if x not in stand and groesse in groessen and da[x].stat().st_size == groesse
                     and sha and sha_von(x) == sha), '')
        if not ziel and sha and sha in belegt:   # identische Datei ist bereits an anderem bekannten Ort
            ziel = next((x for x in da if x in stand and stand[x]['sha'] == sha and sha_von(x) == sha), '')
        out['verschoben' if ziel else 'fehlt'].append({'rel': r, 'sha': sha, 'groesse': groesse, 'nach': ziel})
    for r, p in da.items():
        if r in stand and stand[r]['sha']:
            try:
                if p.stat().st_size != stand[r]['groesse'] or sha_von(r) != stand[r]['sha']:
                    out['veraendert'].append({'rel': r, 'sha': stand[r]['sha']})
            except OSError:
                continue
    return out


def leftovers(root):
    """Files and folders that the processing left behind when it was interrupted. Only complete if no processing runs.

    Other temporary folders are not listed: an open window may still need them, for example for an OCR preview.
    """
    root = Path(root)
    working = [p for p in (root / '05_Temp').glob('*') if re.match(r'(\d{8}-\d{6}-[0-9a-f]{10}|wiederholung)-', p.name)]
    copies = [Path(folder) / name for top in (arc.fertig(root), root / '02_Pruefen', root / '03_Originale')
              for folder, _dirs, names in os.walk(top) for name in names
              if name.startswith('.ki-scan-') and name.endswith('.tmp')]
    return sorted(working + copies)


def startpruefung(root, abweichungen=True, processing=None):
    """Beim Start: Speicherziel, Datenbank, offene Vorgaenge, fehlende Archivdateien. Schreibt nichts.
    Rueckgabe {'blockiert': bool, 'befunde': [{'code', 'stufe', 'anzahl', 'text'}]}.
    processing: False if the caller itself makes sure that no processing runs."""
    root = Path(root)
    out = []

    def add(code, stufe, text, anzahl=1):
        out.append({'code': code, 'stufe': stufe, 'anzahl': anzahl, 'text': text})
    if text := archive_location.problem(root):      # without the archive, nothing below can be checked
        add('ARCHIV_ORT', 'blockiert', text)
        return {'blockiert': True, 'befunde': out}
    if text := sender_folders.problem(root):
        add('AUSSTELLER_ORDNER', 'blockiert', text + ' - aus einer Sicherung wiederherstellen.')
    else:
        try:
            configuration.current(root)
        except configuration.ConfigurationError as exc:      # a run would only end, without showing the reason
            add('KONFIGURATION', 'blockiert', str(exc))
    db_ok = True
    if kdb.path(root).is_file():
        try:
            probleme = [p for p in kdb.check(root) if 'Volltext' not in p]
        except Exception as exc:
            probleme = [type(exc).__name__]
        if probleme:
            db_ok = False
            add('DATENBANK', 'blockiert', 'Die lokale Datenbank ist fehlerhaft. In der Oberflaeche aus der Sicherung '
                                         'wiederherstellen.', len(probleme))
    try:
        stand = bekannter_stand(root) if db_ok else {}
    except Exception:
        stand = {}
    folder = arc.fertig(root)
    speicher_ok = True
    try:
        if stand and not folder.is_dir():
            speicher_ok = False
            add('ARCHIV_FEHLT', 'blockiert', 'Der Archivordner ist nicht erreichbar. Laufwerk pruefen; es wird '
                                             'nichts veraendert.', len(stand))
        elif stand and not _vorhanden(root):
            speicher_ok = False
            add('ARCHIV_LEER', 'blockiert', 'Der Archivordner ist unerwartet leer (z.B. Laufwerk nicht '
                                            'verbunden). Der bekannte Bestand bleibt erhalten.', len(stand))
        elif folder.is_dir():
            os.listdir(folder)
    except (OSError, base.StorageUnavailable):
        speicher_ok = False
        add('ARCHIV_NICHT_LESBAR', 'blockiert', 'Der Archivordner ist nicht vollstaendig lesbar; es wird nichts '
                                               'veraendert.')
    lage = base.stapel_lage(root) if (root / 'Programm').is_dir() else {'verwaist': [], 'unklar': []}
    if lage['verwaist']:                                  # K23 (F11): ein laufender Stapel ist kein Befund
        add('OFFENE_STAPEL', 'warnung', 'Unterbrochene Verarbeitung: fortsetzen oder als geklaert markieren.',
            len(lage['verwaist']))
    if lage['unklar']:
        add('OFFENE_STAPEL', 'warnung', 'Stapel mit unklarem Zustand: KI-Scan beenden und erneut pruefen.', len(lage['unklar']))
    if processing is None:
        processing = base.watcher_running(root) is not False
    rest = leftovers(root) if speicher_ok and not processing and not lage['verwaist'] else []
    if rest:
        add('RESTE', 'warnung', 'Zwischendateien einer unterbrochenen Verarbeitung; sie werden nicht mehr gebraucht und koennen '
                                'geloescht werden: ' + ', '.join(archive_location.short_path(root, p) for p in rest[:5])
            + (' ...' if len(rest) > 5 else ''), len(rest))
    halb = len(base.CorrectionJournal(root).incomplete())
    if halb:
        add('OFFENE_KORREKTUREN', 'warnung', 'Unvollstaendig zurueckgestellte Korrektur(en): Reiter Korrekturen.', halb)
    pending = arc.index_pending(root)
    if pending:
        add('INDEX_AUSSTEHEND', 'warnung', 'Indexabgleich ausstehend; wird wiederholt.', len(pending))
    if speicher_ok and db_ok and abweichungen and stand:
        try:
            a = bestandsabweichungen(root, stand)
            if a['fehlt']:
                add('DATEIEN_FEHLEN', 'warnung', 'Archivdateien fehlen (ausserhalb von KI-Scan entfernt): Reiter Archiv '
                                                 '"Fehlende Dateien".', len(a['fehlt']))
            if a['veraendert']:
                add('FREMD_GEAENDERT', 'warnung', 'Archivdateien wurden ausserhalb von KI-Scan veraendert: Abgleich '
                                                  'ausfuehren und pruefen.', len(a['veraendert']))
        except (OSError, base.StorageUnavailable):
            add('ARCHIV_NICHT_LESBAR', 'blockiert', 'Der Archivordner ist nicht vollstaendig lesbar.')
    return {'blockiert': any(b['stufe'] == 'blockiert' for b in out), 'befunde': out}


def _sicherungen(root):
    """Ordner, die verifizierte Kopien von Archivdateien enthalten koennen."""
    root = Path(root)
    return [root / 'Programm' / 'Korrektur-Sicherungen', root / '03_Originale']


def quellen(root, sha, groesse, zusatzordner=None):
    """Sicherungen mit genau diesem Inhalt (SHA-256); zusatzordner: vom Benutzer gewaehlte eigene Sicherung."""
    out = []
    if not sha:
        return out
    for folder in _sicherungen(root) + ([Path(zusatzordner)] if zusatzordner else []):
        for p in sorted(folder.rglob('*.pdf')) if folder.is_dir() else []:
            try:
                if p.stat().st_size == groesse and base.sha256(p) == sha:
                    out.append(p)
            except OSError:
                continue
    return out


def wiederherstellen_vorschau(root, rel, zusatzordner=None):
    root = Path(root)
    a = bestandsabweichungen(root)
    eintrag = next((e for e in a['fehlt'] if e['rel'] == rel), None)
    if eintrag is None:
        moved = next((e for e in a['verschoben'] if e['rel'] == rel), None)
        if moved:
            raise BetriebError('Die Datei wurde verschoben (' + moved['nach'] + '); keine zweite Kopie.')
        raise BetriebError('Die Datei fehlt nicht.')
    ziel = arc.fertig(root) / rel
    if ziel.exists():
        raise BetriebError('Am bisherigen Ort liegt eine andere Datei; sie wird nicht ueberschrieben.')
    found = quellen(root, eintrag['sha'], eintrag['groesse'], zusatzordner)
    if not found:
        raise BetriebError('Keine Sicherung mit identischem Inhalt vorhanden. Eigenen Sicherungsordner waehlen oder manuell '
                           'klaeren (Originalscans in 03_Originale).')
    return {'rel': rel, 'ziel': str(ziel), 'quelle': str(found[0]), 'sha': eintrag['sha']}


def wiederherstellen(root, vorschau):
    """Genau die bestaetigte Vorschau ausfuehren (ruecknehmbar). Rueckgabe: Korrektur-ID."""
    root = Path(root)
    base.assert_writable(root)
    ziel, quelle = Path(vorschau['ziel']), Path(vorschau['quelle'])
    if ziel != arc.fertig(root) / vorschau['rel']:
        raise BetriebError('Vorschau passt nicht zur Installation')
    with base.CorrectionJournal(root).transaction('wiederherstellung', vorschau['rel']) as tx:
        if ziel.exists() or not quelle.is_file() or base.sha256(quelle) != vorschau['sha']:
            raise arc.PlanOutdated('Lage seit der Vorschau geaendert; bitte erneut pruefen.')
        ziel.parent.mkdir(parents=True, exist_ok=True)
        data = quelle.read_bytes()
        with open(ziel, 'xb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tx.created(ziel)
        if base.sha256(ziel) != vorschau['sha']:
            raise BetriebError('Pruefung nach der Wiederherstellung fehlgeschlagen')
        kdb.kv_set(root, 'vermisst', vorschau['rel'], kdb.MISSING)
        corr = tx.id
    return corr


# ---------------------------------------------------------------- Vollsicherung und Rueckstellprobe (K22-07, W11)
VOLL_ORDNER = ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', 'Programm')
MANIFEST = 'manifest.json'


def files_to_back_up(root):
    """Alle zu sichernden Dateien; ohne Sperr-, Temp- und Datenbankdateien (die Datenbank kommt ueber die Backup-API),
    je mit ihrem Platz in der Sicherung. Das Archiv kommt als 01_Fertig hinein."""
    def fehler(exc):
        raise base.StorageUnavailable('Ordner nicht lesbar: ' + type(exc).__name__)
    for name in VOLL_ORDNER:
        folder = arc.fertig(root) if name == archive_location.DEFAULT else Path(root) / name
        if not folder.is_dir():
            continue
        for wurzel, dirs, namen in os.walk(base.lang(folder), onerror=fehler):
            dirs[:] = [d for d in dirs if not d.startswith('.staging') and d != '__pycache__']
            for n in namen:
                if n.endswith('.lock') or n.startswith(kdb.path(root).name):
                    continue
                yield Path(wurzel) / n, (Path(name) / Path(wurzel).relative_to(base.lang(folder)) / n).as_posix()


def vollsicherung(root, ziel, fortschritt=None):
    """Vollstaendige Sicherung des Bestands in einen NEUEN Unterordner von ziel. Jede Kopie wird per SHA-256 geprueft.
    Es wird nichts ueberschrieben. Rueckgabe: Sicherungsordner."""
    root, ziel = Path(root).resolve(), Path(ziel).resolve()
    if any(ziel.is_relative_to(ordner) for ordner in (root, arc.fertig(root).resolve())):
        raise BetriebError('Die Sicherung muss ausserhalb der Installation und ihres Archivs liegen.')
    if not (root / 'Programm').is_dir():
        raise BetriebError('Keine Installation: ' + str(root))
    pr = startpruefung(root, abweichungen=False)
    if pr['blockiert']:
        raise BetriebError('Bestand nicht vollstaendig erreichbar: ' + '; '.join(b['text'] for b in pr['befunde']))
    target = ziel / ('KI-Scan-Vollsicherung-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    with base.write_lock(root, base.LOCK_TIMEOUT_UI):
        files = list(files_to_back_up(root))
        db = kdb.path(root)
        base._platz(ziel, sum(f.stat().st_size for f, _rel in files) + (db.stat().st_size * 2 if db.is_file() else 0))
        target.mkdir(parents=True, exist_ok=False)
        try:
            folder_access.restrict(target)      # before the first document is there
        except (OSError, subprocess.SubprocessError):       # for example a disk without access rights
            print('Hinweis: ' + folder_access.HINT.format(target))
        manifest = {'build': base.BUILD, 'zeit': dt.datetime.now().astimezone().isoformat(timespec='seconds'), 'dateien': {},
                    'datenbank': '', 'vollstaendig': False}
        manifest['archivordner'] = str(arc.fertig(root))       # where the documents under 01_Fertig came from
        for n, (f, rel) in enumerate(files, 1):
            out = target / rel
            os.makedirs(base.lang(out.parent), exist_ok=True)
            sha = base.sha256(f)
            shutil.copy2(f, base.lang(out))
            if base.sha256(out) != sha:
                raise BetriebError('Kopie fehlerhaft: ' + rel)
            manifest['dateien'][rel] = sha
            if fortschritt and n % 50 == 0:
                fortschritt(n, len(files))
        if db.is_file():
            copy = kdb.backup(root, 'voll', dest=target / '_datenbank')
            os.replace(copy, target / 'Programm' / db.name)
            shutil.rmtree(target / '_datenbank', ignore_errors=True)
            manifest['datenbank'] = 'Programm/' + db.name
            manifest['dateien'][manifest['datenbank']] = base.sha256(target / 'Programm' / db.name)
        manifest['vollstaendig'] = True
        base.atomic_json(target / MANIFEST, manifest)
    return target


def rueckstellprobe(sicherung, arbeitsordner):
    """Sicherung in einen leeren, separaten Ordner zurueckspielen und pruefen: Hashes, Datenbankintegritaet,
    Fremdschluessel, Volltextsuche, Dokumentzahl. Der Bestand und die Sicherung werden nicht veraendert.
    Rueckgabe: Bericht {'ok': bool, 'fehler': [...], ...}."""
    sicherung, arbeit = Path(sicherung), Path(arbeitsordner)
    manifest = base.read_json(sicherung / MANIFEST, {}) or {}
    bericht = {'ok': False, 'fehler': [], 'dateien': 0, 'dokumente_archiv': 0, 'dokumente_index': None, 'suchprobe': None}
    if not manifest.get('vollstaendig'):
        bericht['fehler'].append('Sicherung unvollstaendig (kein gueltiges Manifest)')
        return bericht
    if arbeit.exists() and any(arbeit.iterdir()):
        raise BetriebError('Der Ordner fuer die Rueckstellprobe muss leer sein.')
    root, archiv = arbeit / 'KI-Scan', arbeit / 'Archiv'
    for ordner in (archiv, *(root / name for name in VOLL_ORDNER if name != archive_location.DEFAULT)):
        ordner.mkdir(parents=True, exist_ok=True)
    for rel, sha in manifest['dateien'].items():
        oben, _, rest = rel.partition('/')
        src, dst = sicherung / rel, archiv / rest if oben == archive_location.DEFAULT else root / rel
        if not os.path.isfile(base.lang(src)):
            bericht['fehler'].append('fehlt in der Sicherung: ' + rel)
            continue
        os.makedirs(base.lang(dst.parent), exist_ok=True)
        shutil.copy2(base.lang(src), base.lang(dst))
        if base.sha256(dst) != sha:
            bericht['fehler'].append('Hash abweichend: ' + rel)
        else:
            bericht['dateien'] += 1
    archive_location.write(root, archiv)        # nicht der Ort aus der Sicherung: das echte Archiv bleibt unberuehrt
    pdfs = [p for p in base.walk_pdfs(arc.fertig(root)) if not arc.is_temp(p)]
    bericht['dokumente_archiv'] = len(pdfs)
    if manifest.get('datenbank'):
        try:
            bericht['fehler'] += ['Datenbank: ' + p for p in kdb.check(root, full=True)]
            with kdb.connect(root) as con:
                if con.execute('PRAGMA foreign_key_check').fetchall():
                    bericht['fehler'].append('Datenbank: Fremdschluesselfehler')
                rows = con.execute('SELECT rel, text FROM dokumente').fetchall()
            bericht['dokumente_index'] = len(rows)
            verwaist = [r['rel'] for r in rows if not (arc.fertig(root) / r['rel']).is_file()]
            if verwaist:
                bericht['fehler'].append(f'Indexeintraege ohne Datei: {len(verwaist)}')
            probe = next(((r['rel'], w) for r in rows for w in (r['text'] or '').split() if len(w) >= 5 and w.isalpha()), None)
            if probe:
                bericht['suchprobe'] = probe[0] in kdb.fulltext(root, probe[1])
                if not bericht['suchprobe']:
                    bericht['fehler'].append('Volltextsuche findet das Probedokument nicht')
        except Exception as exc:
            bericht['fehler'].append('Datenbank nicht lesbar: ' + type(exc).__name__)
    bericht['ok'] = not bericht['fehler']
    return bericht



# ---------------------------------------------------------------- K22 (W24): Abgleich Datei - Index - XMP - Suche
def _leer(v):
    """F28: fehlender Schluessel, None und Leerzeichen sind derselbe leere Wert."""
    return '' if v is None else str(v).strip()


def dokument_pruefen(root, rel, erwartet_id=None):
    """Prueft ein Archivdokument gegen Datei, Index, XMP, Pfadangabe, Dateiname, ID, Volltextsuche und offene Vermerke.
    Rueckgabe: Liste von Codes (leer = vollstaendig konsistent). Aendert nichts."""
    root = Path(root)
    p = arc.fertig(root) / rel
    if not p.is_file():
        return ['DATEI_FEHLT']
    out = []
    e = kdb.documents(root, with_text=False).get(rel)
    if not e:
        return ['INDEX_FEHLT']
    if e.get('sha') != base.sha256(p):
        out.append('INDEX_SHA_ABWEICHEND')
    x = arc.xmp_fields(_xml(p))
    ix = e.get('xmp') or {}
    abweichend = sorted(k for k in arc.INDEX_KEYS if _leer(x.get(k)) != _leer(ix.get(k)))   # der Index fuehrt diese Felder
    if abweichend:
        out.append('INDEX_XMP_ABWEICHEND:' + ','.join(abweichend))
    if not arc.doc_id(x):
        out.append('ID_FEHLT')
    elif erwartet_id and arc.doc_id(x) != erwartet_id:
        out.append('ID_ANDERS')
    ordner = Path(rel).parent.as_posix()
    if _leer(x.get('archivePath')) and x['archivePath'].strip() != ordner:
        out.append('XMP_PFAD_ABWEICHEND')
    datum = arc.full_date(x.get('documentdate'))
    if datum and datum != '0000-00-00' and naming.name_date(Path(rel).name) != arc.expected_name_date(x):
        out.append('DATEINAME_DATUM_ABWEICHEND')
    wort = next((w for w in kdb.fold_text(Path(rel).stem).split() if len(w) > 3), '')
    if wort and rel not in (kdb.fulltext(root, wort) or set()):
        out.append('SUCHE_FINDET_NICHT')
    if rel in arc.index_pending(root):
        out.append('INDEXABGLEICH_AUSSTEHEND')
    return out


def _xml(path):
    import pymupdf
    with pymupdf.open(path) as d:
        return d.get_xml_metadata()


# ---------------------------------------------------------------- K22 (W25): Fehler und offene Punkte an einer Stelle
def fehleruebersicht(root):
    """[{zeit, gruppe, ursache, prio, status, aktion, loesung, datei, wiederholen}] - offen, blockiert, erledigt.
    Nur lesend; die Historie bleibt in den Journalen erhalten."""
    root = Path(root)
    out = []

    def add(zeit, gruppe, ursache, prio, status, aktion, loesung, datei='', wiederholen='', kennung=''):
        out.append({'zeit': zeit or '', 'gruppe': gruppe, 'ursache': ursache, 'prio': prio, 'status': status,
                    'aktion': aktion, 'loesung': loesung, 'datei': datei, 'wiederholen': wiederholen, 'kennung': kennung})
    jetzt = dt.datetime.now().astimezone().isoformat(timespec='seconds')
    for b in startpruefung(root)['befunde']:
        if b['code'] in ('INDEX_AUSSTEHEND', 'OFFENE_STAPEL'):
            continue                     # unten je Fall
        add(jetzt, 'Start und Bestand', f"{b['text']} ({b['anzahl']})", 'hoch', 'blockiert' if b['stufe'] == 'blockiert' else 'offen',
            'nichts veraendert', 'Fehlende Dateien wiederherstellen' if b['code'] == 'DATEIEN_FEHLEN' else 'siehe Text',
            wiederholen='wiederherstellen' if b['code'] == 'DATEIEN_FEHLEN' else '', kennung=b['code'])
    for p in base.open_batches(root):
        zustand = base.batch_state(root, p)
        if zustand in ('aktiv', 'beendet'):
            continue
        d = base.read_json(p, {}) or {}
        fertig_n = sum(1 for t in (d.get('teile') or {}).values() if t.get('status') == 'veroeffentlicht')
        add(d.get('gestartet'), 'Verarbeitung', 'Stapel unterbrochen' if zustand == 'verwaist' else 'Stapel: Zustand unklar',
            'hoch', 'offen', f'{fertig_n} Teil(e) bereits abgelegt; Original und Eingang unveraendert',
            'Fortsetzen oder als geklaert markieren' if zustand == 'verwaist' else 'KI-Scan beenden und erneut pruefen',
            wiederholen='fortsetzen' if zustand == 'verwaist' else '', kennung=p.stem)
    for e in base.CorrectionJournal(root).entries():
        st = e.get('status', '')
        if st in base.FINAL_BAD.values():
            add(e.get('zeit'), 'Korrektur', f"{e.get('art')}: {e.get('fehler', 'Fehler')}, Rueckstellung unvollstaendig", 'hoch', 'offen',
                'Sicherungen der betroffenen Dateien vorhanden', 'Reiter Korrekturen: Ruecknahme pruefen', kennung=e['id'])
        elif st in (base.FINAL_OK['fehler'], base.FINAL_OK['abbruch']):
            add(e.get('zeit'), 'Korrektur', f"{e.get('art')}: {e.get('fehler', 'abgebrochen')}", 'niedrig', 'erledigt',
                'vollstaendig zurueckgestellt, keine Aenderung', 'bei Bedarf erneut ausfuehren', kennung=e['id'])
    for rel, v in arc.index_pending(root).items():
        add(v.get('zeit'), 'Index', f"Suchindex noch nicht abgeglichen ({v.get('grund', '')})", 'mittel', 'offen',
            'Datei selbst ist geschrieben', 'erneut abgleichen', datei=rel, wiederholen='index', kennung=rel)
    import ki_scan_actions as actions
    for r in actions.requests(root, ('fehlgeschlagen', 'quelle_geaendert', 'angefordert')):
        if r.get('status') == 'angefordert' and not r.get('blockiert'):
            continue
        status = 'blockiert' if r.get('status') == 'angefordert' else 'offen'
        add(r.get('geaendert') or r.get('zeit'), 'Neuanalyse', r.get('fehler') or r.get('blockiert') or 'Quelle geaendert', 'mittel',
            status, 'Archivdokument unveraendert', 'erneut anfordern', datei=r.get('rel', ''), wiederholen='neuanalyse', kennung=r['id'])
    pruefen = root / '02_Pruefen'
    for p in sorted(pruefen.glob('*.pdf')) if pruefen.is_dir() else []:
        rec = base.read_json(p.with_suffix(base.REVIEW_SUFFIX), {}) or {}
        zeit = dt.datetime.fromtimestamp(p.stat().st_mtime).astimezone().isoformat(timespec='seconds')
        add(zeit, 'Pflichtpruefung', rec.get('grund') or rec.get('grund_code') or 'Pruefung noetig', 'mittel', 'offen',
            'Dokument liegt unveraendert in 02_Pruefen', 'Reiter Pflichtpruefung', datei='02_Pruefen/' + p.name, kennung=p.name)
    reihe = {'blockiert': 0, 'offen': 1, 'erledigt': 2}
    prio = {'hoch': 0, 'mittel': 1, 'niedrig': 2}
    out.sort(key=lambda x: x['zeit'], reverse=True)
    out.sort(key=lambda x: (reihe[x['status']], prio[x['prio']]))
    return out


# ---------------------------------------------------------------- K22-12: lokaler Detailbericht
def detailbericht(root):
    """Lokaler Bericht mit Build, Arbeitsmodus, Laufzeiten, Konfliktgruenden, betroffenen Feldern, Ruecknahmen und
    Indexstatus. Enthaelt Dateinamen und ist NICHT zum Weitergeben gedacht (dafuer: Diagnose-Export). Keine
    Dokumentinhalte. Rueckgabe: Pfad der neuen Datei (ueberschreibt nie)."""
    import ki_scan_bestand as best
    root = Path(root)
    now = dt.datetime.now().astimezone()
    settings = base.load_settings(root)
    lines = ['KI-Scan Detailbericht - NUR LOKAL (enthaelt Dateinamen; zum Weitergeben den Diagnose-Export verwenden)',
             f'Erstellt: {now.isoformat(timespec="seconds")}',
             f'Build: {base.BUILD}',
             f'Arbeitsmodus: {base.installation_art(root)}; KI-Scan laeuft: {"ja" if base.watcher_running(root) else "nein"}',
             f'Modellstrategie: {settings.get("modell_strategie")}; OCR: {settings.get("ocr_strategie")}', '',
             'NEUANALYSEN (Status, Dauer, Umfang, Konflikte)']
    for r in sorted(best.records(root), key=lambda r: r.get('zeit', '')):
        new = r.get('neu') or {}
        konflikte = ', '.join(f"{k.get('feld', '?')}" + (f" (Seite {k['seite']})" if k.get('seite') else '')
                              for k in new.get('konflikte') or [])
        lines.append(f"- {r.get('rel', '')}: {r.get('status', '')}; Dauer {r.get('dauer_s', '-')} s; Umfang "
                     f"{', '.join(r.get('felder') or ['alle Felder'])}; Status Analyse {new.get('status', '-')}"
                     + (f"; Konfliktfelder: {konflikte}" if konflikte else '')
                     + (f"; Grund: {new['grund']}" if new.get('grund') else '')
                     + (f"; Fehler: {r['fehler']}" if r.get('fehler') else ''))
    lines += ['', 'KORREKTUREN MIT RUECKSTELLUNG ODER RUECKNAHME']
    final = set(base.FINAL_OK.values()) | set(base.FINAL_BAD.values())
    for e in base.CorrectionJournal(root).entries():
        if e.get('status') in final:
            lines.append(f"- {e.get('zeit', '')} {e.get('art', '')}: {e.get('status')} ({e.get('fehler', '')})")
    pending = arc.index_pending(root)
    lines += ['', 'INDEX', f'Ausstehende Abgleiche: {len(pending)}']
    lines += [f"- {rel}: {v.get('grund', '')}" for rel, v in pending.items()]
    lines += ['', 'FEHLER UND OFFENE PUNKTE']
    lines += [f"- [{x['status']}/{x['prio']}] {x['gruppe']}: {x['ursache']} {x['datei']} -> {x['loesung']}"
              for x in fehleruebersicht(root) if x['status'] != 'erledigt']
    folder = root / '06_Bewertung'
    folder.mkdir(exist_ok=True)
    path = folder / f"Detailbericht_{now.strftime('%Y%m%d-%H%M%S')}.txt"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"Detailbericht_{now.strftime('%Y%m%d-%H%M%S')}_{n}.txt"
    with path.open('x', encoding='utf-8-sig', newline='\r\n') as f:
        f.write('\n'.join(lines) + '\n')
    return path
