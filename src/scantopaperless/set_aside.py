"""Take a document out of review without filing it, for example a duplicate or an unreadable file (#9, #4).

Nothing is lost: the correction keeps a verified copy and can be undone, and the original in 03_Originale stays.
"""

import datetime as dt
from pathlib import Path

import ki_scan_actions as actions
import ki_scan_base as base

KIND = 'dokument_zurueckgelegt'
MAX_REASON = 200


def duplicate_of(root, item):
    """The filed document that this review document probably repeats, or None if there is none (any more)."""
    path = item['daten'].get('duplicate_of')
    return Path(path) if path and base.gehoert_zu(root, path) and Path(path).is_file() else None


def run(root, item, reason):
    """Close the review of `item` without filing it. Returns the ID of the correction.

    The PDF is never opened, because it can be one that crashes MuPDF.
    """
    base.assert_writable(root)
    root, pdf, data = Path(root), Path(item['pdf']), item['daten']
    reason = ' '.join(reason.split())[:MAX_REASON]
    if not reason:
        raise actions.ActionError('Bitte einen Grund angeben')
    if pdf.parent != root / '02_Pruefen' or not pdf.is_file():
        raise actions.ActionError('Das Dokument liegt nicht mehr in 02_Pruefen')
    details = {'document_id': data.get('part_id', ''), 'batch': data.get('processingId', ''), 'reason': reason}
    with base.CorrectionJournal(root).transaction(KIND, f'{pdf.name}: {reason}', set_aside=details) as tx:
        tx.keep_file(pdf)
        tx.remove(pdf)
        if item['sidecar']:
            closed = root / 'Programm' / 'Pruefabschluss' / Path(item['sidecar']).name
            closed.parent.mkdir(exist_ok=True)
            record = {**data, 'pruefstatus': 'zurueckgelegt', 'set_aside_reason': reason, 'korrektur': tx.id,
                      'abgeschlossen': dt.datetime.now().astimezone().isoformat(timespec='seconds')}
            tx.json_file(closed, lambda: base.atomic_json(closed, record))
            tx.json_remove_file(item['sidecar'])
        actions.drop_requests(root, pdf, tx)
        return tx.id
