"""The `ask` tool: an agent seated at the centre asks it a card, and the centre keeps the card once; and `keeping_tool`,
what every tool that keeps something at the centre shares with it. The card's arguments, rules, defects and hash are
aco's (`aco.card_contract`), and a caller may send that hash to have the card kept only under it; this module is the
one place Board imports aco, so the card's schema, the numbers an item may have and the letters of its options, which
the Decisions read types its answer by, come from here."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, cast

from aco.card_contract import (
    MAXIMUM_ITEM,
    MINIMUM_ITEM,
    AskAnswer,
    AskArguments,
    CardContractError,
    ask_arguments_schema,
    card_hash,
    card_schema,
)
from aco.expectation_grammar import OPTION_LETTERS
from agents.mcp_server import PersonRequest, PersonTool
from agents.mcp_server.route_call import tell_answer_parties
from agents.member import AnswerParties
from agents.tools import ToolDeclaration, ToolFacts, ToolKind, ToolOutcome, tool_parameters
from agents.turn import StrictModel

from board.tool_contract import ASK, CARD_HASH_ARGUMENT, CARD_HASH_DIFFERS, PLACE_ARGUMENT
from board.web.centre import CENTRE, CentreId

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping, Sequence
    from datetime import date

    from agents.turn import JsonObject

__all__ = [
    "DESCRIPTION",
    "MAXIMUM_ITEM",
    "MINIMUM_ITEM",
    "OPTION_LETTERS",
    "AtTheCentre",
    "KeepingCall",
    "KeepsCard",
    "ask_tool",
    "card_schema",
    "keeping_tool",
    "no_call_meta_text",
]


def no_call_meta_text(tool: str) -> str:
    """What `tool` answers a call without the meta that says whom its words reached and drew on."""
    return f"{tool} needs the call's meta with its listeners and concerned"


DESCRIPTION = (
    "Ask the centre a decision card for an item of a repository. It answers the card's hash and whether the card was "
    "new; the same card asked again is kept once. "
    f"Send `{CARD_HASH_ARGUMENT}` only if you hold the hash aco printed for this card; the centre then keeps the card "
    "only under that hash."
)


class KeepsCard[Answer](Protocol):
    """Keeps a card with the plain values of its ask, the asking account and the ids of its listeners and concerned;
    the answer says whether the card was new, or awaits to. The store supplies it, host fits it."""

    def __call__(
        self,
        *,
        repository: str,
        item: int,
        card_hash: str,
        asked_by: str,
        asked_on: date,
        card: Mapping[str, object],
        account_id: str,
        listeners: Sequence[str],
        concerned: Sequence[str],
    ) -> Answer: ...


@dataclass(frozen=True)
class KeepingCall:
    """A relayed call that keeps something: the asking account, the tool's arguments without the place and the ids of
    the people its turn reached (listeners) and drew on (concerned)."""

    account_id: str
    arguments: JsonObject
    listeners: Sequence[str]
    concerned: Sequence[str]


class AtTheCentre(StrictModel):
    """The centre as the place a call is sent to."""

    place: CentreId


def _properties_of(schema: Mapping[str, object]) -> dict[str, object]:
    return cast("dict[str, object]", schema["properties"])


def _at_the_centre(schema: Mapping[str, object]) -> dict[str, object]:
    """The arguments of `schema`, and the centre as the place they are sent to."""
    place = tool_parameters(AtTheCentre)
    required = cast("list[str]", schema["required"])
    return {
        **schema,
        "properties": {**_properties_of(place), **_properties_of(schema)},
        "required": [*cast("list[str]", place["required"]), *required],
    }


def keeping_tool(
    name: str,
    description: str,
    arguments_schema: Mapping[str, object],
    keep: Callable[[KeepingCall], Awaitable[ToolOutcome]],
    record: type[StrictModel] | None = None,
) -> PersonTool:
    """A tool at the centre that keeps what its call sends, whose arguments are the place and those of
    `arguments_schema`. The front refuses a call that does not fit `record`, the record of the whole call, before the
    guard. `keep` answers a call that carries its meta; a call without it, which the guard lets through, is refused."""

    async def answer(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        if request.call is None:
            return ToolOutcome(no_call_meta_text(name), is_error=True)
        # The answer shows no person, which a runner reads as told and not as unknown.
        tell_answer_parties(request.scope, AnswerParties(audience=(), present=()))
        return await keep(
            KeepingCall(
                account_id=request.caller.principal.sub,
                arguments={key: value for key, value in arguments.items() if key != PLACE_ARGUMENT},
                listeners=[person.sub for person in request.call.listeners or ()],
                concerned=[person.sub for person in request.call.concerned or ()],
            )
        )

    return PersonTool(
        ToolDeclaration(
            name=name,
            description=description,
            parameters=_at_the_centre(arguments_schema),
            facts=ToolFacts(
                kind=ToolKind.AT_PLACE,
                place_argument=PLACE_ARGUMENT,
                place_kind=CENTRE.kind,
                keeps=True,
                publishes=False,
            ),
        ),
        answer,
        arguments=record,
    )


def ask_tool(keep: KeepsCard[Awaitable[bool]]) -> PersonTool:
    """The tool that keeps an ask's card through `keep`."""

    async def ask(call: KeepingCall) -> ToolOutcome:
        of_aco = {key: value for key, value in call.arguments.items() if key != CARD_HASH_ARGUMENT}
        try:
            asked = AskArguments.from_json(of_aco)
        except CardContractError as refusal:
            return ToolOutcome(str(refusal), is_error=True)
        hash_of_card = card_hash(asked.card)
        # A sent null or a value that is no string differs too; only a call without the argument is not compared.
        if call.arguments.get(CARD_HASH_ARGUMENT, hash_of_card) != hash_of_card:
            return ToolOutcome(CARD_HASH_DIFFERS, is_error=True)
        written = await keep(
            repository=asked.repository,
            item=asked.item,
            card_hash=hash_of_card,
            asked_by=asked.asked_by,
            asked_on=asked.asked_on,
            card=asked.card,
            account_id=call.account_id,
            listeners=call.listeners,
            concerned=call.concerned,
        )
        return ToolOutcome(json.dumps(AskAnswer(card_hash=hash_of_card, written=written).to_json()), is_error=False)

    schema = ask_arguments_schema()
    properties = {**_properties_of(schema), CARD_HASH_ARGUMENT: {"type": "string"}}
    return keeping_tool(ASK, DESCRIPTION, {**schema, "properties": properties}, ask)
