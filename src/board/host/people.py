"""Board's people routes: platform's export and erasure of one person, which webauth answers for the one client of the
realm that holds the people token. The caller is an admin's access token on a machine path of the bearer gate; Board
supplies the holdings and the client to webauth's `install`, and writes no route, body or token check of its own."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from webauth.middleware import MachinePaths
from webauth.people import PEOPLE_PATH_PREFIX
from webauth.policies import AuthorizedParties, PathRules

if TYPE_CHECKING:
    from webauth.ports import PersonHoldings

    from board.config.settings import RealmSettings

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


def build_people(realm: RealmSettings, holdings: PersonHoldings) -> PeopleMount | None:
    """The mount for the realm's people client, or none without one: neither route exists then."""
    return None if realm.people_client_id is None else PeopleMount(realm.people_client_id, holdings)
