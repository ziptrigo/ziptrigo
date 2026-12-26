"""File transfer's part of "Download your data" (issue #416): metadata only (transfers, requests,
the download log), built through the real engine against the fake bucket. Nothing here may carry an
IP address, a hash, a storage key or what staff wrote."""

from datetime import timedelta

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core import account_export as registry
from apps.core.tests.account_export.app_support import (  # noqa: F401
    all_text,
    assert_matches_schemas,
    bucket,
    build_export,
    built,
    export_bucket,
)

from ..models import (
    AbuseReport,
    AlbumPhoto,
    BlockedSender,
    DownloadEvent,
    RequestInvite,
    Transfer,
    TransferFile,
    TransferKind,
    TransferRecipient,
    TransferStatus,
)
from .support import new_user

pytestmark = [pytest.mark.django_db]

DOWNLOAD_KEYS = {'transfer_id', 'file_id', 'file_name', 'kind', 'photo_count', 'created_at'}


def make_transfer(owner, **fields) -> Transfer:
    fields.setdefault('status', TransferStatus.ACTIVE)
    fields.setdefault('completed_at', timezone.now())
    return Transfer.objects.create(owner=owner, **fields)


def add_file(transfer, name='report.pdf', size=1024, **fields) -> TransferFile:
    fields.setdefault('uploaded', True)
    fields.setdefault('uploaded_at', timezone.now())
    return TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=size,
        storage_key=f'transfers/{transfer.pk}/SECRET-KEY-{name}',
        checksum='SECRET-CHECKSUM',
        upload_id='SECRET-UPLOAD',
        **fields,
    )


@pytest.fixture
def stocked(user):
    """A sent transfer (password, limit, recipients, a download log with IPs), an ended one, a
    taken-down one, a request with uploads, and the things that must stay out."""
    sent = make_transfer(
        user,
        title='Q3 report',
        message='**Here** you go',
        expires_at=timezone.now() + timedelta(days=5),
        max_downloads=5,
        password_hash=make_password('SECRET-PASSWORD'),
        size_bytes=3000,
        credits_charged=4,
        manage_token='SECRET-MANAGE-TOKEN',
        sender_ip='198.51.100.9',
        anon_cookie_id='SECRET-COOKIE',
    )
    first = add_file(sent, 'report.pdf', 1024)
    add_file(sent, 'data.csv', 2000)
    add_file(sent, 'half.bin', 5, uploaded=False)  # an upload in flight
    AlbumPhoto.objects.create(file=first, info={'camera': 'Pixel'}, has_location=True)
    TransferRecipient.objects.create(
        transfer=sent, email='ann@example.com', last_sent_at=timezone.now()
    )
    DownloadEvent.objects.create(transfer=sent, file=first, ip='203.0.113.77')
    DownloadEvent.objects.create(transfer=sent, file=None, ip='203.0.113.78')
    ended = make_transfer(
        user,
        status=TransferStatus.DELETED,
        deleted_at=timezone.now(),
        ended_at=timezone.now(),
    )
    add_file(ended, 'old.txt', 10)
    removed = make_transfer(
        user,
        status=TransferStatus.TAKEN_DOWN,
        taken_down_at=timezone.now(),
        takedown_reason='It broke the rules',
        takedown_internal_note='STAFF ONLY NOTE',
        held_for_review_at=timezone.now(),
    )
    add_file(removed, 'bad.exe', 7)
    AbuseReport.objects.create(
        transfer=removed,
        reason='malware',
        details='REPORTER SECRET',
        reporter_email='reporter@example.com',
        reporter_ip='203.0.113.9',
    )
    BlockedSender.objects.create(kind='email', value='STAFF-BLOCKED@example.com')
    Transfer.objects.create(owner=user, status=TransferStatus.DRAFT)  # never listed
    Transfer.objects.create(owner=user, status=TransferStatus.PENDING_CONFIRMATION)
    request = make_transfer(
        user,
        kind=TransferKind.REQUEST,
        title='Wedding photos',
        message='Send them please',
        upload_audience='selected',
        max_files=10,
        max_total_size_bytes=10**9,
        size_bytes=500,
    )
    jane = new_user(name='Jane Doe', email='jane@example.com', email_confirmed=True)
    add_file(
        request,
        'cake.jpg',
        300,
        uploader_user=jane,
        uploader_name='Jane Doe',
        uploader_email='jane@example.com',
        uploader_token_hash='b' * 64,
        uploader_ip='203.0.113.50',
    )
    add_file(
        request,
        'hall.jpg',
        200,
        uploader_name='Someone typed',
        uploader_token_hash='c' * 64,
        uploader_ip='203.0.113.51',
    )
    add_file(request, 'pending.jpg', 9, uploaded=False, uploader_ip='203.0.113.52')
    RequestInvite.objects.create(transfer=request, email='jane@example.com')
    DownloadEvent.objects.create(transfer=request, file=None, ip='203.0.113.60')
    done = make_transfer(
        user,
        kind=TransferKind.REQUEST,
        done_at=timezone.now(),
        done_by_user=jane,
        done_by_name='ignored',
    )
    return {'sent': sent, 'ended': ended, 'removed': removed, 'request': request, 'done': done}


class TestTransfers:
    def test_a_transfer_holds_what_the_dashboard_shows(self, user, bucket, stocked):
        zipped = built(user, bucket, 'file_transfer')
        rows = {row['id']: row for row in zipped.json('file_transfer/transfers.json')}
        assert set(rows) == {
            str(stocked[name].pk) for name in ('sent', 'ended', 'removed')
        }  # no draft, no request
        row = rows[str(stocked['sent'].pk)]
        assert row['title'] == 'Q3 report' and row['display_name'] == 'Q3 report'
        assert row['message'] == '**Here** you go'
        assert row['status'] == 'active' and row['has_password'] is True
        assert row['max_downloads'] == 5 and row['download_count'] == 2
        assert row['downloads_remaining'] == 3
        assert (row['size_bytes'], row['credits_charged']) == (3000, 4)
        assert row['notify_on_download'] is True
        assert row['download_url'].endswith(f'/t/{stocked["sent"].slug}/')
        assert row['slug'] == stocked['sent'].slug
        assert [f['name'] for f in row['files']] == [
            'report.pdf',
            'data.csv',
        ]  # not the one in flight
        (recipient,) = row['recipients']
        assert recipient['email'] == 'ann@example.com' and recipient['last_sent_at']
        assert row['deleted_at'] is None and row['taken_down'] is False

    def test_an_abandoned_draft_is_not_a_transfer_you_sent(self, user, bucket, stocked):
        # What `cleanup_drafts` leaves: a draft moved to `deleted` that was never sent.
        abandoned = Transfer.objects.create(
            owner=user, status=TransferStatus.DELETED, deleted_at=timezone.now()
        )
        assert abandoned.completed_at is None
        add_file(abandoned, 'never-sent.txt', 3)
        zipped = built(user, bucket, 'file_transfer')
        ids = {row['id'] for row in zipped.json('file_transfer/transfers.json')}
        assert str(abandoned.pk) not in ids and str(stocked['ended'].pk) in ids
        assert 'never-sent.txt' not in all_text(zipped, 'file_transfer')

    def test_an_unnamed_transfer_is_called_by_its_first_file(self, user, bucket, stocked):
        rows = {
            r['id']: r
            for r in built(user, bucket, 'file_transfer').json('file_transfer/transfers.json')
        }
        assert rows[str(stocked['ended'].pk)]['display_name'] == 'old.txt'

    def test_ended_and_deleted_ones_are_flagged_and_a_takedown_has_its_reason(
        self, user, bucket, stocked
    ):
        rows = {
            r['id']: r
            for r in built(user, bucket, 'file_transfer').json('file_transfer/transfers.json')
        }
        ended = rows[str(stocked['ended'].pk)]
        assert ended['status'] == 'deleted' and ended['deleted_at'] and ended['ended_at']
        removed = rows[str(stocked['removed'].pk)]
        assert removed['taken_down'] is True and removed['takedown_reason'] == 'It broke the rules'
        assert removed['held_for_review'] is True and removed['status'] == 'taken_down'

    def test_a_request_holds_its_settings_files_and_uploaders(self, user, bucket, stocked):
        rows = {
            r['id']: r
            for r in built(user, bucket, 'file_transfer').json('file_transfer/requests.json')
        }
        assert set(rows) == {str(stocked['request'].pk), str(stocked['done'].pk)}
        row = rows[str(stocked['request'].pk)]
        assert row['title'] == 'Wedding photos' and row['upload_audience'] == 'selected'
        assert (row['max_files'], row['max_total_size_bytes']) == (10, 10**9)
        assert row['effective_max_files'] == 10 and row['is_open'] is True
        assert row['file_count'] == 2 and row['uploader_count'] == 2
        files = {f['name']: f for f in row['files']}
        assert set(files) == {'cake.jpg', 'hall.jpg'}  # not the pending one
        assert files['cake.jpg']['uploader_name'] == 'Jane Doe'
        assert files['cake.jpg']['uploader_email'] == 'jane@example.com'
        assert files['hall.jpg']['uploader_name'] == 'Someone typed'
        assert files['hall.jpg']['uploader_email'] == ''
        (invite,) = row['invites']
        assert invite['email'] == 'jane@example.com'
        assert row['url'].endswith(f'/t/{stocked["request"].slug}/') and row['download_count'] == 1
        assert row['display_name'] == 'Wedding photos' and row['done_by'] == ''

    def test_a_done_request_says_who_marked_it_done_and_untitled_ones_are_named(
        self, user, bucket, stocked
    ):
        rows = {
            r['id']: r
            for r in built(user, bucket, 'file_transfer').json('file_transfer/requests.json')
        }
        done = rows[str(stocked['done'].pk)]
        assert done['is_open'] is False and done['done_at'] and done['done_by'] == 'Jane Doe'
        assert done['display_name'] == 'Untitled request'
        assert done['effective_max_files'] > 0  # the site's maximum

    def test_the_download_log_has_no_ip_addresses(self, user, bucket, stocked):
        rows = built(user, bucket, 'file_transfer').json('file_transfer/downloads.json')
        assert len(rows) == 3
        by_transfer = {}
        for row in rows:
            by_transfer.setdefault(row['transfer_id'], []).append(row)
            assert set(row) == DOWNLOAD_KEYS
        sent = by_transfer[str(stocked['sent'].pk)]
        assert sorted(r['kind'] for r in sent) == ['file', 'zip_or_removed_file']
        file_row = next(r for r in sent if r['kind'] == 'file')
        assert file_row['file_name'] == 'report.pdf' and file_row['file_id']
        assert next(r for r in sent if r['kind'] != 'file')['file_name'] is None
        assert 'is_zip' not in file_row

    def test_a_download_of_a_file_removed_since_keeps_its_name(self, user, bucket, stocked):
        DownloadEvent.objects.create(transfer=stocked['request'], file_name='gone.jpg')
        rows = built(user, bucket, 'file_transfer').json('file_transfer/downloads.json')
        (removed,) = [r for r in rows if r['file_name'] == 'gone.jpg']
        assert (removed['kind'], removed['file_id']) == ('file', None)

    def test_an_old_download_of_a_file_removed_since_is_not_called_the_zip(
        self, user, bucket, stocked
    ):
        gone = add_file(stocked['request'], 'gone.jpg')
        DownloadEvent.objects.create(transfer=stocked['request'], file=gone, ip='203.0.113.77')
        gone.delete()  # DownloadEvent.file is SET_NULL
        rows = built(user, bucket, 'file_transfer').json('file_transfer/downloads.json')
        mine = [r for r in rows if r['transfer_id'] == str(stocked['request'].pk)]
        assert len(mine) == 2
        removed = next(r for r in mine if r['file_id'] is None)
        assert removed['kind'] == 'zip_or_removed_file' and removed['file_name'] is None
        assert all(set(row) == DOWNLOAD_KEYS for row in rows)
        schema = next(
            r.schema
            for e in registry.get_exporters()
            if e.label == 'file_transfer'
            for r in e.record_types
            if r.name == 'downloads'
        )
        description = schema['properties']['kind']['description']
        assert 'in entries from before December 2026, a file removed afterwards' in description

    def test_nothing_secret_or_staff_is_in_the_export(self, user, bucket, stocked):
        zipped = built(user, bucket, 'file_transfer', json=True, xlsx=True)
        text = all_text(zipped, 'file_transfer')
        for secret in (
            'SECRET',
            'STAFF',
            'REPORTER',
            'reporter@example.com',
            '203.0.113',
            '198.51.100',
            '"ip"',
            'uploader_ip',
            'password_hash',
            'pbkdf2',
            'storage_key',
            'checksum',
            'manage_token',
            'upload_id',
            'draft_token',
            'cookie',
            'uploader_token',
            'internal_note',
            'transfers/',
        ):
            assert secret not in text, secret
        assert AbuseReport.objects.count() == 1 and BlockedSender.objects.count() == 1
        readme = zipped.text('README.txt')
        assert 'the files themselves' in readme and 'IP addresses' in readme

    def test_there_are_no_files_to_download(self):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'file_transfer']
        assert exporter.has_files is False and exporter.extra_files is None

    def test_no_stored_file_is_in_the_zip_even_with_files_ticked(self, user, bucket, stocked):
        zipped = built(user, bucket, 'file_transfer', files=True)
        assert not [n for n in zipped.paths() if '/files/' in n]
        stored = [f for f in zipped.manifest['files'] if f['kind'] in ('current', 'original')]
        assert stored == []

    def test_other_users_data_is_not_in_it(self, user, bucket, stocked):
        other = new_user(email='other@example.com', email_confirmed=True)
        theirs = make_transfer(other, title='THEIR TRANSFER', message='THEIR MESSAGE')
        add_file(theirs, 'THEIR FILE.pdf')
        TransferRecipient.objects.create(transfer=theirs, email='their@example.com')
        DownloadEvent.objects.create(transfer=theirs, file=None)
        theirs_request = make_transfer(other, kind=TransferKind.REQUEST, title='THEIR REQUEST')
        add_file(theirs_request, 'x.jpg', uploader_name='THEIR UPLOADER')
        zipped = built(user, bucket, 'file_transfer')
        assert 'THEIR' not in all_text(zipped, 'file_transfer')
        assert 'their@example.com' not in all_text(zipped, 'file_transfer')
        assert len(zipped.json('file_transfer/downloads.json')) == 3

    def test_a_user_who_never_used_it_gets_empty_files(self, user, bucket):
        zipped = built(user, bucket, 'file_transfer')
        for name in ('transfers', 'requests', 'downloads'):
            assert zipped.json(f'file_transfer/{name}.json') == []
        assert not Transfer.objects.filter(owner=user).exists()

    def test_every_file_matches_its_schema(self, user, bucket, stocked):
        zipped = built(user, bucket, 'file_transfer', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'file_transfer') == 3
        assert 'file_transfer/file_transfer.xlsx' in zipped.names

    def test_the_export_finishes_ready(self, user, bucket, stocked):
        export, _zipped = build_export(user, bucket, 'file_transfer')
        assert export.status == 'ready'


class TestQueries:
    def test_the_number_of_queries_does_not_grow_with_the_data(self, user, stocked):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'file_transfer']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())

        def count() -> int:
            total = 0
            for record_type in exporter.record_types:
                with CaptureQueriesContext(connection) as captured:
                    list(record_type.records(context))
                total += len(captured)
            return total

        count()  # the singleton settings row is made on the first read
        few = count()
        for number in range(15):
            transfer = make_transfer(user, title=f'T{number}', is_album=True)
            AlbumPhoto.objects.create(file=add_file(transfer, f'f{number}.jpg'))
            TransferRecipient.objects.create(transfer=transfer, email=f'r{number}@example.com')
            DownloadEvent.objects.create(transfer=transfer, file=None)
            request = make_transfer(user, kind=TransferKind.REQUEST, title=f'R{number}')
            add_file(request, f'u{number}.bin', uploader_name='U')
            RequestInvite.objects.create(transfer=request, email=f'i{number}@example.com')
        assert count() == few
