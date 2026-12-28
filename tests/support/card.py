"""The arguments of an agent's keeping calls the way it sends them to the centre: an ask of a card that aco's contract
accepts, and a report of the cards that still wait."""

from typing import TYPE_CHECKING, cast

from aco.card_contract import card_hash

from board.web.centre import CENTRE

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agents.turn import JsonObject
    from pydantic import JsonValue

CARD_TEXT = "Ein Klick auf den Ursprungs-Link springt in der App, der Song bleibt offen."
ASKED_BY = "head"
ASKED_ON = "2026-12-01"
CARD_REPOSITORY = "owner/a"
CARD_ITEM = 7
STEP_LINE = "Leg den Schlüssel des Testdienstes an."
STEP_PURPOSE = "Ohne ihn kann der Testdienst nichts senden."
STEP_PASTE = "make schluessel \\\n\t--einmal"
STEP_EXPECTED = "Die Zeile nennt den neuen Schlüssel."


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


def card_line(*, asked_by: str | None = ASKED_BY, text: str = CARD_TEXT) -> JsonObject:
    """The open option line aco lists for `card()` whose text is `text`, as `read_inbox` prints it: the card among the
    line's state, under its hash, each option with its letter, and `asked_by` only when the line stores one."""
    shown: JsonObject = {**card(), "text": text}
    options = cast("list[JsonObject]", shown["options"])
    return {
        "index": 1,
        "form": "option",
        "asked_on": ASKED_ON,
        **({} if asked_by is None else {"asked_by": asked_by}),
        "ruling": None,
        "ruled_on": None,
        "card_hash": card_hash(shown),
        "stored_card_hash": None,
        "via": None,
        "other": None,
        "returned_on": None,
        "returned_note": None,
        **shown,
        "options": [{"letter": letter, **option} for letter, option in zip("AB", options, strict=True)],
    }


def card_line_of_a_newer_aco() -> JsonObject:
    """`card_line()` as an aco prints it that knows attachments: a key `ask` does not declare, and a hash over it."""
    return {**card_line(), "attachments": ["skizze.png"], "card_hash": "0" * 64}


def waiting_step(**changes: JsonValue) -> JsonObject:
    """A step that waits on `CARD_REPOSITORY`'s item `CARD_ITEM`, as a report sends it, with `changes` replacing
    members."""
    step: JsonObject = {
        "repository": CARD_REPOSITORY,
        "item": CARD_ITEM,
        "step": STEP_LINE,
        "since": ASKED_ON,
        "asked_by": ASKED_BY,
        "purpose": STEP_PURPOSE,
        "paste": STEP_PASTE,
        "expected": STEP_EXPECTED,
    }
    return {**step, **changes}


def report_arguments(
    waiting: Sequence[JsonObject] = (),
    incomplete: Sequence[JsonObject] = (),
    read: Sequence[str] = (),
    **changes: JsonValue,
) -> JsonObject:
    """The arguments of a report at the centre that names the cards of `waiting`, the gaps of `incomplete` and the
    repositories of `read`, with `changes` replacing members."""
    arguments: JsonObject = {
        "place": CENTRE.id,
        "waiting": list(waiting),
        "incomplete": list(incomplete),
        "read": list(read),
    }
    return {**arguments, **changes}


PICTURE_TEXT = "Zeichnung-7f3a91"
PICTURE_CAPTION = "So sieht der Sprung aus."


def picture(label: str, *, namespaced: bool = True) -> str:
    """An SVG of the size and shape aco's card contract accepts, whose one `<text>` is `label`. The contract takes
    inline SVG, so a picture need not declare its namespace."""
    namespace = ' xmlns="http://www.w3.org/2000/svg"' if namespaced else ""
    return (
        f'<svg{namespace} viewBox="0 0 120 60">'
        '<rect width="120" height="60" fill="#fff"/>'
        f'<text x="10" y="35" fill="#123">{label}</text></svg>'
    )


def pictured_card(option_count: int = 2) -> JsonObject:
    """`card()` with `option_count` options, a Today picture and a picture for each option, each captioned."""
    pictured = card()
    options = cast("list[JsonObject]", pictured["options"])
    last = options[-1]
    options.extend({**last, "name": f"{last['name']} {index}"} for index in range(len(options), option_count))
    for index, option in enumerate(options):
        option.pop("same_as_today", None)
        option["picture"] = picture(f"{PICTURE_TEXT}-{index}", namespaced=index == 0)
        option["caption"] = f"{PICTURE_CAPTION} {index}"
    return {
        **pictured,
        "picture": picture(f"{PICTURE_TEXT}-today"),
        "caption": f"{PICTURE_CAPTION} heute",
    }
