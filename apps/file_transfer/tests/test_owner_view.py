"""The sender looking at their recipients' page (issue #437): nothing they do there is counted,
nothing is sent, and a recipient sees the page exactly as before."""

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.tests.factories import UserFactory

from ..models import DownloadEvent, TransferStatus
from ..services import downloads
from ..services import password as password_service
from .test_preview_full import _add, _download, _full, _png

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

BANNER = 'data-owner-banner'


def _active(transfer, **overrides):
    transfer.status = TransferStatus.ACTIVE
    for key, value in overrides.items():
        setattr(transfer, key, value)
    transfer.save()
    return transfer


def _page(transfer):
    return reverse('t:download', args=[transfer.slug])


@pytest.fixture
def owner_client(client, funded_user):
    client.force_login(funded_user)
    return client


@pytest.fixture
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr(
        downloads,
        'send_download_notification',
        type('T', (), {'enqueue': staticmethod(lambda *a: calls.append(a))}),
    )
    return calls


class TestServiceCountFalse:
    def test_no_event_no_notification_and_no_ending(
        self,
        draft_transfer,
        uploaded_file,
        fake_storage,
        queued,
        django_capture_on_commit_callbacks,
    ):
        _active(draft_transfer, max_downloads=1)
        with django_capture_on_commit_callbacks(execute=True):
            url = downloads.record_download(
                draft_transfer, uploaded_file, '1.2.3.4', storage=fake_storage, count=False
            )
        assert uploaded_file.storage_key in url
        assert DownloadEvent.objects.count() == 0
        assert queued == []
        draft_transfer.refresh_from_db()
        assert draft_transfer.status == TransferStatus.ACTIVE

    def test_still_refuses_an_unavailable_transfer(
        self, draft_transfer, uploaded_file, fake_storage
    ):
        from django.core.exceptions import ValidationError

        with pytest.raises(ValidationError):
            downloads.record_download(
                draft_transfer, uploaded_file, None, storage=fake_storage, count=False
            )

    def test_still_refuses_a_file_of_another_transfer(
        self, draft_transfer, uploaded_file, fake_storage, funded_user
    ):
        from django.core.exceptions import ValidationError

        from ..models import Transfer

        _active(draft_transfer)
        other = Transfer.objects.create(owner=funded_user, status=TransferStatus.ACTIVE)
        with pytest.raises(ValidationError):
            downloads.record_download(other, uploaded_file, None, storage=fake_storage, count=False)

    def test_still_needs_a_ready_zip(self, draft_transfer, uploaded_file, fake_storage):
        from django.core.exceptions import ValidationError

        _active(draft_transfer)
        with pytest.raises(ValidationError):
            downloads.record_download(draft_transfer, None, None, storage=fake_storage, count=False)


class TestUnavailableReason:
    @pytest.mark.parametrize(
        ('overrides', 'word'),
        [
            ({'status': TransferStatus.DISABLED}, 'disabled'),
            ({'status': TransferStatus.SUSPENDED}, 'suspended'),
            ({'status': TransferStatus.TAKEN_DOWN}, 'taken down'),
            ({'status': TransferStatus.DELETED}, 'deleted'),
            ({'status': TransferStatus.EXPIRED}, 'expired'),
            ({'held_for_review_at': timezone.now()}, 'on hold'),
            ({'expires_at': timezone.now() - timedelta(minutes=1)}, 'expired'),
            ({'status': TransferStatus.DRAFT}, "hasn't been sent yet"),
            ({'status': TransferStatus.PENDING_CONFIRMATION}, "hasn't been sent yet"),
        ],
    )
    def test_one_sentence_per_state(self, draft_transfer, overrides, word):
        _active(draft_transfer, **overrides)
        assert word in downloads.unavailable_reason(draft_transfer)

    def test_an_unknown_state_is_not_called_expired(self, draft_transfer):
        _active(draft_transfer, status='something_new')
        reason = downloads.unavailable_reason(draft_transfer)
        assert 'no longer available' in reason
        assert 'expired' not in reason

    def test_limit_reached(self, draft_transfer, uploaded_file):
        _active(draft_transfer, max_downloads=1)
        DownloadEvent.objects.create(transfer=draft_transfer, file=uploaded_file)
        assert 'download limit' in downloads.unavailable_reason(draft_transfer)

    def test_empty_when_available(self, draft_transfer):
        _active(draft_transfer)
        assert downloads.unavailable_reason(draft_transfer) == ''


class TestThePage:
    def test_owner_sees_the_banner_and_no_report_box(
        self, owner_client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer)
        response = owner_client.get(_page(draft_transfer))
        content = response.content.decode()
        assert response.status_code == 200
        assert BANNER in content
        assert "aren't counted" in content
        assert 'Report this transfer' not in content
        assert reverse('t:download-file', args=[draft_transfer.slug, uploaded_file.id]) in content
        assert 'asked for the password' not in content

    def test_owner_skips_the_password(self, owner_client, draft_transfer, uploaded_file):
        _active(draft_transfer, password_hash=password_service.hash_password('sekret'))
        content = owner_client.get(_page(draft_transfer)).content.decode()
        assert 'Recipients are asked for the password first; you aren' in content
        assert 'Unlock' not in content
        assert reverse('t:download-file', args=[draft_transfer.slug, uploaded_file.id]) in content

    def test_owner_downloads_without_the_password(
        self, owner_client, draft_transfer, uploaded_file, fake_storage
    ):
        _active(draft_transfer, password_hash=password_service.hash_password('sekret'))
        response = owner_client.get(_download(draft_transfer, uploaded_file))
        assert response.status_code == 302
        assert uploaded_file.storage_key in response['Location']

    def test_anonymous_and_other_users_see_the_page_as_before(
        self, client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer, password_hash=password_service.hash_password('sekret'))
        anonymous = client.get(_page(draft_transfer)).content.decode()
        other = Client()
        other.force_login(UserFactory())
        signed_in = other.get(_page(draft_transfer)).content.decode()
        for content in (anonymous, signed_in):
            assert BANNER not in content
            assert 'Report this transfer' in content
            assert 'Unlock' in content
            assert (
                reverse('t:download-file', args=[draft_transfer.slug, uploaded_file.id])
                not in content
            )

    def test_the_owners_answer_varies_on_cookie_and_is_not_publicly_cached(
        self, owner_client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer)
        response = owner_client.get(_page(draft_transfer))
        assert 'Cookie' in response.get('Vary', '')
        assert response['Cache-Control'] == 'private, no-store'

    def test_the_owners_unavailable_answer_is_not_cached_either(self, owner_client, draft_transfer):
        _active(draft_transfer, status=TransferStatus.DISABLED)
        response = owner_client.get(_page(draft_transfer))
        assert response.status_code == 404
        assert response['Cache-Control'] == 'private, no-store'
        assert 'Cookie' in response.get('Vary', '')

    def test_the_preview_dialog_knows_the_owner_does_not_count(
        self, owner_client, client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer)
        type(uploaded_file).objects.filter(pk=uploaded_file.pk).update(preview_type='text/plain')
        owner_page = owner_client.get(_page(draft_transfer)).content.decode()
        recipient_page = Client().get(_page(draft_transfer)).content.decode()
        assert 'x-data="ftPreview"' in owner_page
        assert 'data-owner="1"' in owner_page
        assert 'x-data="ftPreview"' in recipient_page
        assert 'data-owner' not in recipient_page


class TestNothingIsCounted:
    def test_file_download_with_a_limit_of_one(
        self, owner_client, draft_transfer, uploaded_file, fake_storage, queued
    ):
        _active(draft_transfer, max_downloads=1)
        assert owner_client.get(_download(draft_transfer, uploaded_file)).status_code == 302
        assert DownloadEvent.objects.count() == 0
        assert queued == []
        draft_transfer.refresh_from_db()
        assert draft_transfer.status == TransferStatus.ACTIVE
        assert draft_transfer.download_count == 0
        # A recipient still has their one download.
        assert Client().get(_download(draft_transfer, uploaded_file)).status_code == 302
        assert DownloadEvent.objects.count() == 1

    def test_zip_download(
        self,
        owner_client,
        draft_transfer,
        uploaded_file,
        fake_storage,
        django_capture_on_commit_callbacks,
    ):
        _active(draft_transfer, max_downloads=1)
        with django_capture_on_commit_callbacks(execute=True):
            owner_client.get(reverse('t:zip-status', args=[draft_transfer.slug]))
        response = owner_client.get(reverse('t:download-zip', args=[draft_transfer.slug]))
        assert response.status_code == 302
        assert DownloadEvent.objects.count() == 0
        draft_transfer.refresh_from_db()
        assert draft_transfer.status == TransferStatus.ACTIVE

    def test_view_full(self, owner_client, draft_transfer, fake_storage, queued):
        file = _add(draft_transfer, fake_storage, 'photo.png', _png())
        _active(draft_transfer, max_downloads=1)
        response = owner_client.get(_full(draft_transfer, file))
        assert response.status_code == 200
        assert DownloadEvent.objects.count() == 0
        assert queued == []
        draft_transfer.refresh_from_db()
        assert draft_transfer.status == TransferStatus.ACTIVE
        # Nothing was remembered as counted in the session.
        assert not downloads.is_counted(owner_client.session, draft_transfer.id, file.id)


class TestUnavailableForTheOwner:
    def test_the_reason_is_shown_and_the_status_stays_404(
        self, owner_client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer, status=TransferStatus.DISABLED)
        response = owner_client.get(_page(draft_transfer))
        content = response.content.decode()
        assert response.status_code == 404
        assert BANNER in content
        assert 'This transfer is disabled' in content
        assert reverse('file_transfer:dashboard') in content

    def test_downloads_are_still_refused(self, owner_client, draft_transfer, uploaded_file):
        _active(draft_transfer, status=TransferStatus.DISABLED)
        assert owner_client.get(_download(draft_transfer, uploaded_file)).status_code == 404

    def test_a_recipients_page_is_unchanged(self, client, draft_transfer):
        _active(draft_transfer, status=TransferStatus.DISABLED)
        response = client.get(_page(draft_transfer))
        content = response.content.decode()
        assert response.status_code == 404
        assert BANNER not in content
        assert 'disabled' not in content
        # Byte for byte what any other visitor gets (a signed-in non-owner has a different header).
        assert Client().get(_page(draft_transfer)).content == response.content
        other = Client()
        other.force_login(UserFactory())
        other_content = other.get(_page(draft_transfer)).content.decode()
        assert BANNER not in other_content
        assert 'disabled' not in other_content


class TestFileRequestsUnchanged:
    def test_an_owners_download_of_a_request_is_still_logged(
        self, owner_client, make_request, user_uploader, upload_to_request, fake_storage
    ):
        transfer = make_request()
        file = upload_to_request(transfer, user_uploader)
        response = owner_client.get(_download(transfer, file))
        assert response.status_code == 302
        assert DownloadEvent.objects.filter(transfer=transfer).count() == 1
        assert BANNER not in owner_client.get(_page(transfer)).content.decode()


class TestLinksToThePage:
    def test_dashboard_row_has_view_page_while_not_ended(
        self, owner_client, draft_transfer, uploaded_file
    ):
        _active(draft_transfer)
        content = owner_client.get(reverse('file_transfer:dashboard')).content.decode()
        assert 'data-view-page' in content
        assert f'href="{_page(draft_transfer)}"' in content
        assert 'rel="noopener"' in content

    def test_dashboard_row_has_none_once_ended(self, owner_client, draft_transfer, uploaded_file):
        _active(draft_transfer, status=TransferStatus.EXPIRED, ended_at=timezone.now())
        url = reverse('file_transfer:dashboard') + '?filter=ended'
        assert 'data-view-page' not in owner_client.get(url).content.decode()

    def test_sent_page_links_to_it(self, owner_client, draft_transfer, uploaded_file):
        _active(draft_transfer)
        response = owner_client.get(reverse('file_transfer:sent', args=[draft_transfer.id]))
        assert 'id="view-page-link"' in response.content.decode()
        assert _page(draft_transfer) in response.content.decode()

    def test_request_row_has_view_page(self, owner_client, make_request):
        transfer = make_request()
        url = reverse('file_transfer:dashboard') + '?kind=request'
        content = owner_client.get(url).content.decode()
        assert 'data-view-page' in content
        assert _page(transfer) in content
