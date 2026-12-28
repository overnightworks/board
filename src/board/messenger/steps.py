"""The steps of the inbox as the `steps` of a report: each printed step under the record's keys, checked against the
record itself, so that a step Board would refuse costs its own item and never the report, then cut to what the served
Board's `report_waiting` declares for a step. The steps sent stay within half of the largest body Board's front reads,
and no step's text leaves this module but in a step that is sent."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from agents.member import member_arguments
from agents.turn import MAX_EVENT_BYTES
from pydantic import ValidationError

from board.messenger.cards import asking_role, cut, declared_arguments, member
from board.tool_contract import REPORT_WAITING, STEPS_ARGUMENT, WaitingStep

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject
    from pydantic import JsonValue

    from board.messenger.inbox import Step

# The rest of the call stays for the report's other lists.
_MOST_SENT_BYTES: Final = MAX_EVENT_BYTES // 2


@dataclass(frozen=True)
class UnsentStep:
    """A step the report does not hold, by its item, and the code why."""

    repository: str
    item: int
    code: str


@dataclass(frozen=True)
class Steps:
    """The steps a report sends and the ones it does not."""

    sent: list[JsonValue]
    unsent: tuple[UnsentStep, ...]


def declared_step(tools: Sequence[ToolDeclaration]) -> object:
    """The schema of one step the `report_waiting` among `tools` declares; `None` when there is none a step can be cut
    to, so that no step is ever sent uncut."""
    step = member(member(declared_arguments(tools, REPORT_WAITING), STEPS_ARGUMENT), "items")
    return step if member(step, "properties") else None


def _record_of(step: Step) -> JsonObject:
    """The members of the record as `step` gives them, checked or not."""
    printed = {name: value for name, value in step.printed.items() if name in WaitingStep.model_fields}
    named = {"repository": step.repository, "item": step.item, "asked_by": asking_role(step.printed, step.repository)}
    return cast("JsonObject", {**printed, **named})


def _is_kept(record: JsonObject) -> bool:
    try:
        member_arguments(WaitingStep, record)
    except ValidationError:
        return False
    return True


def _bytes_as_sent(step: object) -> int:
    """The bytes of `step` in a body as the MCP client's HTTP library writes JSON."""
    return len(json.dumps(step, ensure_ascii=False, separators=(",", ":")).encode())


def steps_of(steps: Sequence[Step], *, declared: object) -> Steps | None:
    """What a report sends of `steps`, in their order, cut to the schema `declared`; `None` when the served Board
    declares no step, so that the report says nothing of steps. A step the record refuses, or a later one of an item
    that already had one, has the code `refused`; one from where the sent list would pass its size on has
    `too_large`."""
    if declared is None:
        return None
    sent: list[JsonValue] = []
    unsent: list[UnsentStep] = []
    # Board refuses a whole report that holds two steps of one item, and aco's paged listing can name an item twice.
    items: set[tuple[str, int]] = set()
    # A list is its brackets and each entry with a comma, one comma fewer than entries.
    size = 1
    for step in steps:
        record = _record_of(step)
        if (step.repository, step.item) in items or not _is_kept(record):
            unsent.append(UnsentStep(step.repository, step.item, "refused"))
            continue
        items.add((step.repository, step.item))
        cut_step = cast("JsonValue", cut(record, declared))
        size += _bytes_as_sent(cut_step) + 1
        if size > _MOST_SENT_BYTES:
            unsent.append(UnsentStep(step.repository, step.item, "too_large"))
        else:
            sent.append(cut_step)
    return Steps(sent, tuple(unsent))
