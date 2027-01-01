"""Changing confirmed rules: switch off and on, revoke, replace; every step with time and reason (#9).

A changed rule is a new rule. The old one stays in the list and names its successor, so `history` can follow the steps.
"""

import ki_scan_base as base
import ki_scan_learning as learning
import name_pattern
import pdf_fields
from rule_scope import Scope

ACTIVE, OFF, REVOKED, REPLACED = 'gilt', 'ausgeschaltet', 'widerrufen', 'ersetzt'
MAX_REASON = 200
# Kind of the correction: the states it is possible in, and what it changes.
STEPS = {'regel_geaendert': ((ACTIVE,), {}),
         'regel_ausgeschaltet': ((ACTIVE,), {'aktiv': False}), 'regel_eingeschaltet': ((OFF,), {'aktiv': True}),
         'regel_widerrufen': ((ACTIVE, OFF), {'aktiv': False, 'widerrufen': True})}


def state(rule):
    if rule.get('aktiv'):
        return ACTIVE
    return REPLACED if rule.get('ersetzt_durch') else REVOKED if rule.get('widerrufen') else OFF


def problem(reason):
    """Why this reason cannot be stored, or ''."""
    reason = ' '.join(reason.split())
    if not reason:
        return 'Bitte einen Grund eintragen.'
    if pdf_fields.clean(reason) != reason:
        return 'Der Grund enthaelt unzulaessige Zeichen.'
    return f'Der Grund darf hoechstens {MAX_REASON} Zeichen haben.' if len(reason) > MAX_REASON else ''


def switch_off(root, rid, reason):
    """The rule no longer applies, but can be switched on again."""
    return _change(root, rid, reason, 'regel_ausgeschaltet')


def switch_on(root, rid, reason):
    return _change(root, rid, reason, 'regel_eingeschaltet')


def revoke(root, rid, reason):
    """The rule ends for good; only undoing this correction brings it back."""
    return _change(root, rid, reason, 'regel_widerrufen')


def replace(root, rid, reason, create):
    """`create(tx)` stores the new version of an active rule, which ends the old one."""
    with _correction(root, 'regel_geaendert', rid, reason) as tx:
        _expect(root, rid, 'regel_geaendert')
        create(tx)
        return tx.id


def set_category(root, rid, route, reason):
    def create(tx):
        rule = learning.load(root)['regeln'][rid]
        learning.create_rule(tx, rule['art'], rule['aussteller'], rule['dokumentart'], route)
    return replace(root, rid, reason, create)


def history(data, rid):
    """The steps of a rule and of the rules it replaced, oldest first: (time, what, reason)."""
    return sorted(_steps(data['regeln'], rid), key=lambda step: step[0])


def _steps(rules, rid):
    rule = rules[rid]
    earlier = [n for n, r in rules.items() if isinstance(r, dict) and r.get('ersetzt_durch') == rid]
    for number in earlier:
        yield from _steps(rules, number)
    yield rule['erstellt'], 'geaendert' if earlier else 'bestaetigt', rule.get('grund', '')
    for step in rule.get('verlauf', ()):
        yield step['zeit'], step['aktion'], step['grund']


def _change(root, rid, reason, kind):
    _, values = STEPS[kind]
    with _correction(root, kind, rid, reason) as tx:
        rule = _expect(root, rid, kind)
        if values['aktiv']:
            _refuse_second(root, rule)
        new = {**rule, **values}
        step = {'zeit': learning.now(), 'aktion': 'eingeschaltet' if values['aktiv'] else state(new),
                'grund': tx.entry['grund']}
        tx.db_set('regeln', rid, {**new, 'verlauf': [*rule.get('verlauf', ()), step]})
        return tx.id


def _correction(root, kind, rid, reason):
    if text := problem(reason):
        raise ValueError(text)
    base.assert_writable(root)
    reason = ' '.join(reason.split())
    return base.CorrectionJournal(root).transaction(kind, f'{rid}: {reason}', grund=reason)


def check(rule, kind):
    """Refuse a step that is not possible in the present state of the rule."""
    if state(rule) not in STEPS[kind][0]:
        raise ValueError(f'Das geht nicht: Diese Regel ist {state(rule)}.' if state(rule) != ACTIVE
                         else 'Diese Regel gilt bereits.')


def _expect(root, rid, kind):
    rule = learning.load(root)['regeln'].get(rid)
    if not isinstance(rule, dict):
        raise ValueError('Regel nicht gefunden. Bitte die Liste neu laden.')
    check(rule, kind)
    return rule


def _refuse_second(root, rule):
    scope = Scope.load(root)
    for other in learning.active_rules(learning.load(root)).values():
        if learning.same_place(other, rule, scope) and \
                (rule['art'] != name_pattern.KIND or name_pattern.same_words(other['muster'], rule['muster'])):
            raise ValueError('Dafuer gilt bereits eine andere Regel. Bitte zuerst diese ausschalten oder aendern.')
