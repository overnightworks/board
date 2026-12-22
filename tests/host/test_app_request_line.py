import json
from typing import TYPE_CHECKING

import logline
import logline.testing
import pytest

from tests.support.sign_in import composed_app

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.testing import FakeIssuer

pytestmark = pytest.mark.integration


@pytest.mark.usefixtures("sign_in_settings")
@pytest.mark.parametrize(
    "address",
    [pytest.param("/login", id="a-page"), pytest.param("/", id="a-refusal-of-the-session-gate")],
)
def test_a_request_writes_one_request_line(
    build_directory: Path, issuer: FakeIssuer, capsys: pytest.CaptureFixture[str], address: str
) -> None:
    client = composed_app(build_directory, issuer).client()
    capsys.readouterr()

    with logline.testing.configured("board"):
        client.get(address)

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["event"] for record in records].count(logline.REQUEST_EVENT) == 1
