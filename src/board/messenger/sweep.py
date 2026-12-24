"""The sweep: what waits on the operator's PC becomes cards Board keeps for him alone, and a report says which still
wait, what was not covered and which repositories were read. One sweep reads the standing and the tools Board serves,
then the inbox, then who is present, asks each waiting line and reports. It keeps nothing for the next one, and one that
cannot say honestly what it covered sends no report, so the report Board holds stands."""

import logging
from dataclasses import dataclass
from traceback import walk_tb
from typing import TYPE_CHECKING, Final, Never, Protocol

from agents.mcp_client import LATE_ANSWER_ERRORS, open_member_session
from agents.member import CallMeta, RelayedCallRefusal, StandingState
from agents.member_outcomes import CallFailure, leaves_of
from pydantic import BaseModel, ConfigDict, ValidationError

from board.config.secret_files import StartRefusedError
from board.messenger.account import owner_of
from board.messenger.cards import ask_of, declared_card
from board.messenger.inbox import Gap, Stopped
from board.messenger.outage import MessengerEndedError, is_about_one_call, is_refused_token, outage_code
from board.tool_contract import (
    ASK,
    CARD_HASH_ARGUMENT,
    CARD_HASH_DIFFERS,
    PLACE_ARGUMENT,
    REPORT_FRESH_FOR,
    REPORT_WAITING,
    ReportAnswer,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from agents.mcp_client import KeptToken
    from agents.mcp_client.results import Relayed
    from agents.member import MemberStanding, PlaceRef, PlaceWindow
    from agents.tools import ToolDeclaration, ToolOutcome
    from agents.turn import JsonObject, Principal
    from pydantic import JsonValue, SecretStr

    from board.messenger.inbox import Inbox, Line

# A third of the time a report counts as fresh, so that two sweeps may fail before Board calls it stale.
SWEEP_SECONDS: Final = REPORT_FRESH_FOR.total_seconds() / 3
# Spares the calls to the forge that each read of the inbox makes.
_LEAST_PAUSE_SECONDS: Final = 60.0

logger = logging.getLogger(__package__)


class SweepSession(Protocol):
    """What a sweep asks of a member session."""

    async def read_standing(self) -> MemberStanding: ...
    async def declared_tools(self) -> tuple[ToolDeclaration, ...]: ...
    async def read_place(self, place: PlaceRef) -> PlaceWindow | None: ...
    async def invoke(
        self, name: str, arguments: JsonObject, *, meta: CallMeta
    ) -> Relayed[ToolOutcome] | RelayedCallRefusal: ...


type OpenSweepSession = Callable[[str, Callable[[], SecretStr]], AbstractAsyncContextManager[SweepSession]]
type ReadInbox = Callable[[], Awaitable[Inbox | Stopped]]


class _Kept(BaseModel):
    """What Board answers an `ask` it took."""

    model_config = ConfigDict(strict=True, frozen=True)

    card_hash: str
    written: bool


async def _ask(
    session: SweepSession, line: Line, *, card: object, place: str, meta: CallMeta
) -> JsonObject | str | Stopped:
    """The entry `line` adds to the report's waiting cards once Board keeps its card, else the code under which its item
    is not covered; `Stopped` when the relayed call itself was refused, which no further call of this sweep passes."""
    arguments = ask_of(line.printed, card=card, place=place, repository=line.repository, item=line.item)
    if arguments is None:
        return "no_hash"
    try:
        answer = await session.invoke(ASK, arguments, meta=meta)
    except CallFailure as failure:
        if not is_about_one_call(failure):
            raise
        return failure.code
    if isinstance(answer, RelayedCallRefusal):
        return Stopped(answer.value)
    if answer.answer.is_error:
        return "hash_differs" if answer.answer.content == CARD_HASH_DIFFERS else "refused"
    try:
        kept = _Kept.model_validate_json(answer.answer.content)
    except ValidationError:
        return "unusable"
    if kept.card_hash != arguments[CARD_HASH_ARGUMENT]:
        return "hash_differs"
    return {"repository": line.repository, "item": line.item, CARD_HASH_ARGUMENT: kept.card_hash}


@dataclass(frozen=True)
class _Ready:
    """What a sweep that may read the inbox holds of Board: the place it keeps cards at and what the served `ask`
    declares for a card."""

    place: PlaceRef
    card: object


@dataclass(frozen=True)
class _Covered:
    """The waiting cards Board keeps, as the report names them, and what no kept card covers."""

    waiting: list[JsonValue]
    gaps: tuple[Gap, ...]


async def _ready(session: SweepSession) -> _Ready | Stopped:
    """Whether aco is worth reading: the account is seated, and Board takes the cards and the report."""
    standing = await session.read_standing()
    place = next((held.place for held in standing.standings if held.state is not StandingState.INVITED), None)
    if place is None:
        return Stopped("not_seated")
    tools = await session.declared_tools()
    card = declared_card(tools)
    if card is None or all(tool.name != REPORT_WAITING for tool in tools):
        return Stopped("board_too_old")
    return _Ready(place, card)


async def _cover(session: SweepSession, inbox: Inbox, *, ready: _Ready, meta: CallMeta) -> _Covered | Stopped:
    """Asks each waiting line of `inbox`; `Stopped` when Board refused a relayed call itself."""
    waiting: list[JsonValue] = []
    gaps = dict.fromkeys(inbox.gaps)
    for line in inbox.lines:
        asked = await _ask(session, line, card=ready.card, place=ready.place.id, meta=meta)
        if isinstance(asked, Stopped):
            return asked
        if isinstance(asked, str):
            named = {"repository": line.repository, "item": line.item, "code": asked}
            logger.warning("messenger.card_not_kept", extra=named)
            gaps[Gap(line.repository, line.item)] = None
        else:
            waiting.append(asked)
    return _Covered(waiting, tuple(gaps))


async def _report(
    session: SweepSession, covered: _Covered, *, read: tuple[str, ...], place: PlaceRef, meta: CallMeta
) -> Stopped | None:
    """Tells Board what still waits of the repositories `read`; why Board did not take it, or `None`."""
    incomplete: list[JsonValue] = [
        {"repository": gap.repository} if gap.item is None else {"repository": gap.repository, "item": gap.item}
        for gap in covered.gaps
    ]
    report: JsonObject = {
        PLACE_ARGUMENT: place.id,
        "waiting": covered.waiting,
        "incomplete": incomplete,
        "read": list(read),
    }
    answer = await session.invoke(REPORT_WAITING, report, meta=meta)
    if isinstance(answer, RelayedCallRefusal):
        return Stopped(answer.value)
    if answer.answer.is_error:
        return Stopped("report_refused")
    removed = ReportAnswer.model_validate_json(answer.answer.content).removed
    counts = {"waiting": len(covered.waiting), "incomplete": len(incomplete), "read": len(read), "removed": removed}
    logger.info("messenger.reported", extra=counts)
    return None


async def _report_of(
    session: SweepSession, *, owner: Principal, read: ReadInbox, clock: Callable[[], float]
) -> Stopped | None:
    """One sweep in `session`; why it sent no report, or `None` once Board took it."""
    ready = await _ready(session)
    if isinstance(ready, Stopped):
        return ready
    read_at = clock()
    inbox = await read()
    if isinstance(inbox, Stopped):
        return inbox
    window = await session.read_place(ready.place)
    if window is None or window.present is None:
        return Stopped("not_held")
    # The front refuses the call when anyone the window did not name is present by now.
    meta = CallMeta(told_present=window.present, listeners=(owner,), concerned=())
    covered = await _cover(session, inbox, ready=ready, meta=meta)
    if isinstance(covered, Stopped):
        return covered
    if clock() - read_at > SWEEP_SECONDS:
        return Stopped("read_too_old")
    return await _report(session, covered, read=inbox.read, place=ready.place, meta=meta)


async def _sweep(
    url: str,
    token: KeptToken,
    client_id: str,
    *,
    read: ReadInbox,
    clock: Callable[[], float],
    open_session: OpenSweepSession,
) -> Stopped | None:
    """One sweep over a session of its own; an outage of Board, the realm or the way there is its code, and a failure no
    wait mends raises `MessengerEndedError`."""
    stopped: Stopped | None = None
    failures: tuple[Exception, ...] = ()
    try:
        await token.renewed()
        async with open_session(url, token.bearer) as session:
            owner = owner_of(token.bearer(), client_id)
            stopped = await _report_of(session, owner=owner, read=read, clock=clock)
    # As in the seat's loop: a connection lost under a call reaches it as a bare cancellation, and the failure follows
    # when the session ends.
    except* (CallFailure, *LATE_ANSWER_ERRORS) as group:
        failures = tuple(leaves_of(group))
    if not failures:
        return stopped
    if any(is_refused_token(failure) for failure in failures):
        token.drop()
    return Stopped(outage_code(failures))


def _unforeseen(error: Exception) -> MessengerEndedError:
    """The one line of an error no sweep foresees: its type and where it was raised, none of its text, which can quote
    a card."""
    leaf = next(iter(leaves_of(error)))
    *_, (frame, line) = walk_tb(leaf.__traceback__)
    where = frame.f_globals["__name__"]
    return MessengerEndedError(f"a sweep failed with {type(leaf).__name__} in {where} line {line}")


async def keep_reporting(
    url: str,
    token: KeptToken,
    client_id: str,
    *,
    read: ReadInbox,
    wait: Callable[[float], Awaitable[None]],
    clock: Callable[[], float],
    open_session: OpenSweepSession = open_member_session,
) -> Never:
    """Sweeps without end at Board's endpoint `url` as the account `client_id`, `read` answering the inbox; raises
    `MessengerEndedError` on a failure no wait mends."""
    while True:
        try:
            started = clock()
            stopped = await _sweep(url, token, client_id, read=read, clock=clock, open_session=open_session)
        except MessengerEndedError, StartRefusedError:
            raise
        except Exception as error:
            raise _unforeseen(error) from None
        if stopped is not None:
            count = {} if stopped.count is None else {"count": stopped.count}
            logger.warning("messenger.sweep_stopped", extra={"code": stopped.code, **count})
        await wait(max(started + SWEEP_SECONDS - clock(), _LEAST_PAUSE_SECONDS))
