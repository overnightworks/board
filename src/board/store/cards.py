"""The cards asked at the centre: kept once by their repository, item and hash."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from webauth.postgres import database_errors_as_store_errors

from board.store.schema import cards

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date, datetime

    from sqlalchemy import Connection, Engine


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
class CardCount:
    """The cards that name a subject: `named` in all, `kept_by_others` of them asked by another account."""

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
    keeps the row it has. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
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
        return connection.execute(statement).first() is not None


def _names(subject: str) -> ColumnElement[bool]:
    """The cards the subject's account asked and those whose wide set (listeners and concerned) holds the subject."""
    return or_(cards.c.account_id == subject, cards.c.listeners.any(subject), cards.c.concerned.any(subject))


def cards_naming(connection: Connection, subject: str) -> list[HeldCard]:
    """The cards that name the subject, in the order they were kept."""
    rows = connection.execute(select(cards).where(_names(subject)).order_by(cards.c.received_at, cards.c.card_hash))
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


def count_cards_naming(connection: Connection, subject: str) -> CardCount:
    """How many cards name the subject, and how many of those another account asked."""
    named, kept_by_others = connection.execute(
        select(func.count(), func.count().filter(cards.c.account_id != subject)).where(_names(subject))
    ).one()
    return CardCount(named=named, kept_by_others=kept_by_others)


def delete_cards_naming(connection: Connection, subject: str) -> CardCount:
    """Deletes every card that names the subject on the caller's transaction and counts what went."""
    asking_accounts = connection.execute(delete(cards).where(_names(subject)).returning(cards.c.account_id)).scalars()
    accounts = list(asking_accounts)
    return CardCount(named=len(accounts), kept_by_others=sum(account != subject for account in accounts))
