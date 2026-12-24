"""Board's people erase over the centre's book, served by `board serve` over a migrated database and asked with the
people client's token: it takes the person off the book as one more act of the centre's frame, inside its own
transaction, counting each kind in the dry and the real run, and waking what changed after the commit. An agent
account's erase deletes its own row and seat. The erase takes the book's locks before it touches the account, and
the export lists the parts of the book that name the person."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, cast

import httpx2
import pytest
from agents.calling import BookEntry, CallOutcome, ControlRowState, EndedCall
from webauth.ports import AccountKind

from board.config.settings import read_database_settings
from board.store.centre import PostgresCentreBook, open_centre_book
from board.store.postgres import database_engine
from board.web.calling import CENTRE_AGENTS_PATH
from tests.support.calling import (
    AGENT_NAME,
    OWNER,
    VIEWER,
    AList,
    ServedCentre,
    WakeRecordingPlaceStore,
    an_invitation_by,
    an_open_call,
    everyone_agrees,
    put_in_the_book,
    serve_the_centre,
    signed_in,
    the_place_store,
)
from tests.support.loopback import ToLoopbackSync
from tests.support.mcp import AGENT_SUBJECT
from tests.support.people import (
    ask,
    counted,
    erase,
    held,
    people_token,
    read_export,
    seat_account,
    seed_account,
    seed_card,
)
from tests.support.sign_in import LOGIN_GROUP, PUBLIC_ORIGIN, member_claims
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from psycopg.rows import TupleRow
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

ANOTHER_AGENT = "another-agent"
EPOCH = 3
STAY = "stay-1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("logging_restored", "sign_in_settings", "people_client"),
]

type Arrangement = Callable[[ScratchDatabase], None]
type Counts = Callable[..., dict[str, object]]


@dataclass(frozen=True)
class Erasing:
    """The centre as the viewer, the owner and the listening agent find it, the people client that erases and the place
    store that records every wake."""

    centre: ServedCentre
    store: WakeRecordingPlaceStore
    people: httpx2.Client
    token: str
    database: ScratchDatabase

    def erase(self, subject: str, *, dry_run: bool = False) -> tuple[int, dict[str, object]]:
        """The status and the body of the erasure of `subject`."""
        answer = erase(self.people, subject, self.token, dry_run=dry_run)
        return answer.status_code, answer.json()

    def book(self) -> list[TupleRow]:
        return held(self.database)[3]


def served(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[Erasing], None],
    **outside: Any,
) -> None:
    """`board serve` over the migrated `database`, where the owner holds a live session, the viewer is signed in and the
    agent listens on its standing, with every wake recorded; `body` runs with the centre. `outside` replaces what `main`
    takes from outside the process."""
    store = WakeRecordingPlaceStore()

    def run(centre: ServedCentre) -> None:
        with httpx2.Client(
            base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(centre.port), follow_redirects=False
        ) as people:
            body(Erasing(centre, store, people, people_token(issuer), database))

    serve_the_centre(database, build_directory, issuer, mcp_url, run, place_store=the_place_store(store), **outside)


def the_viewer_and_owner_agree() -> AList:
    return everyone_agrees(VIEWER, OWNER)


def a_call_told_to_the_viewer() -> BookEntry:
    return BookEntry(epoch=EPOCH, ended_call=EndedCall(inviter=VIEWER, outcome=CallOutcome.BUSY, at=datetime.now(UTC)))


def seated_for_the_owner(_database: ScratchDatabase, epoch: int = EPOCH, keep_days: int | None = None) -> None:
    """The agent's book at `epoch` and its seat for the owner, whose runner keeps what it remembers for `keep_days` days
    and to whose stay the viewer and the owner are admitted."""
    put_in_the_book(BookEntry(epoch=epoch))
    seat_account(
        AGENT_SUBJECT, owner=OWNER, generation=STAY, name=AGENT_NAME, keep_days=keep_days, admitted=(VIEWER, OWNER)
    )


def nothing_arranged(_database: ScratchDatabase) -> None:
    """The listening agent as it is: an account with no row."""


def entered(entry: BookEntry) -> Arrangement:
    """The agent's row `entry`."""
    return lambda _database: put_in_the_book(entry)


def the_row(
    epoch: int, *, owner: str | None = None, inviter: str | None = None, ended_inviter: str | None = None
) -> tuple[str, int, str | None, str | None, str | None]:
    """The agent's row as the database holds it: its epoch and the accounts the invitation and the ended call name."""
    return AGENT_SUBJECT, epoch, owner, inviter, ended_inviter


@dataclass(frozen=True)
class Parts:
    """What the book holds after an erasure: its rows, its seats and its admissions."""

    book: list[tuple[str, int, str | None, str | None, str | None]]
    seats: list[tuple[str, str, str]]
    admissions: list[tuple[str, str]]


NOTHING_LEFT = Parts([], [], [])
ONE_ROW_AT_THE_EPOCH = Parts([the_row(EPOCH)], [], [])


def an_erasure_counts_each_kind_and_a_second_dry_run_reads_zero(
    erasing: Erasing, subject: str, arrangement: Arrangement, counts: Counts, parts: Parts, standings: list[str]
) -> None:
    """The dry run changes nothing and wakes nothing, the real run answers the same counts and leaves `parts` and wakes
    `standings`, and a second dry run reads zero."""
    arrangement(erasing.database)
    before = held(erasing.database)

    dry = erasing.erase(subject, dry_run=True)

    assert held(erasing.database) == before
    assert erasing.store.published == []
    assert dry == (HTTPStatus.OK, counts(dry_run=True))

    assert erasing.erase(subject) == (HTTPStatus.OK, counts(dry_run=False))

    after = held(erasing.database)
    assert subject not in [account_id for account_id, *_ in after[0]]
    assert after[3:] == (parts.book, parts.seats, parts.admissions)
    assert erasing.store.standings_woken() == standings
    assert erasing.erase(subject, dry_run=True) == (
        HTTPStatus.OK,
        counted(subject, dry_run=True, sessions=0, accounts=0),
    )


def a_card_the_owner_listened_to(database: ScratchDatabase) -> None:
    seed_card(database, AGENT_SUBJECT, item=1, listeners=[OWNER])


def seated_with_a_card_the_owner_listened_to(database: ScratchDatabase) -> None:
    seated_for_the_owner(database)
    a_card_the_owner_listened_to(database)


OWNER_ERASED = partial(counted, OWNER, sessions=1, accounts=1)
VIEWER_ERASED = partial(counted, VIEWER, sessions=1, accounts=1)


@pytest.mark.parametrize(
    ("subject", "agreeing", "arrangement", "counts", "parts", "standings"),
    [
        pytest.param(
            OWNER,
            the_viewer_and_owner_agree(),
            seated_with_a_card_the_owner_listened_to,
            partial(OWNER_ERASED, cards=1, kept_by_others=1, admissions=1, stays=1),
            Parts([the_row(EPOCH + 1)], [], []),
            [AGENT_SUBJECT],
            id="the-owner-of-a-seated-agent",
        ),
        pytest.param(
            OWNER,
            {},
            seated_for_the_owner,
            partial(OWNER_ERASED, admissions=1, stays=1),
            Parts([the_row(EPOCH + 1)], [], []),
            [AGENT_SUBJECT],
            id="the-owner-of-a-seated-agent-under-no-valid-list",
        ),
        pytest.param(
            OWNER,
            the_viewer_and_owner_agree(),
            entered(an_open_call(epoch=EPOCH)),
            partial(OWNER_ERASED, invitations=1),
            Parts([the_row(EPOCH, ended_inviter=VIEWER)], [], []),
            [AGENT_SUBJECT],
            id="the-owner-of-an-open-invitation",
        ),
        pytest.param(
            VIEWER,
            the_viewer_and_owner_agree(),
            entered(an_open_call(epoch=EPOCH)),
            partial(VIEWER_ERASED, invitations=1),
            ONE_ROW_AT_THE_EPOCH,
            [AGENT_SUBJECT],
            id="the-inviter-of-an-open-invitation",
        ),
        pytest.param(
            VIEWER,
            the_viewer_and_owner_agree(),
            entered(a_call_told_to_the_viewer()),
            partial(VIEWER_ERASED, ended_calls=1),
            ONE_ROW_AT_THE_EPOCH,
            [],
            id="told-an-ended-call",
        ),
        pytest.param(
            VIEWER,
            the_viewer_and_owner_agree(),
            seated_for_the_owner,
            partial(VIEWER_ERASED, admissions=1),
            Parts([the_row(EPOCH)], [(AGENT_SUBJECT, OWNER, STAY)], [(AGENT_SUBJECT, OWNER)]),
            [],
            id="admitted-to-another-owners-stay",
        ),
    ],
)
def test_a_persons_erasure_takes_each_part_of_the_book_that_names_her_counts_it_and_a_second_dry_run_reads_zero(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    subject: str,
    agreeing: AList,
    arrangement: Arrangement,
    counts: Counts,
    parts: Parts,
    standings: list[str],
) -> None:
    served(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        lambda erasing: an_erasure_counts_each_kind_and_a_second_dry_run_reads_zero(
            erasing, subject, arrangement, counts, parts, standings
        ),
        **agreeing,
    )


AGENT_ERASED = partial(counted, AGENT_SUBJECT, sessions=0, accounts=1)


@pytest.mark.parametrize(
    ("arrangement", "counts"),
    [
        pytest.param(nothing_arranged, AGENT_ERASED, id="a-listening-agent-with-no-row"),
        pytest.param(
            entered(BookEntry(epoch=1)), partial(AGENT_ERASED, book_entries=1), id="an-agent-sent-away-before"
        ),
        pytest.param(
            entered(an_open_call(epoch=EPOCH)),
            partial(AGENT_ERASED, book_entries=1, invitations=1),
            id="an-agent-holding-an-open-invitation",
        ),
        pytest.param(
            partial(seated_for_the_owner, epoch=0),
            partial(AGENT_ERASED, seats=1, stays=1),
            id="a-seated-agent-with-people-admitted",
        ),
    ],
)
def test_an_agent_accounts_erasure_deletes_its_book_row_and_seat_and_counts_them(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    arrangement: Arrangement,
    counts: Counts,
) -> None:
    served(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        lambda erasing: an_erasure_counts_each_kind_and_a_second_dry_run_reads_zero(
            erasing, AGENT_SUBJECT, arrangement, counts, NOTHING_LEFT, []
        ),
        **the_viewer_and_owner_agree(),
    )


@pytest.mark.parametrize(
    ("subject", "standings"),
    [
        pytest.param(OWNER, [AGENT_SUBJECT], id="the-owners-erasure"),
        pytest.param(AGENT_SUBJECT, [], id="the-agent-accounts-erasure"),
    ],
)
def test_an_erasure_that_ends_a_stay_wakes_the_changed_standings_and_every_other_seated_agents_window_once(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    subject: str,
    standings: list[str],
) -> None:
    def erased(erasing: Erasing) -> None:
        seated_for_the_owner(migrated_database)
        seed_account(migrated_database, ANOTHER_AGENT, kind=AccountKind.AGENT)
        seat_account(ANOTHER_AGENT, owner=VIEWER, admitted=(VIEWER,))

        status, _counted = erasing.erase(subject)

        assert status == HTTPStatus.OK
        assert erasing.store.standings_woken() == standings
        assert erasing.store.windows_woken() == [ANOTHER_AGENT]

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


def test_an_erased_agent_whose_listen_is_still_open_is_not_listed_and_a_press_on_its_key_answers_unavailable(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def erased(erasing: Erasing) -> None:
        assert erasing.centre.rows() == [(ControlRowState.AVAILABLE, AGENT_NAME, None)]

        status, _counted = erasing.erase(AGENT_SUBJECT)

        assert status == HTTPStatus.OK
        assert erasing.centre.rows() == []
        answer = erasing.centre.press()
        assert (answer.status_code, answer.json()) == (HTTPStatus.CONFLICT, {"refusal": "agent-unavailable"})

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


def test_a_person_erased_and_signed_in_again_is_shown_by_the_groups_the_issuer_holds_then(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def erased(erasing: Erasing) -> None:
        assert erasing.centre.rows() == [(ControlRowState.AVAILABLE, AGENT_NAME, None)]

        status, _counted = erasing.erase(VIEWER)

        assert status == HTTPStatus.OK
        with signed_in(erasing.centre.port, issuer, VIEWER, (LOGIN_GROUP,)) as again:
            control = again.get(CENTRE_AGENTS_PATH).json()
        assert (control["rows"], control["shown"]) == ([], False)

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


def test_an_erasure_drops_the_held_groups_of_everybody_else_too(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def erased(erasing: Erasing) -> None:
        assert erasing.centre.agents().json()["shown"]
        issuer.subject_claims[VIEWER] = dict(member_claims(groups=(LOGIN_GROUP,)))

        status, _counted = erasing.erase(OWNER)

        assert status == HTTPStatus.OK
        control = erasing.centre.agents().json()
        assert (control["rows"], control["shown"]) == ([], False)

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


def test_an_erasure_the_database_cuts_off_after_the_book_step_leaves_everything_and_wakes_nothing(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def erased(erasing: Erasing) -> None:
        seated_for_the_owner(migrated_database)
        another_agent_seated(migrated_database)
        seed_card(migrated_database, OWNER, item=1)
        before = held(migrated_database)

        with ThreadPoolExecutor(max_workers=1) as pool, migrated_database.connect() as holder, holder.transaction():
            holder.execute("SELECT item FROM cards FOR UPDATE")
            answer = pool.submit(erase, erasing.people, OWNER, erasing.token, dry_run=False)
            wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            migrated_database.rows(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                " WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )

        assert answer.result(WAIT_SECONDS).status_code == HTTPStatus.INTERNAL_SERVER_ERROR
        after = held(migrated_database)
        # webauth ends the person's sessions ahead of the erasure, so only they are gone.
        assert (after[0], after[2:]) == (before[0], before[2:])
        assert erasing.store.standings_woken() == []
        assert erasing.store.windows_woken() == []

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


def erased_while_another_transaction_holds_the_agent(
    erasing: Erasing, subject: str, holder_acts: Callable[[PostgresCentreBook], None]
) -> tuple[int, dict[str, object]]:
    """The answer to the erasure of `subject`, which waits while a second transaction holds the entry of the listening
    agent; `holder_acts` then runs on that transaction, which commits before the answer is read."""
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        database_engine(read_database_settings()) as engine,
        open_centre_book(engine) as holder,
    ):
        holder.entries([AGENT_SUBJECT])
        answer = pool.submit(erasing.erase, subject)
        wait_for(lambda: erasing.database.waiting_for_a_lock() == 1)
        holder_acts(holder)
    return answer.result(WAIT_SECONDS)


def accepted(holder: PostgresCentreBook) -> None:
    """The agent's accept: the invitation goes, and the seat is written for the owner."""
    holder.save(AGENT_SUBJECT, BookEntry(epoch=EPOCH))
    holder.seat(AGENT_SUBJECT, generation=STAY, owner=OWNER, name=AGENT_NAME, keep_days=None)


def an_act_that_reaches_another_seated_agent(holder: PostgresCentreBook) -> None:
    """An act whose one ordered call reached the agent first and now reaches the other seated agent."""
    holder.entries([ANOTHER_AGENT])


def another_agent_seated(database: ScratchDatabase) -> None:
    seed_account(database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    seat_account(ANOTHER_AGENT, owner=VIEWER)


@pytest.mark.parametrize(
    ("subject", "arrangement", "holder_acts", "counts", "book"),
    [
        pytest.param(
            OWNER,
            entered(an_open_call(epoch=EPOCH)),
            accepted,
            partial(OWNER_ERASED, stays=1),
            [the_row(EPOCH + 1)],
            id="the-owner-whose-agent-is-seated-while-the-erasure-waits",
        ),
        pytest.param(
            AGENT_SUBJECT,
            nothing_arranged,
            accepted,
            partial(AGENT_ERASED, book_entries=1, seats=1, stays=1),
            [],
            id="the-agent-account-seated-while-the-erasure-waits",
        ),
        pytest.param(
            AGENT_SUBJECT,
            another_agent_seated,
            an_act_that_reaches_another_seated_agent,
            AGENT_ERASED,
            [(ANOTHER_AGENT, 0, None, None, None)],
            id="an-agent-with-no-row-whose-row-an-act-inserts-while-the-erasure-waits",
        ),
    ],
)
def test_an_erasure_takes_the_book_locks_before_it_touches_the_account(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    subject: str,
    arrangement: Arrangement,
    holder_acts: Callable[[PostgresCentreBook], None],
    counts: Counts,
    book: list[tuple[str, int, str | None, str | None, str | None]],
) -> None:
    def erased(erasing: Erasing) -> None:
        arrangement(migrated_database)

        answer = erased_while_another_transaction_holds_the_agent(erasing, subject, holder_acts)

        assert answer == (HTTPStatus.OK, counts(dry_run=False))
        assert subject not in [account_id for account_id, *_ in held(migrated_database)[0]]
        assert erasing.book() == book

    served(migrated_database, build_directory, issuer, mcp_url, erased, **the_viewer_and_owner_agree())


ENDS = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)
ENDED_AT = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
CENTRE_KEYS = frozenset({"invitations", "ended_calls", "admissions", "stays", "book_entry", "seat"})
KEPT_FOR_DAYS = 7


def an_invitation_from_the_viewer_until_the_end() -> BookEntry:
    return BookEntry(epoch=EPOCH, invitation=an_invitation_by(VIEWER, ENDS))


def a_call_told_to_the_viewer_at_its_end() -> BookEntry:
    return BookEntry(epoch=EPOCH, ended_call=EndedCall(inviter=VIEWER, outcome=CallOutcome.BUSY, at=ENDED_AT))


def kept_seated(database: ScratchDatabase) -> None:
    seated_for_the_owner(database, keep_days=KEPT_FOR_DAYS)


A_STAY = {"name": AGENT_NAME, "keep_days": KEPT_FOR_DAYS, "generation": STAY}


@pytest.mark.parametrize(
    ("subject", "arrangement", "listed", "others"),
    [
        pytest.param(
            OWNER,
            kept_seated,
            {"admissions": [{"generation": STAY}], "stays": [A_STAY]},
            3,
            id="the-owner-of-a-seated-agent",
        ),
        pytest.param(
            VIEWER,
            entered(an_invitation_from_the_viewer_until_the_end()),
            {"invitations": [{"as_owner": False, "as_inviter": True, "expires_at": "2026-12-31T12:00:00Z"}]},
            2,
            id="the-inviter-of-an-open-invitation",
        ),
        pytest.param(
            OWNER,
            entered(an_invitation_from_the_viewer_until_the_end()),
            {"invitations": [{"as_owner": True, "as_inviter": False, "expires_at": "2026-12-31T12:00:00Z"}]},
            2,
            id="the-owner-of-an-open-invitation",
        ),
        pytest.param(
            VIEWER,
            entered(a_call_told_to_the_viewer_at_its_end()),
            {"ended_calls": [{"outcome": "busy", "at": "2026-12-15T12:00:00Z"}]},
            1,
            id="told-an-ended-call",
        ),
        pytest.param(VIEWER, seated_for_the_owner, {"admissions": [{"generation": STAY}]}, 2, id="admitted-to-a-stay"),
        pytest.param(
            AGENT_SUBJECT,
            kept_seated,
            {"book_entry": {"epoch": EPOCH}, "seat": A_STAY},
            2,
            id="a-seated-agent-account",
        ),
        pytest.param(
            AGENT_SUBJECT,
            entered(an_invitation_from_the_viewer_until_the_end()),
            {"book_entry": {"epoch": EPOCH, "invitation": {"expires_at": "2026-12-31T12:00:00Z"}}},
            2,
            id="an-agent-account-holding-an-open-invitation",
        ),
        pytest.param(
            AGENT_SUBJECT,
            entered(a_call_told_to_the_viewer_at_its_end()),
            {"book_entry": {"epoch": EPOCH, "ended_call": {"outcome": "busy", "at": "2026-12-15T12:00:00Z"}}},
            1,
            id="an-agent-account-holding-an-ended-call",
        ),
    ],
)
def test_an_export_lists_each_part_of_the_book_that_names_the_person_and_withholds_the_other_accounts(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    subject: str,
    arrangement: Arrangement,
    listed: dict[str, object],
    others: int,
) -> None:
    def exported(erasing: Erasing) -> None:
        arrangement(migrated_database)

        answer = ask(erasing.people, subject, erasing.token)

        assert answer.status_code == HTTPStatus.OK
        _, text, document = read_export(answer.content)
        data = cast("dict[str, object]", document["data"])
        assert {key: value for key, value in data.items() if key in CENTRE_KEYS} == listed
        assert {"kind": "centre_accounts", "count": others, "reason": "others"} in cast(
            "list[dict[str, object]]", document["withheld"]
        )
        assert [account for account in (OWNER, VIEWER, AGENT_SUBJECT) if account != subject and account in text] == []

    served(migrated_database, build_directory, issuer, mcp_url, exported, **the_viewer_and_owner_agree())
