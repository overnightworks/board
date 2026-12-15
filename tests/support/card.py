"""The arguments of an ask the way an agent sends them to the centre: a card that aco's contract accepts."""

from typing import TYPE_CHECKING

from board.web.centre import CENTRE

if TYPE_CHECKING:
    from agents.turn import JsonObject
    from pydantic import JsonValue

CARD_TEXT = "Ein Klick auf den Ursprungs-Link springt in der App, der Song bleibt offen."
ASKED_BY = "head"
ASKED_ON = "2026-12-01"
CARD_REPOSITORY = "owner/a"
CARD_ITEM = 7


def card() -> JsonObject:
    """A complete open card of two options."""
    return {
        "text": CARD_TEXT,
        "question": "Soll dein Song beim Sprung zum Ursprungs-Take offen bleiben?",
        "problem": "Klickst du den Link zum Ursprungs-Take, ist dein geöffneter Song weg.",
        "decision_kind": "product",
        "area": "Song-Seite",
        "topic": "Sprung zum Ursprungs-Take",
        "recommended": "A",
        "reason": "Behebt den Verlust; Strg- und Mittelklick bleiben normale Links.",
        "options": [
            {
                "name": "Song bleibt offen",
                "effect": "Die App springt selbst: v5 klappt auf, Take 7 ist markiert.",
                "notice": "Du bleibst in deinem Song; Zurück führt zur Ansicht davor.",
                "cost": "Mehr Navigationscode, abgesichert durch Browserfälle.",
                "undo": "reversible",
                "undo_how": "jederzeit änderbar.",
                "contract": "Ein normaler Klick öffnet die Version in der App; der Song bleibt geöffnet.",
            },
            {
                "name": "Bleibt wie heute",
                "effect": "Der Browser springt; der Song schließt sich.",
                "same_as_today": True,
                "notice": "Nach dem Klick wählst du den Song neu.",
                "cost": "Keine.",
                "undo": "reversible",
                "undo_how": "es wird nichts gebaut.",
                "contract": "Der Ursprungs-Link bleibt ein normaler Browser-Sprung.",
            },
        ],
    }


def ask_arguments(**changes: JsonValue) -> JsonObject:
    """The arguments of an ask of `card()` at the centre, with `changes` replacing members."""
    arguments: JsonObject = {
        "place": CENTRE.id,
        "repository": CARD_REPOSITORY,
        "item": CARD_ITEM,
        "asked_by": ASKED_BY,
        "asked_on": ASKED_ON,
        "card": card(),
    }
    return {**arguments, **changes}
