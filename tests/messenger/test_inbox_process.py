"""One read of the inbox through the `aco` on PATH: what is sent to it, where and with which environment it runs, how
each way it fails ends as a code, that no process is left behind and that nothing it writes reaches the log or
stderr."""

import asyncio
import json
import logging
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from logline.testing import captured

from board.config.settings import MESSENGER_PREFIX
from board.messenger.inbox import Inbox, Stopped, read_inbox
from tests.support.aco_stand_in import aco_stand_in, inbox_answer, item_row, repository_read, tool_result
from tests.support.card import CARD_TEXT, card, card_line
from tests.support.waiting import POLL_SECONDS, WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.support.aco_stand_in import AcoStandIn

pytestmark = pytest.mark.integration

SHORT_SECONDS = 1
THE_INBOX = inbox_answer(repository_read("owner/a", item_row(7, card_line())))
# Words of the card a broken answer carries.
CARD_WORDS = (CARD_TEXT, str(card()["question"]))
A_CARD = " ".join(CARD_WORDS)


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AcoStandIn:
    """The stand-in `aco`, the only program on PATH."""
    stand_in = aco_stand_in(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(stand_in.directory))
    return stand_in


def read(seconds: float = WAIT_SECONDS) -> Inbox | Stopped:
    return asyncio.run(read_inbox(seconds=seconds))


def test_it_starts_aco_in_no_checkout_without_the_messengers_settings_and_calls_read_inbox_alone(
    stand_in: AcoStandIn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(f"{MESSENGER_PREFIX}CLIENT_SECRET_FILE", str(tmp_path / "secret"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    stand_in.answers(THE_INBOX)

    inbox = read()

    assert isinstance(inbox, Inbox)
    assert inbox.read == ("owner/a",)
    [start] = stand_in.starts()
    assert start["cwd"] == "/"
    assert start["env"]["XDG_CONFIG_HOME"] == str(tmp_path / "config")
    assert [name for name in start["env"] if name.startswith(MESSENGER_PREFIX)] == []
    sent = [(message["method"], message.get("params", {})) for message in stand_in.received()]
    assert [method for method, _ in sent[:3]] == ["initialize", "notifications/initialized", "tools/call"]
    assert (sent[2][1]["name"], sent[2][1].get("arguments", {})) == ("read_inbox", {})
    assert stand_in.left_processes() == []


def test_without_an_aco_on_path_it_stops(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    assert read() == Stopped("aco_missing")


def a_tool_error(stand_in: AcoStandIn) -> None:
    result = {"content": [{"type": "text", "text": A_CARD}], "isError": True}
    stand_in.behaves(result=result)


def an_early_end(stand_in: AcoStandIn) -> None:
    stand_in.behaves(ends_early=True)


def a_line_that_is_no_json(stand_in: AcoStandIn) -> None:
    stand_in.behaves(lines=[f"{A_CARD} is no JSON"], stderr=A_CARD)


def another_shape(stand_in: AcoStandIn) -> None:
    stand_in.behaves(result=tool_result({"cards": [A_CARD]}), stderr=A_CARD)


def a_notification_the_client_cannot_check(stand_in: AcoStandIn) -> None:
    notification = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": A_CARD}}
    stand_in.behaves(lines=[json.dumps(notification)], stderr=A_CARD)


def a_result_the_client_cannot_check(stand_in: AcoStandIn) -> None:
    result = '{"jsonrpc": "2.0", "id": {id}, "result": {"content": ' + json.dumps(A_CARD) + "}}"
    stand_in.behaves(lines=[result], stderr=A_CARD)


@pytest.mark.parametrize(
    ("behave", "code"),
    [
        pytest.param(a_tool_error, "aco_refused", id="a-tool-error"),
        pytest.param(an_early_end, "aco_failed", id="it-ends-early"),
        pytest.param(a_line_that_is_no_json, "aco_failed", id="a-line-that-is-no-json"),
        pytest.param(another_shape, "malformed", id="an-answer-of-another-shape"),
        pytest.param(a_notification_the_client_cannot_check, "aco_failed", id="a-notification-the-client-cannot-check"),
        pytest.param(a_result_the_client_cannot_check, "aco_failed", id="a-result-the-client-cannot-check"),
    ],
)
def test_what_aco_answers_wrong_is_a_code_and_none_of_it_is_written(
    stand_in: AcoStandIn, capfd: pytest.CaptureFixture[str], behave: Callable[[AcoStandIn], None], code: str
) -> None:
    behave(stand_in)

    with captured("board-messenger") as lines:
        stopped = read()
        logging.getLogger("elsewhere").warning("elsewhere.after_the_read")

    written = lines.text() + "".join(capfd.readouterr())
    assert stopped == Stopped(code)
    assert [words for words in CARD_WORDS if words in written] == []
    assert [line["event"] for line in lines.all()] == ["elsewhere.after_the_read"]
    assert stand_in.left_processes() == []


def test_an_aco_that_answers_nothing_within_the_bound_is_ended(stand_in: AcoStandIn) -> None:
    stand_in.behaves(hangs=True)

    assert read(SHORT_SECONDS) == Stopped("timeout")

    assert [method["method"] for method in stand_in.received()][-1] == "tools/call"
    assert stand_in.left_processes() == []


async def until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not condition():
        assert time.monotonic() < deadline, "the condition did not come about"
        await asyncio.sleep(POLL_SECONDS)


def test_a_cancel_while_an_aco_that_outlives_its_stdin_is_closed_ends_the_read_with_no_process_left(
    stand_in: AcoStandIn,
) -> None:
    stand_in.answers(THE_INBOX, outlives_stdin=True)

    async def cancelled_while_closing() -> None:
        reading = asyncio.create_task(read_inbox(seconds=WAIT_SECONDS))
        await until(stand_in.stdin_ended)
        reading.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reading
        assert stand_in.left_processes() == []

    with captured("board-messenger") as lines:
        asyncio.run(cancelled_while_closing())
        logging.getLogger("elsewhere").warning("elsewhere.after_the_read")

    assert [line["event"] for line in lines.events("elsewhere.after_the_read")] == ["elsewhere.after_the_read"]


def test_the_pinned_aco_over_a_root_with_no_repository_refuses_the_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root, config = tmp_path / "root", tmp_path / "config" / "aco"
    root.mkdir()
    config.mkdir(parents=True)
    (config / "config.toml").write_text(f"root = {json.dumps(str(root))}\n")
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config.parent))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    assert read() == Stopped("aco_refused")
