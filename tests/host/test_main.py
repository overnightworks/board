from typing import TYPE_CHECKING

import pytest

from board.host.main import main
from board.web.page_build import PageBuildMissingError

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("logging_restored")

COMMANDS = [pytest.param("serve", id="serve"), pytest.param("migrate", id="migrate")]


def refusal_of(command: str, build_directory: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    with pytest.raises(SystemExit) as refusal:
        main([command], build_directory=build_directory)
    assert refusal.value.code == 1
    return capsys.readouterr().err.splitlines()


@pytest.mark.parametrize("command", COMMANDS)
def test_unset_database_settings_end_the_start_with_a_line_for_each(
    command: str, build_directory: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BOARD_DATABASE_URL", raising=False)
    monkeypatch.delenv("BOARD_DATABASE_PASSWORD_FILE", raising=False)

    lines = refusal_of(command, build_directory, capsys)

    assert lines == ["BOARD_DATABASE_URL is missing", "BOARD_DATABASE_PASSWORD_FILE is missing"]


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(None, "names a file that cannot be read", id="missing-file"),
        pytest.param("", "names an empty file", id="empty-file"),
    ],
)
def test_a_password_file_that_gives_no_password_ends_the_start_naming_the_setting(
    command: str,
    content: str | None,
    reason: str,
    unreachable_database_url: str,
    build_directory: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    password_file = tmp_path / "no-password"
    if content is not None:
        password_file.write_text(content)
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", str(password_file))

    lines = refusal_of(command, build_directory, capsys)

    assert lines == [f"BOARD_DATABASE_PASSWORD_FILE {reason}"]


@pytest.mark.parametrize("command", COMMANDS)
def test_a_database_that_does_not_answer_ends_the_start_naming_the_setting_and_never_the_address(
    command: str, unreachable_database_url: str, build_directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = refusal_of(command, build_directory, capsys)

    assert lines == ["BOARD_DATABASE_URL names a database that does not answer"]
    assert "127.0.0.1" not in "".join(lines)


def test_serve_refuses_to_start_without_a_page_build(unreachable_database_url: str, tmp_path: Path) -> None:
    with pytest.raises(PageBuildMissingError):
        main(["serve"], build_directory=tmp_path)
