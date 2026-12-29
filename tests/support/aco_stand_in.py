"""`aco` as the messenger meets it: a program first on PATH that answers the MCP handshake and `read_inbox` as a file
of the test tells it, and records each of its starts and each line it reads. It runs as that program too, so it imports
the standard library alone. The builders below make the inbox it answers, in the shapes aco prints."""

import json
import os
import signal
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

_BEHAVIOUR = "behaviour.json"
_STARTS = "starts.jsonl"
_RECEIVED = "received.jsonl"
# Written once the client ended the stand-in's stdin, when the stand-in outlives that.
_STDIN_ENDED = "stdin-ended"


def tool_result(answer: object) -> dict[str, object]:
    """The result of a tool call that answers `answer`, as aco's server writes it."""
    return {"content": [{"type": "text", "text": json.dumps(answer)}], "structuredContent": answer, "isError": False}


def inbox_answer(
    *repositories: Mapping[str, object], unreadable: Sequence[Mapping[str, object]] = ()
) -> dict[str, object]:
    """What `read_inbox` answers with the entries of `repositories` and the checkouts it could not read."""
    return {"root": "/made/up/root", "repositories": list(repositories), "unreadable": list(unreadable)}


def repository_read(
    name: str, *rows: Mapping[str, object], unread: Sequence[int] = (), steps: Sequence[Mapping[str, object]] = ()
) -> dict[str, object]:
    """The entry of a repository read in full, with the items of `rows`, the numbers of the items `unread` and the
    `steps` that wait on the operator."""
    return {
        "repository": name,
        "items": list(rows),
        "steps": list(steps),
        "unread_items": [
            {"number": number, "title": "An item nobody can read", "reason": "a made up reason"} for number in unread
        ],
    }


def item_row(number: int, *lines: Mapping[str, object]) -> dict[str, object]:
    """The entry of the item `number` with its waiting `lines`."""
    return {"number": number, "title": "A made up item", "open": len(lines), "total": len(lines), "lines": list(lines)}


def step_row(number: int) -> dict[str, object]:
    """The entry of the step the item `number` waits on the operator for."""
    return {
        "number": number,
        "title": "A made up step item",
        "step": "A made up wait for the operator",
        "since": "2026-12-01",
        "url": f"https://forge.test/made/up/issues/{number}",
        "purpose": "A made up purpose of the step",
        "paste": "a made up command",
        "paste_kind": "command",
        "expected": "A made up outcome of the step",
    }


def without(entry: Mapping[str, object], key: str) -> dict[str, object]:
    """`entry` as an aco prints it that has no `key`."""
    return {name: value for name, value in entry.items() if name != key}


@dataclass(frozen=True)
class AcoStandIn:
    """The stand-in in `directory`, which holds the `aco` program."""

    directory: Path

    def answers(self, answer: object, **behaviour: object) -> None:
        """Every call of a tool answers `answer`, the process behaving as `behaviour` says."""
        self.behaves(result=tool_result(answer), **behaviour)

    def behaves(self, **behaviour: object) -> None:
        """`ends_early`: it exits before the handshake. `result`: what a call of a tool answers. `lines`: the raw lines
        it writes instead, `{id}` standing for the call's id, after which it exits. `stderr`: what it writes there on a
        call. `hangs`: it answers no call. `outlives_stdin`: it goes on once its stdin ends, until it is killed."""
        (self.directory / _BEHAVIOUR).write_text(json.dumps(behaviour))

    def starts(self) -> list[dict[str, Any]]:
        """Each start, in order: its pid, directory and environment."""
        return _records(self.directory / _STARTS)

    def received(self) -> list[dict[str, Any]]:
        """Each message read on stdin, in order."""
        return _records(self.directory / _RECEIVED)

    def stdin_ended(self) -> bool:
        return (self.directory / _STDIN_ENDED).exists()

    def left_processes(self) -> list[int]:
        """The pids of the starts whose process still exists."""
        return [start["pid"] for start in self.starts() if _exists(start["pid"])]


def aco_stand_in(directory: Path) -> AcoStandIn:
    """Writes the program `aco` into `directory`, which answers an inbox of no repository until told otherwise."""
    directory.mkdir(parents=True, exist_ok=True)
    program = directory / "aco"
    program.write_text(
        f"#!{sys.executable}\n"
        "import runpy, sys\n"
        f"sys.argv.append({str(directory)!r})\n"
        f"runpy.run_path({__file__!r}, run_name='__main__')\n"
    )
    program.chmod(0o755)
    stand_in = AcoStandIn(directory)
    stand_in.answers(inbox_answer())
    return stand_in


def _records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def _exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _record(path: Path, value: object) -> None:
    with path.open("a") as records:
        records.write(json.dumps(value) + "\n")


def _say(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _answer(message: Mapping[str, Any], result: object) -> None:
    _say(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}))


def _serve(directory: Path, behaviour: Mapping[str, Any]) -> None:
    for line in sys.stdin:
        message = json.loads(line)
        _record(directory / _RECEIVED, message)
        method = message.get("method")
        if method == "initialize":
            version = message["params"]["protocolVersion"]
            server = {"name": "aco", "version": "stand-in"}
            _answer(message, {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": server})
        elif method == "tools/list":
            _answer(message, {"tools": [{"name": "read_inbox", "inputSchema": {"type": "object"}}]})
        elif method == "tools/call" and not behaviour.get("hangs"):
            sys.stderr.write(behaviour.get("stderr", ""))
            sys.stderr.flush()
            if "lines" in behaviour:
                for raw in behaviour["lines"]:
                    _say(raw.replace("{id}", json.dumps(message["id"])))
                return
            _answer(message, behaviour["result"])


def _run(directory: Path) -> None:
    behaviour = json.loads((directory / _BEHAVIOUR).read_text())
    _record(directory / _STARTS, {"pid": os.getpid(), "cwd": str(Path.cwd()), "env": dict(os.environ)})
    if behaviour.get("ends_early"):
        sys.exit(1)
    _serve(directory, behaviour)
    if behaviour.get("outlives_stdin"):
        (directory / _STDIN_ENDED).touch()
        while True:
            signal.pause()


if __name__ == "__main__":
    _run(Path(sys.argv[-1]))
