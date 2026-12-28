"""The `report_waiting` tool: an agent seated at the centre reports every card of its account that still waits, the
repositories it read in full, what it could not cover and, when it reports them, the steps that wait in what it read,
and the centre removes the account's other cards of those repositories and keeps the report, with its steps, in place
of the account's earlier one. Which account that is comes from the call's token, never from an argument."""

import json
from typing import TYPE_CHECKING, Annotated, Protocol, cast

from agents.member import member_arguments
from agents.tools import ToolOutcome, tool_parameters
from agents.turn import StrictModel, UnicodeText
from pydantic import Field, ValidationInfo, field_validator

from board.tool_contract import MOST_ENTRIES, REPORT_WAITING, STEPS_ARGUMENT, ReportAnswer, WaitingStep
from board.web.ask import MAXIMUM_ITEM, MINIMUM_ITEM, AtTheCentre, KeepingCall, keeping_tool

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from datetime import datetime

    from agents.mcp_server import PersonTool
    from pydantic import JsonValue

DESCRIPTION = (
    "Report to the centre every card of your account that still waits, by repository, item and hash, the repositories "
    "you read in full, each as owner/name, and what you could not cover: a repository, or one item of it. The centre "
    "removes your other cards of the repositories you read, keeps this report in place of your last one, adds to it "
    "each repository you did not read of which it still holds a card or a kept step of yours that names this "
    "report's people, and answers how many cards it removed. The steps you send, each of a repository you read and one "
    "to an item, replace "
    "those it kept of the repositories you read, it keeps a step of another repository only where this report's people "
    "all had it, and a report without steps drops every step."
)

# Text that is not blank and holds no NUL character, which the store cannot keep.
type _Named = Annotated[UnicodeText, Field(pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
# The numbers aco's contract lets an item have.
_ITEM_BOUNDS = Field(ge=MINIMUM_ITEM, le=MAXIMUM_ITEM)
_AT_MOST = Field(max_length=MOST_ENTRIES)


def _shown_without_null(schema: dict[str, JsonValue]) -> None:
    """Leaves the value's own schema alone for a member that may be left out: a null is refused, so none is shown."""
    value, _null = cast("list[dict[str, JsonValue]]", schema.pop("anyOf"))
    del schema["default"]
    schema.update(value)


def _left_out_never_null[Member](value: Member) -> Member:
    if value is None:
        raise ValueError("a member is left out, never null")
    return value


class WaitingCard(StrictModel):
    """A card that still waits, by the key the centre keeps it under."""

    repository: _Named
    item: Annotated[int, _ITEM_BOUNDS]
    card_hash: _Named


class NotCovered(StrictModel):
    """What a report could not cover: the whole repository, or the one item of it that `item` names."""

    repository: _Named
    item: Annotated[int, _ITEM_BOUNDS] | None = Field(default=None, json_schema_extra=_shown_without_null)

    _item_is_left_out = field_validator("item")(_left_out_never_null)


class _ReportedStep(WaitingStep):
    """A step that waits on a person, of an item within the numbers aco lets one have."""

    item: Annotated[int, _ITEM_BOUNDS]


class ReportArguments(StrictModel):
    """The arguments of a report."""

    waiting: Annotated[tuple[WaitingCard, ...], _AT_MOST]
    incomplete: Annotated[tuple[NotCovered, ...], _AT_MOST]
    # The repositories the report read in full, each as `owner/name`.
    read: Annotated[tuple[_Named, ...], _AT_MOST]
    # The steps that wait in those repositories; left out, the report says nothing of steps.
    steps: Annotated[tuple[_ReportedStep, ...], _AT_MOST] | None = Field(
        default=None, json_schema_extra=_shown_without_null
    )

    _steps_are_left_out = field_validator(STEPS_ARGUMENT)(_left_out_never_null)

    @field_validator(STEPS_ARGUMENT)
    @classmethod
    def _are_one_to_an_item_of_the_repositories_read(
        cls, steps: tuple[_ReportedStep, ...], info: ValidationInfo
    ) -> tuple[_ReportedStep, ...]:
        read = frozenset(info.data.get("read", ()))
        if any(step.repository not in read for step in steps):
            raise ValueError("a step is of a repository the report read")
        if len({(step.repository, step.item) for step in steps}) != len(steps):
            raise ValueError("an item has one step")
        return steps


class _ReportCall(ReportArguments, AtTheCentre):
    """The whole call of a report, as the front checks it."""


class KeepsReport[Answer](Protocol):
    """Removes the account's cards of a repository of `read` that neither wait nor fall under what the report could not
    cover, an entry without an item being a whole repository, and keeps the report, with its steps when it has them,
    and the ids of its listeners and concerned, adding repositories that were not read; the answer says how many cards
    went, or awaits to. The store supplies it, host fits it."""

    def __call__(
        self,
        *,
        account_id: str,
        waiting: Sequence[tuple[str, int, str]],
        incomplete: Sequence[tuple[str, int | None]],
        read: Sequence[str],
        steps: Sequence[WaitingStep] | None,
        listeners: Sequence[str],
        concerned: Sequence[str],
        reported_at: datetime,
    ) -> Answer: ...


def report_tool(keep: KeepsReport[Awaitable[int]], now: Callable[[], datetime]) -> PersonTool:
    """The tool that keeps a report through `keep` at the time `now` tells."""

    async def report(call: KeepingCall) -> ToolOutcome:
        reported = member_arguments(ReportArguments, call.arguments)
        removed = await keep(
            account_id=call.account_id,
            waiting=[(card.repository, card.item, card.card_hash) for card in reported.waiting],
            incomplete=[(entry.repository, entry.item) for entry in reported.incomplete],
            read=reported.read,
            steps=reported.steps,
            listeners=call.listeners,
            concerned=call.concerned,
            reported_at=now(),
        )
        return ToolOutcome(json.dumps(ReportAnswer(removed=removed).model_dump()), is_error=False)

    return keeping_tool(REPORT_WAITING, DESCRIPTION, tool_parameters(ReportArguments), report, _ReportCall)
