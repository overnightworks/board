"""The `report_waiting` tool: an agent seated at the centre reports every card of its account that still waits, the
repositories it read in full and what it could not cover, and the centre removes the account's other cards of those
repositories and keeps the report in place of the account's earlier one. Which account that is comes from the call's
token, never from an argument."""

import json
from typing import TYPE_CHECKING, Protocol

from agents.mcp_server.route_call import ARGUMENTS_REFUSED_TEXT
from agents.member import member_arguments
from agents.tools import ToolOutcome, tool_parameters
from pydantic import ValidationError

from board.web.ask import KeepingCall, keeping_tool
from board.web.tool_contract import REPORT_WAITING, ReportAnswer, ReportArguments

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence
    from datetime import datetime

    from agents.mcp_server import PersonTool

DESCRIPTION = (
    "Report to the centre every card of your account that still waits, by repository, item and hash, the repositories "
    "you read in full, each as owner/name, and what you could not cover: a repository, or one item of it. The centre "
    "removes your other cards of the repositories you read, keeps this report in place of your last one, adds to it "
    "each repository you did not read of which it still holds a card that names this report's people, and answers how "
    "many cards it removed."
)


class KeepsReport[Answer](Protocol):
    """Removes the account's cards of a repository of `read` that neither wait nor fall under what the report could not
    cover, an entry without an item being a whole repository, and keeps the report with the ids of its listeners and
    concerned, adding repositories that were not read; the answer says how many cards went, or awaits to. The store
    supplies it, host fits it."""

    def __call__(
        self,
        *,
        account_id: str,
        waiting: Sequence[tuple[str, int, str]],
        incomplete: Sequence[tuple[str, int | None]],
        read: Sequence[str],
        listeners: Sequence[str],
        concerned: Sequence[str],
        reported_at: datetime,
    ) -> Answer: ...


def _refused_text(refusal: ValidationError) -> str:
    """Each failing argument by its path and the kind of its failure, and no value."""
    failures = {f"{'.'.join(map(str, failure['loc']))} ({failure['type']})" for failure in refusal.errors()}
    return f"{ARGUMENTS_REFUSED_TEXT}: {', '.join(sorted(failures))}"


def report_tool(keep: KeepsReport[Awaitable[int]], now: Callable[[], datetime]) -> PersonTool:
    """The tool that keeps a report through `keep` at the time `now` tells."""

    async def report(call: KeepingCall) -> ToolOutcome:
        try:
            reported = member_arguments(ReportArguments, call.arguments)
        except ValidationError as refusal:
            return ToolOutcome(_refused_text(refusal), is_error=True)
        removed = await keep(
            account_id=call.account_id,
            waiting=[(card.repository, card.item, card.card_hash) for card in reported.waiting],
            incomplete=[(entry.repository, entry.item) for entry in reported.incomplete],
            read=reported.read,
            listeners=call.listeners,
            concerned=call.concerned,
            reported_at=now(),
        )
        return ToolOutcome(json.dumps(ReportAnswer(removed=removed).model_dump()), is_error=False)

    return keeping_tool(REPORT_WAITING, DESCRIPTION, tool_parameters(ReportArguments), report)
