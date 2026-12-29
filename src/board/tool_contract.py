"""What a program that calls `ask` or `report_waiting` shares with the centre: the tools' names, the argument that names
the place, the argument of `ask` that holds its card's hash and what `ask` answers another hash, the most entries a list
of a report holds, the argument of a report that holds its steps and the record of one step, the record of a report's
answer and how long a report stays fresh. It stands below the web adapter and imports no other module of Board, so a
program on another machine can import it."""

import unicodedata
from datetime import date, timedelta
from typing import Annotated

from agents.turn import StrictModel, UnicodeText
from pydantic import AfterValidator, Field, PositiveInt

ASK = "ask"
REPORT_WAITING = "report_waiting"
PLACE_ARGUMENT = "place"
CARD_HASH_ARGUMENT = "card_hash"
CARD_HASH_DIFFERS = "The centre's hash of this card differs from card_hash, so the card was not kept."
MOST_ENTRIES = 1_000
# After this long without a report, what the centre knows of a person's cards and steps counts as old.
REPORT_FRESH_FOR = timedelta(minutes=6)
STEPS_ARGUMENT = "steps"

# Control, format, line separator and paragraph separator characters: they show nothing themselves, and can hide or
# reorder what stands beside them.
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
_SHOWN_CONTROLS = frozenset("\n\t")


def _shows_all_it_holds(text: str) -> str:
    if not text.strip():
        raise ValueError("a shown text is not blank")
    if any(
        unicodedata.category(character) in _HIDDEN_CATEGORIES and character not in _SHOWN_CONTROLS for character in text
    ):
        raise ValueError("a shown text holds no hidden character")
    return text


# A text a person reads, and may copy, as it stands.
ShownText = Annotated[UnicodeText, AfterValidator(_shows_all_it_holds)]


class WaitingStep(StrictModel):
    """A step that waits on a person: the item it belongs to, what it asks, the day it began to wait, the desk that asks
    it, what it is for, the command or link to use and what using it should show."""

    repository: Annotated[ShownText, Field(max_length=200)]
    item: PositiveInt
    step: Annotated[ShownText, Field(max_length=500)]
    since: date
    asked_by: Annotated[ShownText, Field(max_length=100)]
    purpose: Annotated[ShownText, Field(max_length=1_000)]
    paste: Annotated[ShownText, Field(max_length=2_000)]
    expected: Annotated[ShownText, Field(max_length=1_000)]


class ReportAnswer(StrictModel):
    """What the centre answers a report it kept: how many cards it removed."""

    removed: int
