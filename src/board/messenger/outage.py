"""What a failed round means to the messenger. An outage of Board, the realm or the way there is waited out without
end; every other failure ends the messenger, whose unit starts it again."""

import logging
from http import HTTPStatus
from typing import TYPE_CHECKING, Final

from agents.member_outcomes import (
    LISTEN_NOT_HONORED_CODE,
    StatusFailure,
    TokenStatusFailure,
    UnusableAnswer,
    jsonrpc_code,
    status_code,
)
from mcp_types import INTERNAL_ERROR

if TYPE_CHECKING:
    from collections.abc import Sequence

_WAITS_SECONDS: Final = (1.0, 2.0, 4.0, 8.0, 16.0, 30.0)
# Beside every 5xx. A proxy whose routes are not loaded yet answers 404.
_WAITED_STATUSES: Final = frozenset({HTTPStatus.NOT_FOUND, HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.TOO_MANY_REQUESTS})
# A store that failed inside a call, and a front that ends its listens because it stops; trying the latter again
# without a wait would spin.
_WAITED_ANSWERS: Final = frozenset({jsonrpc_code(INTERNAL_ERROR), LISTEN_NOT_HONORED_CODE})

logger = logging.getLogger(__package__)


class MessengerEndedError(Exception):
    """The messenger cannot go on; the message is its one stderr line and holds no secret."""


def is_refused_token(failure: Exception) -> bool:
    """Whether Board refused the token it was brought; a status of the realm's grant is no such refusal."""
    return (
        isinstance(failure, StatusFailure)
        and not isinstance(failure, TokenStatusFailure)
        and failure.status == HTTPStatus.UNAUTHORIZED
    )


def _is_waited_out(failure: Exception) -> bool:
    match failure:
        case StatusFailure(status=status):
            # Board answers 401 also while it cannot read the realm's keys, so its 401 is an outage.
            return status >= HTTPStatus.INTERNAL_SERVER_ERROR or status in _WAITED_STATUSES or is_refused_token(failure)
        case UnusableAnswer(code=code):
            return code in _WAITED_ANSWERS
        case _:
            # No answer at all, and the errors of an answer that lands after its session ended.
            return True


def _code_of(failure: Exception) -> str:
    match failure:
        case StatusFailure(status=status):
            return status_code(status)
        case UnusableAnswer(code=code):
            return code
        case _:
            return "network"


class Outage:
    """The waiting that runs, if one does: the code it logged last and how long the next wait is."""

    def __init__(self) -> None:
        self._waits = 0
        self._code: str | None = None

    def next_wait(self, failures: Sequence[Exception]) -> float:
        """The seconds to wait before the next try after a round that failed in `failures`; raises
        `MessengerEndedError` when one of them is no outage."""
        ending = next((failure for failure in failures if not _is_waited_out(failure)), None)
        if ending is not None:
            peer = "the realm's token endpoint" if isinstance(ending, TokenStatusFailure) else "Board"
            raise MessengerEndedError(f"a call to {peer} failed with {_code_of(ending)}, which no wait mends")
        code = _code_of(failures[0])
        if code != self._code:
            logger.warning("messenger.waiting", extra={"code": code})
            self._code = code
        seconds = _WAITS_SECONDS[min(self._waits, len(_WAITS_SECONDS) - 1)]
        self._waits += 1
        return seconds

    def over(self) -> None:
        """A round was good again."""
        if self._code is not None:
            logger.info("messenger.resumed")
        self._waits, self._code = 0, None
