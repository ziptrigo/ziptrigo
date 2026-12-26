"""Downloading from a photo album (issue #491): what is in the zips, what counts, how many zips are
kept, and that a low-res-only album never gives up an original."""

import io
import json
import zipfile
from datetime import timedelta
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.tasks import TaskResultStatus
from django.urls import reverse
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from .. import download_urls, jobs
from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    AlbumZip,
    DownloadEvent,
    Transfer,
    TransferFile,
    TransferStatus,
    ZipStatus,
)
from ..services import album, album_zip, lifecycle
from ..services.password import hash_password

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def _file(transfer, storage, name, *, photo=True, status=AlbumPhotoStatus.READY):
    file = TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=100,
        part_size_bytes=100,
        uploaded=True,
        photo_type='image/jpeg' if photo else '',
        preview_type='image/jpeg' if photo else 'text/plain',
        storage_key=f'transfers/{transfer.pk}/{uuid4()}',
    )
    storage.objects[file.storage_key] = f'original {name}'.encode()
    if photo:
        position = AlbumPhoto.objects.filter(file__transfer=transfer).count()
        AlbumPhoto.objects.create(
            file=file, position=position, status=status, low_bytes=10, thumb_bytes=1
        )
        if status == AlbumPhotoStatus.READY:
            storage.objects[album.low_key(transfer.pk, file.pk)] = f'low {name}'.encode()
    return file


@pytest.fixture
def sent(draft_transfer, fake_storage) -> Transfer:
    """A sent album: b.jpg and a.HEIC, one photo with no copies and a text file."""
    _file(draft_transfer, fake_storage, 'b.jpg')
    _file(draft_transfer, fake_storage, 'a.HEIC')
    _file(draft_transfer, fake_storage, 'broken.jpg', status=AlbumPhotoStatus.UNAVAILABLE)
    _file(draft_transfer, fake_storage, 'notes.txt', photo=False)
    Transfer.objects.filter(pk=draft_transfer.pk).update(
        is_album=True,
        album_sort='manual',
        status=TransferStatus.ACTIVE,
        completed_at=timezone.now(),
        title='Algarve 2026',
        size_bytes=400,
    )
    draft_transfer.refresh_from_db()
    return draft_transfer


@pytest.fixture
def database_queue(settings):
    """Tasks become rows of the real queue, run by nothing."""
    settings.TASKS = {
        'default': settings.TASKS['default'] | {'BACKEND': 'django_tasks_db.DatabaseBackend'}
    }


@pytest.fixture
def run_queue(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _low_only(transfer):
    Transfer.objects.filter(pk=transfer.pk).update(album_quality='low')
    transfer.refresh_from_db()


def _id(transfer, name) -> str:
    return str(transfer.files.get(name=name).pk)


def _ask(client, transfer, quality, *names, ids=None):
    file_ids = ids if ids is not None else [_id(transfer, name) for name in names] or None
    return client.post(
        reverse('t:album-zip-request', args=[transfer.slug]),
        json.dumps({'quality': quality, 'file_ids': file_ids}),
        content_type='application/json',
    )


def _entries(storage, key) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(storage.objects[key])) as zf:
        assert all(info.compress_type == zipfile.ZIP_STORED for info in zf.infolist())
        return {info.filename: zf.read(info) for info in zf.infolist()}


def _made(client, transfer, run_queue, quality, *names) -> AlbumZip:
    before = set(AlbumZip.objects.values_list('pk', flat=True))
    with run_queue():
        assert _ask(client, transfer, quality, *names).status_code == 200
    return AlbumZip.objects.exclude(pk__in=before).get()


def _take(client, found):
    return client.get(reverse('t:album-zip-download', args=[found.transfer.slug, found.pk]))


class TestZips:
    def test_a_selection_in_high_res(self, client, sent, fake_storage, run_queue):
        with run_queue():
            asked = _ask(client, sent, 'high', 'broken.jpg', 'b.jpg').json()
        assert (asked['status'], asked['photos'], asked['left_out']) == ('building', 2, 0)
        done = client.get(asked['check']).json()
        assert done['status'] == 'ready' and done['size']
        found = AlbumZip.objects.get()
        assert _entries(fake_storage, found.key) == {
            'b.jpg': b'original b.jpg',
            'broken.jpg': b'original broken.jpg',
        }
        assert 'algarve-2026-high-res.zip' in client.get(done['download'])['Location']

    def test_low_res_leaves_out_what_has_no_copy(self, client, sent, fake_storage, run_queue):
        with run_queue():
            asked = _ask(client, sent, 'low', 'b.jpg', 'a.HEIC', 'broken.jpg').json()
        assert (asked['photos'], asked['left_out']) == (2, 1)
        assert _entries(fake_storage, AlbumZip.objects.get().key) == {
            'b.webp': b'low b.jpg',
            'a.webp': b'low a.HEIC',
        }

    def test_photos_still_being_prepared_are_counted_apart(
        self, client, sent, fake_storage, run_queue
    ):
        waiting = _file(sent, fake_storage, 'wait.jpg', status=AlbumPhotoStatus.PENDING)
        with run_queue():
            asked = _ask(client, sent, 'low', 'b.jpg', 'broken.jpg', 'wait.jpg').json()
        assert (asked['photos'], asked['left_out'], asked['preparing']) == (1, 1, 1)
        alone = _ask(client, sent, 'low', ids=[str(waiting.pk)])
        assert alone.json()['error'] == album_zip.PREPARING_MESSAGE

    def test_everything_keeps_the_other_files_apart(self, client, sent, fake_storage, run_queue):
        with run_queue():
            asked = _ask(client, sent, 'high').json()
        assert client.get(asked['check']).json()['status'] == 'ready'
        assert asked['photos'] is None
        sent.refresh_from_db()
        assert set(_entries(fake_storage, sent.zip_key)) == {
            'a.HEIC',
            'b.jpg',
            'broken.jpg',
            'Other files/notes.txt',
        }
        assert 'algarve-2026-high-res.zip' in client.get(asked['download'])['Location']
        assert not AlbumZip.objects.exists()

    def test_repeated_names_are_numbered(self, client, sent, fake_storage, run_queue):
        twin = _file(sent, fake_storage, 'b.png')
        with run_queue():
            _ask(client, sent, 'low', ids=[_id(sent, 'b.jpg'), str(twin.pk)])
        names = set(_entries(fake_storage, AlbumZip.objects.get().key))
        assert names == {'b.webp', 'b (1).webp'}

    def test_the_same_photos_are_one_zip(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        with run_queue():
            again = _ask(client, sent, 'low', 'a.HEIC', 'b.jpg').json()
        assert again['status'] == 'ready'
        assert AlbumZip.objects.get().key == found.key

    @pytest.mark.parametrize(
        'body',
        [
            {},
            {'quality': 'huge', 'file_ids': []},
            {'quality': 'low'},
            {'quality': 'low', 'file_ids': []},
            {'quality': 'low', 'file_ids': 'all'},
            {'quality': 'high', 'file_ids': [str(uuid4())]},
            {'quality': 'high', 'file_ids': [1, None]},
        ],
    )
    def test_refuses_nonsense(self, client, sent, body):
        url = reverse('t:album-zip-request', args=[sent.slug])
        response = client.post(url, json.dumps(body), content_type='application/json')
        assert response.status_code == 422 and response.json()['error']
        assert not AlbumZip.objects.exists()

    def test_refuses_files_that_arent_photos_of_this_album(self, client, sent):
        assert _ask(client, sent, 'high', 'b.jpg', 'notes.txt').status_code == 422
        assert _ask(client, sent, 'low', 'broken.jpg').status_code == 422

    def test_a_zip_of_another_album_is_not_given(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        other = Transfer.objects.create(
            owner=sent.owner, slug='another', is_album=True, status=TransferStatus.ACTIVE
        )
        state = client.get(reverse('t:album-zip', args=[other.slug, found.pk]))
        assert state.status_code == 404
        taken = client.get(reverse('t:album-zip-download', args=[other.slug, found.pk]))
        assert taken['Location'] == reverse('t:download', args=[other.slug])


class TestBuilding:
    def test_a_failure_can_be_tried_again(self, client, sent, fake_storage, run_queue):
        gone = sent.files.get(name='b.jpg').storage_key
        content = fake_storage.objects.pop(gone)
        with run_queue():
            check = _ask(client, sent, 'high', 'b.jpg', 'a.HEIC').json()['check']
        assert client.get(check).json()['status'] == 'failed'
        assert not fake_storage.active_uploads
        fake_storage.objects[gone] = content
        with run_queue():
            _ask(client, sent, 'high', 'b.jpg', 'a.HEIC')
        assert client.get(check).json()['status'] == 'ready'

    def test_a_replaced_build_does_nothing(self, client, sent, fake_storage, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        AlbumZip.objects.update(status=ZipStatus.BUILDING)
        album_zip.build_album_zip.call(str(found.pk), 'transfers/x/album-zips/old.zip')
        assert AlbumZip.objects.get().status == ZipStatus.BUILDING
        assert 'transfers/x/album-zips/old.zip' not in fake_storage.objects

    def test_a_stuck_build_is_taken_over_under_another_key(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        long_ago = timezone.now() - timedelta(hours=1)
        AlbumZip.objects.update(status=ZipStatus.BUILDING, build_started_at=long_ago)
        with run_queue():
            _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        now = AlbumZip.objects.get()
        assert (now.status, now.key != found.key) == (ZipStatus.READY, True)

    def test_one_still_in_the_queue_keeps_its_turn(self, client, sent, run_queue, database_queue):
        long_ago = timezone.now() - timedelta(hours=2)
        with run_queue():
            _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        AlbumZip.objects.update(build_started_at=long_ago, last_used_at=long_ago)
        key = AlbumZip.objects.get().key
        assert not AlbumZip.objects.filter(album_zip._removable(timezone.now())).exists()
        with run_queue():
            _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        assert AlbumZip.objects.get().key == key
        task = DBTaskResult.objects.get()
        assert task.priority < 0  # Emails wait in the same queue.
        # Its worker died: now it is taken over.
        DBTaskResult.objects.update(status=TaskResultStatus.RUNNING)
        with run_queue():
            _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        assert AlbumZip.objects.get().key != key

    def test_the_lease_starts_with_the_build(self, client, sent, run_queue, monkeypatch):
        started = []
        write = album_zip.write_zip

        def look(*args):
            started.append(AlbumZip.objects.get().build_started_at)
            return write(*args)

        monkeypatch.setattr(album_zip, 'write_zip', look)
        asked_at = timezone.now()
        found = AlbumZip.objects.create(
            transfer=sent,
            quality='low',
            selection_hash='x',
            file_ids=[_id(sent, 'b.jpg')],
            status=ZipStatus.BUILDING,
            key='transfers/x/album-zips/a.zip',
            build_started_at=asked_at - timedelta(minutes=29),
            last_used_at=asked_at,
        )
        album_zip.build_album_zip.call(str(found.pk), found.key)
        assert started[0] >= asked_at

    def test_an_album_that_ends_meanwhile_leaves_nothing(
        self, client, sent, fake_storage, run_queue, monkeypatch
    ):
        write = album_zip.write_zip

        def write_then_end(*args):
            size = write(*args)
            lifecycle.end_transfer(sent, TransferStatus.DELETED)
            fake_storage.objects[args[1]] = b'written after the sweep'
            return size

        monkeypatch.setattr(album_zip, 'write_zip', write_then_end)
        with run_queue():
            _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        assert not AlbumZip.objects.exists()
        assert not fake_storage.objects


class TestHowManyAreKept:
    def _fill(self, sent, *, used):
        for number in range(album_zip.MAX_ZIPS):
            AlbumZip.objects.create(
                transfer=sent,
                quality='low',
                selection_hash=str(number),
                file_ids=[],
                status=ZipStatus.READY,
                key=f'old-{number}',
                last_used_at=used - timedelta(minutes=number),
            )

    def test_the_one_unused_for_longest_makes_room(self, client, sent, fake_storage, run_queue):
        self._fill(sent, used=timezone.now() - timedelta(hours=1))
        fake_storage.objects['old-9'] = b'zip'
        _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        assert AlbumZip.objects.count() == album_zip.MAX_ZIPS
        assert not AlbumZip.objects.filter(key='old-9').exists()
        assert 'old-9' not in fake_storage.objects

    def test_one_in_use_is_never_removed(self, client, sent):
        self._fill(sent, used=timezone.now())
        response = _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        assert response.json()['error'] == album_zip.TOO_MANY_MESSAGE
        assert AlbumZip.objects.count() == album_zip.MAX_ZIPS

    def test_a_failed_one_holds_no_place(self, client, sent, run_queue):
        self._fill(sent, used=timezone.now())
        AlbumZip.objects.filter(key='old-3').update(status=ZipStatus.FAILED)
        _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        assert not AlbumZip.objects.filter(key='old-3').exists()

    def test_a_download_that_starts_meanwhile_saves_its_zip(self, client, sent, monkeypatch):
        self._fill(sent, used=timezone.now() - timedelta(hours=1))
        delete = QuerySet.delete

        def download_first(queryset):
            if queryset.model is AlbumZip:
                AlbumZip.objects.filter(key='old-9').update(last_used_at=timezone.now())
            return delete(queryset)

        monkeypatch.setattr(QuerySet, 'delete', download_first)
        response = _ask(client, sent, 'low', 'b.jpg', 'a.HEIC')
        assert response.json()['error'] == album_zip.TOO_MANY_MESSAGE
        assert AlbumZip.objects.filter(key='old-9').exists()

    def test_the_job_removes_what_a_day_went_by(self, client, sent, fake_storage, run_queue):
        old = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        AlbumZip.objects.update(last_used_at=timezone.now() - timedelta(hours=25))
        kept = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
        jobs.purge_album_zips()
        assert [z.pk for z in AlbumZip.objects.all()] == [kept.pk]
        assert old.key not in fake_storage.objects and kept.key in fake_storage.objects

    def test_downloading_keeps_it(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        AlbumZip.objects.update(last_used_at=timezone.now() - timedelta(hours=25))
        assert _take(client, found).status_code == 302
        jobs.purge_album_zips()
        assert AlbumZip.objects.exists()

    def test_ending_the_album_forgets_them(self, client, sent, fake_storage, run_queue):
        _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        lifecycle.end_transfer(sent, TransferStatus.DELETED)
        assert not AlbumZip.objects.exists()
        assert not fake_storage.objects


class TestCounting:
    def test_low_res_never_counts(self, client, sent, run_queue):
        Transfer.objects.filter(pk=sent.pk).update(max_downloads=1)
        photo = reverse('t:album-low-download', args=[sent.slug, _id(sent, 'a.HEIC')])
        assert 'a.webp' in client.get(photo)['Location']
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        assert found.key in _take(client, found)['Location']
        assert not DownloadEvent.objects.exists()

    def test_a_high_res_zip_counts_once_when_taken(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
        assert not DownloadEvent.objects.exists()
        with run_queue():
            _take(client, found)
        event = DownloadEvent.objects.get()
        assert (event.photo_count, event.file) == (2, None)
        client.force_login(sent.owner)
        assert '2 photos (zip)' in client.get(reverse('file_transfer:dashboard')).content.decode()

    def test_the_last_download_ends_the_album_and_still_works(
        self, client, sent, fake_storage, run_queue
    ):
        Transfer.objects.filter(pk=sent.pk).update(max_downloads=1)
        found = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
        assert found.key in _take(client, found)['Location']
        sent.refresh_from_db()
        assert sent.status == TransferStatus.EXPIRED
        assert found.key in fake_storage.objects
        assert client.get(reverse('t:album', args=[sent.slug])).status_code == 404
        assert _take(client, found).status_code == 404

    def test_the_sender_never_counts(self, client, sent, run_queue):
        client.force_login(sent.owner)
        found = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
        assert _take(client, found).status_code == 302
        client.get(reverse('t:download-file', args=[sent.slug, _id(sent, 'b.jpg')]))
        assert not DownloadEvent.objects.exists()

    def test_a_zip_gone_since_goes_back_to_the_page(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
        AlbumZip.objects.all().delete()
        assert _take(client, found)['Location'] == reverse('t:download', args=[sent.slug])

    @pytest.mark.parametrize(('count', 'says'), [(1, '1 photo was'), (3, '3 photos were')])
    def test_the_email_says_how_many(self, sent, monkeypatch, count, says):
        from ..services import emails

        mails = []
        monkeypatch.setattr(emails, 'send_email', lambda **mail: mails.append(mail))
        Transfer.objects.filter(pk=sent.pk).update(notify_on_download=True)
        emails.send_download_notification.call(str(sent.pk), None, count)
        assert mails[0]['subject'] == f'{says} downloaded'


class TestAccess:
    def test_the_password_comes_first(self, client, sent, run_queue):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        Transfer.objects.filter(pk=sent.pk).update(password_hash=hash_password('sesame'))
        assert _ask(client, sent, 'low', 'b.jpg').status_code == 403
        for url in (
            reverse('t:album-zip', args=[sent.slug, found.pk]),
            reverse('t:album-zip-all', args=[sent.slug]),
        ):
            assert client.get(url).status_code == 403
        # Addresses a browser goes to lead back to the album, which asks for it.
        for url in self._downloads(sent, found):
            assert client.get(url)['Location'] == reverse('t:download', args=[sent.slug])

    def _downloads(self, sent, found):
        return (
            reverse('t:album-zip-download', args=[sent.slug, found.pk]),
            reverse('t:album-low-download', args=[sent.slug, _id(sent, 'b.jpg')]),
        )

    def test_a_refused_download_is_a_page(self, client, sent, run_queue, settings, ratelimit_clock):
        found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_DOWNLOAD_IP': (0, 60)}
        for url in self._downloads(sent, found):
            limited = client.get(url)
            assert (limited.status_code, limited['Content-Type'][:9]) == (429, 'text/html')
        settings.RATELIMIT_ENABLE = False
        Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.DISABLED)
        for url in self._downloads(sent, found):
            gone = client.get(url)
            assert gone.status_code == 404 and b'<html' in gone.content

    def test_a_file_the_page_doesnt_show_has_no_download_of_its_own(self, client, sent):
        url = reverse('t:download-file', args=[sent.slug, _id(sent, 'notes.txt')])
        assert client.get(url).status_code == 404

    def test_an_ordinary_transfer_has_none_of_this(self, client, sent):
        Transfer.objects.filter(pk=sent.pk).update(is_album=False)
        assert _ask(client, sent, 'low', 'b.jpg').status_code == 404
        url = reverse('t:download-file', args=[sent.slug, _id(sent, 'notes.txt')])
        assert client.get(url).status_code == 302

    def test_rate_limit(self, client, sent, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_ALBUM_ZIP_IP': (1, 60)}
        assert _ask(client, sent, 'low', 'b.jpg', 'a.HEIC').status_code == 200
        limited = _ask(client, sent, 'low', 'b.jpg')
        assert (limited.status_code, 'error' in limited.json()) == (429, True)


@pytest.mark.parametrize('owner', [False, True])
def test_no_route_gives_an_original_of_a_low_res_only_album(
    client, sent, fake_storage, run_queue, owner
):
    """Every address under `/t/` is asked for, its sender included, with zips made before."""
    high = _made(client, sent, run_queue, 'high', 'b.jpg', 'a.HEIC')
    with run_queue():
        _ask(client, sent, 'high')
    _low_only(sent)
    sent.refresh_from_db()
    originals = [f.storage_key for f in sent.files.all()] + [high.key, sent.zip_key]
    if owner:
        client.force_login(sent.owner)
    values = {
        'slug': [sent.slug],
        'file_id': [str(f.pk) for f in sent.files.all()],
        'zip_id': [str(high.pk)],
        'page': [1],
        'token': ['x'],
    }
    asked = 0
    for pattern in download_urls.urlpatterns:
        names = list(pattern.pattern.converters)
        for file_id in values['file_id'] if 'file_id' in names else ['']:
            kwargs = {name: values[name][0] for name in names} | (
                {'file_id': file_id} if file_id else {}
            )
            url = reverse(f't:{pattern.name}', kwargs=kwargs)
            for response in (client.get(url), client.post(url, {'quality': 'high'})):
                asked += 1
                said = response.headers.get('Location', '') + response.content.decode()
                assert not any(key in said for key in originals), url
                assert 'notes.txt' not in said, url
    assert asked > 50
    for name in ('zip-status', 'download-zip', 'album-zip-all'):
        assert client.get(reverse(f't:{name}', args=[sent.slug])).status_code == 404
    assert _ask(client, sent, 'high').json() == {'error': album_zip.NO_ORIGINALS_MESSAGE}
    assert _ask(client, sent, 'high', 'b.jpg').json() == {'error': album_zip.NO_ORIGINALS_MESSAGE}
    page = client.get(reverse('t:album', args=[sent.slug])).json()
    assert (page['originals'], page['other_files'], page['everything_bytes']) == (False, 0, 0)
    assert not DownloadEvent.objects.exists()


def test_the_service_refuses_originals_too(sent):
    from ..services.downloads import record_download

    _low_only(sent)
    with pytest.raises(ValidationError):
        record_download(sent, sent.files.first(), None)


def test_the_page_says_what_everything_includes(client, sent):
    html = client.get(reverse('t:download', args=[sent.slug])).content.decode()
    assert 'Includes 1 other file.' in html
    assert 'low res only' not in html
    _low_only(sent)
    html = client.get(reverse('t:download', args=[sent.slug])).content.decode()
    assert 'The sender shares these photos in low res only.' in html
    assert 'other file' not in html and 'High res' not in html


def test_the_admin_shows_no_object_key(admin_client, client, sent, run_queue):
    found = _made(client, sent, run_queue, 'low', 'b.jpg', 'a.HEIC')
    for url in (
        reverse('custom_admin:file_transfer_albumzip_changelist'),
        reverse('custom_admin:file_transfer_albumzip_change', args=[found.pk]),
    ):
        response = admin_client.get(url)
        assert response.status_code == 200
        assert found.key not in response.content.decode()
