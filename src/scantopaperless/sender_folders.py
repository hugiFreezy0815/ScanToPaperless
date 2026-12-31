"""The folders in a separate archive: one readable folder per sender, optionally with a level per year (#8, ADR-0004).

A sender keeps the folder of its first document, also when its short name changes later. Two senders never share one.
The category is metadata only; it neither names a folder nor keeps a document from being filed.
"""

import re
import unicodedata
from pathlib import Path

import pymupdf

import archive_location
import archive_routing
import ki_scan_base as base
import ki_scan_names as names
import ki_scan_naming as naming
import pdf_fields

FILE = 'sender_folders.json'        # in Programm: {'version': 1, 'year_folder': bool, 'folders': {sender: folder}}
MAX_LENGTH = 65


class SenderFolderError(ValueError):
    """The folder of a sender is not known for certain. The text is for the user."""


def active(root):
    """Sender folders belong to a separate archive; 01_Fertig keeps its category folders, so the two never mix."""
    return archive_location.is_separate(root)


def target(root, sender, date, folder=''):
    """The folder for a document, relative to the archive. `date` is the one in the file name. Writes nothing.
    `folder`: a new folder for the sender instead of its present one."""
    data = _load(root)
    year = date[:4] if data['year_folder'] and re.fullmatch(r'[1-9]\d{3}', date[:4]) else ''
    return '/'.join(part for part in (folder or _folder(root, data['folders'], sender), year) if part)


def prepare(root, sender, folder, tx=None):
    """Create the folder that `target` named and note it for the sender. `tx`: the correction that it belongs to."""
    parts = folder.split('/')
    # Something else may have been filed since `target`. A move may also go to the folder for the present short name.
    if parts[0] != _folder(root, _load(root)['folders'], sender) and parts[0] != present_name(root, sender):
        raise SenderFolderError(f'Der Ordner fuer "{sender}" hat sich geaendert - bitte erneut versuchen')
    record(root, sender, parts[0], tx)
    archive = current = archive_location.folder(root)
    for part in parts:
        if part != readable(part):
            raise SenderFolderError(f'Ungueltiger Ordnername "{part}"')
        current = current / part
        current.mkdir(exist_ok=True)
        archive_routing.plain_dir(current)
        if not current.resolve(strict=True).is_relative_to(archive.resolve(strict=True)):
            raise SenderFolderError('Der Ordner liegt ausserhalb des Archivs')
    return current


def recorded(root, sender):
    """The folder that a sender has now, or None."""
    return _own(_load(root)['folders'], sender, _registry(root))


def record(root, sender, folder, tx=None):
    """Note the folder of a sender."""
    data, registry = _load(root), _registry(root)
    if _own(data['folders'], sender, registry) == folder:
        return
    known = next((who for who in data['folders'] if _identity(who, registry) == _identity(sender, registry)), sender)
    path = root / 'Programm' / FILE
    if tx:
        if not path.exists():
            base.atomic_json(path, data)
        tx.json_set(path, ['folders', known], folder)
    else:
        data['folders'][known] = folder
        base.atomic_json(path, data)


def present_name(root, sender):
    """The folder that a sender would get today, for example after a new short name. Raises if another sender has it."""
    folders, registry = _load(root)['folders'], _registry(root)
    own = _own(folders, sender, registry)
    others = {who: name for who, name in folders.items() if _identity(who, registry) != _identity(sender, registry)}
    name = _folder(root, others, sender)
    return own if own and _key(own) == _key(name) else name      # Windows cannot tell the two apart


def year_folder(root):
    return _load(root)['year_folder']


def set_year_folder(root, value):
    """Change the option for future documents. It can be undone in the tab for corrections."""
    base.assert_writable(root)
    data, path = _load(root), root / 'Programm' / FILE
    with base.CorrectionJournal(root).transaction('jahresordner', 'Jahresordner ' + ('ein' if value else 'aus')) as tx:
        if not path.exists():
            base.atomic_json(path, data)
        tx.json_set(path, ['year_folder'], value)


def claim(root, claimed, sender, folder):
    """False if another sender of the same batch already gets this folder. `claimed` holds what the batch has so far."""
    identity = _identity(sender, _registry(root))
    return claimed.setdefault(_key(folder.split('/')[0]), identity) == identity


def undo_conflicts(root, steps):
    """Why undoing these steps of a correction would give a sender a folder that another one has by now."""
    path = root / 'Programm' / FILE
    changes = [step for step in steps if step['art'] == 'json' and Path(step['datei']).name == FILE]
    back = {step['schluessel'][1]: step['vorher'] for step in changes
            if step['schluessel'][0] == 'folders' and isinstance(step['vorher'], str)}
    if not back or not path.exists():
        return []
    registry, folders = _registry(root), {**_load(root)['folders'], **back}
    return [f'Der Ordner "{folder}" gehoert inzwischen "{other}"' for sender, folder in back.items()
            for other, taken in folders.items()
            if _key(taken) == _key(folder) and _identity(other, registry) != _identity(sender, registry)]


def problem(root):
    """Why the folder of a sender cannot be found, or ''."""
    try:
        if active(root):
            _load(root)
    except (OSError, ValueError, archive_location.ArchiveLocationError) as exc:
        return str(exc)
    return ''


def fits(root, sender, folder):
    """Whether a folder, relative to the archive, is the one of this sender, with or without a year."""
    first, *rest = folder.split('/')
    try:
        return _key(first) == _key(_folder(root, _load(root)['folders'], sender)) \
            and (not rest or bool(re.fullmatch(r'\d{4}', '/'.join(rest))))
    except SenderFolderError:
        return False


def metadata(config, route, vehicle, confirmed):
    """The metadata fields of a category. An unknown one leaves them empty, an unconfirmed one is only a proposal."""
    known = config['routes'].get(route)
    path = known['path'] if known else ['']
    return {'category': path[0], 'subcategory': base.template_subcategory(path, path),
            'entity': pdf_fields.clean(vehicle) if known and known.get('entity') == 'text' else '',
            'archiveRoute': route if known else '',
            'categoryStatus': 'confirmed' if known and confirmed else 'unconfirmed'}


def readable(name):
    """A folder name that Windows accepts and that still reads like the sender: umlauts, spaces and & stay."""
    text = ''.join(' ' if c in '<>:"/\\|?*' or unicodedata.category(c)[0] in 'CZ' else c
                   for c in unicodedata.normalize('NFC', name))
    text = ' '.join(text.split()).strip(' .')
    if len(text) > MAX_LENGTH:
        text = text[:MAX_LENGTH + 1].rpartition(' ')[0].strip(' .')
    if not text or text.split('.')[0].strip().upper() in archive_routing.RESERVED:
        raise SenderFolderError(f'Aus "{name}" laesst sich kein Ordnername bilden - bitte einen Kurznamen vergeben')
    return text


def _folder(root, folders, sender):
    registry = _registry(root)
    if own := _own(folders, sender, registry):
        return own
    settings, short_names = base.load_settings(root), naming.load_short_names(root)

    def new(who):
        return readable(_name(who, settings, short_names))
    name = new(sender)
    wanted = _identity(sender, registry)
    for other in dict.fromkeys([*folders, *registry.senders]):
        try:
            if _key(folders.get(other) or new(other)) != _key(name):
                continue
        except SenderFolderError:
            continue
        # Comparing senders is slow, so only those with the same folder name get here.
        if _identity(other, registry) != wanted and _key(_own(folders, other, registry) or name) == _key(name):
            raise SenderFolderError(f'Der Ordner "{name}" steht auch fuer "{other}". Ist es derselbe Aussteller, die '
                                    'Schreibweisen zusammenfuehren; sonst einen anderen Kurznamen vergeben')
    if other := _occupant(root, name, wanted, registry):
        raise SenderFolderError(f'Im Ordner "{name}" liegen noch Dokumente von "{other}" - '
                                'bitte einen anderen Kurznamen vergeben')
    return name


def _occupant(root, folder, wanted, registry):
    """Another sender whose documents are still in this folder, for example signed ones that a move left behind, or ''.
    Only read when a sender gets a folder, so the files themselves decide and not an index that may be out of date."""
    import ki_scan_archive as arc  # noqa: PLC0415 - it imports this module
    checked = {''}
    for pdf in (archive_location.folder(root) / folder).rglob('*.pdf'):
        try:
            with pymupdf.open(pdf) as document:
                other = arc.xmp_fields(document.get_xml_metadata()).get('provider', '')
        except (OSError, RuntimeError, ValueError):     # it does not say whose it is
            continue
        if other not in checked and _identity(other, registry) != wanted:
            return other
        checked.add(other)
    return ''


def _name(sender, settings, short_names):
    """The short name of a sender, or its name without the legal form, both as written."""
    core, cut = naming.without_legal_form(sender)
    for form in (sender, core):
        if short := short_names.get(naming.fold(' '.join(naming.words(form)))):
            return short
    if not cut or not settings['rechtsform_entfernen']:
        return sender
    words = list(re.finditer(re.escape(core.split()[-1]), sender))      # `core` has lost its punctuation
    return sender[:words[-1].end()] if len(words) == 1 else core


def _own(folders, sender, registry):
    if sender in folders:
        return folders[sender]
    wanted = _identity(sender, registry)
    return next((folder for who, folder in folders.items() if _identity(who, registry) == wanted), None)


def _identity(sender, registry):
    return naming.fold(sender if sender in registry.senders else registry.match_sender(sender)[0] or sender)


def _key(folder):
    """Names that Windows or the user would take for the same."""
    return unicodedata.normalize('NFC', folder).casefold()


def _registry(root):
    return names.Registry.load(root / 'Programm' / base.NAMES_FILE)


def _load(root):
    path = root / 'Programm' / FILE
    data = base.read_json(path) if path.exists() else {'version': 1, 'year_folder': False, 'folders': {}}
    if not isinstance(data, dict) or set(data) != {'version', 'year_folder', 'folders'} or data['version'] != 1 \
            or not isinstance(data['year_folder'], bool) or not isinstance(data['folders'], dict) \
            or not all(isinstance(folder, str) and folder == readable(folder) for folder in data['folders'].values()):
        raise SenderFolderError(f'Programm\\{FILE} ist ungueltig')
    return data
