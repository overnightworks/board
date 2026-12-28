"""The cards asked at the centre, kept once by their repository, item and hash, and the last report of each asking
account, which removes the account's cards that no longer wait and carries the steps that wait. Both writes first hold
the seat of the asking agent, so a stay that ends waits for them and a person's erase finds what they wrote. A report's
steps are current while they came with it, which only this module decides: steps that are not current are handed to no
reader, no export and no later report."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, and_, case, delete, func, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from webauth.postgres import database_errors_as_store_errors

from board.store.centre import hold_seat
from board.store.schema import card_reports, cards

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date, datetime

    from sqlalchemy import Connection, Engine, Table

    from board.tool_contract import WaitingStep

# The steps of a report are current while they came with it: a writer that knows neither of their columns moves the
# report's time and leaves them behind.
_STEPS_CAME_WITH_THE_REPORT = card_reports.c.steps_reported_at == card_reports.c.reported_at
_CURRENT_STEPS = case((_STEPS_CAME_WITH_THE_REPORT, card_reports.c.steps)).label("current_steps")


@dataclass(frozen=True)
class HeldCard:
    """A kept card as the export lists it."""

    repository: str
    item: int
    card_hash: str
    asked_by: str
    asked_on: date
    received_at: datetime
    card: Mapping[str, object]
    account_id: str
    listeners: tuple[str, ...]
    concerned: tuple[str, ...]


@dataclass(frozen=True)
class ListedCard:
    """A kept card as a listener reads it: the card and its ask, naming no account and no person."""

    repository: str
    item: int
    card_hash: str
    asked_by: str
    asked_on: date
    card: Mapping[str, object]


@dataclass(frozen=True)
class ListedReport:
    """A kept report as a listener reads it: its time, what it could not cover and its current steps, none where it says
    nothing of steps, naming no account and no person."""

    reported_at: datetime
    incomplete: Sequence[Mapping[str, str | int]]
    steps: Sequence[Mapping[str, str | int]] | None = None


@dataclass(frozen=True)
class HeldReport:
    """A kept report as the export lists it."""

    reported_at: datetime
    incomplete: Sequence[Mapping[str, str | int]]
    account_id: str
    listeners: tuple[str, ...]
    concerned: tuple[str, ...]
    steps: Sequence[Mapping[str, str | int]] | None


@dataclass(frozen=True)
class NamingCount:
    """The cards, or the reports, that name a subject: `named` in all, `kept_by_others` of them another account's."""

    named: int
    kept_by_others: int


def keep_card(
    engine: Engine,
    *,
    repository: str,
    item: int,
    card_hash: str,
    asked_by: str,
    asked_on: date,
    card: Mapping[str, object],
    account_id: str,
    listeners: Sequence[str],
    concerned: Sequence[str],
) -> bool:
    """Keeps the card in one transaction and answers whether it was new: a card of the same repository, item and hash
    keeps the row it has. An account without a seat keeps nothing and fails. A database that fails raises
    `StoreUnavailableError` or `SessionStoreError`."""
    statement = (
        insert(cards)
        .values(
            repository=repository,
            item=item,
            card_hash=card_hash,
            asked_by=asked_by,
            asked_on=asked_on,
            card=dict(card),
            account_id=account_id,
            listeners=list(listeners),
            concerned=list(concerned),
        )
        .on_conflict_do_nothing(index_elements=[cards.c.repository, cards.c.item, cards.c.card_hash])
        .returning(cards.c.card_hash)
    )
    with database_errors_as_store_errors(), engine.begin() as connection:
        hold_seat(connection, account_id)
        return connection.execute(statement).first() is not None


def _names_all(table: Table, listeners: Sequence[str], concerned: Sequence[str]) -> ColumnElement[bool]:
    """Whether a card or a report names all of `listeners` among its listeners and all of `concerned` among its
    listeners and concerned: only such a row may bring what it holds to those people."""
    return and_(
        table.c.listeners.contains(list(listeners)),
        (table.c.listeners + table.c.concerned).contains(list(concerned)),
    )


def _held_outside(
    connection: Connection,
    account_id: str,
    covered: Sequence[str],
    listeners: Sequence[str],
    concerned: Sequence[str],
) -> Sequence[str]:
    """The repositories outside `covered` of which the account holds a card that may bring the name of its repository
    to `listeners` and `concerned`."""
    statement = (
        select(cards.c.repository)
        .where(
            cards.c.account_id == account_id,
            cards.c.repository.not_in(covered),
            _names_all(cards, listeners, concerned),
        )
        .distinct()
    )
    return connection.execute(statement).scalars().all()


def _kept_steps(
    connection: Connection,
    account_id: str,
    read: Sequence[str],
    listeners: Sequence[str],
    concerned: Sequence[str],
) -> list[Mapping[str, str | int]]:
    """The steps of the account's earlier report that a report which read `read` keeps: the current ones of another
    repository, when that report may bring them to `listeners` and `concerned`. Once the account has a report, its row
    is locked here until the transaction ends, so a report waits for another one of the account."""
    statement = (
        select(case((_names_all(card_reports, listeners, concerned), _CURRENT_STEPS)))
        .where(card_reports.c.account_id == account_id)
        .with_for_update()
    )
    steps: Sequence[Mapping[str, str | int]] | None = connection.execute(statement).scalar_one_or_none()
    read_repositories = frozenset(read)
    return [step for step in steps or () if step["repository"] not in read_repositories]


def keep_report(
    engine: Engine,
    *,
    account_id: str,
    waiting: Sequence[tuple[str, int, str]],
    incomplete: Sequence[tuple[str, int | None]],
    read: Sequence[str],
    steps: Sequence[WaitingStep] | None,
    listeners: Sequence[str],
    concerned: Sequence[str],
    reported_at: datetime,
) -> int:
    """Removes the account's cards of a repository of `read` that `waiting` does not name by repository, item and hash,
    except those of a repository (no item) or an item `incomplete` names, keeps the report in place of the account's
    earlier one, and answers how many cards went, all in one transaction. With `steps` the kept report holds them and
    the earlier report's current steps of a repository not in `read`, without `steps` it holds none. It holds
    `incomplete` and then, once each and by name, every other repository not in `read` of which the account still holds
    a card or a kept step. An earlier card brings its repository's name, and an earlier step is kept, only when its row
    names all the report's people: every one of `listeners` among its listeners, every one of `concerned` among its
    listeners and concerned. `read` itself is not kept. An account without a seat changes nothing and fails. A database
    that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    whole_repositories = [repository for repository, item in incomplete if item is None]
    single_items = [(repository, item) for repository, item in incomplete if item is not None]
    removal = (
        delete(cards)
        .where(
            cards.c.account_id == account_id,
            cards.c.repository.in_(read),
            tuple_(cards.c.repository, cards.c.item, cards.c.card_hash).not_in(waiting),
            cards.c.repository.not_in(whole_repositories),
            tuple_(cards.c.repository, cards.c.item).not_in(single_items),
        )
        .returning(cards.c.card_hash)
    )
    with database_errors_as_store_errors(), engine.begin() as connection:
        hold_seat(connection, account_id)
        removed = connection.execute(removal).all()
        kept = [] if steps is None else _kept_steps(connection, account_id, read, listeners, concerned)
        held_cards = _held_outside(connection, account_id, [*read, *whole_repositories], listeners, concerned)
        held_steps = {str(step["repository"]) for step in kept} - set(whole_repositories)
        unread = sorted(held_steps.union(held_cards))
        entries = [*incomplete, *((repository, None) for repository in unread)]
        report = {
            "reported_at": reported_at,
            "incomplete": [
                {"repository": repository} if item is None else {"repository": repository, "item": item}
                for repository, item in entries
            ],
            "listeners": list(listeners),
            "concerned": list(concerned),
            "steps": None if steps is None else [*(step.model_dump(mode="json") for step in steps), *kept],
            "steps_reported_at": None if steps is None else reported_at,
        }
        connection.execute(
            insert(card_reports)
            .values(account_id=account_id, **report)
            .on_conflict_do_update(index_elements=[card_reports.c.account_id], set_=report)
        )
    return len(removed)


def _names(table: Table, subject: str) -> ColumnElement[bool]:
    """The rows of the cards or the reports that the subject's account wrote and those whose wide set (listeners and
    concerned) holds the subject."""
    return or_(table.c.account_id == subject, table.c.listeners.any(subject), table.c.concerned.any(subject))


def cards_naming(connection: Connection, subject: str) -> list[HeldCard]:
    """The cards that name the subject, in the order they were kept."""
    rows = connection.execute(
        select(cards).where(_names(cards, subject)).order_by(cards.c.received_at, cards.c.card_hash)
    )
    return [
        HeldCard(
            repository=row.repository,
            item=row.item,
            card_hash=row.card_hash,
            asked_by=row.asked_by,
            asked_on=row.asked_on,
            received_at=row.received_at,
            card=row.card,
            account_id=row.account_id,
            listeners=tuple(row.listeners),
            concerned=tuple(row.concerned),
        )
        for row in rows
    ]


def cards_listed_to(engine: Engine, listener: str) -> list[ListedCard]:
    """The cards whose kept listeners name `listener`, oldest kept first, in a connection of its own. The asking account
    and the concerned never read through this; a database that fails raises `StoreUnavailableError` or
    `SessionStoreError`."""
    statement = (
        select(cards.c.repository, cards.c.item, cards.c.card_hash, cards.c.asked_by, cards.c.asked_on, cards.c.card)
        .where(cards.c.listeners.any(listener))
        .order_by(cards.c.received_at, cards.c.card_hash)
    )
    with database_errors_as_store_errors(), engine.connect() as connection:
        return [ListedCard(*row) for row in connection.execute(statement)]


def reports_listed_to(engine: Engine, listener: str) -> list[ListedReport]:
    """The reports whose kept listeners name `listener`, oldest first, in a connection of its own. The asking account
    and the concerned never read through this; a database that fails raises `StoreUnavailableError` or
    `SessionStoreError`."""
    statement = (
        select(card_reports.c.reported_at, card_reports.c.incomplete, _CURRENT_STEPS)
        .where(card_reports.c.listeners.any(listener))
        .order_by(card_reports.c.reported_at, card_reports.c.account_id)
    )
    with database_errors_as_store_errors(), engine.connect() as connection:
        return [ListedReport(*row) for row in connection.execute(statement)]


def reports_naming(connection: Connection, subject: str) -> list[HeldReport]:
    """The reports that name the subject, in the order of their time."""
    rows = connection.execute(
        select(card_reports, _CURRENT_STEPS)
        .where(_names(card_reports, subject))
        .order_by(card_reports.c.reported_at, card_reports.c.account_id)
    )
    return [
        HeldReport(
            reported_at=row.reported_at,
            incomplete=row.incomplete,
            account_id=row.account_id,
            listeners=tuple(row.listeners),
            concerned=tuple(row.concerned),
            steps=row.current_steps,
        )
        for row in rows
    ]


def empty_steps_not_current(connection: Connection) -> None:
    """Empties on the caller's transaction the steps of every report they did not come with, whoever it names: nobody
    can read them, and the store cannot tell to whom they were reported."""
    connection.execute(
        update(card_reports).where(~_STEPS_CAME_WITH_THE_REPORT).values(steps=None, steps_reported_at=None)
    )


def count_naming(connection: Connection, table: Table, subject: str) -> NamingCount:
    """How many rows of the cards or the reports name the subject, and how many of those another account wrote."""
    named, kept_by_others = connection.execute(
        select(func.count(), func.count().filter(table.c.account_id != subject)).where(_names(table, subject))
    ).one()
    return NamingCount(named=named, kept_by_others=kept_by_others)


def delete_naming(connection: Connection, table: Table, subject: str) -> NamingCount:
    """Deletes every card, or every report, that names the subject on the caller's transaction and counts what went."""
    writing_accounts = connection.execute(
        delete(table).where(_names(table, subject)).returning(table.c.account_id)
    ).scalars()
    accounts = list(writing_accounts)
    return NamingCount(named=len(accounts), kept_by_others=sum(account != subject for account in accounts))
