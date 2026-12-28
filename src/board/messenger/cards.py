"""A line of the inbox as the arguments of `ask`: its card cut to what the served Board's `ask` declares for one, sent
under the hash aco printed for the line, so Board keeps the card only if it holds that very hash."""

from typing import TYPE_CHECKING, Final, cast

from board.tool_contract import ASK, CARD_HASH_ARGUMENT, PLACE_ARGUMENT

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject

_CARD: Final = "card"

# An object of JSON, as a tool's schema and aco's line hold one.
type _Object = Mapping[str, object]


def member(value: object, name: str) -> object:
    """The member `name` of `value`, `None` when `value` is no object or has none."""
    return cast("_Object", value).get(name) if isinstance(value, dict) else None


def declared_arguments(tools: Sequence[ToolDeclaration], tool_name: str) -> object:
    """The schema of each argument the tool `tool_name` among `tools` declares; `None` when there is no such tool."""
    return member(next((tool.parameters for tool in tools if tool.name == tool_name), None), "properties")


def declared_card(tools: Sequence[ToolDeclaration]) -> object:
    """The schema of the card the `ask` among `tools` declares; `None` when there is none a line can be cut to and sent
    under its hash, so that no line is ever sent uncut."""
    arguments = declared_arguments(tools, ASK)
    card = member(arguments, _CARD)
    option = member(member(member(card, "properties"), "options"), "items")
    cuttable = member(arguments, CARD_HASH_ARGUMENT) is not None and member(option, "properties")
    return card if cuttable else None


def cut(value: object, schema: object) -> object:
    """`value` without the members `schema` does not name."""
    properties = member(schema, "properties")
    if isinstance(value, dict) and properties is not None:
        named = cast("_Object", properties)
        given = cast("_Object", value)
        return {name: cut(held, named[name]) for name, held in given.items() if name in named}
    items = member(schema, "items")
    if isinstance(value, list) and items is not None:
        return [cut(held, items) for held in cast("list[object]", value)]
    return cast("object", value)


def asking_role(printed: Mapping[str, object], repository: str) -> object:
    """The role that asks what `printed` holds: the one it stores, else the repository's name without the owner."""
    return printed.get("asked_by", repository.rpartition("/")[2])


def ask_of(line: Mapping[str, object], *, card: object, place: str, repository: str, item: int) -> JsonObject | None:
    """The arguments that ask the card of `line`, cut to the schema `card`; `None` for a line without a hash."""
    card_hash = line.get(CARD_HASH_ARGUMENT)
    if card_hash is None:
        return None
    asked_on = line.get("asked_on")
    return cast(
        "JsonObject",
        {
            PLACE_ARGUMENT: place,
            "repository": repository,
            "item": item,
            "asked_by": asking_role(line, repository),
            **({} if asked_on is None else {"asked_on": asked_on}),
            _CARD: cut(line, card),
            CARD_HASH_ARGUMENT: card_hash,
        },
    )
