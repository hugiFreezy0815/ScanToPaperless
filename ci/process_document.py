"""Process one synthetic bank statement with the program files of an installation.

Usage: python process_document.py <installation> <start-check|review|confirm|filed> <month>
  start-check  only ask the program whether it may start
  review       process a document that must go to review
  confirm      finish the review of this document
  filed        process a document that must be filed automatically
"""
import importlib
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
DAYS = {'Maerz': '31', 'April': '30', 'Mai': '31'}
MONTHS = {'Maerz': '03', 'April': '04', 'Mai': '05'}


def load(root: Path) -> dict:
    """The modules of the installation, not a copy assembled from the repository."""
    sys.path.insert(0, str(REPOSITORY / 'tests' / 'reference'))
    import reference_run

    reference_run.engine._program_folder = lambda: root / 'Programm'
    mods = reference_run.engine._import_product()
    mods.update(run=reference_run, actions=importlib.import_module('ki_scan_actions'),
                operations=importlib.import_module('ki_scan_betrieb'))
    for name in ('scan', 'actions', 'operations'):
        assert Path(mods[name].__file__).parent == root / 'Programm', mods[name].__file__
    return mods


def process(mods: dict, root: Path, month: str) -> str:
    """Return the name of the folder in which the document ends up."""
    import case_files

    case = case_files.load('R01_*')[0]
    pages = [[line.replace('31. Maerz', f'{DAYS[month]}. {month}').replace('Maerz', month) for line in page]
             for page in case['pages']]
    model = {**case['model'], 'subject': case['model']['subject'].replace('Maerz', month),
             'date': f'2026-{MONTHS[month]}-{DAYS[month]}'}
    source = root / '00_Eingang' / f'{month}.pdf'
    mods['run'].write_pdf(source, pages)
    review = root / '02_Pruefen'
    before = set(review.rglob('*.pdf'))
    assert mods['scan'].process(source, root, mods['run'].simulated_model(mods, model))
    assert not source.exists()
    return 'review' if set(review.rglob('*.pdf')) - before else 'filed'


def confirm(mods: dict, root: Path) -> None:
    [item] = mods['actions'].review_documents(root)
    assert item['grund_code'] == 'ABSENDER_NEU', item['grund']
    settings = mods['scan'].load_settings(root)
    category = {key: item['kategorie'][key] for key in ('route', 'entity')}
    values = {**item['werte'], **category, 'dateiname': ''}
    mods['actions'].finalize_review(root, item, values, mods['scan'].runtime_config(root, settings), settings)


def main(root: Path, action: str, month: str) -> None:
    mods = load(root)
    with mods['run'].engine._quiet_logging(), mods['run'].engine._portable(mods):
        if action == 'start-check':
            result = mods['operations'].startpruefung(root)
            assert not result['blockiert'], result
        elif action == 'confirm':
            confirm(mods, root)
        else:
            assert process(mods, root, month) == action, [i['grund'] for i in mods['actions'].review_documents(root)]


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
