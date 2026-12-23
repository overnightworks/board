"""The bucket of the tests: the Garage the run provides, which a boto3 client of the tests' own fills and reads, and a
store in memory whose switches make it fail."""

import hashlib
import io
import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, override

from boto3.session import Session
from botocore.config import Config

from board.config.settings import CREDENTIALS_FILE_SETTING
from board.store.object_store import Deletion, ObjectStore, StoredObject
from tests.support.settings import BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING
from tests.support.store_url import store_url

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    import pytest
    from types_boto3_s3 import S3Client

    from board.config.settings import ObjectStoreSettings

# What `scripts/test_stores.sh` and CI name the run's Garage by.
BUCKET_VARIABLE = "BOARD_TEST_S3_BUCKET"
AWS_VARIABLES = (ENDPOINT_SETTING, REGION_SETTING, CREDENTIALS_FILE_SETTING)
# Read at import, before any test sets the environment of `board serve` over these names.
_AT_IMPORT = {name: os.environ[name] for name in (BUCKET_VARIABLE, *AWS_VARIABLES) if name in os.environ}


def digest_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class Garage:
    """The run's bucket; the tests of one run share it, so each uses account ids of its own."""

    bucket: str
    client: S3Client

    def put(self, account_id: str, content: bytes) -> str:
        """Puts `content` under the account's prefix and answers its digest."""
        digest = digest_of(content)
        self.client.put_object(Bucket=self.bucket, Key=f"{account_id}/{digest}", Body=content)
        return digest

    def digests(self, account_id: str) -> list[str]:
        """The keys below the account's prefix."""
        prefix = f"{account_id}/"
        listing = self.client.list_objects_v2(Bucket=self.bucket, Prefix=prefix)
        return sorted(entry["Key"].removeprefix(prefix) for entry in listing.get("Contents", []) if "Key" in entry)


def the_runs_garage(monkeypatch: pytest.MonkeyPatch) -> Garage:
    """Sets the environment `board serve` reads to the run's Garage and answers a client of it."""
    bucket = store_url(BUCKET_VARIABLE, "Garage", _AT_IMPORT)
    monkeypatch.setenv(BUCKET_SETTING, bucket)
    for name in AWS_VARIABLES:
        monkeypatch.setenv(name, store_url(name, "Garage", _AT_IMPORT))
    return Garage(bucket, Session().client("s3", config=Config(s3={"addressing_style": "path"})))


class _FailingRead(io.RawIOBase):
    def __init__(self, failure: Exception) -> None:
        self._failure = failure

    @override
    def read(self, size: int = -1, /) -> bytes:
        raise self._failure


class InMemoryObjectStore(ObjectStore):
    """A bucket in memory. `failure` is raised by listing and reading and ends a deletion at once, `read_failure` fails
    the read of an opened object, `deletion_limit` ends a deletion after that many objects and `on_call` runs at each
    listing and deletion."""

    def __init__(self) -> None:
        self.held: dict[str, dict[str, bytes]] = {}
        self.failure: Exception | None = None
        self.read_failure: Exception | None = None
        self.deletion_limit: int | None = None
        self.on_call: Callable[[], None] = lambda: None

    def put(self, account_id: str, content: bytes) -> str:
        digest = digest_of(content)
        self.held.setdefault(account_id, {})[digest] = content
        return digest

    def digests(self, account_id: str) -> list[str]:
        return sorted(self.held.get(account_id, {}))

    @override
    def listed(self, account_id: str) -> tuple[StoredObject, ...]:
        self.on_call()
        if self.failure is not None:
            raise self.failure
        return tuple(
            StoredObject(digest, len(content)) for digest, content in sorted(self.held.get(account_id, {}).items())
        )

    @contextmanager
    @override
    def reader(self, account_id: str, digest: str) -> Generator[io.Reader[bytes]]:
        if self.failure is not None:
            raise self.failure
        if self.read_failure is not None:
            yield _FailingRead(self.read_failure)
        else:
            yield io.BytesIO(self.held[account_id][digest])

    @override
    def delete_all(self, account_id: str) -> Deletion:
        self.on_call()
        if self.failure is not None:
            return Deletion(0, complete=False)
        digests = self.digests(account_id)
        gone = digests[: self.deletion_limit]
        for digest in gone:
            del self.held[account_id][digest]
        return Deletion(len(gone), complete=len(gone) == len(digests))


def in_memory_object_store(_settings: ObjectStoreSettings) -> ObjectStore:
    """The object store of tests that need no bucket."""
    return InMemoryObjectStore()
