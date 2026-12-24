"""What waits on the operator, as the `aco` of this PC answers `read_inbox`: what waits, what was not covered and what
was read, or the code under which a sweep sends nothing.

Each read starts a fresh `aco mcp` in `/`, which is no checkout, so aco lists every repository in full, and ends it.
Nothing aco writes reaches a log: its stderr is discarded, and while it is read no record of a logger outside this
package is written, for the SDK logs a line it cannot read together with its text. Only codes leave this module."""

import logging
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, ConfigDict, ValidationError

from board.config.settings import MESSENGER_PREFIX
from board.tool_contract import MOST_ENTRIES

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from typing import TextIO

    from mcp_types import CallToolResult

_NO_CHECKOUT: Final = "/"
_READ_INBOX: Final = "read_inbox"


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


def _environment() -> dict[str, str]:
    """This process's environment without the messenger's own settings, which name its account's secret."""
    return {name: value for name, value in os.environ.items() if not name.startswith(MESSENGER_PREFIX)}


@contextmanager
def _nothing_of_aco_logged() -> Generator[TextIO]:
    """While the block runs only this package's records are written; it yields where aco's stderr goes, nowhere. The
    filter sits on the root's handlers, since a filter on a logger does not see the records of others."""
    own = logging.Filter(logging.getLogger(__package__).name)
    handlers = logging.getLogger().handlers[:]
    with Path(os.devnull).open("w") as nowhere:
        for handler in handlers:
            handler.addFilter(own)
        try:
            yield nowhere
        finally:
            for handler in handlers:
                handler.removeFilter(own)


async def _answer_of_aco(seconds: float) -> CallToolResult:
    """What a fresh `aco mcp` answers `read_inbox` within `seconds`; its process is ended by then."""
    server = StdioServerParameters(command="aco", args=["mcp"], cwd=_NO_CHECKOUT, env=_environment())
    with anyio.fail_after(seconds), _nothing_of_aco_logged() as nowhere:
        async with stdio_client(server, errlog=nowhere) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            return await session.call_tool(_READ_INBOX)


async def _read(seconds: float) -> Inbox | Stopped:
    """One read within `seconds`; a failure is a code and never its text, which can quote a card."""
    try:
        result = await _answer_of_aco(seconds)
    except FileNotFoundError:
        return Stopped("aco_missing")
    except TimeoutError:
        return Stopped("timeout")
    except Exception:
        return Stopped("aco_failed")
    return Stopped("aco_refused") if result.is_error else inbox_of(result.structured_content)


async def read_inbox(*, seconds: float) -> Inbox | Stopped:
    """One read of the inbox, bounded to `seconds`. It runs in a task of its own, so that a cancel of the caller
    cancels the read's scope and waits for its end: a plain cancel that meets the SDK's close leaves aco running."""
    answers: list[Inbox | Stopped] = []

    async def read() -> None:
        answers.append(await _read(seconds))

    async with anyio.create_task_group() as reading:
        reading.start_soon(read)
    [answer] = answers
    return answer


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
