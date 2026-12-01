import re
from pathlib import Path

import pytest

from board.config.secret_files import StartRefusedError
from board.config.settings import DatabaseSettings, read_database_settings, setting_name

README = Path(__file__).parents[2] / "README.md"
URL = "postgresql://board@database.example:5432/board"
# What the refusal tests put where a password or a secret value would stand; no line may repeat it.
SENTINEL = "sentinel-value"


@pytest.fixture
def password_file(tmp_path: Path) -> Path:
    file = tmp_path / "database-password"
    file.write_text(f"{SENTINEL}\n")
    return file


@pytest.fixture
def database_environment(monkeypatch: pytest.MonkeyPatch, password_file: Path) -> None:
    monkeypatch.setenv("BOARD_DATABASE_URL", URL)
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", str(password_file))


@pytest.mark.usefixtures("database_environment")
def test_the_settings_name_the_database_and_the_file_that_holds_its_password(password_file: Path) -> None:
    settings = read_database_settings()

    assert settings.database_url == URL
    assert settings.database_password_file == password_file


@pytest.mark.parametrize(
    "url",
    [
        pytest.param(f"postgresql://board:{SENTINEL}@database.example/board", id="with-a-password"),
        pytest.param("postgresql://board:@database.example/board", id="with-an-empty-password"),
        pytest.param("postgresql://board@database.example/board?host=elsewhere.example", id="with-a-query-parameter"),
        pytest.param("postgresql://board@database.example/board?", id="with-an-empty-query"),
        pytest.param(
            "postgresql://board@database.example/board#?host=elsewhere.example", id="with-a-query-in-a-fragment"
        ),
        pytest.param("postgresql+psycopg://board@database.example/board", id="with-a-driver"),
        pytest.param("mysql://board@database.example/board", id="of-another-database"),
        pytest.param("postgresql://database.example/board", id="without-a-user"),
        pytest.param("postgresql://board@/board", id="without-a-host"),
        pytest.param("postgresql://board@database.example", id="without-a-database"),
        pytest.param("postgresql://board@database.example:port/board", id="with-a-port-that-is-no-number"),
        pytest.param("postgresql://board@database.example:/board", id="with-an-empty-port"),
        pytest.param(SENTINEL, id="no-url"),
    ],
)
def test_a_database_url_that_is_not_a_plain_passwordless_one_refuses_the_start_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch, database_environment: None, url: str
) -> None:
    monkeypatch.setenv("BOARD_DATABASE_URL", url)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value) == "BOARD_DATABASE_URL is malformed"


@pytest.mark.parametrize("setting", ["BOARD_DATABASE_URL", "BOARD_DATABASE_PASSWORD_FILE"])
def test_a_missing_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, database_environment: None, setting: str
) -> None:
    monkeypatch.delenv(setting)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value) == f"{setting} is missing"


def test_a_relative_password_file_refuses_the_start_naming_the_setting(
    monkeypatch: pytest.MonkeyPatch, database_environment: None
) -> None:
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", f"{SENTINEL}/password")

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value) == "BOARD_DATABASE_PASSWORD_FILE is malformed"


def test_every_refused_setting_has_a_line_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOARD_DATABASE_URL", f"postgresql://board:{SENTINEL}@database.example/board")
    monkeypatch.delenv("BOARD_DATABASE_PASSWORD_FILE", raising=False)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value).splitlines() == [
        "BOARD_DATABASE_URL is malformed",
        "BOARD_DATABASE_PASSWORD_FILE is missing",
    ]


def test_the_settings_show_neither_the_url_nor_the_password_file(database_environment: None) -> None:
    settings = read_database_settings()

    assert URL not in repr(settings)
    assert "database-password" not in repr(settings)


def test_the_readme_table_names_every_setting_and_only_them() -> None:
    section = README.read_text().partition("## Configuration")[2].partition("\n## ")[0]
    table_settings = set(re.findall(r"^\| `(BOARD_[A-Z_]+)` \|", section, flags=re.MULTILINE))

    assert table_settings == {setting_name(field) for field in DatabaseSettings.model_fields}
