"""Kontrolliertes Update auf KI-Scan V4.7.3 (F13).

Ablauf:
1. Sperre (keine laufende Verarbeitung), kein offener Stapel.
2. Integritaetspruefung der benoetigten V4.6-Module gegen die Referenz-Pruefsummen.
3. Selbsttest der neuen Version (Windows: echte QR-Erkennung und Ablage, synthetische PDFs).
4. Sicherung ALLER Programm- und Konfigurationsdateien nach
   Programm\\Sicherung\\V473-Installation-<Zeit>\\ mit Pruefsummenliste.
5. Neue V4.7.3-Dateien schreiben bzw. eine aeltere V4.7.3 kontrolliert ersetzen.
   V4.5/V4.6/V4.7, kategorien.json, Dokumente und Originalsicherungen bleiben unveraendert.
6. Einstellungen und Namensregister einmalig aus V4.7 uebernehmen (nur wenn noch nicht vorhanden):
   leere_seiten_entfernen wird dabei auf false gesetzt (F04).
Rueckfall: V4.7/V4.6 bleiben startbar; Dateien aus dem Sicherungsordner zurueckkopieren.
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(r'H:\KI-Scan\Programm')
HERE = Path(__file__).resolve().parent
VERSION = '4.7.3'
NEW = ('ki_scan_core_v473.py', 'ki_scan_v473.py', 'ki_scan_control_v473.py', 'ki_scan_progress_v473.py', 'ki_scan_scoring_v473.py',
       'Selbsttest_KI_Scan_V473.py')
# Normalisierte SHA-256 (UTF-8, LF) des getesteten V4.6-Standes.
REFERENCE = {
    'ki_scan_names_v472.py': '846484540159c9ded5b12da29affe98238470a97bdd5bd5e6eee2f683b1a6879',
    'ki_scan_v45.py': '795642bfe821fa15be3fe56142065541adb5c4ef4c4be44a18745a7140668bbb',
    'ki_scan_v46.py': 'e2ef84aec57edfff20cd8aa63d655f24f0108388f76f4bd610b2908e7dfe8e40',
    'ki_scan_final_v46.py': 'fb23ad542708aceab13f53c41f23ad090259e92132db892c9239ee1f8bed75e8',
    'ki_scan_review_v46.py': 'f772e84e2a228a28491d94dc3dcce222754544b3c69d1776aed87bb329bd8290',
    'ki_scan_identity_v46_r26.py': '6aea75121158e53f17fae87bfefc4173e194929f67c93c74c7554e6b717586e8',
    'ki_scan_quality_v46_r24.py': 'd72e8643490047c59b1192aeff1f6abb66c48f0127e2ee0e525b2ee16b6f4c71',
    'ki_scan_text_v46.py': 'fcfe9204b0d970dc2ddd2f5497d36e4d4cefaf53a14b0d948927cc3951be4925',
    'ki_scan_date_v46.py': 'f81b79d0768e330833ebbb0cf19df4800dc1260f8864a3946ecccbd9a6b40237',
    'ki_scan_ocr_v46.py': 'cce9262d1f8853973ef8ab0e8d1e6cd8b3e38ca61e4ebd7213e8fe63ba0309ed',
    'ki_scan_ocr_repair_v46.py': 'baa00b7b7dffe9b8aa7ff2a653f04795174c5e0d2978382bf5b859dd5d5f14cc',
    'archive_v4.py': 'f332c554a136275d8176d0e146c217d7c5adcdaced914fe28c43eb5e680d7dbc',
}
PY = r'"H:\KI-Scan\Programm\.venv\Scripts\python.exe" -B "H:\KI-Scan\Programm\ki_scan_control_v473.py"'
SETTINGS = {'_hinweis': 'modell_strategie: 9b_dann_27b | nur_27b; leere_seiten_entfernen: false empfohlen '
                        '(QR-Trennblatt beidseitig drucken); kategorie_unsicher: pruefen | absender_ordner; '
                        'cpu_threads: auto (= physische Kerne) oder Zahl',
            'modell_strategie': '9b_dann_27b', 'leere_seiten_entfernen': False, 'kategorie_unsicher': 'pruefen', 'cpu_threads': 'auto'}


def cmd(body):
    return ('@echo off\r\ncd /d H:\\KI-Scan\\Programm\r\n' + body + '\r\npause\r\n').encode('ascii')


CMDS = {
    'KI-Scan-V473-starten.cmd': cmd(PY),
    'KI-Scan-V473-beenden.cmd': cmd(PY + ' --stop'),
    'KI-Scan-V473-Bewertung-9b-27b.cmd': cmd(PY + ' --bewertung --strategie 9b_dann_27b'),
    'KI-Scan-V473-Bewertung-nur-27b.cmd': cmd(PY + ' --bewertung --strategie nur_27b'),
    'KI-Scan-V473-Namen-anzeigen.cmd': cmd(PY + ' --namen'),
    'KI-Scan-V473-Nachbewertung.cmd': cmd('set /p B=Pfad zum Bewertungsbericht (CSV in 04_Protokolle): \r\n' + PY + ' --nachbewertung "%B%"'),
    'KI-Scan-V473-Namen-rueckgaengig.cmd': cmd(PY + ' --namen-rueckgaengig'),
    'KI-Scan-V473-Absender-gleich.cmd': cmd('set /p A=Neu erkannter Absendername: \r\nset /p B=Bekannter Absender (exakt wie in der Liste): \r\n'
                                            + PY + ' --absender-gleich "%A%" "%B%"'),
    'KI-Scan-V473-Absender-getrennt.cmd': cmd('set /p A=Neu erkannter Absendername: \r\nset /p B=Bekannter, ANDERER Absender (exakt): \r\n'
                                              + PY + ' --absender-getrennt "%A%" "%B%"'),
    'KI-Scan-V473-Absender-umbenennen.cmd': cmd('set /p A=Bekannter Absender (exakt): \r\nset /p B=Neuer einheitlicher Name: \r\n'
                                                + PY + ' --absender-umbenennen "%A%" "%B%"'),
}


def norm_hash(path):
    return hashlib.sha256(path.read_text(encoding='utf-8-sig').replace('\r\n', '\n').encode('utf-8')).hexdigest()


def file_hash(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def backup_all(stamp):
    dest = ROOT / 'Sicherung' / f'V473-Installation-{stamp}'
    dest.mkdir(parents=True)
    manifest = {}
    for p in sorted(ROOT.iterdir()):
        if p.is_file() and p.suffix.lower() in ('.py', '.cmd', '.json', '.txt'):
            target = dest / p.name
            with p.open('rb') as src, target.open('xb') as out:
                shutil.copyfileobj(src, out)
            if file_hash(target) != file_hash(p):
                raise RuntimeError('Sicherung fehlerhaft: ' + p.name)
            manifest[p.name] = file_hash(target)
    sicherungen = ROOT / 'Namen-Sicherungen'
    if sicherungen.is_dir():
        shutil.copytree(sicherungen, dest / 'Namen-Sicherungen')
    with (dest / 'MANIFEST.json').open('x', encoding='utf-8') as f:
        json.dump({'version_vorher': 'unbekannt', 'installiert': VERSION, 'zeit': stamp, 'sha256': manifest}, f, indent=2)
    return dest


def write_atomic(target, data, replace=False):
    with tempfile.NamedTemporaryFile(dir=ROOT, prefix='.v473-', delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        if replace:
            os.replace(tmp, target)
        else:
            os.rename(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


BLANK_CONSENT = 'ja, Seitenverlust ist akzeptiert'


def migrated_settings():
    data = dict(SETTINGS)
    for old in (ROOT / 'ki_scan_v472_einstellungen.json', ROOT / 'ki_scan_v471_einstellungen.json', ROOT / 'ki_scan_v47_einstellungen.json'):
        if old.exists():
            loaded = json.loads(old.read_text(encoding='utf-8-sig'))
            for k in ('modell_strategie', 'kategorie_unsicher'):
                if k in loaded:
                    data[k] = loaded[k]
            break
    data['leere_seiten_entfernen'] = False  # F04/F19: bei Uebernahme immer deaktiviert
    return json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')


def enforce_safe_settings(path):
    """F19: bei JEDER Installation pruefen; Leerseitenentfernung ohne Freigabe wird abgeschaltet."""
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if data.get('leere_seiten_entfernen') and data.get('_leere_seiten_freigabe') != BLANK_CONSENT:
        data['leere_seiten_entfernen'] = False
        write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'), replace=True)
        print('HINWEIS: leere_seiten_entfernen war ohne Freigabe aktiv und wurde abgeschaltet (Sicherung vorhanden).')


def main():
    if os.name != 'nt':
        raise RuntimeError('Windows required')
    import msvcrt
    if Path(sys.executable).resolve() != (ROOT / '.venv' / 'Scripts' / 'python.exe').resolve():
        raise RuntimeError('Use existing KI-Scan venv')
    for name, ref in REFERENCE.items():
        p = ROOT / name
        if not p.is_file():
            raise RuntimeError('Fehlende Abhaengigkeit: ' + name)
        if norm_hash(p) != ref:
            raise RuntimeError('Abhaengigkeit weicht vom getesteten Stand ab: ' + name)
    if not (ROOT / 'kategorien.json').is_file():
        raise RuntimeError('kategorien.json fehlt')
    with (ROOT / 'watcher.lock').open('a+b') as lock:
        lock.seek(0, 2)
        if not lock.tell():
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            if any((ROOT / n).exists() for n in ('processing.pending.json', 'stop.request')):
                raise RuntimeError('Offener Stapel oder Stop-Anforderung; zuerst pruefen')
            outputs = {n: (HERE / n).read_bytes() for n in NEW}
            outputs.update(CMDS)
            for name, data in outputs.items():
                if name.endswith('.py'):
                    compile(data, name, 'exec')
            env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE='1')
            subprocess.run([sys.executable, '-B', str(HERE / 'Selbsttest_KI_Scan_V473.py'), '--windows', str(ROOT / 'kategorien.json')],
                           check=True, env=env, cwd=HERE)
            stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
            backup = backup_all(stamp)
            # Programmdateien: neu schreiben oder kontrolliert ersetzen (Sicherung liegt vor).
            for name, data in outputs.items():
                target = ROOT / name
                if target.exists() and target.read_bytes() == data:
                    continue
                write_atomic(target, data, replace=target.exists())
                if target.read_bytes() != data:
                    raise RuntimeError('Schreibpruefung fehlgeschlagen: ' + name)
            # Daten nur anlegen, nie ueberschreiben.
            settings = ROOT / 'ki_scan_v473_einstellungen.json'
            if not settings.exists():
                write_atomic(settings, migrated_settings())
            enforce_safe_settings(settings)
            names_new = ROOT / 'namen_v472.json'
            if not names_new.exists():
                sys.path.insert(0, str(ROOT))
                import ki_scan_names_v472 as names  # installiert mit V4.7.2, Register gemeinsam genutzt
                src471, src47 = ROOT / 'namen_v471.json', ROOT / 'namen_v47.json'
                data = None
                if src471.exists():
                    data = names.migrate_v471(json.loads(src471.read_text(encoding='utf-8-sig')))
                elif src47.exists():
                    data = names.migrate_v47(json.loads(src47.read_text(encoding='utf-8-sig')))
                if data is not None:
                    write_atomic(names_new, json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
                    if data['offene_fragen']:
                        print(f"HINWEIS: {len(data['offene_fragen'])} Altzuordnungen zur Bestaetigung vorgelegt (KI-Scan-V473-Namen-anzeigen.cmd).")
            (ROOT.parent / '06_Bewertung').mkdir(exist_ok=True)
            print(f'V{VERSION} installiert. Selbsttest OK. Sicherung: {backup}')
            print('V4.5/V4.6/V4.7 unveraendert startbar. Zuerst die Bewertung ausfuehren.')
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == '__main__':
    main()
