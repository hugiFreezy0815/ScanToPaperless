"""Notice that an AI model was replaced under the same name (#7).

Another model can recognise documents differently. So the first run remembers the checksum of each model, and after a
change nothing is processed until the user agrees. The checksum is that of the manifest, a small file that names all
parts of the model by their own checksums. Ollama checks these parts when it downloads them.
"""

import hashlib
from pathlib import Path

import ki_scan_base as base
from analysis_basics import LARGE, SMALL

FILE = 'models.json'


def changed(root, settings):
    """Names of the models that are not the ones remembered."""
    known = _read(root)
    return [name for name, checksum in _installed(root, settings).items() if known.get(name, checksum) != checksum]


def text(names):
    return (f'KI-Modell wurde ersetzt: {", ".join(names)}. Es kann Dokumente anders erkennen als bisher, deshalb wird '
            'nichts verarbeitet, bis es in der Oberflaeche bestaetigt ist (KI-Scan starten). Der Vergleichstest ist '
            'schon vorher moeglich.')


def remember(root, settings):
    """Remember models that are used for the first time. A replaced one needs `accept`."""
    _store(root, {**_installed(root, settings), **_read(root)}, 'KI-Modell gemerkt')


def accept(root, settings):
    _store(root, {**_read(root), **_installed(root, settings)}, 'KI-Modell bestaetigt')


def _installed(root, settings):
    library = base.ollama_dir(root, settings) / 'Modelle' / 'manifests' / 'registry.ollama.ai' / 'library'
    manifests = {name: library / name.replace(':', '/') for name in (SMALL, LARGE)}
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in manifests.items() if path.is_file()}


def _read(root):
    path = _path(root)
    if not path.exists():
        return {}
    data = base.read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get('models'), dict):
        raise ValueError(f'Programm\\{FILE} ist nicht lesbar. Bitte die Datei aus einer Sicherung zurueckholen.')
    return data['models']


def _store(root, models, description):
    if models == _read(root):
        return
    base.assert_writable(root)
    with base.CorrectionJournal(root).transaction('einstellungen', description) as tx:
        tx.json_file(_path(root), lambda: base.atomic_json(_path(root), {'version': 1, 'models': models}))


def _path(root):
    return Path(root) / 'Programm' / FILE
