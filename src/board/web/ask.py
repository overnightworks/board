"""The `ask` tool: an agent seated at the centre asks it a card, and the centre keeps the card once. The card's
arguments, rules, defects and hash are aco's (`aco.card_contract`); this module is the one place Board imports aco, so
the card's schema and the letters of its options, which the Decisions read types its answer by, come from here."""

import json
from typing import TYPE_CHECKING, Protocol, cast

from aco.card_contract import AskAnswer, AskArguments, CardContractError, ask_arguments_schema, card_hash, card_schema
from aco.expectation_grammar import OPTION_LETTERS
from agents.mcp_server import PersonRequest, PersonTool
from agents.mcp_server.route_call import tell_answer_parties
from agents.member import AnswerParties
from agents.tools import ToolDeclaration, ToolFacts, ToolKind, ToolOutcome

from board.web.centre import CENTRE

if TYPE_CHECKING:
    from collections.abc import Awaitable, Mapping, Sequence
    from datetime import date

    from agents.turn import JsonObject

__all__ = [
    "ASK",
    "DESCRIPTION",
    "NO_CALL_META_TEXT",
    "OPTION_LETTERS",
    "PLACE_ARGUMENT",
    "KeepsCard",
    "ask_tool",
    "card_schema",
]

ASK = "ask"
PLACE_ARGUMENT = "place"
NO_CALL_META_TEXT = "ask needs the call's meta with its listeners and concerned"
DESCRIPTION = (
    "Ask the centre a decision card for an item of a repository. It answers the card's hash and whether the card was "
    "new; the same card asked again is kept once."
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


def _parameters() -> dict[str, object]:
    """aco's arguments of an ask, and the centre as the place they are asked at."""
    schema = ask_arguments_schema()
    properties = cast("dict[str, object]", schema["properties"])
    required = cast("list[str]", schema["required"])
    return {
        **schema,
        "properties": {PLACE_ARGUMENT: {"type": "string", "const": CENTRE.id}, **properties},
        "required": [PLACE_ARGUMENT, *required],
    }


def ask_tool(keep: KeepsCard[Awaitable[bool]]) -> PersonTool:
    """The tool that keeps an ask's card through `keep`."""

    async def ask(request: PersonRequest, arguments: JsonObject) -> ToolOutcome:
        if request.call is None:
            return ToolOutcome(NO_CALL_META_TEXT, is_error=True)
        # The answer shows no person, which a runner reads as told and not as unknown.
        tell_answer_parties(request.scope, AnswerParties(audience=(), present=()))
        try:
            asked = AskArguments.from_json({name: value for name, value in arguments.items() if name != PLACE_ARGUMENT})
        except CardContractError as refusal:
            return ToolOutcome(str(refusal), is_error=True)
        hash_of_card = card_hash(asked.card)
        written = await keep(
            repository=asked.repository,
            item=asked.item,
            card_hash=hash_of_card,
            asked_by=asked.asked_by,
            asked_on=asked.asked_on,
            card=asked.card,
            account_id=request.caller.principal.sub,
            listeners=[person.sub for person in request.call.listeners or ()],
            concerned=[person.sub for person in request.call.concerned or ()],
        )
        return ToolOutcome(json.dumps(AskAnswer(card_hash=hash_of_card, written=written).to_json()), is_error=False)

    return PersonTool(
        ToolDeclaration(
            name=ASK,
            description=DESCRIPTION,
            parameters=_parameters(),
            facts=ToolFacts(
                kind=ToolKind.AT_PLACE,
                place_argument=PLACE_ARGUMENT,
                place_kind=CENTRE.kind,
                keeps=True,
                publishes=False,
            ),
        ),
        ask,
    )
