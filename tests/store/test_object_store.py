"""The bucket's adapter: what Garage can show on the run's Garage, and what it gives only by failing on stubbed
answers."""

import io
from typing import TYPE_CHECKING, override
from urllib.parse import urlsplit
from uuid import uuid4

import logline
import pytest
from boto3.session import Session
from botocore.endpoint import MAX_POOL_CONNECTIONS
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    FlexibleChecksumError,
    NoCredentialsError,
    ReadTimeoutError,
    ResponseStreamingError,
)
from botocore.parsers import ResponseParserError
from botocore.response import StreamingBody
from botocore.stub import Stubber
from webauth.ports import StoreUnavailableError

from board.config.settings import ObjectStoreSettings, read_aws_settings, read_bucket_settings
from board.store.object_store import (
    Deletion,
    ObjectStoreError,
    S3ObjectStore,
    StoredObject,
    s3_client,
    s3_object_store,
)
from tests.support.object_store import digest_of
from tests.support.sign_in import BUCKET

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from types_boto3_s3 import S3Client

    from tests.support.object_store import Garage

pytestmark = pytest.mark.integration

ACCOUNT = "account-anna"
DIGESTS = ("a" * 64, "b" * 64, "c" * 64)
CONTENT = b"the bytes of a video"
ENDPOINT_OF_A_FAILURE = "http://objects.test:3900/board-bucket/account-anna"


def settings() -> ObjectStoreSettings:
    return ObjectStoreSettings(read_bucket_settings(), read_aws_settings())


def test_every_object_of_an_account_is_listed_read_and_deleted_page_by_page_and_no_other_prefix_is_touched(
    garage: Garage,
) -> None:
    account = f"account-{uuid4().hex}"
    other = f"account-{uuid4().hex}"
    longer = f"{account}-longer"
    contents = [f"video {number}".encode() for number in range(5)]
    digests = sorted(garage.put(account, content) for content in contents)
    garage.put(other, CONTENT)
    garage.put(longer, CONTENT)
    store = S3ObjectStore(s3_client(Session()), garage.bucket, page_size=2)

    listed = store.listed(account)
    with store.reader(account, digest_of(contents[0])) as reader:
        read = reader.read()
    deletion = store.delete_all(account)

    assert listed == tuple(StoredObject(digest, len(contents[0])) for digest in digests)
    assert read == contents[0]
    assert deletion == Deletion(5, complete=True)
    assert (garage.digests(account), store.listed(account)) == ([], ())
    assert garage.digests(other) == garage.digests(longer) == [digest_of(CONTENT)]


def test_the_stores_client_takes_endpoint_region_and_key_from_the_environment(garage: Garage) -> None:
    account = f"account-{uuid4().hex}"
    garage.put(account, CONTENT)

    listed = s3_object_store(settings()).listed(account)

    assert listed == (StoredObject(digest_of(CONTENT), len(CONTENT)),)


def test_more_reads_at_once_than_the_client_pools_log_no_line_that_names_the_endpoint(
    garage: Garage, logging_restored: None, capsys: pytest.CaptureFixture[str]
) -> None:
    account = f"account-{uuid4().hex}"
    digest = garage.put(account, CONTENT)
    host = urlsplit(read_aws_settings().endpoint_url_s3).hostname
    assert host is not None
    capsys.readouterr()
    logline.configure("board")
    store = s3_object_store(settings())
    readers = [store.reader(account, digest) for _ in range(MAX_POOL_CONNECTIONS + 1)]

    for body in [reader.__enter__() for reader in readers]:
        body.read()
    for reader in readers:
        reader.__exit__(None, None, None)

    output = capsys.readouterr()
    assert host not in output.out + output.err


@pytest.fixture
def client(sign_in_settings: dict[str, str]) -> S3Client:
    """The adapter's client over the environment's bucket nothing reaches, so only a stubbed call answers."""
    return s3_client(Session())


@pytest.fixture
def stubbed(client: S3Client) -> Generator[Stubber]:
    with Stubber(client) as stubber:
        yield stubber
        stubber.assert_no_pending_responses()


def a_page(*digests: str, more: bool = False) -> dict[str, object]:
    return {
        "IsTruncated": more,
        "Contents": [{"Key": f"{ACCOUNT}/{digest}", "Size": 1} for digest in digests],
        **({"NextContinuationToken": "next"} if more else {}),
    }


def deleted(*digests: str) -> dict[str, object]:
    return {"Deleted": [{"Key": f"{ACCOUNT}/{digest}"} for digest in digests]}


def a_page_then_a_partly_refused_delete(stubber: Stubber) -> None:
    stubber.add_response("list_objects_v2", a_page(*DIGESTS))
    refusal = {"Key": f"{ACCOUNT}/{DIGESTS[2]}", "Code": "AccessDenied", "Message": "Access Denied"}
    stubber.add_response("delete_objects", {**deleted(*DIGESTS[:2]), "Errors": [refusal]})


def a_delete_that_refuses_every_key(stubber: Stubber) -> None:
    stubber.add_response("list_objects_v2", a_page(*DIGESTS))
    stubber.add_response("delete_objects", {})


def an_outage_after_the_first_page(stubber: Stubber) -> None:
    stubber.add_response("list_objects_v2", a_page(*DIGESTS[:2], more=True))
    stubber.add_response("delete_objects", deleted(*DIGESTS[:2]))
    stubber.add_client_error("list_objects_v2", "ServiceUnavailable", http_status_code=503)


def a_refused_key(stubber: Stubber) -> None:
    stubber.add_client_error("list_objects_v2", "AccessDenied", http_status_code=403)


def a_refused_delete_call(stubber: Stubber) -> None:
    stubber.add_response("list_objects_v2", a_page(*DIGESTS))
    stubber.add_client_error("delete_objects", "InternalError", http_status_code=500)


def a_listing_without_a_size(stubber: Stubber) -> None:
    stubber.add_response("list_objects_v2", {"IsTruncated": False, "Contents": [{"Key": f"{ACCOUNT}/{DIGESTS[0]}"}]})


@pytest.mark.parametrize(
    ("answers", "count", "why"),
    [
        pytest.param(a_page_then_a_partly_refused_delete, 2, "refused", id="some-keys-refused"),
        pytest.param(a_delete_that_refuses_every_key, 0, "refused", id="every-key-refused"),
        pytest.param(an_outage_after_the_first_page, 2, "unavailable", id="an-outage-after-the-first-page"),
        pytest.param(a_refused_delete_call, 0, "unavailable", id="a-server-error-at-the-delete"),
        pytest.param(a_refused_key, 0, "failed", id="a-refused-key"),
        pytest.param(a_listing_without_a_size, 0, "failed", id="a-listing-without-a-size"),
    ],
)
def test_a_deletion_that_cannot_finish_counts_what_the_bucket_confirmed_and_warns_why(
    client: S3Client,
    stubbed: Stubber,
    caplog: pytest.LogCaptureFixture,
    answers: Callable[[Stubber], None],
    count: int,
    why: str,
) -> None:
    answers(stubbed)

    deletion = S3ObjectStore(client, BUCKET).delete_all(ACCOUNT)

    assert deletion == Deletion(count, complete=False)
    assert [(record.getMessage(), record.__dict__["why"]) for record in caplog.records] == [
        ("attachments.delete_stopped", why)
    ]


def listing(store: S3ObjectStore) -> None:
    store.listed(ACCOUNT)


def opening(store: S3ObjectStore) -> None:
    with store.reader(ACCOUNT, DIGESTS[0]):
        pass


def reading(store: S3ObjectStore) -> None:
    with store.reader(ACCOUNT, DIGESTS[0]) as reader:
        reader.read()


def assert_boards_error_alone(
    client: S3Client, call: Callable[[S3ObjectStore], None], expected: type[Exception]
) -> None:
    """`call` fails with `expected`, whose text names neither the endpoint nor the account and which shows no cause."""
    with pytest.raises(expected) as raised:
        call(S3ObjectStore(client, BUCKET))

    assert "objects.test" not in str(raised.value)
    assert "account-anna" not in str(raised.value)
    assert (raised.value.__cause__, raised.value.__suppress_context__) == (None, True)


class _Raw(io.BytesIO):
    """The raw stream of an answer whose `read` raises `failure`."""

    def __init__(self, failure: Exception) -> None:
        super().__init__(b"")
        self._failure = failure

    @override
    def read(self, size: int | None = -1, /) -> bytes:
        raise self._failure


def failing_call(client: S3Client, operation: str, failure: Exception) -> None:
    """The call `operation` of the client fails with `failure` instead of answering."""

    def fail(**_kwargs: object) -> None:
        raise failure

    client.meta.events.register(f"before-call.s3.{operation}", fail)


def failing_read(client: S3Client, failure: Exception) -> None:
    """The client answers one `get_object` with a body whose `read` fails with `failure`."""
    stubber = Stubber(client)
    stubber.add_response("get_object", {"Body": StreamingBody(_Raw(failure), 1)})
    stubber.activate()


def client_error(status: int) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": "Nope", "Message": ENDPOINT_OF_A_FAILURE},
            "ResponseMetadata": {
                "RequestId": "1",
                "HostId": "1",
                "HTTPStatusCode": status,
                "HTTPHeaders": {},
                "RetryAttempts": 0,
            },
        },
        "Nope",
    )


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        pytest.param(
            EndpointConnectionError(endpoint_url=ENDPOINT_OF_A_FAILURE), StoreUnavailableError, id="no-connection"
        ),
        pytest.param(
            ConnectTimeoutError(endpoint_url=ENDPOINT_OF_A_FAILURE), StoreUnavailableError, id="a-connect-timeout"
        ),
        pytest.param(ReadTimeoutError(endpoint_url=ENDPOINT_OF_A_FAILURE), StoreUnavailableError, id="a-read-timeout"),
        pytest.param(client_error(503), StoreUnavailableError, id="a-server-error"),
        pytest.param(client_error(403), ObjectStoreError, id="a-refused-key"),
        pytest.param(NoCredentialsError(), ObjectStoreError, id="no-credentials"),
        pytest.param(ResponseParserError(ENDPOINT_OF_A_FAILURE), ObjectStoreError, id="an-answer-that-is-no-s3"),
        pytest.param(ValueError(ENDPOINT_OF_A_FAILURE), ObjectStoreError, id="a-size-that-is-no-number"),
        pytest.param(RecursionError(ENDPOINT_OF_A_FAILURE), ObjectStoreError, id="a-redirect-loop"),
    ],
)
def test_a_failure_of_boto3_becomes_boards_error_with_a_fixed_text_and_no_cause(
    client: S3Client, failure: Exception, expected: type[Exception]
) -> None:
    failing_call(client, "ListObjectsV2", failure)

    assert_boards_error_alone(client, listing, expected)


def test_a_bucket_that_cannot_be_reached_at_the_open_is_unavailable(client: S3Client) -> None:
    failing_call(client, "GetObject", EndpointConnectionError(endpoint_url=ENDPOINT_OF_A_FAILURE))

    assert_boards_error_alone(client, opening, StoreUnavailableError)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        pytest.param(ReadTimeoutError(endpoint_url=ENDPOINT_OF_A_FAILURE), StoreUnavailableError, id="a-read-timeout"),
        pytest.param(ResponseStreamingError(error=ENDPOINT_OF_A_FAILURE), StoreUnavailableError, id="a-broken-stream"),
        pytest.param(FlexibleChecksumError(error_msg=ENDPOINT_OF_A_FAILURE), ObjectStoreError, id="a-wrong-checksum"),
    ],
)
def test_a_failed_read_becomes_boards_error_with_a_fixed_text_and_no_cause(
    client: S3Client, failure: Exception, expected: type[Exception]
) -> None:
    failing_read(client, failure)

    assert_boards_error_alone(client, reading, expected)


def test_a_body_cut_short_fails_the_read(client: S3Client, stubbed: Stubber) -> None:
    stubbed.add_response("get_object", {"Body": StreamingBody(io.BytesIO(b"abc"), 10)})

    with pytest.raises(ObjectStoreError), S3ObjectStore(client, BUCKET).reader(ACCOUNT, DIGESTS[0]) as reader:
        reader.read()
