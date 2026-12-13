"""The admin of account exports and the jobs that keep them tidy (issue #416)."""

from datetime import timedelta

import pytest
from django.contrib.admin.models import LogEntry
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import get_balance
from apps.core import account_export as registry
from apps.core import jobs
from apps.core.models import AccountExport, Notification
from apps.core.models.exports import ExportStatus
from apps.core.scheduler import get_job

from .support import FakeFile, build_all, make_files_exporter, make_user, start

pytestmark = [pytest.mark.django_db]

LIST = 'custom_admin:core_accountexport_changelist'


@pytest.fixture
def ready(funded, bucket, only_core_exporters):
    shop = make_files_exporter('shop', bucket, [FakeFile('a', 'a.txt', b'1')], price=2)
    with registry.registered(*only_core_exporters, shop):
        export = start(funded, files=True, apps=('shop',))
        build_all(export)
    export.refresh_from_db()
    return export


@pytest.fixture
def staff(client):
    admin = make_user(is_staff=True, is_superuser=True)
    client.force_login(admin)
    return client


class TestTheAdmin:
    def test_the_list_shows_who_asked_what_and_the_credits(self, staff, ready, funded):
        html = staff.get(reverse(LIST)).content.decode()
        assert funded.email in html and 'ready' in html
        assert staff.get(f'{reverse(LIST)}?status=ready').status_code == 200

    def test_the_page_is_read_only_and_shows_no_object_key_nor_error_text(self, staff, ready):
        AccountExport.objects.filter(pk=ready.pk).update(
            last_error='RuntimeError: could not read transfers/account-exports/secret/part-01.zip'
        )
        url = reverse('custom_admin:core_accountexport_change', args=[ready.pk])
        response = staff.get(url)
        assert response.status_code == 200
        html = response.content.decode()
        assert 'part-01.zip' not in html and 'transfers/account-exports' not in html
        assert 'secret' not in html and 'RuntimeError' in html  # the type only
        assert 'name="_save"' not in html and 'Delete' not in html.replace('Delete selected', '')
        assert staff.post(url, {}).status_code == 403
        assert (
            staff.post(
                reverse('custom_admin:core_accountexport_delete', args=[ready.pk]), {'post': 'yes'}
            ).status_code
            == 403
        )
        assert (
            reverse('custom_admin:core_accountexport_add')
            and staff.get(reverse('custom_admin:core_accountexport_add')).status_code == 403
        )

    def test_the_action_deletes_the_zips_now_and_logs_it(self, staff, ready, bucket):
        assert bucket.keys('transfers/account-exports/')
        response = staff.post(
            reverse(LIST),
            {'action': 'delete_selected_exports', '_selected_action': [str(ready.pk)]},
            follow=True,
        )
        assert response.status_code == 200
        ready.refresh_from_db()
        assert ready.status == ExportStatus.DELETED
        assert not bucket.keys('transfers/account-exports/')
        assert 'Deleted 1 export(s).' in response.content.decode()
        entry = LogEntry.objects.get(object_id=str(ready.pk))
        assert 'Deleted the export early' in entry.change_message

    def test_an_export_being_built_is_left_alone(self, staff, funded, only_core_exporters):
        export = start(funded)
        response = staff.post(
            reverse(LIST),
            {'action': 'delete_selected_exports', '_selected_action': [str(export.pk)]},
            follow=True,
        )
        export.refresh_from_db()
        assert export.status == ExportStatus.BUILDING
        assert '1 could not be deleted' in response.content.decode()

    def test_only_a_superuser_gets_the_action(self, client, ready):
        staffer = make_user(is_staff=True)
        client.force_login(staffer)
        response = client.post(
            reverse(LIST),
            {'action': 'delete_selected_exports', '_selected_action': [str(ready.pk)]},
        )
        ready.refresh_from_db()
        assert response.status_code == 403 and ready.status == ExportStatus.READY

    def test_deleting_a_user_takes_their_exports_along(self, staff, ready, funded):
        from apps.accounts.admin import CASCADE_WITH_USER_MODELS

        assert 'core.accountexport' in CASCADE_WITH_USER_MODELS
        response = staff.post(
            reverse('custom_admin:accounts_user_delete', args=[funded.pk]),
            {'post': 'yes'},
            follow=True,
        )
        assert response.status_code == 200
        assert not AccountExport.objects.filter(pk=ready.pk).exists()


class TestTheJobs:
    def test_both_are_registered_with_a_description(self):
        purge = get_job('core.purge_account_exports')
        retry = get_job('core.retry_account_exports')
        assert purge is not None and retry is not None
        assert purge.description and retry.description
        assert purge.interval == timedelta(hours=24)
        assert retry.interval == timedelta(minutes=5)

    def test_the_purge_expires_old_exports_and_deletes_their_zips(self, ready, bucket):
        AccountExport.objects.filter(pk=ready.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        jobs.purge_account_exports()
        ready.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED
        assert not bucket.keys('transfers/account-exports/')

    def test_without_storage_the_purge_only_marks_what_expired(self, ready, bucket):
        """The zips can't be reached, so nothing is deleted, but a ready export past its time stops
        offering Download buttons (W-9 Tracker's `expire_without_storage`); one not yet due stays."""
        from apps.core.services.account_export import storage as export_storage

        AccountExport.objects.filter(pk=ready.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        other = AccountExport.objects.create(
            user=ready.user,
            status=ExportStatus.READY,
            expires_at=timezone.now() + timedelta(days=3),
        )
        keys = bucket.keys('transfers/account-exports/')
        export_storage.set_storage(None)
        jobs.purge_account_exports()
        ready.refresh_from_db()
        other.refresh_from_db()
        assert ready.status == ExportStatus.EXPIRED
        assert other.status == ExportStatus.READY
        assert bucket.keys('transfers/account-exports/') == keys  # nothing was reachable

    def test_once_storage_is_back_the_expired_exports_zips_are_deleted(self, ready, bucket):
        from apps.core.services.account_export import storage as export_storage

        AccountExport.objects.filter(pk=ready.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        previous = export_storage._factory
        export_storage.set_storage(None)
        jobs.purge_account_exports()
        export_storage.set_storage(previous)
        jobs.purge_account_exports()
        assert not bucket.keys('transfers/account-exports/')
        assert not ready.parts.exists()

    def test_the_retry_job_resumes_a_stalled_build(self, funded, only_core_exporters):
        export = start(funded)
        AccountExport.objects.filter(pk=export.pk).update(
            progress_at=timezone.now() - timedelta(minutes=10)
        )
        jobs.retry_account_exports()
        export.refresh_from_db()
        assert export.status == ExportStatus.READY

    def test_without_storage_a_build_is_failed_and_refunded(
        self, funded, bucket, only_core_exporters
    ):
        from apps.core.services.account_export import storage as export_storage

        shop = make_files_exporter('shop', bucket, [FakeFile('a', 'a.txt', b'1')], price=4)
        with registry.registered(*only_core_exporters, shop):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('shop',))
            assert get_balance(funded) == balance - 4
            export_storage.set_storage(None)
            jobs.retry_account_exports()
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED and export.refunded_credits == 4
        assert get_balance(funded) == balance
        assert Notification.objects.filter(user=funded, key=f'core_export:{export.pk}').exists()


class TestDeletingAUser:
    """The zips are under `transfers/account-exports/<user>/`, not the user's own prefix, and the
    cascade removes the rows the daily job would find them by: a `pre_delete(User)` receiver
    queues their deletion."""

    def user_prefix(self, user_id):
        return f'transfers/account-exports/{user_id}/'

    def test_the_zips_are_deleted_when_the_user_is(
        self, ready, funded, bucket, django_capture_on_commit_callbacks
    ):
        other = make_user()
        user_id = funded.pk
        bucket.put(f'transfers/account-exports/{other.pk}/x/part-01.zip', b'keep')
        assert bucket.keys(self.user_prefix(user_id))
        with django_capture_on_commit_callbacks(execute=True):
            funded.delete()
        assert not bucket.keys(self.user_prefix(user_id))
        assert bucket.keys(f'transfers/account-exports/{other.pk}/')  # another user's stay
        assert not AccountExport.objects.filter(pk=ready.pk).exists()

    def test_nothing_is_deleted_before_the_deletion_commits(
        self, ready, funded, bucket, django_capture_on_commit_callbacks
    ):
        user_id = funded.pk
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            funded.delete()
        assert bucket.keys(self.user_prefix(user_id))  # queued for the commit, not run yet
        assert callbacks

    def test_a_rolled_back_deletion_deletes_nothing(
        self, ready, funded, bucket, django_capture_on_commit_callbacks
    ):
        from django.db import transaction

        user_id = funded.pk
        with django_capture_on_commit_callbacks(execute=True):
            try:
                with transaction.atomic():
                    funded.delete()
                    raise RuntimeError('something else failed')
            except RuntimeError:
                pass
        assert bucket.keys(self.user_prefix(user_id))

    def test_it_does_nothing_without_storage(
        self, funded, user, django_capture_on_commit_callbacks
    ):
        from apps.core.services.account_export import storage as export_storage

        export_storage.set_storage(None)
        with django_capture_on_commit_callbacks(execute=True):
            user.delete()  # must not raise

    def test_a_storage_that_is_not_set_up_is_a_no_op(self, funded, bucket):
        from apps.core.services.account_export import lifecycle
        from apps.core.services.account_export import storage as export_storage

        bucket.put(f'transfers/account-exports/{funded.pk}/x/part-01.zip', b'z')
        export_storage.set_storage(lambda: None)
        lifecycle.delete_user_exports.call(str(funded.pk))
        assert bucket.keys(self.user_prefix(funded.pk))

    def test_the_task_deletes_by_plain_id_and_runs_on_the_default_queue(self, funded, bucket):
        from apps.core.services.account_export import lifecycle

        bucket.put(f'transfers/account-exports/{funded.pk}/x/part-01.zip', b'z')
        lifecycle.delete_user_exports.call(str(funded.pk))
        assert not bucket.keys(self.user_prefix(funded.pk))
        assert lifecycle.delete_user_exports.queue_name == 'default'

    def test_a_failure_queueing_never_blocks_deleting_the_user(
        self, funded, monkeypatch, django_capture_on_commit_callbacks, caplog
    ):
        from apps.accounts.models import User
        from apps.core.services.account_export import lifecycle

        class Broken:
            name = 'broken'

            def enqueue(self, *args):
                raise RuntimeError('queue down')

        monkeypatch.setattr(lifecycle, 'delete_user_exports', Broken())
        user_id = funded.pk
        with django_capture_on_commit_callbacks(execute=True):
            funded.delete()
        assert not User.objects.filter(pk=user_id).exists()
        assert 'Could not queue' in caplog.text

    def test_a_failed_delete_is_tried_again_and_then_given_up(
        self, funded, bucket, monkeypatch, caplog
    ):
        from apps.core.services.account_export import lifecycle

        bucket.put(f'transfers/account-exports/{funded.pk}/x/part-01.zip', b'z')
        bucket.failing_prefix_delete = True
        calls = []
        real = lifecycle.delete_all_for_user

        def flaky(user_id):
            calls.append(user_id)
            if len(calls) == 3:
                bucket.failing_prefix_delete = False
            return real(user_id)

        monkeypatch.setattr(lifecycle, 'delete_all_for_user', flaky)
        lifecycle.delete_user_exports.call(str(funded.pk))
        assert len(calls) == 3 and 'retrying' in caplog.text
        assert not bucket.keys(self.user_prefix(funded.pk))

    def test_it_gives_up_after_the_last_try_and_logs_the_prefix(self, funded, bucket, caplog):
        from apps.core.services.account_export import lifecycle

        bucket.put(f'transfers/account-exports/{funded.pk}/x/part-01.zip', b'z')
        bucket.failing_prefix_delete = True
        lifecycle.delete_user_exports.call(
            str(funded.pk), len(lifecycle.USER_EXPORTS_RETRY_DELAYS) + 1
        )
        assert 'Giving up deleting the data export zips' in caplog.text
        assert self.user_prefix(funded.pk) in caplog.text
        assert bucket.keys(self.user_prefix(funded.pk))

    def test_the_retry_is_deferred_when_the_backend_can_defer(self, funded, monkeypatch):
        from apps.core.services.account_export import lifecycle

        queued = []

        class Backend:
            supports_defer = True

        class Stub:
            def get_backend(self):
                return Backend()

            def using(self, run_after):
                queued.append(('using', run_after))
                return self

            def enqueue(self, *args):
                queued.append(('enqueue', args))

        monkeypatch.setattr(lifecycle, 'delete_user_exports', Stub())
        lifecycle._requeue_user_exports('abc', 2, timedelta(minutes=5))
        assert queued[0][0] == 'using' and queued[0][1] > timezone.now() + timedelta(minutes=4)
        assert queued[1] == ('enqueue', ('abc', 2))


def test_the_settings_page_has_the_two_new_knobs(staff):
    html = staff.get(
        reverse('custom_admin:core_coresettings_changelist'), follow=True
    ).content.decode()
    assert 'account_export_part_bytes' in html and 'account_export_retention_days' in html
