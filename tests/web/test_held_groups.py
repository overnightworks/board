"""A person's callers groups as the view holds them: for at most five minutes, gone at their end without anybody
reading, replaced only by a read that started later, dropped whole at an erase, and never a refusal or a group that
grants no call."""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from agents.calling import callers_group
from starlette.requests import HTTPConnection
from webauth.oidc_login import AccessTokenRefusal, AccessTokenRefusalReason

from board.web.held_groups import HELD_FOR, HeldGroups

if TYPE_CHECKING:
    from collections.abc import Callable

VIEWER = "viewer-account"
ANOTHER = "another-account"
FIRST = frozenset({callers_group("first-owner")})
SECOND = frozenset({callers_group("second-owner")})
THIRD = frozenset({callers_group("third-owner")})
A_MOMENT = timedelta(microseconds=1)
CONNECTION = HTTPConnection({"type": "http", "headers": []})

pytestmark = pytest.mark.integration


@dataclass
class Issuer:
    """The issuer's answer to a group read, which is what it holds as the read starts; a `slow` read answers only when
    the test sets its gate."""

    holds: frozenset[str] | AccessTokenRefusal = FIRST
    slow: bool = False
    gates: list[asyncio.Event] = field(default_factory=list[asyncio.Event])

    async def groups_of(self, _connection: HTTPConnection) -> frozenset[str] | AccessTokenRefusal:
        answer = self.holds
        if self.slow:
            self.gates.append(gate := asyncio.Event())
            await gate.wait()
        return answer


@dataclass
class ScheduledCall:
    due: timedelta
    run: Callable[[], None]
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


@dataclass
class Clock:
    """The time the test moves, and what was asked to run at a later one."""

    now: timedelta = timedelta()
    scheduled: list[ScheduledCall] = field(default_factory=list[ScheduledCall])

    def ends_later(self, delay: timedelta, run: Callable[[], None]) -> ScheduledCall:
        self.scheduled.append(call := ScheduledCall(self.now + delay, run))
        return call

    def move(self, by: timedelta) -> None:
        self.now += by
        due = [call for call in self.scheduled if call.due <= self.now]
        self.scheduled = [call for call in self.scheduled if call.due > self.now]
        for call in due:
            if not call.cancelled:
                call.run()


@dataclass
class Arranged:
    issuer: Issuer
    clock: Clock
    held: HeldGroups

    def shown(self, person: str = VIEWER) -> frozenset[str] | AccessTokenRefusal:
        return asyncio.run(self.held.shown(person, CONNECTION))

    def fresh(self, person: str = VIEWER) -> frozenset[str] | AccessTokenRefusal:
        return asyncio.run(self.held.fresh(person, CONNECTION))


@pytest.fixture
def arranged() -> Arranged:
    issuer, clock = Issuer(), Clock()
    return Arranged(issuer, clock, HeldGroups(issuer.groups_of, clock.ends_later))


def test_a_set_is_held_for_five_minutes_and_is_gone_at_their_end(arranged: Arranged) -> None:
    assert arranged.shown() == FIRST
    arranged.issuer.holds = SECOND

    arranged.clock.move(HELD_FOR - A_MOMENT)
    assert arranged.shown() == FIRST

    arranged.clock.move(A_MOMENT)
    assert arranged.shown() == SECOND
    assert timedelta(minutes=5) >= HELD_FOR


def test_a_fresh_read_replaces_the_set_and_the_replaced_sets_end_leaves_the_new_one(arranged: Arranged) -> None:
    arranged.shown()
    arranged.clock.move(HELD_FOR - A_MOMENT)
    arranged.issuer.holds = SECOND

    assert arranged.fresh() == SECOND

    arranged.issuer.holds = THIRD
    arranged.clock.move(A_MOMENT)
    assert arranged.shown() == SECOND


@pytest.mark.parametrize("first_to_end", [pytest.param(0, id="the-earlier"), pytest.param(1, id="the-later")])
def test_of_two_overlapping_reads_the_one_that_started_later_is_held(arranged: Arranged, first_to_end: int) -> None:
    async def overlap() -> list[frozenset[str] | AccessTokenRefusal]:
        arranged.issuer.slow = True
        reads: list[asyncio.Task[frozenset[str] | AccessTokenRefusal]] = []
        for groups in (FIRST, SECOND):
            arranged.issuer.holds = groups
            reads.append(asyncio.create_task(arranged.held.fresh(VIEWER, CONNECTION)))
            await asyncio.sleep(0)
        for index in (first_to_end, 1 - first_to_end):
            arranged.issuer.gates[index].set()
            await reads[index]
        return await asyncio.gather(*reads)

    assert asyncio.run(overlap()) == [FIRST, SECOND]

    arranged.issuer.slow = False
    arranged.issuer.holds = THIRD
    assert arranged.shown() == SECOND


def test_an_erase_drops_every_persons_set(arranged: Arranged) -> None:
    arranged.shown(VIEWER)
    arranged.shown(ANOTHER)
    arranged.issuer.holds = SECOND

    arranged.held.forget_all()

    assert (arranged.shown(VIEWER), arranged.shown(ANOTHER)) == (SECOND, SECOND)
    arranged.issuer.holds = THIRD
    assert (arranged.shown(VIEWER), arranged.shown(ANOTHER)) == (SECOND, SECOND)


def test_a_read_under_way_during_an_erase_is_answered_and_not_held(arranged: Arranged) -> None:
    async def erased_while_reading() -> frozenset[str] | AccessTokenRefusal:
        arranged.issuer.slow = True
        read = asyncio.create_task(arranged.held.fresh(VIEWER, CONNECTION))
        await asyncio.sleep(0)
        arranged.held.forget_all()
        arranged.issuer.gates[0].set()
        return await read

    assert asyncio.run(erased_while_reading()) == FIRST

    arranged.issuer.slow = False
    arranged.issuer.holds = SECOND
    assert arranged.shown() == SECOND


@pytest.mark.parametrize("reason", list(AccessTokenRefusalReason))
def test_a_refusal_is_not_held_and_replaces_nothing(arranged: Arranged, reason: AccessTokenRefusalReason) -> None:
    refusal = AccessTokenRefusal(reason)
    arranged.shown(VIEWER)
    arranged.issuer.holds = refusal

    assert (arranged.fresh(VIEWER), arranged.shown(VIEWER)) == (refusal, FIRST)
    assert arranged.shown(ANOTHER) == refusal
    arranged.issuer.holds = SECOND
    assert arranged.shown(ANOTHER) == SECOND


def test_each_person_has_a_set_of_her_own(arranged: Arranged) -> None:
    arranged.shown(VIEWER)
    arranged.issuer.holds = SECOND

    assert (arranged.shown(ANOTHER), arranged.shown(VIEWER)) == (SECOND, FIRST)


def test_only_callers_groups_are_held(arranged: Arranged) -> None:
    arranged.issuer.holds = FIRST | {"/apps/board/user", callers_group("x").rpartition("/")[0]}
    arranged.shown()

    assert arranged.shown() == FIRST
