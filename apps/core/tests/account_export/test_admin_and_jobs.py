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

    def test_the_purge_does_nothing_without_storage(self, ready):
        from apps.core.services.account_export import storage as export_storage

        AccountExport.objects.filter(pk=ready.pk).update(
            expires_at=timezone.now() - timedelta(hours=1)
        )
        export_storage.set_storage(None)
        jobs.purge_account_exports()
        ready.refresh_from_db()
        assert ready.status == ExportStatus.READY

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


def test_the_settings_page_has_the_two_new_knobs(staff):
    html = staff.get(
        reverse('custom_admin:core_coresettings_changelist'), follow=True
    ).content.decode()
    assert 'account_export_part_bytes' in html and 'account_export_retention_days' in html
