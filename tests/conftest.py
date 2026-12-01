from typing import TYPE_CHECKING

import pytest

from board.web.page_build import APP_DIRECTORY, BUILT_LANG, SHELL_FILE

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def build_directory(tmp_path: Path) -> Path:
    """A page build as `make frontend` writes it: one shell carrying the built `lang`, and one asset."""
    directory = tmp_path / "build"
    (directory / APP_DIRECTORY).mkdir(parents=True)
    (directory / SHELL_FILE).write_bytes(b"<!doctype html>" + BUILT_LANG + b"<body>shell</body></html>")
    (directory / APP_DIRECTORY / "entry.js").write_text("console.log('board');")
    return directory
