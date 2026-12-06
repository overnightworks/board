"""The ordered list of the coordinating boards, `boards.toml` beside this module: the one owner of its schema.

The file holds one `[[board]]` table per board, each with a `name` of the form `owner/name`; the order of the tables
is the order of the boards, and a board stands at most once.
"""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, cast

BOARDS_FILE = Path(__file__).parent / "boards.toml"
_BOARD_NAME = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", re.ASCII)
_TOP_LEVEL_KEYS = frozenset({"board"})
_ENTRY_KEYS = frozenset({"name"})


class BoardsFileError(Exception):
    """The boards file breaks its schema; the message names the file, the entry and the rule."""


@dataclass(frozen=True)
class Board:
    name: str


def read_boards(path: Path = BOARDS_FILE) -> tuple[Board, ...]:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        raise BoardsFileError(f"{path}: cannot be read as TOML") from None
    if unknown := document.keys() - _TOP_LEVEL_KEYS:
        raise BoardsFileError(f"{path}: the key {min(unknown)!r} is not known")
    entries = document.get("board")
    if not _is_table_list(entries):
        raise BoardsFileError(f"{path}: must hold at least one [[board]] table")
    boards: dict[str, Board] = {}
    for position, entry in enumerate(entries, start=1):
        board = _read_entry(f"{path}: board entry {position}", entry)
        if board.name in boards:
            raise BoardsFileError(f"{path}: board entry {position} ({board.name}) is listed twice")
        boards[board.name] = board
    return tuple(boards.values())


def _read_entry(label: str, entry: dict[str, object]) -> Board:
    if unknown := entry.keys() - _ENTRY_KEYS:
        raise BoardsFileError(f"{label}: the key {min(unknown)!r} is not known")
    name = entry.get("name")
    if name is None:
        raise BoardsFileError(f"{label}: has no name")
    if not isinstance(name, str) or not _BOARD_NAME.fullmatch(name):
        raise BoardsFileError(f"{label}: the name must be owner/name")
    return Board(name)


def _is_table_list(value: object) -> TypeGuard[list[dict[str, object]]]:
    if not isinstance(value, list):
        return False
    items = cast("list[object]", value)
    return bool(items) and all(isinstance(item, dict) for item in items)
