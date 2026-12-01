import shutil
from typing import TYPE_CHECKING

import pytest

from board.web.page_build import APP_DIRECTORY, BUILT_LANG, SHELL_FILE, PageBuild, PageBuildMissingError

if TYPE_CHECKING:
    from pathlib import Path


def test_the_shell_names_the_language_the_server_answers_in(build_directory: Path) -> None:
    page_build = PageBuild.load(build_directory)

    shell = page_build.shell_in("de")

    built_shell = (build_directory / SHELL_FILE).read_bytes()
    assert shell.count(b'<html lang="de">') == 1
    assert shell.replace(b'<html lang="de">', b"") == built_shell.replace(BUILT_LANG, b"")


def test_a_missing_shell_refuses_the_start(build_directory: Path) -> None:
    (build_directory / SHELL_FILE).unlink()

    with pytest.raises(PageBuildMissingError, match="page build is missing"):
        PageBuild.load(build_directory)


def test_a_missing_app_directory_refuses_the_start(build_directory: Path) -> None:
    shutil.rmtree(build_directory / APP_DIRECTORY)

    with pytest.raises(PageBuildMissingError, match="page build is missing"):
        PageBuild.load(build_directory)


@pytest.mark.parametrize("lang_elements", [0, 2], ids=["no-lang-to-set", "two-langs-to-set"])
def test_a_shell_without_a_single_built_lang_refuses_the_start(build_directory: Path, lang_elements: int) -> None:
    (build_directory / SHELL_FILE).write_bytes(BUILT_LANG * lang_elements)

    with pytest.raises(PageBuildMissingError, match="single"):
        PageBuild.load(build_directory)
