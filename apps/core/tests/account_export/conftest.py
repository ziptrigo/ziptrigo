"""Fixtures of the account export tests (issue #416). `ImmediateBackend` (the test `TASKS`
backend) runs a task inline at `.enqueue()` and swallows its exceptions, so assert on database
state, and use `django_capture_on_commit_callbacks(execute=True)` around anything queued on
commit."""

from collections.abc import Generator

import pytest

from apps.billing.services import add_credits
from apps.core import account_export as registry
from apps.core.services.account_export import storage as export_storage

from .support import FakeBucket, make_user


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


@pytest.fixture(autouse=True)
def export_bucket(monkeypatch, bucket) -> Generator[FakeBucket]:
    """The zips are written to an in-memory bucket (a test that wants the feature off sets
    `storage.set_storage(None)`); the registered storage is put back after the test."""
    previous = (export_storage._factory, export_storage._prefix)
    export_storage.set_storage(lambda: bucket, prefix='transfers/account-exports')
    yield bucket
    export_storage._factory, export_storage._prefix = previous


@pytest.fixture
def user(db):
    return make_user('testuser@example.com', name='Test User')


@pytest.fixture
def funded(user):
    """The user with plenty of credits."""
    add_credits(user, 1000, description='test', source='test')
    return user


@pytest.fixture
def only_core_exporters():
    """The real exporters of `core`'s own apps only (account, billing, notifications, feedback),
    so a test's expectations don't depend on which products are installed (the registry is
    restored after)."""
    keep = [
        e
        for e in registry.get_exporters()
        if e.label in {'account', 'billing', 'notifications', 'feedback'}
    ]
    with registry.registered(*keep):
        yield keep


class SentEmails:
    """What the export's two emails (the code, "it's ready") handed to `send_email`."""

    def __init__(self) -> None:
        self.items: list[dict] = []

    def codes(self) -> list[str]:
        import re

        found = []
        for item in self.items:
            if 'data export code' in item['subject']:
                match = re.search(r'^(\d{6,10})$', item['text_body'], re.MULTILINE)
                assert match is not None
                found.append(match.group(1))
        return found

    @property
    def code(self) -> str:
        return self.codes()[-1]

    def to(self, subject_part: str) -> list[dict]:
        return [item for item in self.items if subject_part in item['subject']]


@pytest.fixture
def sent(monkeypatch) -> SentEmails:
    """Capture the emails instead of sending them."""
    capture = SentEmails()

    def fake(**kwargs):
        capture.items.append(kwargs)
        return 1, 0

    monkeypatch.setattr('apps.core.services.email_verification.send_email', fake)
    monkeypatch.setattr('apps.core.services.account_export.emails.send_email', fake)
    return capture


@pytest.fixture
def signed_in(client, user):
    client.force_login(user)
    return client
