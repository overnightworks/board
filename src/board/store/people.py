"""What Board holds about a person, for webauth's people routes (`webauth.people.install_people_routes`).

webauth owns the routes, the caller check, the export's ZIP, both erasure bodies and the person's sessions; this module
supplies the account through `webauth.ports.PersonHoldings`. webauth calls it on a worker thread, outside its own
sign-in entry, so the erasure may take the sign-in lock itself.
"""

from contextlib import contextmanager
from typing import TYPE_CHECKING

from webauth.ports import HeldExport, KindCount, PersonCounts
from webauth.postgres import database_errors_as_store_errors

from board.store.accounts import PostgresSubjectUserStore

if TYPE_CHECKING:
    from collections.abc import Generator

    from webauth.ports import ExportValue

    from board.store.accounts import AccountRecord
    from board.store.postgres import PostgresSignIn

ACCOUNT_DATA_KEY = "account"
ACCOUNT_KIND = "account"


def _counts(accounts: int) -> PersonCounts:
    return PersonCounts(kinds=(KindCount(ACCOUNT_KIND, accounts),), affects_others=())


class PostgresPersonHoldings:
    """Board's `PersonHoldings`: the account in Postgres, whose sessions webauth stores aside and which end with it. A
    read that cannot reach the database raises `StoreUnavailableError`, which webauth answers with 503."""

    def __init__(self, sign_in: PostgresSignIn) -> None:
        self._sign_in = sign_in

    def export(self, subject: str) -> HeldExport:
        account = self._account_of(subject)
        data: dict[str, ExportValue] = {}
        if account is not None:
            data[ACCOUNT_DATA_KEY] = {"username": account.username, "role": account.role, "kind": account.kind.value}
        return HeldExport(data=data, withheld=())

    def census(self, subject: str) -> PersonCounts:
        return _counts(int(self._account_of(subject) is not None))

    @contextmanager
    def stop_work(self, subject: str) -> Generator[tuple[KindCount, ...]]:
        """Board runs no work for a person, so an erasure never finds any to wait for. The read ahead of the erasure
        makes an unreachable database answer 503, which promises that nothing changed, before anything is blocked."""
        self._account_of(subject)
        yield ()

    def erase(self, subject: str) -> PersonCounts:
        """The account goes in one sign-in entry, so every sign-in, logout and token admission of every pod waits for
        the commit, and the cascade ends any session that arose meanwhile."""
        with self._sign_in.account_entry() as (accounts, _):
            return _counts(int(accounts.delete(subject)))

    def _account_of(self, subject: str) -> AccountRecord | None:
        with database_errors_as_store_errors(), self._sign_in.engine.begin() as connection:
            return PostgresSubjectUserStore(connection).get(subject)
