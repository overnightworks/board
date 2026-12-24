"""What a program that calls `ask` or `report_waiting` shares with the centre: the tools' names, the argument that names
the place, the most entries a list of a report holds, and the records of a report and its answer. It imports no other
module of `board.web` and nothing of a server, so a program on another machine can import it."""

from typing import Annotated, cast

from aco.card_contract import MAXIMUM_ITEM, MINIMUM_ITEM
from agents.turn import StrictModel, UnicodeText
from pydantic import Field, JsonValue, field_validator

ASK = "ask"
REPORT_WAITING = "report_waiting"
PLACE_ARGUMENT = "place"
MOST_ENTRIES = 1_000

# Text that is not blank and holds no NUL character, which the store cannot keep.
type _Named = Annotated[UnicodeText, Field(pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
# The numbers aco's contract lets an item have.
_ITEM_BOUNDS = Field(ge=MINIMUM_ITEM, le=MAXIMUM_ITEM)
_AT_MOST = Field(max_length=MOST_ENTRIES)


def _shown_as_a_number_or_left_out(schema: dict[str, JsonValue]) -> None:
    """Leaves the number alone in the schema of an item that may be left out: a null is refused, so none is shown."""
    number, _null = cast("list[dict[str, JsonValue]]", schema.pop("anyOf"))
    del schema["default"]
    schema.update(number)


class WaitingCard(StrictModel):
    """A card that still waits, by the key the centre keeps it under."""

    repository: _Named
    item: Annotated[int, _ITEM_BOUNDS]
    card_hash: _Named


class NotCovered(StrictModel):
    """What a report could not cover: the whole repository, or the one item of it that `item` names."""

    repository: _Named
    item: Annotated[int, _ITEM_BOUNDS] | None = Field(default=None, json_schema_extra=_shown_as_a_number_or_left_out)

    @field_validator("item", mode="before")
    @classmethod
    def _is_left_out_never_null(cls, item: object) -> object:
        if item is None:
            raise ValueError("an item is left out, never null")
        return item


class ReportArguments(StrictModel):
    """The arguments of a report without its place."""

    waiting: Annotated[tuple[WaitingCard, ...], _AT_MOST]
    incomplete: Annotated[tuple[NotCovered, ...], _AT_MOST]
    # The repositories the report read in full, each as `owner/name`.
    read: Annotated[tuple[_Named, ...], _AT_MOST]


class ReportAnswer(StrictModel):
    """What the centre answers a report it kept: how many cards it removed."""

    removed: int
