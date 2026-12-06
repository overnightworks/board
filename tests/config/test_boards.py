from typing import TYPE_CHECKING

import pytest

from board.config.boards import Board, BoardsFileError, read_boards

if TYPE_CHECKING:
    from pathlib import Path


def _write(directory: Path, content: str) -> Path:
    file = directory / "boards.toml"
    file.write_text(content, encoding="utf-8")
    return file


def test_the_shipped_file_reads() -> None:
    assert read_boards()


def test_the_boards_come_in_the_order_of_the_file(tmp_path: Path) -> None:
    file = _write(tmp_path, '[[board]]\nname = "acme/second"\n\n[[board]]\nname = "acme/first"\n')

    assert read_boards(file) == (Board("acme/second"), Board("acme/first"))


@pytest.mark.parametrize(
    ("content", "rule"),
    [
        pytest.param(
            '[[board]]\nname = "acme/one"\n\n[[board]]\nname = "acme/two\n',
            "(at line 5, column 17)",
            id="not-toml-names-its-position",
        ),
        pytest.param('title = "x"\n[[board]]\nname = "acme/one"\n', "key 'title' is not known", id="unknown-file-key"),
        pytest.param("", "at least one [[board]] table", id="no-board"),
        pytest.param('board = "acme/one"\n', "at least one [[board]] table", id="board-is-not-a-table-array"),
        pytest.param(
            'board = ["acme/one"]\n', "board entry 1 must be a [[board]] table", id="board-entry-is-not-a-table"
        ),
        pytest.param(
            'board = [{name = "acme/one"}, "acme/two"]\n',
            "board entry 2 must be a [[board]] table",
            id="board-entry-after-a-table-is-not-a-table",
        ),
        pytest.param('[[board]]\nname = "acme/one"\nowner = "x"\n', "board entry 1: the key 'owner'", id="unknown-key"),
        pytest.param('[[board]]\nname = "acme/one"\n[[board]]\n', "board entry 2: has no name", id="missing-name"),
        pytest.param("[[board]]\nname = 3\n", "board entry 1: the name must be owner/name", id="name-is-not-text"),
        pytest.param('[[board]]\nname = "one"\n', "the name must be owner/name", id="name-without-owner"),
        pytest.param('[[board]]\nname = "a/b/c"\n', "the name must be owner/name", id="name-with-a-third-part"),
        pytest.param('[[board]]\nname = "acme/o ne"\n', "the name must be owner/name", id="name-with-a-space"),
        pytest.param(
            '[[board]]\nname = "acme/one"\n[[board]]\nname = "acme/two"\n[[board]]\nname = "acme/one"\n',
            "board entry 3 (acme/one) is listed twice",
            id="duplicate",
        ),
        pytest.param(
            '[[board]]\nname = "Acme/One"\n[[board]]\nname = "acme/one"\n',
            "board entry 2 (acme/one) is listed twice",
            id="duplicate-in-another-case",
        ),
    ],
)
def test_a_malformed_file_is_refused_naming_the_entry_and_the_rule(tmp_path: Path, content: str, rule: str) -> None:
    path = _write(tmp_path, content)

    with pytest.raises(BoardsFileError) as refusal:
        read_boards(path)

    assert rule in str(refusal.value)


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(BoardsFileError, match="cannot be read"):
        read_boards(tmp_path / "absent.toml")
