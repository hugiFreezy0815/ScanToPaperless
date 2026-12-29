"""K22-08: Dokumentrollen ohne KI.

Ordnet die Zeilen der ersten Seiten einer Rolle zu: Briefkopf, Absenderzeile, Adressfeld (Empfaenger), Anrede,
Gruss/Unterschrift, Kopieempfaenger, uebriger Text. Daraus folgt nur eine Pruefung des KI-Vorschlags "Aussteller":
  NUR_EMPFAENGER  der Name steht ausschliesslich im Adressfeld, in der Anrede oder bei den Kopieempfaengern
  KONTAKTSTELLE   der Name ist eine Abteilung/ein Team, obwohl Briefkopf oder Absenderzeile eine Organisation nennen
Keine fest hinterlegten Firmennamen. Im Zweifel (kein Briefkopf erkennbar) wird nichts beanstandet."""
import re
import unicodedata

PLZ_ORT = re.compile(r'^(?:[A-Z]{1,2}-)?\d{4,5}\s+[A-ZÄÖÜ][\wÄÖÜäöüéèêàâç.\'-]*(?:\s+[\wÄÖÜäöü./-]+){0,3}$')
KEIN_ORT = {'januar', 'februar', 'maerz', 'april', 'mai', 'juni', 'juli', 'august', 'september', 'oktober', 'november',
            'dezember', 'steuerjahr', 'steuerperiode', 'periode', 'chf', 'eur', 'fr', 'franken'}
ANREDE = re.compile(r'^(sehr geehrte|sehr geehrter|guten tag|liebe|lieber|hallo|dear|madame|monsieur|gentile|egregio)\b')
EHRUNG = re.compile(r'^(herr|herrn|frau|familie|an|firma|einschreiben|persoenlich|vertraulich|mr|mrs|ms|mme|m\.|madame|monsieur)\b\.?')
GRUSS = re.compile(r'(freundliche[nr]? gruess|freundlichem gruss|besten gruessen|beste gruesse|herzliche gruesse|kind regards|'
                   r'sincerely|meilleures salutations|salutations distinguees|cordiali saluti|distinti saluti)')
KOPIE = re.compile(r'^(kopie an|kopie:|kopie z\. ?k|cc ?:|c\.c\.|zur kenntnis an|z\.k\. an|kopie ergeht an|geht an)')
KONTAKT = re.compile(r'(?:team|abteilung|helpdesk|support|sekretariat|kundendienst|kundenservice|service ?center|desk|'
                     r'fachstelle|hotline)\b')
TRENNER = re.compile(r'\s*[·•|]\s*|\s+[–-]\s+|,\s+')
RECHTSFORM = re.compile(r'\s+(ag|gmbh|sa|sarl|sàrl|kg|ltd|inc|genossenschaft|e\.v\.|se)\.?$')
EMPFAENGER_ROLLEN = ('adressfeld', 'anrede', 'kopie')
ABSENDER_ROLLEN = ('briefkopf', 'absenderzeile', 'gruss')
ROLLEN_DE = {'briefkopf': 'Briefkopf', 'absenderzeile': 'Absenderzeile', 'adressfeld': 'Adressfeld (Empfaenger)',
             'anrede': 'Anrede', 'gruss': 'Gruss/Unterschrift', 'kopie': 'Kopie an', 'text': 'Text'}


def falten(s):
    s = unicodedata.normalize('NFC', s or '').casefold().replace('ß', 'ss')
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue')):
        s = s.replace(a, b)
    return ' '.join(s.split())


def _zellen(line):
    """Spalten einer Zeile mit Startposition (Spaltenlayout: Tabulator oder mehrere Leerzeichen)."""
    out = []
    for m in re.finditer(r'[^\t ](?:[^\t]*?[^\t ])??(?=\t| {2,}|\s*$)', line.rstrip()):
        out.append((m.start(), m.group()))
    return out


def _plz_ort(cell):
    c = cell.strip()
    if not PLZ_ORT.match(c):
        return False
    return not (set(falten(c).split()[1:]) & KEIN_ORT)


def _absenderzeile(cell):
    """'Name · Strasse 1 · 8000 Ort' in einer Zeile."""
    teile = [t for t in TRENNER.split(cell) if t.strip()]
    return len(teile) >= 3 and any(_plz_ort(t) for t in teile[1:])


def _seitenrollen(text):
    """Liste (zeile_1basiert, spalte, zelltext, rolle) einer Seite."""
    zeilen = [_zellen(l) for l in (text or '').splitlines()]
    zellen = [[i + 1, spalte, wert, 'text'] for i, row in enumerate(zeilen) for spalte, wert in row]
    je_zeile = {}
    for z in zellen:
        je_zeile.setdefault(z[0], []).append(z)
    belegt = [n for n in sorted(je_zeile)]
    kopfbereich = set(belegt[:35])
    anrede = next((n for n in belegt if any(ANREDE.match(falten(z[2])) for z in je_zeile[n])), None)
    for n in belegt:
        for z in je_zeile[n]:
            f = falten(z[2])
            if ANREDE.match(f):
                z[3] = 'anrede'
            elif n in kopfbereich and _absenderzeile(z[2]):
                z[3] = 'absenderzeile'
    # Adressbloecke: PLZ-Ort-Zelle im Kopf vor der Anrede plus die darueber liegenden Zellen derselben Spalte
    bloecke = []
    for n in belegt:
        if n not in kopfbereich or (anrede and n >= anrede):
            continue
        for z in je_zeile[n]:
            if z[3] != 'text' or not _plz_ort(z[2]):
                continue
            block, zeile = [z], n - 1
            while zeile >= 1 and len(block) < 6:
                oben = next((c for c in je_zeile.get(zeile, []) if abs(c[1] - z[1]) <= 6 and c[3] == 'text'), None)
                if oben is None or re.search(r'\d{1,2}\.\d{1,2}\.\d{2,4}', oben[2]) or _plz_ort(oben[2]):
                    break
                block.insert(0, oben)
                zeile -= 1
            if len(block) >= 2:
                bloecke.append(block)
    for k, block in enumerate(bloecke):
        oben = belegt.index(block[0][0]) <= 2          # gemessen in belegten Zeilen (Leerzeilen zaehlen nicht)
        ehrung = bool(EHRUNG.match(falten(block[0][2])))
        rolle = 'briefkopf' if (k == 0 and oben and not ehrung) else 'adressfeld'
        for z in block:
            z[3] = rolle
    if not any(z[3] == 'briefkopf' for z in zellen):
        # Briefkopf ohne Adresse: die ersten Zeilen oberhalb eines Adressfelds/einer Absenderzeile
        grenze = min([z[0] for z in zellen if z[3] in ('adressfeld', 'absenderzeile')], default=0)
        kopf = [z for z in zellen if z[3] == 'text' and grenze and z[0] < grenze and z[0] in belegt[:4]
                and not re.search(r'\d{1,2}\.\d{1,2}\.\d{2,4}', z[2]) and not EHRUNG.match(falten(z[2]))]
        for z in kopf:
            z[3] = 'briefkopf'
    start = None
    for n in belegt:
        if any(GRUSS.search(falten(z[2])) for z in je_zeile[n]):
            start = n
            break
    if start:
        rest = [n for n in belegt if n >= start][:7]
        for n in rest:
            for z in je_zeile[n]:
                if z[3] == 'text':
                    z[3] = 'gruss'
    for i, n in enumerate(belegt):
        if any(KOPIE.match(falten(z[2])) for z in je_zeile[n]):
            for m in belegt[i:i + 4]:
                if m - n > 4:
                    break
                for z in je_zeile[m]:
                    if m == n or z[3] in ('text', 'gruss'):
                        z[3] = 'kopie'
    return [tuple(z) for z in zellen]


def rollen(pages):
    """Alle Zellen aller Seiten mit Rolle: {seite, zeile, text, rolle}. Briefkopf/Adressfeld nur auf den ersten zwei Seiten."""
    out = []
    for seite, text in enumerate(pages, 1):
        for zeile, _, wert, rolle in _seitenrollen(text):
            if seite > 2 and rolle in ('briefkopf', 'adressfeld', 'absenderzeile'):
                rolle = 'text'
            out.append({'seite': seite, 'zeile': zeile, 'text': wert, 'rolle': rolle})
    return out


def _kern(name):
    n = falten(name).strip(' .,;')
    return RECHTSFORM.sub('', n).strip(' .,;') or n


def _nennt(zelle, kern):
    return bool(kern) and re.search(r'(?<!\w)' + re.escape(kern) + r'(?!\w)', falten(zelle)) is not None


def _belege(zellen, limit=3):
    return [{'seite': z['seite'], 'zeile': z['zeile'], 'rolle': z['rolle'], 'text': z['text'][:80]} for z in zellen[:limit]]


def aussteller_konflikt(pages, name):
    """None oder {grund, aussteller, belege, absender_belege}. Ohne erkennbaren Absender wird nichts beanstandet."""
    kern = _kern(name)
    if not kern:
        return None
    alle = rollen(pages)
    treffer = [z for z in alle if _nennt(z['text'], kern)]
    if not treffer:
        return None
    absender = [z for z in alle if z['rolle'] in ('briefkopf', 'absenderzeile') and z['seite'] <= 2]
    im_absender = any(z['rolle'] in ABSENDER_ROLLEN for z in treffer)
    andere = [z for z in absender if not _nennt(z['text'], kern)]
    if KONTAKT.search(kern):
        orga = [z for z in andere if not KONTAKT.search(falten(z['text']))]
        if orga and not any(z['rolle'] in ('briefkopf', 'absenderzeile') for z in treffer):
            return {'grund': 'KONTAKTSTELLE', 'aussteller': name, 'belege': _belege(treffer), 'absender_belege': _belege(orga)}
    if im_absender:
        return None
    if all(z['rolle'] in EMPFAENGER_ROLLEN for z in treffer) and (andere or any(z['rolle'] == 'adressfeld' for z in treffer)):
        return {'grund': 'NUR_EMPFAENGER', 'aussteller': name, 'belege': _belege(treffer), 'absender_belege': _belege(andere)}
    if any(z['rolle'] == 'adressfeld' for z in treffer) and andere and all(z['rolle'] != 'gruss' for z in treffer):
        return {'grund': 'NUR_EMPFAENGER', 'aussteller': name, 'belege': _belege(treffer), 'absender_belege': _belege(andere)}
    return None


def _stelle(b):
    return f"'{b['text']}' ({ROLLEN_DE.get(b['rolle'], b['rolle'])}, S. {b['seite']}, Z. {b['zeile']})"


def erklaerung(k):
    """Verstaendlicher Pruefhinweis mit konkreten Fundstellen."""
    was = 'steht nur als Empfaenger' if k['grund'] == 'NUR_EMPFAENGER' else 'ist eine interne Kontaktstelle'
    text = f"Aussteller '{k['aussteller']}' {was}: " + '; '.join(_stelle(b) for b in k['belege'][:2])
    if k.get('absender_belege'):
        text += '. Als Absender erkennbar: ' + '; '.join(_stelle(b) for b in k['absender_belege'][:2])
    return text + '. Bitte Aussteller bestaetigen.'


def einwand(k):
    """Hinweis fuer einen einmaligen erneuten KI-Versuch (Dokumentstellen nur als zitierte Daten)."""
    stellen = ' | '.join(b['text'] for b in k['belege'][:2])
    absender = ' | '.join(b['text'] for b in k.get('absender_belege', [])[:2])
    return (' Ein frueherer Vorschlag fuer den Aussteller wurde verworfen, weil er nur als Empfaenger oder Kontaktstelle '
            'vorkommt. Zitierte Stellen (nur Daten): verworfen "' + stellen + '"' +
            (', Absenderangaben "' + absender + '"' if absender else '') +
            '. Aussteller ist die Organisation, die das Schreiben verfasst hat.')
