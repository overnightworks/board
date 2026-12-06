"""Board's audit sink, which needs no database."""

import logging
from typing import TYPE_CHECKING

from webauth.ports import AccountEvent, AccountEventKind

from board.store.accounts import LoggingAuditSink
from tests.support.people import PERSON

if TYPE_CHECKING:
    import pytest


def test_an_account_event_is_logged_by_its_kind_and_subject(caplog: pytest.LogCaptureFixture) -> None:
    event = AccountEvent(kind=AccountEventKind.USER_CREATED, actor_id=None, subject_id=PERSON, role="user")

    with caplog.at_level(logging.INFO):
        LoggingAuditSink().account_event(event)

    [record] = caplog.records
    assert (record.getMessage(), record.__dict__["kind"], record.__dict__["sub"]) == (
        "account.changed",
        "user_created",
        PERSON,
    )
