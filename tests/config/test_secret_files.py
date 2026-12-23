from operator import methodcaller
from typing import TYPE_CHECKING

import pytest

from board.config.secret_files import StartRefusedError, read_secret_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

SETTING = "BOARD_EXAMPLE_FILE"


@pytest.mark.parametrize(
    ("content", "secret"),
    [
        pytest.param(b"generated-secret\n", "generated-secret", id="a-final-newline-is-dropped"),
        pytest.param(b"generated-secret", "generated-secret", id="without-a-newline"),
        pytest.param(b"generated-secret\n\n", "generated-secret\n", id="only-one-newline-is-dropped"),
    ],
)
def test_the_file_holds_the_secret(tmp_path: Path, content: bytes, secret: str) -> None:
    file = tmp_path / "secret"
    file.write_bytes(content)

    assert read_secret_file(file, SETTING).get_secret_value() == secret


@pytest.mark.parametrize(
    ("arrange", "reason"),
    [
        pytest.param(methodcaller("unlink", missing_ok=True), "cannot be read", id="missing"),
        pytest.param(methodcaller("mkdir"), "cannot be read", id="a-directory"),
        pytest.param(methodcaller("write_bytes", b"\xff\xfe"), "cannot be read", id="not-text"),
        pytest.param(methodcaller("write_bytes", b""), "an empty file", id="empty"),
        pytest.param(methodcaller("write_bytes", b"\n"), "an empty file", id="only-a-newline"),
    ],
)
def test_a_file_that_cannot_give_a_secret_refuses_the_start_naming_the_setting(
    tmp_path: Path, arrange: Callable[[Path], object], reason: str
) -> None:
    file = tmp_path / "secret"
    arrange(file)

    with pytest.raises(StartRefusedError) as refusal:
        read_secret_file(file, SETTING)

    assert str(refusal.value).startswith(SETTING)
    assert reason in str(refusal.value)
    assert str(file) not in str(refusal.value)
