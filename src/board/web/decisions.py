"""The Decisions view's read: the cards the centre keeps whose listeners name the signed-in person, and what the reports
whose listeners name her say about how much of her cards that is. It is no read of the centre: a person sees a card and
learns of a report only through the listeners they name, never through the concerned or the asking account, and the
answer tells no account and no set of people. The card's schema is aco's (`aco.card_contract.card_schema`) and
so are the letters of its options (`OPTION_LETTERS`); both come through `board.web.ask`, the one module that imports
aco, and the wire takes them through this module."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, RootModel
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

from board.tool_contract import REPORT_FRESH_FOR
from board.web.api_prefix import API_PREFIX
from board.web.ask import OPTION_LETTERS, card_schema
from board.web.installed import installed_on_app

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from fastapi import FastAPI
    from pydantic.config import JsonDict

__all__ = ["CARDS_PATH", "OPTION_LETTERS", "install_cards", "serve_cards"]

CARDS_PATH = f"{API_PREFIX}cards"
READERS_STATE = "card_readers"


def _schema_of_aco(schema: JsonDict) -> None:
    schema.update(cast("JsonDict", card_schema()))


class Card(RootModel[dict[str, object]]):
    """A card as the agent sent it; its schema is aco's."""

    model_config = ConfigDict(json_schema_extra=_schema_of_aco)


class AskedCard(BaseModel):
    """A card asked for the signed-in person with the repository and item it is about, its hash and the desk and day it
    was asked."""

    repository: str
    item: int
    card_hash: str
    asked_by: str
    asked_on: date
    card: Card


class Uncovered(BaseModel):
    """A repository a report could not cover, or the one item of it that `item` numbers."""

    model_config = ConfigDict(frozen=True)

    repository: str
    item: int | None = None


class LastReport(BaseModel):
    """What the reports that name the person as listener say of a list: the oldest time of those that speak for it,
    whether that is all of them and the time is still fresh, and each repository or item one of them could not cover,
    once."""

    reported_at: datetime
    fresh: bool
    incomplete: list[Uncovered]


class CardsAnswer(BaseModel):
    """The cards the person is a listener of, oldest kept first, and what her reports say, or `never` without one."""

    cards: list[AskedCard]
    report: LastReport | Literal["never"]


class ListedReport(Protocol):
    """A kept report as a listener reads it: when it came, what it holds as not covered and its current steps, none
    where it says nothing of steps."""

    @property
    def reported_at(self) -> datetime: ...

    @property
    def incomplete(self) -> Sequence[Mapping[str, str | int]]: ...

    @property
    def steps(self) -> Sequence[Mapping[str, str | int]] | None: ...


@dataclass(frozen=True)
class CardReaders:
    """What the read routes read at each call: the cards and the reports whose listeners name a person, by the person's
    id, and the time."""

    cards_listed_to: Callable[[str], Sequence[AskedCard]]
    reports_listed_to: Callable[[str], Sequence[ListedReport]]
    now: Callable[[], datetime]


def summed(
    reports: Sequence[ListedReport], vouching: Sequence[ListedReport], now: datetime
) -> LastReport | Literal["never"]:
    """What `reports`, those that name a person as listener, say of a list that `vouching` of them speak for: `never`
    when none of them does, else the oldest time of those, `fresh` only when all of `reports` speak for it, and every
    gap of all of them once."""
    if not vouching:
        return "never"
    reported_at = min(report.reported_at for report in vouching)
    entries = dict.fromkeys(Uncovered.model_validate(entry) for report in reports for entry in report.incomplete)
    fresh = len(vouching) == len(reports) and now - reported_at < REPORT_FRESH_FOR
    return LastReport(reported_at=reported_at, fresh=fresh, incomplete=list(entries))


router = APIRouter()


def card_readers(request: Request) -> CardReaders:
    """The readers installed on the app that serves `request`. Raises `RuntimeError` for an app without them."""
    return installed_on_app(request, READERS_STATE, CardReaders, "install_cards")


@router.get(CARDS_PATH)
def cards(
    user: Annotated[AuthenticatedUser, Depends(current_user)], readers: Annotated[CardReaders, Depends(card_readers)]
) -> CardsAnswer:
    """The cards whose kept listeners name the signed-in person, oldest kept first, and what the reports whose listeners
    name her say."""
    # The reports are read first: a card asked before a report was kept is then among the cards that report speaks for.
    reports = readers.reports_listed_to(user.id)
    report = summed(reports, reports, readers.now())
    return CardsAnswer(cards=list(readers.cards_listed_to(user.id)), report=report)


def install_cards(app: FastAPI, readers: CardReaders) -> None:
    """Puts `readers` on `app` for the read routes to read at each call."""
    setattr(app.state, READERS_STATE, readers)


def serve_cards(app: FastAPI) -> None:
    """Adds the cards address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
