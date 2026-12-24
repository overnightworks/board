"""What waits on the operator, as the `aco` of this PC answers `read_inbox`: what waits, what was not covered and what
was read, or the code under which a sweep sends nothing."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, ValidationError

from board.tool_contract import MOST_ENTRIES

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class Stopped:
    """Why a sweep that read the inbox sends nothing, and the count that is over the largest list."""

    code: str
    count: int | None = None


@dataclass(frozen=True)
class Gap:
    """What was not covered: a whole repository, or the one item of it that `item` numbers."""

    repository: str
    item: int | None = None


@dataclass(frozen=True)
class Line:
    """A waiting line of an item, as aco prints it."""

    repository: str
    item: int
    line: Mapping[str, object]


@dataclass(frozen=True)
class Inbox:
    """The waiting lines, the repositories read in full and what was not covered, each repository and gap once."""

    lines: tuple[Line, ...]
    read: tuple[str, ...]
    gaps: tuple[Gap, ...]


class _Answered(BaseModel):
    """A part of aco's answer, of which only the members named here are read."""

    model_config = ConfigDict(strict=True, frozen=True)


class _Row(_Answered):
    number: int
    lines: list[dict[str, object]]


class _Unread(_Answered):
    number: int


class _Repository(_Answered):
    """A repository read in full holds `items` and `unread_items`; one that could not be read holds `unavailable`."""

    repository: str
    unavailable: str | None = None
    items: list[_Row] | None = None
    unread_items: list[_Unread] | None = None


class _Checkout(_Answered):
    repository: str | None


class _Listing(_Answered):
    repositories: list[_Repository]
    unreadable: list[_Checkout]


def inbox_of(answer: object) -> Inbox | Stopped:
    """What a report can say of `answer`, the structured result of `read_inbox`, or why it can say nothing."""
    try:
        listing = _Listing.model_validate(answer)
    except ValidationError:
        return Stopped("malformed")
    lines: list[Line] = []
    read: dict[str, None] = {}
    gaps: dict[Gap, None] = {}
    for checkout in listing.unreadable:
        if checkout.repository is None:
            return Stopped("unnamed_checkout")
        gaps[Gap(checkout.repository)] = None
    for entry in listing.repositories:
        if entry.unavailable is not None:
            gaps[Gap(entry.repository)] = None
        elif entry.items is None:
            return Stopped("malformed")
        elif entry.unread_items is None:
            return Stopped("aco_too_old")
        else:
            read[entry.repository] = None
            gaps.update(dict.fromkeys(Gap(entry.repository, unread.number) for unread in entry.unread_items))
            lines.extend(Line(entry.repository, row.number, line) for row in entry.items for line in row.lines)
    if not read:
        return Stopped("no_repository")
    can_be_incomplete = gaps.keys() | {Gap(line.repository, line.item) for line in lines}
    for count in (len(lines), len(read), len(can_be_incomplete)):
        if count > MOST_ENTRIES:
            return Stopped("too_many", count)
    return Inbox(tuple(lines), tuple(read), tuple(gaps))
