"""What Board holds about a person, for webauth's people routes, which `WebAuth.install(..., people=)` mounts.

webauth owns the routes, the caller check, the export's ZIP, both erasure bodies and the person's sessions; this module
supplies the account and the cards that name the person through `webauth.ports.PersonHoldings`. webauth calls it on a
worker thread, outside its own sign-in entry, so the erasure may take the sign-in lock itself.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING, cast, override

from webauth.ports import (
    HeldExport,
    KindCount,
    OthersAction,
    OthersCount,
    PersonCounts,
    PersonHoldings,
    Withheld,
    WithheldReason,
)
from webauth.postgres import database_errors_as_store_errors

from board.store.accounts import PostgresSubjectUserStore
from board.store.cards import CardCount, cards_naming, count_cards_naming, delete_cards_naming

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence

    from sqlalchemy import Connection
    from webauth.ports import ExportValue

    from board.store.accounts import AccountRecord
    from board.store.cards import HeldCard
    from board.store.postgres import PostgresSignIn

ACCOUNT_DATA_KEY = "account"
ACCOUNT_KIND = "account"
CARDS_DATA_KEY = "cards"
CARD_KIND = "card"
CARD_PEOPLE_KIND = "card_people"


def _counts(accounts: int, cards: CardCount) -> PersonCounts:
    """A card another account asked is an object that account keeps and loses with the erasure."""
    others = (OthersCount(CARD_KIND, cards.kept_by_others, OthersAction.DELETE),) if cards.kept_by_others else ()
    return PersonCounts(
        kinds=(KindCount(ACCOUNT_KIND, accounts), KindCount(CARD_KIND, cards.named)), affects_others=others
    )


def _card_export(subject: str, card: HeldCard) -> dict[str, ExportValue]:
    """The subject's part of a card: the card as sent and the roles the subject has in it."""
    return {
        "repository": card.repository,
        "item": card.item,
        "card_hash": card.card_hash,
        "asked_by": card.asked_by,
        "asked_on": card.asked_on.isoformat(),
        "received_at": card.received_at,
        "card": cast("Mapping[str, ExportValue]", card.card),
        "as_asker": card.account_id == subject,
        "as_listener": subject in card.listeners,
        "as_concerned": subject in card.concerned,
    }


def _other_people(subject: str, cards: Sequence[HeldCard]) -> int:
    """How many people other than the subject the cards name, the asking account included, each counted once per
    card."""
    return sum(len({card.account_id, *card.listeners, *card.concerned} - {subject}) for card in cards)


class PostgresPersonHoldings(PersonHoldings):
    """Board's `PersonHoldings`: the account in Postgres, whose sessions webauth stores aside and which end with it. A
    read that cannot reach the database raises `StoreUnavailableError`, which webauth answers with 503."""

    def __init__(self, sign_in: PostgresSignIn) -> None:
        self._sign_in = sign_in

    @override
    def export(self, subject: str) -> HeldExport:
        with self._read(subject) as (connection, account):
            cards = cards_naming(connection, subject)
        data: dict[str, ExportValue] = {}
        if account is not None:
            data[ACCOUNT_DATA_KEY] = {"username": account.username, "role": account.role, "kind": account.kind.value}
        if cards:
            data[CARDS_DATA_KEY] = [_card_export(subject, card) for card in cards]
        others = _other_people(subject, cards)
        return HeldExport(
            data=data, withheld=(Withheld(CARD_PEOPLE_KIND, others, WithheldReason.OTHERS),) if others else ()
        )

    @override
    def census(self, subject: str) -> PersonCounts:
        with self._read(subject) as (connection, account):
            return _counts(int(account is not None), count_cards_naming(connection, subject))

    @contextmanager
    @override
    def stop_work(self, subject: str) -> Generator[tuple[KindCount, ...]]:
        """Board runs no work for a person, so an erasure never finds any to wait for. The read ahead of the erasure
        makes an unreachable database answer 503, which promises that nothing changed, before anything is blocked."""
        self.census(subject)
        yield ()

    @override
    def erase(self, subject: str) -> PersonCounts:
        """The cards that name the person go before the account, in the account's one sign-in entry, so every sign-in,
        logout and token admission of every pod waits for the commit, and the cascade ends any session that arose
        meanwhile."""
        with self._sign_in.account_entry() as (connection, accounts, _):
            removed = delete_cards_naming(connection, subject)
            return _counts(int(accounts.delete(subject)), removed)

    @contextmanager
    def _read(self, subject: str) -> Generator[tuple[Connection, AccountRecord | None]]:
        """The account of `subject` and the read connection it came from, in one transaction."""
        with database_errors_as_store_errors(), self._sign_in.engine.begin() as connection:
            yield connection, PostgresSubjectUserStore(connection).get(subject)
