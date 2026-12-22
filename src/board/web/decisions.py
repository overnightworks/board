"""The Decisions view's read: the cards the centre keeps whose listeners name the signed-in person. It is no read of the
centre: a person sees a card only through the listeners it names, never through the concerned or the asking account,
and the answer tells no account and no set of people. The card's schema is aco's (`aco.card_contract.card_schema`) and
so are the letters of its options (`OPTION_LETTERS`); both come through `board.web.ask`, the one module that imports
aco, and the wire takes them through this module."""

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Annotated, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, RootModel
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

from board.web.api_prefix import API_PREFIX
from board.web.ask import OPTION_LETTERS, card_schema
from board.web.installed import installed_on_app

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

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


class CardsAnswer(BaseModel):
    """The cards the person is a listener of, oldest kept first."""

    cards: list[AskedCard]


@dataclass(frozen=True)
class CardReaders:
    """What the route reads at each call: `listed_to` the cards whose listeners name a person, by the person's id."""

    listed_to: Callable[[str], Sequence[AskedCard]]


router = APIRouter()


def card_readers(request: Request) -> CardReaders:
    """The readers installed on the app that serves `request`. Raises `RuntimeError` for an app without them."""
    return installed_on_app(request, READERS_STATE, CardReaders, "install_cards")


@router.get(CARDS_PATH)
def cards(
    user: Annotated[AuthenticatedUser, Depends(current_user)], readers: Annotated[CardReaders, Depends(card_readers)]
) -> CardsAnswer:
    """The cards whose kept listeners name the signed-in person, oldest kept first."""
    return CardsAnswer(cards=list(readers.listed_to(user.id)))


def install_cards(app: FastAPI, readers: CardReaders) -> None:
    """Puts `readers` on `app` for the route to read at each call."""
    setattr(app.state, READERS_STATE, readers)


def serve_cards(app: FastAPI) -> None:
    """Adds the cards address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
