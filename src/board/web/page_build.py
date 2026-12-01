from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from board.web.words import Language

BUILD_DIRECTORY = Path(__file__).parent / "build"
SHELL_FILE = "index.html"
APP_DIRECTORY = "_app"
# The language the built shell carries; the server replaces it with the language the page speaks.
BUILT_LANG = b'<html lang="en">'


class PageBuildMissingError(Exception):
    """The page build is not where the server expects it."""


@dataclass(frozen=True)
class PageBuild:
    """What `make frontend` wrote: the shell, held as read, and the directory of the assets it loads."""

    directory: Path
    shell: bytes

    @property
    def app_directory(self) -> Path:
        return self.directory / APP_DIRECTORY

    def shell_in(self, language: Language) -> bytes:
        """The shell with its `lang` set to the language the server answers in; the rest of its bytes stay."""
        return self.shell.replace(BUILT_LANG, f'<html lang="{language}">'.encode())

    @classmethod
    def load(cls, directory: Path) -> PageBuild:
        shell_path = directory / SHELL_FILE
        if not shell_path.is_file() or not (directory / APP_DIRECTORY).is_dir():
            raise PageBuildMissingError(f"The page build is missing at {directory}; run make frontend")
        shell = shell_path.read_bytes()
        if shell.count(BUILT_LANG) != 1:
            raise PageBuildMissingError(
                f"The shell holds no single {BUILT_LANG.decode()} to write the language into; run make frontend"
            )
        return cls(directory=directory, shell=shell)
