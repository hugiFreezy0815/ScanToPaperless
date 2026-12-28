"""K20: Werkzeuge nur fuer Selbsttests.

1. Soll/Ist: Alle assert-Anweisungen der KI-Scan-Module werden beim Laden des Selbsttests so uebersetzt, dass ein
   Fehlschlag Stelle, Pruefung, Ist- und Soll-Wert meldet. Die Tests arbeiten nur mit synthetischen Daten.
2. Isolationswache: Jeder Zugriff des Testprozesses auf Daten einer vorhandenen Installation wird festgehalten und
   laesst den Selbsttest fehlschlagen.
"""
import ast
import importlib
import importlib.abc
import importlib.machinery
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODUL = 'Selbsttest_Pruefbericht_V480'
MAX_WERT = 800
_OPS = {ast.Eq: '==', ast.NotEq: '!=', ast.Lt: '<', ast.LtE: '<=', ast.Gt: '>', ast.GtE: '>=', ast.In: 'in', ast.NotIn: 'not in',
        ast.Is: 'is', ast.IsNot: 'is not'}
_OHNE = object()


# ---------------------------------------------------------------- Soll/Ist
def _text(value):
    if isinstance(value, (set, frozenset)):
        s = '{' + ', '.join(sorted(map(repr, value))) + '}'
    else:
        try:
            s = repr(value)
        except Exception as exc:
            s = f'<nicht darstellbar: {type(exc).__name__}>'
    for folder, mark in ((str(HERE), '<PROGRAMM>'), (tempfile.gettempdir(), '<TEMP>')):
        s = s.replace(folder.replace('\\', '\\\\'), mark).replace(folder, mark)
    return s if len(s) <= MAX_WERT else s[:MAX_WERT] + f'... ({len(s)} Zeichen)'


def fehlschlag(stelle, pruefung, op, ist, soll=_OHNE, meldung=_OHNE):
    zeilen = ['', 'PRUEFUNG FEHLGESCHLAGEN', f'  Stelle  : {stelle}', f'  Pruefung: {pruefung}']
    if op in ('in', 'not in'):
        zeilen += [f'  Gesucht : {_text(ist)}', f'  {"Soll in " if op == "in" else "Nicht in"}: {_text(soll)}']
    elif soll is not _OHNE:
        zeilen += [f'  Ist     : {_text(ist)}', f'  Soll    : {"" if op == "==" else op + " "}{_text(soll)}']
    else:
        zeilen += [f'  Ist     : {_text(ist)}', '  Soll    : wahr (erfuellt)']
    if meldung is not _OHNE:
        zeilen.append(f'  Hinweis : {_text(meldung)}')
    raise AssertionError('\n'.join(zeilen))


class _Umschreiben(ast.NodeTransformer):
    def __init__(self, source, datei):
        self.source, self.datei = source, datei

    def visit_Assert(self, node):
        pruefung = ' '.join((ast.get_source_segment(self.source, node) or 'assert').split())[:300]
        return self._pruefen(node.test, node.msg, node, pruefung)

    def _pruefen(self, test, msg, node, pruefung):
        if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):      # nacheinander: zeigt das falsche Glied
            return [s for v in test.values for s in self._pruefen(v, msg, node, pruefung)]

        def name(n, ctx=ast.Load):
            return ast.Name(id=n, ctx=ctx())

        def ruf(op, ist, soll):
            args = [ast.Constant(f'{self.datei}:{node.lineno}'), ast.Constant(pruefung), ast.Constant(op), ist]
            kw = [ast.keyword('soll', soll)] if soll is not None else []
            if msg is not None:
                kw.append(ast.keyword('meldung', msg))       # wird nur beim Fehlschlag ausgewertet
            mod = ast.Call(name('__import__'), [ast.Constant(MODUL)], [])
            return ast.Expr(ast.Call(ast.Attribute(mod, 'fehlschlag', ast.Load()), args, kw))
        if isinstance(test, ast.Compare) and len(test.ops) == 1:
            links, rechts = '_pb_links', '_pb_rechts'
            stmts = [ast.Assign([name(links, ast.Store)], test.left), ast.Assign([name(rechts, ast.Store)], test.comparators[0]),
                     ast.If(ast.UnaryOp(ast.Not(), ast.Compare(name(links), test.ops, [name(rechts)])),
                            [ruf(_OPS[type(test.ops[0])], name(links), name(rechts))], [])]
        else:
            stmts = [ast.Assign([name('_pb_wert', ast.Store)], test),
                     ast.If(ast.UnaryOp(ast.Not(), name('_pb_wert')), [ruf('', name('_pb_wert'), None)], [])]
        for s in stmts:
            ast.copy_location(s, node)
            ast.fix_missing_locations(s)
        return stmts


def uebersetzen(source, pfad):
    tree = _Umschreiben(source, Path(pfad).name).visit(ast.parse(source, pfad))
    return compile(ast.fix_missing_locations(tree), str(pfad), 'exec', dont_inherit=True, optimize=0)


class _Lader(importlib.machinery.SourceFileLoader):
    def get_code(self, fullname):
        path = self.get_filename(fullname)
        return uebersetzen(self.get_data(path).decode('utf-8-sig').replace('\r\n', '\n'), path)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if '.' in fullname or fullname == MODUL or not (HERE / (fullname + '.py')).is_file():
            return None
        return importlib.util.spec_from_file_location(fullname, HERE / (fullname + '.py'),
                                                      loader=_Lader(fullname, str(HERE / (fullname + '.py'))))


# ---------------------------------------------------------------- Isolationswache
BESTANDSORDNER = ('00_Eingang', '01_Fertig', '02_Pruefen', '03_Originale', '04_Protokolle', '05_Temp', '06_Bewertung', 'Sicherungen')
PROGRAMMORDNER = ('Stapel', 'Korrekturen', 'Korrektur-Sicherungen', 'Wiederholungen', 'Pruefabschluss')
VERSTOESSE = []
ERLAUBT = set()          # einzeln freigegebene Dateien (nur fuer die Ladepruefung der uebergebenen Konfiguration)
_EREIGNISSE = {'open', 'os.listdir', 'os.scandir', 'os.remove', 'os.rename', 'os.mkdir', 'os.rmdir', 'sqlite3.connect',
               'shutil.rmtree', 'shutil.copyfile', 'shutil.move'}


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def installationen(here=None):
    """Vorhandene Installationen, deren Daten tabu sind: die, in der die Testdateien liegen, und die Standardinstallation."""
    here = Path(here or HERE)
    out = [p.parent for p in (here, *here.parents) if p.name == 'Programm'][:1]
    if os.name == 'nt':
        out.append(Path(r'H:\KI-Scan'))
    return list(dict.fromkeys(_norm(p) for p in out))


def _bestandsteil(pfad, roots, here):
    """Relativer Teil, wenn pfad Daten einer Installation betrifft, sonst None. Programmcode und Software zaehlen nicht."""
    for root in roots:
        if not pfad.startswith(root + os.sep):
            continue
        teile = pfad[len(root) + 1:].split(os.sep)
        if teile[0] in map(os.path.normcase, BESTANDSORDNER):
            return teile[0]
        if len(teile) >= 2 and teile[0] == os.path.normcase('Programm'):
            eigener_ordner = here != os.path.join(root, teile[0])     # Paket-/Staging-Ordner unterhalb von Programm
            if eigener_ordner and pfad.startswith(here + os.sep):
                return None
            if teile[1] in map(os.path.normcase, PROGRAMMORDNER):
                return 'Programm/' + teile[1]
            if len(teile) == 2 and teile[1].endswith(('.json', '.jsonl', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                if teile[1] == os.path.normcase('Selbsttest_Kategorien_V480.json'):
                    return None
                return 'Programm/' + teile[1]
    return None


# ---------------------------------------------------------------- Windows-Dateinamen (K21)
_VERBOTEN = set('<>:"|?*') | {chr(i) for i in range(32)}
_GERAETENAMEN = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{n}{i}' for n in ('COM', 'LPT') for i in range(1, 10)}


def windows_namensfehler(pfad):
    """Grund, weshalb Windows diesen Pfad ablehnen oder stillschweigend umdeuten wuerde; sonst None."""
    s = os.fsdecode(pfad)
    if s.startswith('\\\\?\\'):
        s = s[4:]
    if len(s) >= 2 and s[1] == ':' and s[0].isalpha():
        s = s[2:]
    for teil in s.replace('\\', '/').split('/'):
        if teil in ('', '.', '..'):
            continue
        if _VERBOTEN & set(teil):
            return 'unzulaessiges Zeichen'
        if teil[-1] in ' .':
            return 'Punkt oder Leerzeichen am Ende'
        if teil.split('.')[0].rstrip().upper() in _GERAETENAMEN:
            return 'reservierter Geraetename'
        if len(teil) > 255:
            return 'Name laenger als 255 Zeichen'
    return None


def wache(here=None, roots=None):
    here = _norm(here or HERE)
    roots = installationen(here) if roots is None else [_norm(r) for r in roots]

    def hook(event, args):
        if event not in _EREIGNISSE:
            return
        # Zugriffe relativ zu einem Verzeichnis-Handle (z.B. beim Aufraeumen von Temp-Ordnern) sind keine Pfade zum cwd
        if event in ('os.remove', 'os.rmdir', 'os.mkdir') and isinstance(args[-1], int) and args[-1] >= 0:
            return
        intern = event == 'open' and len(args) > 1 and args[1] is None       # os.open (auch mit dir_fd)
        if intern and isinstance(args[0], (str, bytes)) and not os.path.isabs(args[0]):
            return
        for a in args[:2 if event in ('os.rename', 'shutil.copyfile', 'shutil.move') else 1]:
            if not isinstance(a, (str, bytes, os.PathLike)):
                continue
            s = os.fsdecode(a)
            if s.startswith('file:'):
                s = s[5:].split('?')[0]
                if len(s) > 3 and s[0] == '/' and s[2] == ':':           # file:/C:/... (SQLite-URI unter Windows)
                    s = s[1:]
            if not s or s == ':memory:':
                continue
            grund = windows_namensfehler(s)     # auch unter Linux: unter Windows wuerde dieser Zugriff scheitern
            if grund:
                VERSTOESSE.append(f'{event}: unter Windows ungueltiger Dateiname ({grund})')
                raise OSError(123, f'Unter Windows ungueltiger Dateiname ({grund}) bei {event}')
            if len(s) > 1000:
                continue
            pfad = _norm(s)
            teil = _bestandsteil(pfad, roots, here)
            if teil and pfad not in ERLAUBT:
                VERSTOESSE.append(f'{event}: {teil}')
    sys.addaudithook(hook)
    return roots


def starten(modul, funktion='_start'):
    """Einstieg eines Selbsttests: Wache einrichten, Modul mit Soll/Ist-Uebersetzung laden, ausfuehren."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='backslashreplace')
        except (AttributeError, ValueError):
            pass
    sys.path.insert(0, str(HERE))
    sys.meta_path.insert(0, _Finder())
    wache()
    try:
        mod = importlib.import_module(modul)
        code = getattr(mod, funktion)()
    except SystemExit:
        raise
    except BaseException as exc:
        sys.stdout.flush()
        print(f'\nSELBSTTEST FEHLGESCHLAGEN: {modul}: {type(exc).__name__}', file=sys.stderr)
        traceback.print_exc()
        raise SystemExit(1)
    if VERSTOESSE:
        print('SELBSTTEST FEHLGESCHLAGEN: Unzulaessige Dateizugriffe (Bestandsdaten oder Windows-Dateinamen):\n  '
              + '\n  '.join(sorted(set(VERSTOESSE))), file=sys.stderr)
        raise SystemExit(1)
    raise SystemExit(code or 0)
