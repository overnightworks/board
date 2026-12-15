"""Board's people routes: platform's export and erasure of one person, which webauth answers for the one client of the
realm that holds the people token. The caller is an admin's access token on a machine path of the bearer gate; Board
supplies the holdings and the client to webauth's `install`, and writes no route, body or token check of its own."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from anyio import from_thread
from webauth.middleware import MachinePaths
from webauth.people import PEOPLE_PATH_PREFIX
from webauth.policies import AuthorizedParties, PathRules

from board.store.people import CentreHoldings
from board.web.centre import wake_changed
from board.web.centre_people import centre_census, centre_export, take_off_the_book

if TYPE_CHECKING:
    from collections.abc import Generator

    from webauth.ports import AccountKind, HeldExport, PersonCounts, PersonHoldings

    from board.config.settings import RealmSettings
    from board.store.centre import PostgresCentreBook
    from board.store.people import TakeOff
    from board.web.centre import CentreActs, Change

PEOPLE_PATH_RULES = PathRules(prefixes=(PEOPLE_PATH_PREFIX,))


@dataclass(frozen=True)
class PeopleMount:
    """The people client whose token the routes admit, and what Board holds about a person."""

    client_id: str
    holdings: PersonHoldings

    @property
    def machine_paths(self) -> MachinePaths:
        """The paths the bearer gate takes the people client's token on."""
        return MachinePaths(PEOPLE_PATH_RULES, AuthorizedParties(frozenset({self.client_id})))


class PersonOnTheCentre(CentreHoldings):
    """What the centre holds about a person, decided by the web layer's acts. The export and the dry run read on the
    transaction the store hands in, with no call to the event loop. An erasure reads the snapshot of the centre once,
    before the store's transaction takes any lock, runs the act of the erase on that transaction and wakes what it
    changed after the commit, on the app's event loop, which the erasing thread reaches from its worker."""

    def __init__(self, acts: CentreActs) -> None:
        self._acts = acts

    @override
    def export(self, book: PostgresCentreBook, subject: str) -> HeldExport:
        return centre_export(book, subject)

    @override
    def census(self, book: PostgresCentreBook, subject: str) -> PersonCounts:
        return centre_census(book, subject)

    @contextmanager
    @override
    def erasing(self, subject: str) -> Generator[TakeOff]:
        acts = self._acts
        snapshot = from_thread.run(acts.snapshot)
        changes: list[Change] = []

        def take_off(book: PostgresCentreBook, kind: AccountKind) -> PersonCounts:
            counts, change = take_off_the_book(book, subject, kind, snapshot, acts.issuer)
            changes.append(change)
            return counts

        yield take_off
        for change in changes:
            from_thread.run(wake_changed, acts.wake, acts.issuer, change, snapshot)


def build_people(realm: RealmSettings, holdings: PersonHoldings) -> PeopleMount | None:
    """The mount for the realm's people client, or none without one: neither route exists then."""
    return None if realm.people_client_id is None else PeopleMount(realm.people_client_id, holdings)
