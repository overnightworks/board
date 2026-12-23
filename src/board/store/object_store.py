"""The files Board keeps of an account in its bucket: the bytes of each under `<account id>/<SHA-256 of the bytes>`, so
the account's prefix is all the bucket holds of it.

boto3 reads the endpoint, the region and the key from the environment, and the bucket is addressed by path. Only this
module imports boto3 or botocore. Their errors quote keys, addresses and answers, so none leaves this module: a bucket
that cannot be reached raises `StoreUnavailableError` and every other failure `ObjectStoreError`, each with a fixed text
and without its cause.
"""

import io
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol, override

from boto3.session import Session
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, HTTPClientError
from botocore.exceptions import ConnectionError as BotoConnectionError
from botocore.parsers import ResponseParserError
from webauth.ports import StoreUnavailableError

from board.config.secret_files import StartRefusedError, read_secret_file
from board.config.settings import CREDENTIALS_FILE_SETTING

if TYPE_CHECKING:
    from collections.abc import Generator

    from botocore.response import StreamingBody
    from types_boto3_s3 import S3Client
    from types_boto3_s3.type_defs import ObjectTypeDef
    from webauth.ports import FileReader

    from board.config.settings import ObjectStoreSettings

CONNECT_TIMEOUT_SECONDS = 2
# Bounds silence on the socket, not a whole transfer.
READ_TIMEOUT_SECONDS = 10
ATTEMPTS = 2
# Garage deletes a page key by key and answers at its end, so a small page stays inside the read timeout.
PAGE_SIZE = 100

_UNAVAILABLE = "the object store cannot be reached"
_FAILED = "the object store did not do what was asked"
_NO_KEY = f"{CREDENTIALS_FILE_SETTING} names a file that holds no key"

_log = logging.getLogger(__name__)


class ObjectStoreError(Exception):
    """The bucket refused a call or answered what Board cannot use."""


@dataclass(frozen=True)
class StoredObject:
    """An object under an account's prefix: its key below the prefix and its size."""

    digest: str
    bytes: int


@dataclass(frozen=True)
class Deletion:
    """How many objects emptying a prefix removed, and whether the last listing found it empty."""

    deleted: int
    complete: bool


class ObjectStore(Protocol):
    def listed(self, account_id: str) -> tuple[StoredObject, ...]:
        """Every object under the account's prefix."""
        ...

    def reader(self, account_id: str, digest: str) -> FileReader:
        """The bytes of one object, asked for when the reader is entered."""
        ...

    def delete_all(self, account_id: str) -> Deletion:
        """Empties the account's prefix as far as the bucket lets it; a failure ends it without raising."""
        ...


class _Stopped(StrEnum):
    """Why a deletion ended with objects left."""

    UNAVAILABLE = "unavailable"
    FAILED = "failed"
    REFUSED = "refused"


@contextmanager
def _as_board_errors() -> Generator[None]:
    """boto3's errors as Board's: a bucket that cannot be reached or answers with a server error is unavailable."""
    try:
        yield
    except BotoConnectionError, HTTPClientError:
        raise StoreUnavailableError(_UNAVAILABLE) from None
    except ClientError as failure:
        answered = failure.response.get("ResponseMetadata")
        if answered is not None and answered["HTTPStatusCode"] >= 500:
            raise StoreUnavailableError(_UNAVAILABLE) from None
        raise ObjectStoreError(_FAILED) from None
    # botocore lets a size that is no number out as a `ValueError` and a redirect loop as a `RecursionError`.
    except BotoCoreError, ResponseParserError, ValueError, RecursionError:
        raise ObjectStoreError(_FAILED) from None


def _prefix(account_id: str) -> str:
    return f"{account_id}/"


def _stored(entry: ObjectTypeDef, prefix: str) -> StoredObject:
    if "Key" not in entry or "Size" not in entry:
        raise ObjectStoreError(_FAILED)
    return StoredObject(entry["Key"].removeprefix(prefix), entry["Size"])


def _stopped(deleted: int, why: _Stopped) -> Deletion:
    _log.warning("attachments.delete_stopped", extra={"why": why.value})
    return Deletion(deleted, complete=False)


class _Body(io.Reader[bytes]):
    """An object's bytes as they arrive."""

    def __init__(self, body: StreamingBody) -> None:
        self._body = body

    @override
    def read(self, size: int | None = None, /) -> bytes:
        with _as_board_errors():
            return self._body.read(size)


class S3ObjectStore(ObjectStore):
    def __init__(self, client: S3Client, bucket: str, page_size: int = PAGE_SIZE) -> None:
        self._client = client
        self._bucket = bucket
        self._page_size = page_size

    @override
    def listed(self, account_id: str) -> tuple[StoredObject, ...]:
        return tuple(stored for page in self._pages(account_id) for stored in page)

    @contextmanager
    @override
    def reader(self, account_id: str, digest: str) -> Generator[io.Reader[bytes]]:
        with _as_board_errors():
            body = self._client.get_object(Bucket=self._bucket, Key=_prefix(account_id) + digest)["Body"]
        try:
            yield _Body(body)
        finally:
            body.close()

    @override
    def delete_all(self, account_id: str) -> Deletion:
        """Lists the first page again after each delete, so the deletion is complete when a listing is empty. Every
        round removes a whole page or ends it, so it ends."""
        deleted = 0
        try:
            while page := next(self._pages(account_id)):
                keys = [_prefix(account_id) + stored.digest for stored in page]
                with _as_board_errors():
                    answer = self._client.delete_objects(
                        Bucket=self._bucket, Delete={"Objects": [{"Key": key} for key in keys]}
                    )
                confirmed = len(answer.get("Deleted", []))
                deleted += confirmed
                if confirmed < len(keys):
                    return _stopped(deleted, _Stopped.REFUSED)
        except StoreUnavailableError:
            return _stopped(deleted, _Stopped.UNAVAILABLE)
        except ObjectStoreError:
            return _stopped(deleted, _Stopped.FAILED)
        return Deletion(deleted, complete=True)

    def _pages(self, account_id: str) -> Generator[tuple[StoredObject, ...]]:
        """The objects under the account's prefix, a page at a time and at least one page."""
        prefix = _prefix(account_id)
        with _as_board_errors():
            pages = self._client.get_paginator("list_objects_v2").paginate(
                Bucket=self._bucket, Prefix=prefix, PaginationConfig={"PageSize": self._page_size}
            )
            for page in pages:
                yield tuple(_stored(entry, prefix) for entry in page.get("Contents", []))


def s3_client(session: Session) -> S3Client:
    """A client on the endpoint, region and key the environment names, addressing the bucket by path."""
    config = Config(
        s3={"addressing_style": "path"},
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
        read_timeout=READ_TIMEOUT_SECONDS,
        retries={"total_max_attempts": ATTEMPTS, "mode": "standard"},
    )
    return session.client("s3", config=config)


def s3_object_store(settings: ObjectStoreSettings) -> ObjectStore:
    """The store on the bucket the settings name. The client connects on first use, so a bucket that is down stops no
    start; a credentials file that holds no key does."""
    # Read only for the refusal every secret file has; boto3 reads the file itself.
    read_secret_file(settings.aws.shared_credentials_file, CREDENTIALS_FILE_SETTING)
    try:
        # A session of its own, not boto3's default one, which keeps what it read first for the rest of the process.
        # Building it already reads the file.
        session = Session()
        credentials = session.get_credentials()
        if credentials is None or not (credentials.access_key and credentials.secret_key):
            raise StartRefusedError(_NO_KEY)
        client = s3_client(session)
    except BotoCoreError:
        raise StartRefusedError(_NO_KEY) from None
    return S3ObjectStore(client, settings.bucket.s3_bucket)
