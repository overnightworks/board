"""What Board holds about a person, for webauth's people routes, which `WebAuth.install(..., people=)` mounts.

webauth owns the routes, the caller check, the export's ZIP, both erasure bodies and the person's sessions; this module
supplies the account, the cards and the reports that name the person, the files the bucket keeps of the person and their
rows, and the centre's part through a `CentreHoldings`, as `webauth.ports.PersonHoldings`. webauth calls it on a worker
thread, outside its own sign-in entry, so the erasure may take the sign-in lock itself. The bucket is listed and emptied
only while no database transaction is open: an unreachable bucket can hold a call for over 20 seconds.
"""

from contextlib import contextmanager
from functools import partial
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Protocol, cast, override

from webauth.ports import (
    ErasureIncomplete,
    HeldExport,
    HeldFile,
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
from board.store.attachments import attachments_of
from board.store.cards import (
    NamingCount,
    cards_naming,
    count_naming,
    delete_naming,
    empty_steps_not_current,
    reports_naming,
)
from board.store.centre import PostgresCentreBook
from board.store.schema import card_reports, cards

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping, Sequence
    from contextlib import AbstractContextManager

    from sqlalchemy import Connection
    from webauth.ports import AccountKind, ExportValue

    from board.store.accounts import AccountRecord
    from board.store.attachments import Attachment
    from board.store.cards import HeldCard, HeldReport
    from board.store.object_store import ObjectStore, StoredObject
    from board.store.postgres import PostgresSignIn

ACCOUNT_DATA_KEY = "account"
ACCOUNT_KIND = "account"
CARDS_DATA_KEY = "cards"
CARD_KIND = "card"
CARD_PEOPLE_KIND = "card_people"
CARD_REPORTS_DATA_KEY = "card_reports"
CARD_REPORT_KIND = "card_report"
CARD_REPORT_PEOPLE_KIND = "card_report_people"
ATTACHMENTS_DATA_KEY = "attachments"
ATTACHMENT_KIND = "attachment"


type TakeOff = Callable[[PostgresCentreBook, AccountKind], PersonCounts]


class CentreHoldings(Protocol):
    """What the centre's book and seats hold about a person, which the host supplies from the web layer's decisions:
    `export` and `census` read on the transaction of `book` and take no lock, and `erasing` surrounds the erasure's
    transaction. It yields the step the erasure runs on that transaction, which takes the account's person off the book,
    and signals what changed once the block ends without a failure, after the commit."""

    def export(self, book: PostgresCentreBook, subject: str) -> HeldExport: ...

    def census(self, book: PostgresCentreBook, subject: str) -> PersonCounts: ...

    def erasing(self, subject: str) -> AbstractContextManager[TakeOff]: ...


def _counts(accounts: int, held: Mapping[str, NamingCount], objects: int, centre: PersonCounts) -> PersonCounts:
    """The account, the cards and the reports of `held` by their kind, the bucket's objects and then the centre's kinds,
    each in the order the people contract lists them. A card or a report of another account is one that account keeps
    and loses with the erasure."""
    others = (
        OthersCount(kind, count.kept_by_others, OthersAction.DELETE)
        for kind, count in held.items()
        if count.kept_by_others
    )
    return PersonCounts(
        kinds=(
            KindCount(ACCOUNT_KIND, accounts),
            *(KindCount(kind, count.named) for kind, count in held.items()),
            KindCount(ATTACHMENT_KIND, objects),
            *centre.kinds,
        ),
        affects_others=(*others, *centre.affects_others),
    )


def _roles(subject: str, held: HeldCard | HeldReport) -> dict[str, ExportValue]:
    """The roles the subject has in a card or a report."""
    return {
        "as_asker": held.account_id == subject,
        "as_listener": subject in held.listeners,
        "as_concerned": subject in held.concerned,
    }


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
        **_roles(subject, card),
    }


def _report_export(subject: str, report: HeldReport) -> dict[str, ExportValue]:
    """The subject's part of a report: when it came, what it could not cover, its current steps where it has them and
    the roles the subject has in it."""
    return {
        "reported_at": report.reported_at,
        "incomplete": cast("ExportValue", report.incomplete),
        **({} if report.steps is None else {"steps": cast("ExportValue", report.steps)}),
        **_roles(subject, report),
    }


def _attachment_export(attachment: Attachment) -> dict[str, ExportValue]:
    return {
        "digest": attachment.digest,
        "media_type": attachment.media_type,
        "bytes": attachment.bytes,
        "uploaded_at": attachment.uploaded_at,
    }


def _held_file(object_store: ObjectStore, subject: str, stored: StoredObject) -> HeldFile:
    return HeldFile(
        path=PurePosixPath(stored.digest),
        kind=ATTACHMENT_KIND,
        bytes=stored.bytes,
        open=partial(object_store.reader, subject, stored.digest),
    )


def _other_people(subject: str, held: Sequence[HeldCard] | Sequence[HeldReport]) -> int:
    """How many people other than the subject the cards or the reports name, the asking account included, each counted
    once per card or report."""
    return sum(len({each.account_id, *each.listeners, *each.concerned} - {subject}) for each in held)


class PostgresPersonHoldings(PersonHoldings):
    """Board's `PersonHoldings`: the account in Postgres, whose sessions webauth stores aside and which end with it. A
    read that cannot reach the database raises `StoreUnavailableError`, which webauth answers with 503."""

    def __init__(self, sign_in: PostgresSignIn, object_store: ObjectStore, centre: CentreHoldings) -> None:
        self._sign_in = sign_in
        self._object_store = object_store
        self._centre = centre

    @override
    def export(self, subject: str) -> HeldExport:
        with self._read(subject) as (connection, account):
            held_cards = cards_naming(connection, subject)
            reports = reports_naming(connection, subject)
            attachments = attachments_of(connection, subject)
            centre = self._centre.export(PostgresCentreBook(connection), subject)
        objects = self._object_store.listed(subject)
        data: dict[str, ExportValue] = {}
        if account is not None:
            data[ACCOUNT_DATA_KEY] = {"username": account.username, "role": account.role, "kind": account.kind.value}
        if held_cards:
            data[CARDS_DATA_KEY] = [_card_export(subject, card) for card in held_cards]
        if reports:
            data[CARD_REPORTS_DATA_KEY] = [_report_export(subject, report) for report in reports]
        if attachments:
            data[ATTACHMENTS_DATA_KEY] = [_attachment_export(attachment) for attachment in attachments]
        others = (
            (CARD_PEOPLE_KIND, _other_people(subject, held_cards)),
            (CARD_REPORT_PEOPLE_KIND, _other_people(subject, reports)),
        )
        return HeldExport(
            data={**data, **centre.data},
            files=tuple(_held_file(self._object_store, subject, stored) for stored in objects),
            withheld=(
                *(Withheld(kind, count, WithheldReason.OTHERS) for kind, count in others if count),
                *centre.withheld,
            ),
        )

    @override
    def census(self, subject: str) -> PersonCounts:
        with self._read(subject) as (connection, account):
            accounts = int(account is not None)
            held = {
                CARD_KIND: count_naming(connection, cards, subject),
                CARD_REPORT_KIND: count_naming(connection, card_reports, subject),
            }
            centre = self._centre.census(PostgresCentreBook(connection), subject)
        return _counts(accounts, held, len(self._object_store.listed(subject)), centre)

    @contextmanager
    @override
    def stop_work(self, subject: str) -> Generator[tuple[KindCount, ...]]:
        """Board runs no work for a person, so an erasure never finds any to wait for. The read ahead of the erasure
        makes an unreachable database or bucket answer 503, which promises that nothing changed, before anything is
        blocked."""
        self.census(subject)
        yield ()

    @override
    def erase(self, subject: str) -> PersonCounts | ErasureIncomplete:
        """The person goes off the centre's book first, as one act of the book's frame that locks the entries it needs,
        then the cards that name her, then the reports that name her, and empties the steps of every report they did not
        come with, then the account, in the account's one sign-in entry, so every sign-in, logout and token admission of
        every pod waits for the commit, and the cascade ends any session that arose meanwhile and deletes her admissions
        and an agent account's own row and seat. The entry takes the sign-in lock before the frame takes its row locks,
        and no transaction that holds a row lock ever waits for the sign-in lock. An account that does not exist names
        nothing in the book, so it only counts.

        The bucket's objects go after the commit, which removed their rows with the account: a transaction that failed
        would otherwise leave rows whose bytes are gone, while the prefix keeps the files findable for a repeat."""
        with self._centre.erasing(subject) as take_off, self._sign_in.account_entry() as (connection, accounts, _):
            account = accounts.get(subject)
            book = PostgresCentreBook(connection)
            centre = self._centre.census(book, subject) if account is None else take_off(book, account.kind)
            removed = {
                CARD_KIND: delete_naming(connection, cards, subject),
                CARD_REPORT_KIND: delete_naming(connection, card_reports, subject),
            }
            empty_steps_not_current(connection)
            removed_accounts = int(accounts.delete(subject))
        deletion = self._object_store.delete_all(subject)
        counts = _counts(removed_accounts, removed, deletion.deleted, centre)
        return counts if deletion.complete else ErasureIncomplete(counts, leftover=())

    @contextmanager
    def _read(self, subject: str) -> Generator[tuple[Connection, AccountRecord | None]]:
        """The account of `subject` and the read connection it came from, in one transaction that reads one snapshot, so
        the several statements of an export or a census never mix the states before and after a concurrent commit."""
        snapshots = self._sign_in.engine.execution_options(isolation_level="REPEATABLE READ")
        with database_errors_as_store_errors(), snapshots.begin() as connection:
            yield connection, PostgresSubjectUserStore(connection).get(subject)
