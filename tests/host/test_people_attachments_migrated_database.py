"""The people routes composed by `board serve` over a migrated database and a bucket: the export, the dry run and the
erasure cover every object and row under the person's prefix, on the run's Garage where it can show a case and on a
bucket in memory where only a failure can."""

import configparser
import io
import os
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, cast
from uuid import uuid4

import pytest
from webauth.ports import StoreUnavailableError

from board.config.settings import CREDENTIALS_FILE_SETTING, ENDPOINT_SETTING
from board.store.object_store import ObjectStoreError, s3_object_store
from tests.support.loopback import LOOPBACK_HOST, free_port
from tests.support.object_store import InMemoryObjectStore
from tests.support.people import (
    ask,
    asked,
    counted,
    erase,
    held,
    people_token,
    read_export,
    seed_account,
    seed_attachment,
    seed_card,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from webauth.testing import FakeIssuer

    from board.config.settings import ObjectStoreSettings
    from board.store.object_store import ObjectStore
    from tests.support.object_store import Garage
    from tests.support.scratch_database import ScratchDatabase

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("logging_restored", "sign_in_settings", "people_client"),
]

LIST_ATTACHMENTS = "SELECT account_id, digest FROM attachments ORDER BY account_id, digest"
IDLE_IN_TRANSACTION = (
    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'idle in transaction'"
)


def a_subject(name: str) -> str:
    """A subject of its own, since the tests of one run share the bucket."""
    return f"subject-{name}-{uuid4().hex}"


@pytest.fixture
def person() -> str:
    return a_subject("anna")


@pytest.fixture
def stored(migrated_database: ScratchDatabase, person: str) -> ScratchDatabase:
    """The person with one session."""
    seed_account(migrated_database, person, sessions=1)
    return migrated_database


def exported(answer: Response) -> tuple[list[str], dict[str, object]]:
    members, _, document = read_export(answer.content)
    return members, document


def file_in(answer: Response, digest: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        return archive.read(f"files/{digest}")


def handing_out(store: InMemoryObjectStore) -> Callable[[ObjectStoreSettings], ObjectStore]:
    """What builds the app's bucket, which hands it `store`."""

    def hand_out(_settings: ObjectStoreSettings) -> ObjectStore:
        return store

    return hand_out


def test_an_export_holds_every_object_of_the_person_as_a_file_and_every_row_as_data(
    stored: ScratchDatabase, person: str, garage: Garage, build_directory: Path, issuer: FakeIssuer
) -> None:
    with_a_row = garage.put(person, b"a video with a row")
    without_a_row = garage.put(person, b"a video without a row")
    seed_attachment(stored, person, with_a_row, size=18)
    answers: list[Response] = []

    asked(
        build_directory,
        issuer,
        lambda client: answers.append(ask(client, person, people_token(issuer))),
        object_store=s3_object_store,
    )

    [answer] = answers
    members, document = exported(answer)
    assert answer.status_code == 200
    assert sorted(members) == sorted(["export.json", f"files/{with_a_row}", f"files/{without_a_row}"])
    assert file_in(answer, with_a_row) == b"a video with a row"
    assert file_in(answer, without_a_row) == b"a video without a row"
    [row] = cast("dict[str, list[dict[str, object]]]", document["data"])["attachments"]
    assert {key: value for key, value in row.items() if key != "uploaded_at"} == {
        "digest": with_a_row,
        "media_type": "video/webm",
        "bytes": 18,
    }
    assert sorted(cast("list[dict[str, object]]", document["files"]), key=lambda file: str(file["path"])) == sorted(
        (
            {"path": f"files/{digest}", "kind": "attachment", "bytes": size}
            for digest, size in ((with_a_row, 18), (without_a_row, 21))
        ),
        key=lambda file: str(file["path"]),
    )


def test_an_erasure_removes_every_object_and_row_of_the_person_and_nothing_beside_her_prefix(
    stored: ScratchDatabase, person: str, garage: Garage, build_directory: Path, issuer: FakeIssuer
) -> None:
    bystander = a_subject("ben")
    longer = f"{person}-longer"
    seed_account(stored, bystander)
    with_a_row = garage.put(person, b"a video with a row")
    garage.put(person, b"a video without a row")
    seed_attachment(stored, person, with_a_row)
    bystanders = garage.put(bystander, b"the bystander's video")
    seed_attachment(stored, bystander, bystanders)
    longers = garage.put(longer, b"a video under a longer id")
    seed_card(stored, bystander, item=1, concerned=[person])
    token = people_token(issuer)
    answers: list[Response] = []

    def erasing(client: TestClient) -> None:
        answers.extend(
            [
                erase(client, person, token, dry_run=True),
                erase(client, person, token),
                erase(client, person, token, dry_run=True),
            ]
        )

    asked(build_directory, issuer, erasing, object_store=s3_object_store)

    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (200, counted(person, dry_run=True, sessions=1, accounts=1, cards=1, attachments=2, kept_by_others=1)),
        (200, counted(person, dry_run=False, sessions=1, accounts=1, cards=1, attachments=2, kept_by_others=1)),
        (200, counted(person, dry_run=True, sessions=0, accounts=0)),
    ]
    assert garage.digests(person) == []
    assert (garage.digests(bystander), garage.digests(longer)) == ([bystanders], [longers])
    assert stored.rows(LIST_ATTACHMENTS) == [(bystander, bystanders)]


def test_an_export_lists_a_row_whose_object_is_gone_and_holds_no_file(
    stored: ScratchDatabase, person: str, build_directory: Path, issuer: FakeIssuer
) -> None:
    seed_attachment(stored, person, "a" * 64)
    answers: list[Response] = []

    asked(
        build_directory,
        issuer,
        lambda client: answers.append(ask(client, person, people_token(issuer))),
        object_store=handing_out(InMemoryObjectStore()),
    )

    [answer] = answers
    members, document = exported(answer)
    assert (answer.status_code, members, document["files"]) == (200, ["export.json"], [])
    [row] = cast("dict[str, list[dict[str, object]]]", document["data"])["attachments"]
    assert row["digest"] == "a" * 64


def test_a_subject_without_an_account_is_exported_counted_and_erased_by_her_objects(
    migrated_database: ScratchDatabase, person: str, build_directory: Path, issuer: FakeIssuer
) -> None:
    store = InMemoryObjectStore()
    digest = store.put(person, b"a video left behind")
    token = people_token(issuer)
    answers: list[Response] = []

    def asking(client: TestClient) -> None:
        answers.extend(
            [
                ask(client, person, token),
                erase(client, person, token, dry_run=True),
                erase(client, person, token),
                erase(client, person, token, dry_run=True),
            ]
        )

    asked(build_directory, issuer, asking, object_store=handing_out(store))

    export, *erasures = answers
    members, document = exported(export)
    assert (sorted(members), document["data"]) == (["export.json", f"files/{digest}"], {})
    assert [(answer.status_code, answer.json()) for answer in erasures] == [
        (200, counted(person, dry_run=True, sessions=0, accounts=0, attachments=1)),
        (200, counted(person, dry_run=False, sessions=0, accounts=0, attachments=1)),
        (200, counted(person, dry_run=True, sessions=0, accounts=0)),
    ]
    assert store.digests(person) == []


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        pytest.param(StoreUnavailableError("down"), 503, id="a-bucket-that-is-down"),
        pytest.param(ObjectStoreError("refused"), 500, id="a-bucket-that-refuses-the-key"),
    ],
)
@pytest.mark.parametrize(
    ("call", "dry_run"),
    [
        pytest.param(ask, None, id="an-export"),
        pytest.param(erase, True, id="a-dry-run"),
        pytest.param(erase, False, id="an-erasure"),
    ],
)
def test_a_bucket_that_fails_before_a_change_answers_its_status_and_changes_nothing(
    stored: ScratchDatabase,
    person: str,
    build_directory: Path,
    issuer: FakeIssuer,
    failure: Exception,
    status: int,
    call: Callable[..., Response],
    dry_run: bool | None,
) -> None:
    store = InMemoryObjectStore()
    digest = store.put(person, b"a video")
    seed_attachment(stored, person, digest)
    store.failure = failure
    token = people_token(issuer)
    before = held(stored), stored.rows(LIST_ATTACHMENTS)
    answers: list[Response] = []
    options = {} if dry_run is None else {"dry_run": dry_run}

    asked(
        build_directory,
        issuer,
        lambda client: answers.append(call(client, person, token, **options)),
        raise_server_exceptions=False,
        object_store=handing_out(store),
    )

    assert [answer.status_code for answer in answers] == [status]
    assert (held(stored), stored.rows(LIST_ATTACHMENTS)) == before
    assert store.digests(person) == [digest]


@pytest.mark.parametrize(
    "removed_before_the_failure",
    [
        pytest.param(0, id="the-bucket-fails-before-the-first-delete"),
        pytest.param(1, id="the-bucket-fails-after-a-part"),
    ],
)
def test_an_erasure_the_bucket_cannot_finish_answers_500_with_what_went_and_a_repeat_finishes(
    stored: ScratchDatabase, person: str, build_directory: Path, issuer: FakeIssuer, removed_before_the_failure: int
) -> None:
    store = InMemoryObjectStore()
    store.put(person, b"a video")
    store.put(person, b"another video")
    seed_card(stored, person, item=1)
    store.deletion_limit = removed_before_the_failure
    token = people_token(issuer)
    answers: list[Response] = []
    left_after_the_first: list[int] = []

    def erasing(client: TestClient) -> None:
        answers.append(erase(client, person, token))
        left_after_the_first.append(len(store.digests(person)))
        store.deletion_limit = None
        answers.extend([erase(client, person, token), erase(client, person, token, dry_run=True)])

    asked(build_directory, issuer, erasing, object_store=handing_out(store))

    incomplete, repeated, dry_run = answers
    went = counted(person, dry_run=False, sessions=1, accounts=1, cards=1, attachments=removed_before_the_failure)
    assert (incomplete.status_code, incomplete.json()) == (500, {**went, "leftover": []})
    assert left_after_the_first == [2 - removed_before_the_failure]
    assert (repeated.status_code, repeated.json()) == (
        200,
        counted(person, dry_run=False, sessions=0, accounts=0, attachments=2 - removed_before_the_failure),
    )
    assert dry_run.json() == counted(person, dry_run=True, sessions=0, accounts=0)
    assert store.digests(person) == []


def test_a_bucket_that_fails_while_a_file_is_read_never_gives_a_whole_archive(
    stored: ScratchDatabase, person: str, build_directory: Path, issuer: FakeIssuer
) -> None:
    store = InMemoryObjectStore()
    store.put(person, b"a video")
    store.read_failure = StoreUnavailableError("down")
    answers: list[Response] = []

    asked(
        build_directory,
        issuer,
        lambda client: answers.append(ask(client, person, people_token(issuer))),
        raise_server_exceptions=False,
        object_store=handing_out(store),
    )

    [answer] = answers
    assert b"export.json" not in answer.content
    assert not zipfile.is_zipfile(io.BytesIO(answer.content))


def test_no_database_transaction_is_open_while_the_bucket_is_listed_or_emptied(
    stored: ScratchDatabase, person: str, build_directory: Path, issuer: FakeIssuer
) -> None:
    store = InMemoryObjectStore()
    store.put(person, b"a video")
    seen: list[tuple[int, int]] = []

    def look() -> None:
        [(open_transactions,)] = stored.rows(IDLE_IN_TRANSACTION)
        seen.append((open_transactions, len(held(stored)[0])))

    store.on_call = look
    token = people_token(issuer)

    def asking(client: TestClient) -> None:
        ask(client, person, token)
        erase(client, person, token, dry_run=True)
        erase(client, person, token)

    asked(build_directory, issuer, asking, object_store=handing_out(store))

    assert {open_transactions for open_transactions, _ in seen} == {0}
    # The last call empties the prefix, after the account's deletion was committed.
    assert seen[-1] == (0, 0)


def every_call(client: TestClient, subject: str, token: str) -> list[Response]:
    return [ask(client, subject, token), erase(client, subject, token, dry_run=True), erase(client, subject, token)]


@pytest.mark.parametrize("reachable", [True, False], ids=["a-bucket-that-answers", "an-unreachable-bucket"])
def test_no_log_line_names_a_key_a_prefix_the_endpoint_or_the_credential(
    stored: ScratchDatabase,
    person: str,
    garage: Garage,
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reachable: bool,
) -> None:
    digest = garage.put(person, b"a video")
    if not reachable:
        monkeypatch.setenv(ENDPOINT_SETTING, f"http://{LOOPBACK_HOST}:{free_port()}")
    credentials = configparser.ConfigParser()
    credentials.read(Path(os.environ[CREDENTIALS_FILE_SETTING]))
    endpoint = os.environ[ENDPOINT_SETTING].removeprefix("http://")
    unnamed = (person, digest, endpoint, *credentials["default"].values())
    token = people_token(issuer)
    answers: list[Response] = []
    capsys.readouterr()

    asked(
        build_directory,
        issuer,
        lambda client: answers.extend(every_call(client, person, token)),
        object_store=s3_object_store,
    )

    output = capsys.readouterr()
    assert [answer.status_code for answer in answers] == ([200] * 3 if reachable else [503] * 3)
    assert "people_erasure.ended" in output.out
    refusals = [answer.text for answer in answers if answer.is_error]
    for named in unnamed:
        assert all(named not in text for text in (output.out, output.err, *refusals))
