"""The centre's seats, who is present and its book of calls: which accounts sit at the centre, with what generation,
owner and name and the people admitted to the stay, read for the window the MCP front serves and the control's rows,
which accounts hold a live session, and each agent account's epoch with the invitation or ended call it holds. A seat
and the admissions to its stay are written and removed only in the book's transaction, for an agent whose entry the
same transaction locked, and read after that lock. A person's erase reads which agents' rows name her and the days an
agent's runner keeps what it remembers, with no lock."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agents.calling import NO_BOOK_ENTRY, BookEntry, CallOutcome, EndedCall, OpenInvitation
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from webauth.postgres import database_errors_as_store_errors, live_session_clause

from board.store.schema import accounts, centre_admissions, centre_book, centre_seats, sessions

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Mapping
    from datetime import datetime

    from sqlalchemy import Connection, Engine, Row
    from webauth.config import SessionLifetime

# The columns that hold the invitation or the ended call, which a saved entry sets or clears together.
_CALL_COLUMNS = tuple(column.name for column in centre_book.columns if column.name not in {"agent_account_id", "epoch"})


@dataclass(frozen=True)
class Seat:
    """The stay of an agent account that holds a seat: its generation, the account of its owner, its name and the
    accounts of the people admitted to the stay."""

    generation: str
    owner: str
    name: str
    admitted: frozenset[str]


def accounts_with_a_live_session(engine: Engine, now: datetime, lifetime: SessionLifetime) -> frozenset[str]:
    """The ids of the accounts that hold a session the session gate admits at `now` under `lifetime`, read in a
    connection of its own. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.connect() as connection:
        return frozenset(
            connection.execute(
                select(sessions.c.account_id).distinct().where(live_session_clause(sessions, now, lifetime))
            ).scalars()
        )


def _entry_of(row: Row[tuple[object, ...]]) -> BookEntry:
    invitation = (
        None
        if row.invitation_id is None
        else OpenInvitation(
            id=row.invitation_id,
            expires_at=row.invitation_expires_at,
            owner=row.invitation_owner_id,
            bound_to=row.invitation_bound_to,
            inviter=row.invitation_inviter_id,
        )
    )
    ended_call = (
        None
        if row.ended_outcome is None
        else EndedCall(inviter=row.ended_inviter_id, outcome=CallOutcome(row.ended_outcome), at=row.ended_at)
    )
    return BookEntry(epoch=row.epoch, invitation=invitation, ended_call=ended_call)


def _values_of(entry: BookEntry) -> dict[str, object]:
    values: dict[str, object] = {"epoch": entry.epoch, **dict.fromkeys(_CALL_COLUMNS)}
    if (invitation := entry.invitation) is not None:
        values |= {
            "invitation_id": invitation.id,
            "invitation_expires_at": invitation.expires_at,
            "invitation_owner_id": invitation.owner,
            "invitation_bound_to": invitation.bound_to,
            "invitation_inviter_id": invitation.inviter,
        }
    if (ended_call := entry.ended_call) is not None:
        values |= {
            "ended_inviter_id": ended_call.inviter,
            "ended_outcome": ended_call.outcome.value,
            "ended_at": ended_call.at,
        }
    return values


class PostgresCentreBook:
    """The centre's book on the transaction of one connection, which the caller commits or rolls back."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def entries(self, agents: Collection[str]) -> Mapping[str, BookEntry]:
        """The entry of each agent, which the transaction holds locked until it ends. It first inserts the rows the
        agents lack, then locks all of them in the order of the account, so two transactions that ask for the same
        agents never wait on each other in a circle, and the first call of an agent waits on a concurrent first call
        instead of overwriting it. An agent without an account has no row and the entry of epoch 0."""
        asked = sorted(set(agents))
        known_accounts = select(accounts.c.id).where(accounts.c.id.in_(asked)).order_by(accounts.c.id)
        self._connection.execute(
            insert(centre_book)
            .from_select([centre_book.c.agent_account_id], known_accounts)
            .on_conflict_do_nothing(index_elements=[centre_book.c.agent_account_id])
        )
        rows = self._connection.execute(
            select(centre_book)
            .where(centre_book.c.agent_account_id.in_(asked))
            .order_by(centre_book.c.agent_account_id)
            .with_for_update()
        )
        held = {row.agent_account_id: _entry_of(row) for row in rows}
        return {agent: held.get(agent, NO_BOOK_ENTRY) for agent in agents}

    def entry_unlocked(self, agent: str) -> BookEntry:
        """The entry of the agent as the transaction reads it, with no insert and no lock; an agent without a row has
        the entry of epoch 0."""
        row = self._connection.execute(select(centre_book).where(centre_book.c.agent_account_id == agent)).one_or_none()
        return NO_BOOK_ENTRY if row is None else _entry_of(row)

    def naming(self, person: str) -> Mapping[str, BookEntry]:
        """The entry of each agent whose row names the person as the owner or the inviter of its invitation or as the
        inviter of its ended call, as the transaction reads it, with no lock."""
        rows = self._connection.execute(
            select(centre_book).where(
                or_(
                    centre_book.c.invitation_owner_id == person,
                    centre_book.c.invitation_inviter_id == person,
                    centre_book.c.ended_inviter_id == person,
                )
            )
        )
        return {row.agent_account_id: _entry_of(row) for row in rows}

    def keep_days_of(self, agents: Collection[str]) -> Mapping[str, int | None]:
        """The days each seated agent's runner keeps what it remembers, as the transaction reads them, with no lock."""
        rows = self._connection.execute(
            select(centre_seats.c.account_id, centre_seats.c.keep_days).where(centre_seats.c.account_id.in_(agents))
        )
        return {row.account_id: row.keep_days for row in rows}

    def seats(self) -> Mapping[str, Seat]:
        """The stay of each account that holds a seat, as the transaction reads it, in one statement."""
        admitted = (
            select(func.array_agg(centre_admissions.c.person_account_id))
            .where(centre_admissions.c.agent_account_id == centre_seats.c.account_id)
            .scalar_subquery()
        )
        rows = self._connection.execute(
            select(
                centre_seats.c.account_id,
                centre_seats.c.generation,
                centre_seats.c.owner_account_id,
                centre_seats.c.name,
                admitted.label("admitted"),
            )
        )
        return {
            row.account_id: Seat(row.generation, row.owner_account_id, row.name, frozenset(row.admitted or ()))
            for row in rows
        }

    def seat(self, agent: str, *, generation: str, owner: str, name: str, keep_days: int | None) -> None:
        """Seats the agent, whose entry an earlier `entries` of the same transaction holds locked, with its stay's
        generation, its owner and name and the days its runner keeps what it remembers. The agent holds no seat: the
        insert never replaces one."""
        self._connection.execute(
            insert(centre_seats).values(
                account_id=agent, generation=generation, owner_account_id=owner, name=name, keep_days=keep_days
            )
        )

    def admit(self, agent: str, people: Collection[str]) -> None:
        """Admits some people, whose accounts exist and none of whom the stay admits yet, to the stay of the agent,
        whose entry an earlier `entries` of the same transaction holds locked and which holds a seat."""
        self._connection.execute(
            insert(centre_admissions).values(
                [{"agent_account_id": agent, "person_account_id": person} for person in people]
            )
        )

    def unseat(self, agent: str) -> None:
        """Removes the agent's seat, whose entry an earlier `entries` of the same transaction holds locked."""
        self._connection.execute(delete(centre_seats).where(centre_seats.c.account_id == agent))

    def save(self, agent: str, entry: BookEntry) -> None:
        """Writes the entry as the agent's row, which an earlier `entries` of the same transaction holds locked."""
        values = _values_of(entry)
        self._connection.execute(
            insert(centre_book)
            .values(agent_account_id=agent, **values)
            .on_conflict_do_update(index_elements=[centre_book.c.agent_account_id], set_=values)
        )


@contextmanager
def open_centre_book(engine: Engine) -> Generator[PostgresCentreBook]:
    """One transaction on the centre's book, committed when the block ends and rolled back when it raises. A database
    that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.begin() as connection:
        yield PostgresCentreBook(connection)
