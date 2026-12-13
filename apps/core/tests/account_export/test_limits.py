"""The abuse limit of the account export: three started in a rolling 30 days, counted from the
`AccountExport` rows (issue #416)."""

from datetime import timedelta

import pytest
from django.db import transaction
from django.utils import timezone

from apps.billing.services import get_balance
from apps.core.models import AccountExport
from apps.core.models.exports import ExportStatus
from apps.core.services.account_export import limits, planning
from apps.core.services.account_export.errors import ExportQuotaError
from apps.core.services.account_export.options import ExportOptions

from .support import make_user

pytestmark = [pytest.mark.django_db]


def started(user, when, status=ExportStatus.READY):
    export = AccountExport.objects.create(user=user, status=status)
    AccountExport.objects.filter(pk=export.pk).update(created_at=when)
    return export


class TestTheRollingWindow:
    def test_fewer_than_three_leave_it_open(self, user):
        now = timezone.now()
        started(user, now - timedelta(days=2))
        started(user, now - timedelta(days=1))
        assert limits.next_allowed(user, now) is None
        limits.check_quota(user, now)  # does not raise

    def test_three_close_it_until_the_oldest_leaves_the_window(self, user):
        now = timezone.now()
        oldest = now - timedelta(days=25)
        for when in (oldest, now - timedelta(days=10), now - timedelta(days=1)):
            started(user, when)
        assert limits.next_allowed(user, now) == oldest + timedelta(days=30)
        with pytest.raises(ExportQuotaError) as raised:
            limits.check_quota(user, now)
        assert raised.value.retry_after == 5 * 86400
        assert 'The next one is allowed on' in raised.value.messages[0]
        # Five days later the oldest has left: one is allowed again, and a rolling window
        # needs no calendar boundary for it.
        later = now + timedelta(days=5, seconds=1)
        assert limits.next_allowed(user, later) is None

    def test_a_row_exactly_thirty_days_old_no_longer_counts(self, user):
        now = timezone.now()
        started(user, now - timedelta(days=30))
        started(user, now - timedelta(days=2))
        started(user, now - timedelta(days=1))
        assert limits.next_allowed(user, now) is None

    def test_more_than_three_wait_for_enough_of_them_to_leave(self, user):
        """(Staff can't make a fourth, but the rule is "fewer than three count".)"""
        now = timezone.now()
        times = [now - timedelta(days=d) for d in (28, 20, 10, 1)]
        for when in times:
            started(user, when)
        # Two must leave for fewer than three to count: the second oldest decides.
        assert limits.next_allowed(user, now) == times[1] + timedelta(days=30)

    @pytest.mark.parametrize(
        'status',
        [
            ExportStatus.BUILDING,
            ExportStatus.READY,
            ExportStatus.FAILED,
            ExportStatus.EXPIRED,
            ExportStatus.DELETED,
        ],
    )
    def test_every_status_counts_so_a_failure_or_a_delete_dodges_nothing(self, user, status):
        now = timezone.now()
        started(user, now - timedelta(days=3), status)
        started(user, now - timedelta(days=2))
        started(user, now - timedelta(days=1))
        assert limits.next_allowed(user, now) is not None

    def test_another_users_exports_are_not_counted(self, user):
        other = make_user()
        for days in (1, 2, 3):
            started(other, timezone.now() - timedelta(days=days))
        assert limits.next_allowed(user) is None


class TestCreatingChecksItAgain:
    def test_a_fourth_is_refused_when_it_is_written_and_nothing_is_charged(
        self, funded, only_core_exporters
    ):
        for days in (3, 2, 1):
            started(funded, timezone.now() - timedelta(days=days))
        balance = get_balance(funded)
        with pytest.raises(ExportQuotaError):
            planning.check_export(funded, ExportOptions())
        with pytest.raises(ExportQuotaError):
            planning.create_export(funded, ExportOptions())
        assert AccountExport.objects.filter(user=funded).count() == 3
        assert get_balance(funded) == balance

    def test_a_start_that_passed_the_early_check_but_not_the_one_under_the_lock_is_refused(
        self, funded, only_core_exporters, monkeypatch
    ):
        """Other starts were committed between `check_export` and the write (they are seen once
        the user's lock is taken)."""
        real_lock = planning._lock_user

        def lock_then_others_commit(user):
            real_lock(user)
            for days in (3, 2, 1):
                started(user, timezone.now() - timedelta(days=days))

        monkeypatch.setattr(planning, '_lock_user', lock_then_others_commit)
        with pytest.raises(ExportQuotaError):
            planning.create_export(funded, ExportOptions())
        # Nothing was written for the refused start (and no credits were taken: the charge comes
        # after the check).
        assert not AccountExport.objects.filter(user=funded, status=ExportStatus.BUILDING).exists()
        assert get_balance(funded) == 1000

    def test_the_user_row_is_locked_before_the_count_under_it_and_the_charge(
        self, funded, only_core_exporters, monkeypatch
    ):
        """SQLite has no row locks to observe, so record the order the lock is asked for in:
        the user's row (`FOR NO KEY UPDATE`), then the quota count."""
        from django.db.models.query import QuerySet

        events = []
        real_select = QuerySet.select_for_update

        def spy(self, *args, **kwargs):
            events.append(('lock', self.model.__name__, kwargs.get('no_key')))
            return real_select(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', spy)
        real_check = limits.check_quota

        def check(user, now=None):
            events.append(('count',))
            return real_check(user, now)

        monkeypatch.setattr(limits, 'check_quota', check)
        with transaction.atomic():
            planning.create_export(funded, ExportOptions())
        assert ('lock', 'User', True) in events
        # `check_export`'s early count comes first; the one under the lock is the last count and
        # comes after the user's lock.
        last_count = max(i for i, event in enumerate(events) if event == ('count',))
        assert events.index(('lock', 'User', True)) < last_count
