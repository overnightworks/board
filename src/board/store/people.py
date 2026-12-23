"""What Board holds about a person, for webauth's people routes, which `WebAuth.install(..., people=)` mounts.

webauth owns the routes, the caller check, the export's ZIP, both erasure bodies and the person's sessions; this module
supplies the account and the cards that name the person, and the centre's part through a `CentreHoldings`, as
`webauth.ports.PersonHoldings`. webauth calls it on a worker thread, outside its own sign-in entry, so the erasure may
take the sign-in lock itself.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol, cast, override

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
from board.store.centre import PostgresCentreBook

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence
    from contextlib import AbstractContextManager

    from sqlalchemy import Connection
    from webauth.ports import AccountKind, ExportValue

    from board.store.accounts import AccountRecord
    from board.store.cards import HeldCard
    from board.store.postgres import PostgresSignIn

ACCOUNT_DATA_KEY = "account"
ACCOUNT_KIND = "account"
CARDS_DATA_KEY = "cards"
CARD_KIND = "card"
CARD_PEOPLE_KIND = "card_people"


type TakeOff = Callable[[PostgresCentreBook, AccountKind], PersonCounts]


class CentreHoldings(Protocol):
    """What the centre's book and seats hold about a person, which the host supplies from the web layer's decisions:
    `export` and `census` read on the transaction of `book` and take no lock, and `erasing` surrounds the erasure's
    transaction. It yields the step the erasure runs on that transaction, which takes the account's person off the book,
    and signals what changed once the block ends without a failure, after the commit."""

    def export(self, book: PostgresCentreBook, subject: str) -> HeldExport: ...

    def census(self, book: PostgresCentreBook, subject: str) -> PersonCounts: ...

    def erasing(self, subject: str) -> AbstractContextManager[TakeOff]: ...


def _counts(accounts: int, cards: CardCount, centre: PersonCounts) -> PersonCounts:
    """The account, the cards and then the centre's kinds, each in the order the people contract lists them. A card
    another account asked is an object that account keeps and loses with the erasure."""
    others = (OthersCount(CARD_KIND, cards.kept_by_others, OthersAction.DELETE),) if cards.kept_by_others else ()
    return PersonCounts(
        kinds=(KindCount(ACCOUNT_KIND, accounts), KindCount(CARD_KIND, cards.named), *centre.kinds),
        affects_others=(*others, *centre.affects_others),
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

    def __init__(self, sign_in: PostgresSignIn, centre: CentreHoldings) -> None:
        self._sign_in = sign_in
        self._centre = centre

    @override
    def export(self, subject: str) -> HeldExport:
        with self._read(subject) as (connection, account):
            cards = cards_naming(connection, subject)
            centre = self._centre.export(PostgresCentreBook(connection), subject)
        data: dict[str, ExportValue] = {}
        if account is not None:
            data[ACCOUNT_DATA_KEY] = {"username": account.username, "role": account.role, "kind": account.kind.value}
        if cards:
            data[CARDS_DATA_KEY] = [_card_export(subject, card) for card in cards]
        others = _other_people(subject, cards)
        return HeldExport(
            data={**data, **centre.data},
            files=(),
            withheld=(
                *((Withheld(CARD_PEOPLE_KIND, others, WithheldReason.OTHERS),) if others else ()),
                *centre.withheld,
            ),
        )

    @override
    def census(self, subject: str) -> PersonCounts:
        with self._read(subject) as (connection, account):
            return _counts(
                int(account is not None),
                count_cards_naming(connection, subject),
                self._centre.census(PostgresCentreBook(connection), subject),
            )

    @contextmanager
    @override
    def stop_work(self, subject: str) -> Generator[tuple[KindCount, ...]]:
        """Board runs no work for a person, so an erasure never finds any to wait for. The read ahead of the erasure
        makes an unreachable database answer 503, which promises that nothing changed, before anything is blocked."""
        self.census(subject)
        yield ()

    @override
    def erase(self, subject: str) -> PersonCounts:
        """The person goes off the centre's book first, as one act of the book's frame that locks the entries it needs,
        then the cards that name her, then the account, in the account's one sign-in entry, so every sign-in, logout and
        token admission of every pod waits for the commit, and the cascade ends any session that arose meanwhile and
        deletes her admissions and an agent account's own row and seat. The entry takes the sign-in lock before the
        frame takes its row locks, and no transaction that holds a row lock ever waits for the sign-in lock. An account
        that does not exist names nothing in the book, so it only counts."""
        with self._centre.erasing(subject) as take_off, self._sign_in.account_entry() as (connection, accounts, _):
            account = accounts.get(subject)
            book = PostgresCentreBook(connection)
            centre = self._centre.census(book, subject) if account is None else take_off(book, account.kind)
            removed = delete_cards_naming(connection, subject)
            return _counts(int(accounts.delete(subject)), removed, centre)

    @contextmanager
    def _read(self, subject: str) -> Generator[tuple[Connection, AccountRecord | None]]:
        """The account of `subject` and the read connection it came from, in one transaction that reads one snapshot, so
        the several statements of an export or a census never mix the states before and after a concurrent commit."""
        snapshots = self._sign_in.engine.execution_options(isolation_level="REPEATABLE READ")
        with database_errors_as_store_errors(), snapshots.begin() as connection:
            yield connection, PostgresSubjectUserStore(connection).get(subject)
