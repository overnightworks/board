"""The cards asked at the centre: kept once by their repository, item and hash."""

from typing import TYPE_CHECKING

from sqlalchemy.dialects.postgresql import insert
from webauth.postgres import database_errors_as_store_errors

from board.store.schema import cards

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import date

    from sqlalchemy import Engine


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
