"""The cards asked at the centre, kept once by their repository, item and hash, and the last report of each asking
account, which removes the account's cards that no longer wait. Both writes first hold the seat of the asking agent, so
a stay that ends waits for them and a person's erase finds what they wrote."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, delete, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from webauth.postgres import database_errors_as_store_errors

from board.store.centre import hold_seat
from board.store.schema import card_reports, cards

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date, datetime

    from sqlalchemy import Connection, Engine, Table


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
    """A kept report as a listener reads it: its time and what it could not cover, naming no account and no person."""

    reported_at: datetime
    incomplete: Sequence[Mapping[str, str | int]]


@dataclass(frozen=True)
class HeldReport:
    """A kept report as the export lists it."""

    reported_at: datetime
    incomplete: Sequence[Mapping[str, str | int]]
    account_id: str
    listeners: tuple[str, ...]
    concerned: tuple[str, ...]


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


def _held_outside(
    connection: Connection,
    account_id: str,
    covered: Sequence[str],
    listeners: Sequence[str],
    concerned: Sequence[str],
) -> Sequence[str]:
    """The repositories outside `covered` of which the account holds a card that names all of `listeners` among its
    listeners and all of `concerned` among its listeners and concerned, by name: only such a card may bring the name of
    its repository to those people."""
    statement = (
        select(cards.c.repository)
        .where(
            cards.c.account_id == account_id,
            cards.c.repository.not_in(covered),
            cards.c.listeners.contains(list(listeners)),
            (cards.c.listeners + cards.c.concerned).contains(list(concerned)),
        )
        .distinct()
        .order_by(cards.c.repository)
    )
    return connection.execute(statement).scalars().all()


def keep_report(
    engine: Engine,
    *,
    account_id: str,
    waiting: Sequence[tuple[str, int, str]],
    incomplete: Sequence[tuple[str, int | None]],
    read: Sequence[str],
    listeners: Sequence[str],
    concerned: Sequence[str],
    reported_at: datetime,
) -> int:
    """Removes the account's cards of a repository of `read` that `waiting` does not name by repository, item and hash,
    except those of a repository (no item) or an item `incomplete` names, keeps the report in place of the account's
    earlier one, and answers how many cards went, all in one transaction. The kept report holds `incomplete` and then,
    once each and by name, every other repository not in `read` of which the account still holds a card that names all
    the report's people: every one of `listeners` among its listeners, every one of `concerned` among its listeners and
    concerned. `read` itself is not kept. An account without a seat changes nothing and fails. A database that fails
    raises `StoreUnavailableError` or `SessionStoreError`."""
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
        unread = _held_outside(connection, account_id, [*read, *whole_repositories], listeners, concerned)
        entries = [*incomplete, *((repository, None) for repository in unread)]
        report = {
            "reported_at": reported_at,
            "incomplete": [
                {"repository": repository} if item is None else {"repository": repository, "item": item}
                for repository, item in entries
            ],
            "listeners": list(listeners),
            "concerned": list(concerned),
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
        select(card_reports.c.reported_at, card_reports.c.incomplete)
        .where(card_reports.c.listeners.any(listener))
        .order_by(card_reports.c.reported_at, card_reports.c.account_id)
    )
    with database_errors_as_store_errors(), engine.connect() as connection:
        return [ListedReport(*row) for row in connection.execute(statement)]


def reports_naming(connection: Connection, subject: str) -> list[HeldReport]:
    """The reports that name the subject, in the order of their time."""
    rows = connection.execute(
        select(card_reports)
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
        )
        for row in rows
    ]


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
