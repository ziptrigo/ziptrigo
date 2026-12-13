"""Fixtures of the account export tests (issue #416). `ImmediateBackend` (the test `TASKS`
backend) runs a task inline at `.enqueue()` and swallows its exceptions, so assert on database
state, and use `django_capture_on_commit_callbacks(execute=True)` around anything queued on
commit."""

import pytest

from apps.accounts.tests.factories import UserFactory
from apps.billing.services import add_credits
from apps.core import account_export as registry
from apps.core.services.account_export import storage as export_storage

from .support import FakeBucket


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


@pytest.fixture(autouse=True)
def export_bucket(monkeypatch, bucket) -> FakeBucket:
    """The zips are written to an in-memory bucket (a test that wants the feature off sets
    `storage.set_storage(None)`); the registered storage is put back after the test."""
    previous = (export_storage._factory, export_storage._prefix)
    export_storage.set_storage(lambda: bucket, prefix='transfers/account-exports')
    yield bucket
    export_storage._factory, export_storage._prefix = previous


@pytest.fixture
def user(db):
    from datetime import UTC, datetime

    user = UserFactory(name='Test User', email='testuser@example.com')
    user.email_confirmed = True
    user.email_confirmed_at = datetime.now(UTC)
    user.save()
    return user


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
