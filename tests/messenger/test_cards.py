"""An inbox line of aco as the arguments of `ask`: the card cut to what the served Board declares, under the line's own
hash, and nothing at all for a Board whose `ask` could not keep it as it is."""

import copy
from typing import TYPE_CHECKING, Any, cast

import pytest
from aco.card_contract import AskArguments, card_hash

from board.messenger.cards import ask_of, declared_card
from board.web.ask import ask_tool
from board.web.centre import CENTRE
from tests.support.card import ASKED_BY, ASKED_ON, CARD_ITEM, CARD_REPOSITORY, card, card_line, card_line_of_a_newer_aco

if TYPE_CHECKING:
    from collections.abc import Callable

    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject

pytestmark = pytest.mark.integration


async def _keeps_nothing(**_kept: object) -> bool:
    raise AssertionError("no ask reaches Board here")


def the_served_ask() -> ToolDeclaration:
    """`ask` as Board's server declares it."""
    return ask_tool(_keeps_nothing).declaration


def the_ask_of(line: JsonObject, repository: str = CARD_REPOSITORY) -> JsonObject | None:
    declared = declared_card([the_served_ask()])
    return ask_of(line, card=declared, place=CENTRE.id, repository=repository, item=CARD_ITEM)


def test_the_ask_of_a_line_is_one_the_contract_takes_with_the_lines_card_under_the_lines_hash() -> None:
    line = card_line()

    arguments = the_ask_of(line)

    assert arguments is not None
    assert arguments == {
        "place": CENTRE.id,
        "repository": CARD_REPOSITORY,
        "item": CARD_ITEM,
        "asked_by": ASKED_BY,
        "asked_on": ASKED_ON,
        "card": card(),
        "card_hash": line["card_hash"],
    }
    of_aco = {key: value for key, value in arguments.items() if key not in {"place", "card_hash"}}
    assert card_hash(AskArguments.from_json(of_aco).card) == line["card_hash"]


@pytest.mark.parametrize(
    ("stored", "sent"),
    [
        pytest.param("design", "design", id="a-stored-role-wins"),
        pytest.param(None, "a", id="no-stored-role-is-the-repositorys-name-without-the-owner"),
    ],
)
def test_a_line_is_asked_under_its_stored_role_or_else_its_repositorys_name(stored: str | None, sent: str) -> None:
    arguments = the_ask_of(card_line(asked_by=stored))

    assert arguments is not None
    assert arguments["asked_by"] == sent


def test_a_line_that_holds_no_day_is_asked_without_one() -> None:
    arguments = the_ask_of({**card_line(), "asked_on": None})

    assert arguments is not None
    assert "asked_on" not in arguments


def test_a_key_the_declared_card_does_not_name_is_cut_and_the_ask_still_carries_the_lines_hash() -> None:
    line = card_line_of_a_newer_aco()

    arguments = the_ask_of(line)

    assert arguments is not None
    assert arguments["card"] == card()
    assert arguments["card_hash"] == line["card_hash"]


def test_a_line_without_a_hash_is_not_asked() -> None:
    line = card_line()
    del line["card_hash"]

    assert the_ask_of(line) is None


def _without_card_hash(declared: dict[str, Any]) -> None:
    del declared["card_hash"]


def _without_card(declared: dict[str, Any]) -> None:
    del declared["card"]


def _card_without_properties(declared: dict[str, Any]) -> None:
    declared["card"] = {"type": "object"}


def _card_that_is_no_object(declared: dict[str, Any]) -> None:
    declared["card"] = True


def _options_that_are_no_list(declared: dict[str, Any]) -> None:
    declared["card"]["properties"]["options"] = {"type": "string"}


def _options_of_no_properties(declared: dict[str, Any]) -> None:
    declared["card"]["properties"]["options"]["items"] = {"type": "object"}


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(_without_card_hash, id="no-card-hash"),
        pytest.param(_without_card, id="no-card"),
        pytest.param(_card_without_properties, id="a-card-that-names-no-properties"),
        pytest.param(_card_that_is_no_object, id="a-card-that-is-no-object"),
        pytest.param(_options_that_are_no_list, id="options-that-are-no-list"),
        pytest.param(_options_of_no_properties, id="options-that-name-no-properties"),
    ],
)
def test_an_ask_a_line_cannot_be_cut_to_declares_no_card(change: Callable[[dict[str, Any]], None]) -> None:
    served = the_served_ask()
    parameters = copy.deepcopy(served.parameters)
    change(cast("dict[str, Any]", parameters["properties"]))

    assert declared_card([served.model_copy(update={"parameters": parameters})]) is None
    assert declared_card([served]) is not None


def test_a_board_that_declares_no_ask_declares_no_card() -> None:
    assert declared_card([]) is None
