"""Decide whether a document is filed automatically or goes to review (#13). Used for a separate archive.

`decide` only looks at the facts it is given: it reads and changes nothing. Add new reasons here and nowhere else, and
raise RULES with every change of the rules, because each decision is stored with this number.
"""

import dataclasses

RULES = 1
TEXTS = {
    'TEXT_VERBORGEN': 'PDF enthaelt Text, der auf der Seite nicht zu sehen ist - bitte alle Angaben pruefen',
    'ABSENDER_NEU': 'Neuer Aussteller - bitte beim ersten Dokument bestaetigen',
    'DOKUMENTART_NICHT_BELEGT': 'Dokumentart nicht belegt oder widerspruechlich - bitte bestaetigen',
    'DATUM_OFFEN': 'Kein sicheres Dokumentdatum - bitte Datum, Monat oder Jahr eintragen',
    'KATEGORIE_UNBESTAETIGT': 'Kategorie noch nicht bestaetigt',
}


@dataclasses.dataclass(frozen=True)
class Facts:
    """What the analysis found. The defaults never allow filing."""

    problem: str = 'IDENTITAET_UNGEKLAERT'      # reason code of the analysis, '' if it found sender, type and subject
    text_visible: bool | None = False      # no hidden text that the analysis could have read; None: not checked
    sender_confirmed: bool = False      # by the user, also through a confirmed spelling
    type_in_doubt: bool = True
    name_has_date: bool = False     # a day, month or year that the document gives
    folder_problem: str = ''        # reason code: no folder or name is possible
    category_confirmed: bool = False


@dataclasses.dataclass(frozen=True)
class Decision:
    facts: Facts
    reasons: tuple      # codes that need the user, most important first
    notes: tuple        # codes to look at later; they do not keep the document from being filed

    @property
    def file(self):
        return not self.reasons

    def record(self):
        """For the review file and the history."""
        return {'rules': RULES, 'file': self.file, 'reasons': list(self.reasons), 'notes': list(self.notes),
                'facts': dataclasses.asdict(self.facts)}


def decide(facts):
    checks = (
        (facts.problem, bool(facts.problem)),
        ('TEXT_VERBORGEN', not facts.text_visible and not (facts.text_visible is None and facts.problem)),
        ('ABSENDER_NEU', not facts.sender_confirmed),
        ('DOKUMENTART_NICHT_BELEGT', facts.type_in_doubt),
        ('DATUM_OFFEN', not facts.name_has_date),
        (facts.folder_problem, bool(facts.folder_problem)),
    )
    reasons = tuple(dict.fromkeys(code for code, is_open in checks if is_open))
    return Decision(facts, reasons, () if facts.category_confirmed else ('KATEGORIE_UNBESTAETIGT',))
