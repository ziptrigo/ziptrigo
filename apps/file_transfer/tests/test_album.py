"""Photo albums (issue #491), the state: turning one on, making the copies as photos finish
uploading, the races a build can lose, deletion, billing on what is stored, the recovery job, the
queue they wait in and the admin."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models import QuerySet
from django.tasks import task
from django.urls import reverse
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from apps.accounts.tokens import CustomAccessToken
from apps.billing.services import get_balance
from apps.core.scheduler import get_job

from .. import jobs, services
from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    Transfer,
    TransferFile,
    TransferKind,
    TransferStatus,
)
from ..services import album, renditions, send
from ..services.costs import cost_section
from ..services.lifecycle import delete_transfer_files, end_transfer
from ..services.metering import daily_cost, meter_transfer
from ..services.takedown import take_down_transfer
from . import album_images as images
from .support import new_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

_GB = 1024**3


@pytest.fixture
def albums_on(ft_settings):
    ft_settings.albums_enabled = True
    ft_settings.save()
    return ft_settings


@pytest.fixture
def draft(draft_transfer, albums_on):
    return draft_transfer


@pytest.fixture
def album_draft(draft):
    services.set_album(draft, True)
    return draft


@pytest.fixture
def queued(monkeypatch):
    """What would be on the queue, without running it."""
    calls: list[str] = []
    monkeypatch.setattr(
        album, 'build_album_photo', SimpleNamespace(enqueue=lambda file_id: calls.append(file_id))
    )
    return calls


@pytest.fixture
def database_queue(settings):
    """Tasks become rows of the real queue, run by nothing."""
    settings.TASKS = {
        'default': settings.TASKS['default'] | {'BACKEND': 'django_tasks_db.DatabaseBackend'}
    }


@pytest.fixture
def run_queue(django_capture_on_commit_callbacks):
    """Run what is queued on commit (tasks run inline in tests)."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _add(transfer, storage, name='photo.jpg', content=None):
    """A finished upload of `content`, through the services."""
    content = images.jpeg() if content is None else content
    file = services.add_file(transfer, name, len(content), storage=storage)
    storage.seed_object(file.storage_key, len(content), content)
    services.complete_file_upload(file, [{'PartNumber': 1, 'ETag': 'e'}], storage=storage)
    return TransferFile.objects.get(pk=file.pk)


def _photo(file) -> AlbumPhoto:
    return AlbumPhoto.objects.get(file_id=file.pk)


def _fresh(transfer) -> Transfer:
    return Transfer.objects.get(pk=transfer.pk)


def _copies(storage) -> dict[str, bytes]:
    return {key: body for key, body in storage.objects.items() if '/album/' in key}


def _keys(file) -> set[str]:
    return {
        album.low_key(file.transfer_id, file.pk),
        album.thumb_key(file.transfer_id, file.pk),
    }


def _stored_size(storage) -> int:
    return sum(len(body) for body in _copies(storage).values())


def _set(file, **fields) -> None:
    AlbumPhoto.objects.filter(file_id=file.pk).update(**fields)


def _ago(**delta):
    return timezone.now() - timedelta(**delta)


def _send(transfer, **options):
    return services.finalize_send(transfer, services.SendOptions(**options))


def _render_and(monkeypatch, then):
    """Run `then()` while the photo is being rendered: something else happens mid-build."""
    real = album.render_photo

    def rendering(data):
        rendered = real(data)
        then()
        return rendered

    monkeypatch.setattr(album, 'render_photo', rendering)


# -- Turning it on --


class TestSetAlbum:
    def test_off_by_default(self, ft_settings, draft_transfer):
        assert ft_settings.albums_enabled is False
        assert draft_transfer.is_album is False
        with pytest.raises(ValidationError, match='Photo albums are not available.'):
            services.set_album(draft_transfer, True)
        assert _fresh(draft_transfer).is_album is False

    def test_unticking_is_allowed_whatever_the_setting(self, album_draft, ft_settings):
        ft_settings.albums_enabled = False
        ft_settings.save()
        services.set_album(album_draft, False)
        assert _fresh(album_draft).is_album is False

    def test_the_defaults_of_an_album(self, album_draft):
        fresh = _fresh(album_draft)
        assert (fresh.is_album, fresh.album_quality, fresh.album_sort) == (True, 'both', 'taken')
        assert (fresh.cover_file_id, fresh.derived_bytes) == (None, 0)

    def test_only_a_draft(self, draft, fake_storage):
        _add(draft, fake_storage)
        _send(draft)
        with pytest.raises(ValidationError, match='already been sent'):
            services.set_album(draft, True)
        with pytest.raises(ValidationError, match='already been sent'):
            services.set_album(draft, False)

    def test_not_anonymous(self, albums_on):
        transfer = Transfer.objects.create(status=TransferStatus.DRAFT)
        with pytest.raises(ValidationError, match='cannot be a photo album'):
            services.set_album(transfer, True)

    def test_not_a_file_request(self, albums_on, funded_user):
        transfer = Transfer.objects.create(
            owner=funded_user, status=TransferStatus.DRAFT, kind=TransferKind.REQUEST
        )
        with pytest.raises(ValidationError, match='cannot be a photo album'):
            services.set_album(transfer, True)

    def test_ticking_queues_the_photos_already_there_and_only_them(
        self, draft, fake_storage, queued, run_queue
    ):
        first = _add(draft, fake_storage, 'a.jpg')
        _add(draft, fake_storage, 'notes.txt', b'hello')
        second = _add(draft, fake_storage, 'b.png', images.png())
        assert queued == []
        assert not AlbumPhoto.objects.exists()

        with run_queue():
            services.set_album(draft, True)

        assert queued == [str(first.pk), str(second.pk)]
        assert [p.file_id for p in AlbumPhoto.objects.all()] == [first.pk, second.pk]
        assert [p.position for p in AlbumPhoto.objects.all()] == [0, 1]
        assert {p.status for p in AlbumPhoto.objects.all()} == {AlbumPhotoStatus.PENDING}

    def test_ticking_again_does_not_queue_what_is_already_waiting(
        self, album_draft, fake_storage, queued, run_queue
    ):
        with run_queue():
            _add(album_draft, fake_storage)
        with run_queue():
            services.set_album(album_draft, False)
            services.set_album(album_draft, True)
        assert len(queued) == 1

    def test_a_photo_over_50_mb_is_unavailable_without_a_worker(
        self, draft, fake_storage, queued, run_queue, monkeypatch
    ):
        file = _add(draft, fake_storage)
        monkeypatch.setattr(album, 'MAX_SOURCE_BYTES', 10)
        with run_queue():
            services.set_album(draft, True)
        assert queued == []
        assert _photo(file).status == AlbumPhotoStatus.UNAVAILABLE


class TestPhotoType:
    @pytest.mark.parametrize(
        ('name', 'content', 'photo_type'),
        [
            ('a.jpg', images.jpeg(), 'image/jpeg'),
            ('a.png', images.png(), 'image/png'),
            ('a.gif', images.encode(images.solid(), 'GIF'), 'image/gif'),
            ('a.webp', images.encode(images.solid(), 'WEBP'), 'image/webp'),
            ('a.heic', images.heic(), 'image/heic'),
            # The name says nothing: the bytes do.
            ('renamed.txt', images.png(), 'image/png'),
            ('renamed.jpg', b'just some text', ''),
            ('doc.pdf', b'%PDF-1.7 x', ''),
        ],
    )
    def test_set_when_the_upload_completes(
        self, draft_transfer, fake_storage, name, content, photo_type
    ):
        assert _add(draft_transfer, fake_storage, name, content).photo_type == photo_type

    def test_read_from_the_same_head_as_the_preview_type(self, draft_transfer, fake_storage):
        reads = []
        real = fake_storage.get_object_range
        fake_storage.get_object_range = lambda *a: reads.append(a) or real(*a)
        _add(draft_transfer, fake_storage, 'a.png', images.png())
        assert len(reads) == 1

    def test_ordinary_previews_are_unchanged(self, draft_transfer, fake_storage):
        assert _add(draft_transfer, fake_storage, 'a.heic', images.heic()).preview_type == ''
        assert _add(draft_transfer, fake_storage, 'a.png', images.png()).preview_type == 'image/png'

    def test_a_request_upload_has_it_too_and_makes_no_album(
        self, albums_on, make_request, user_uploader, fake_storage, queued
    ):
        transfer = make_request()
        content = images.heic()
        file = services.request_upload.add_file(
            transfer, user_uploader, 'a.heic', len(content), storage=fake_storage
        )
        fake_storage.seed_object(file.storage_key, len(content), content)
        services.request_upload.complete_file(
            transfer,
            file,
            [{'PartNumber': 1, 'ETag': 'e'}],
            user_uploader,
            storage=fake_storage,
        )
        assert TransferFile.objects.get(pk=file.pk).photo_type == 'image/heic'
        assert not AlbumPhoto.objects.exists()


# -- Making the copies --


class TestBuild:
    def test_a_photo_that_finishes_uploading_gets_its_copies(
        self, album_draft, fake_storage, run_queue
    ):
        content = images.encode(
            images.solid(2000, 1000), 'JPEG', exif=images.camera_exif(orientation=6)
        )
        with run_queue():
            file = _add(album_draft, fake_storage, 'a.jpg', content)

        photo = _photo(file)
        assert photo.status == AlbumPhotoStatus.READY
        assert photo.attempts == 1
        assert photo.queued_at is None
        assert (photo.width, photo.height) == (1000, 2000)
        assert photo.taken_at == '2024-05-06T07:08:09'
        assert photo.info['camera'] == 'Apple iPhone 15 Pro'
        assert photo.has_location is True
        assert set(_copies(fake_storage)) == _keys(file)
        assert album.low_key(album_draft.pk, file.pk) == (
            f'transfers/{album_draft.pk}/album/{file.pk}/low.webp'
        )
        assert {fake_storage.content_types[key] for key in _keys(file)} == {'image/webp'}
        assert photo.low_bytes == len(_copies(fake_storage)[album.low_key(album_draft.pk, file.pk)])
        assert photo.thumb_bytes == len(
            _copies(fake_storage)[album.thumb_key(album_draft.pk, file.pk)]
        )
        transfer = _fresh(album_draft)
        assert transfer.derived_bytes == _stored_size(fake_storage) > 0
        assert transfer.billed_bytes == transfer.size_bytes + transfer.derived_bytes
        # The original is byte for byte what was uploaded.
        assert fake_storage.objects[file.storage_key] == content

    def test_an_upload_the_box_already_queued_is_not_queued_twice(
        self, album_draft, fake_storage, queued, run_queue
    ):
        with run_queue():
            file = _add(album_draft, fake_storage)
        with run_queue():
            album.photo_uploaded(file)
        assert queued == [str(file.pk)]

    def test_not_on_a_plain_draft(self, draft, fake_storage, run_queue):
        with run_queue():
            _add(draft, fake_storage)
        assert not AlbumPhoto.objects.exists()
        assert not _copies(fake_storage)

    def test_a_file_that_is_not_a_photo_has_no_row(self, album_draft, fake_storage, run_queue):
        with run_queue():
            _add(album_draft, fake_storage, 'video.mp4', b'\0\0\0\x18ftypmp42' + bytes(64))
        assert not AlbumPhoto.objects.exists()

    def test_a_queueing_problem_does_not_fail_the_upload(
        self, album_draft, fake_storage, monkeypatch
    ):
        def boom(*args, **kwargs):
            raise RuntimeError('no database')

        monkeypatch.setattr(album, '_add_rows', boom)
        assert _add(album_draft, fake_storage).uploaded

    def test_a_duplicate_task_does_nothing(self, album_draft, fake_storage, run_queue, monkeypatch):
        with run_queue():
            file = _add(album_draft, fake_storage)
        before = (_photo(file).attempts, _fresh(album_draft).derived_bytes)
        monkeypatch.setattr(album, 'render_photo', lambda data: pytest.fail('built again'))

        album.build_album_photo.call(str(file.pk))
        album.build_album_photo.call(str(file.pk))

        assert (_photo(file).attempts, _fresh(album_draft).derived_bytes) == before

    def test_a_second_task_while_the_first_builds_does_nothing(
        self, album_draft, fake_storage, queued, monkeypatch
    ):
        file = _add(album_draft, fake_storage)
        renders = []
        _render_and(monkeypatch, lambda: renders.append(album.run_build(file.pk)))
        album.run_build(file.pk)
        assert len(renders) == 1
        assert _photo(file).attempts == 1
        assert _photo(file).status == AlbumPhotoStatus.READY

    @pytest.mark.parametrize('file_id', ['0b9a4a8e-9d0c-4f5e-9d5e-1a1a1a1a1a1a'])
    def test_a_task_for_a_file_that_is_gone(self, file_id):
        album.build_album_photo.call(file_id)

    def test_a_damaged_photo_is_unavailable_for_good(
        self, album_draft, fake_storage, run_queue, monkeypatch
    ):
        with run_queue():
            file = _add(album_draft, fake_storage, 'a.jpg', b'\xff\xd8\xff damaged')
        assert _photo(file).status == AlbumPhotoStatus.UNAVAILABLE
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

        monkeypatch.setattr(album, 'render_photo', lambda data: pytest.fail('built again'))
        _set(file, started_at=_ago(days=1))
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.UNAVAILABLE

    def test_a_storage_error_is_a_failure_and_leaves_nothing(
        self, album_draft, fake_storage, run_queue, monkeypatch
    ):
        real = fake_storage.put_object

        def flaky(key, body, **kwargs):
            if key.endswith('low.webp'):
                raise RuntimeError('S3 is down')
            real(key, body, **kwargs)

        monkeypatch.setattr(fake_storage, 'put_object', flaky)
        with run_queue():
            file = _add(album_draft, fake_storage)

        assert _photo(file).status == AlbumPhotoStatus.FAILED
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

        # Not at once; after the cooldown, and counted once.
        monkeypatch.setattr(fake_storage, 'put_object', real)
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.FAILED
        _set(file, started_at=timezone.now() - album.RETRY_DELAYS[0] - timedelta(seconds=1))
        album.run_build(file.pk)
        assert (_photo(file).status, _photo(file).attempts) == (AlbumPhotoStatus.READY, 2)
        assert _fresh(album_draft).derived_bytes == _stored_size(fake_storage)

    def test_a_building_photo_is_claimed_again_only_after_its_lease(
        self, album_draft, fake_storage, queued
    ):
        file = _add(album_draft, fake_storage)
        _set(file, status=AlbumPhotoStatus.BUILDING, attempts=1, started_at=timezone.now())
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.BUILDING
        _set(file, started_at=timezone.now() - album.BUILD_LEASE - timedelta(seconds=1))
        album.run_build(file.pk)
        assert (_photo(file).status, _photo(file).attempts) == (AlbumPhotoStatus.READY, 2)

    def test_four_attempts_in_all(self, album_draft, fake_storage, queued, monkeypatch):
        file = _add(album_draft, fake_storage)
        calls = []

        def boom(data):
            calls.append(1)
            raise renditions.RenditionFailed('killed')

        monkeypatch.setattr(album, 'render_photo', boom)
        for _ in range(8):
            _set(file, started_at=_ago(hours=3))
            album.run_build(file.pk)
        assert len(calls) == album.MAX_ATTEMPTS == 4
        assert _photo(file).status == AlbumPhotoStatus.FAILED

    def test_each_retry_waits_longer(self, album_draft, fake_storage, queued, monkeypatch):
        """A couple of hours of trouble doesn't fail a photo for good."""
        file = _add(album_draft, fake_storage)
        real = album.render_photo

        def down(data):
            raise renditions.RenditionFailed('down')

        monkeypatch.setattr(album, 'render_photo', down)
        album.run_build(file.pk)
        for attempts, minutes in enumerate((5, 30, 120), start=1):
            assert (_photo(file).status, _photo(file).attempts) == ('failed', attempts)
            _set(file, started_at=_ago(minutes=minutes - 1))
            album.run_build(file.pk)
            assert _photo(file).attempts == attempts, 'retried too soon'
            _set(file, started_at=_ago(minutes=minutes + 1))
            if minutes == 120:
                monkeypatch.setattr(album, 'render_photo', real)
            album.run_build(file.pk)
        assert (_photo(file).status, _photo(file).attempts) == ('ready', 4)

    def test_ticking_the_box_again_gives_a_failed_photo_its_attempts_back(
        self, album_draft, fake_storage, queued, run_queue
    ):
        file = _add(album_draft, fake_storage)
        _set(
            file,
            status=AlbumPhotoStatus.FAILED,
            attempts=album.MAX_ATTEMPTS,
            started_at=timezone.now(),
            queued_at=None,
        )
        queued.clear()

        # Asking for what is already so changes nothing.
        with run_queue():
            services.set_album(album_draft, True)
        assert (_photo(file).status, queued) == (AlbumPhotoStatus.FAILED, [])

        with run_queue():
            services.set_album(album_draft, False)
            services.set_album(album_draft, True)
        assert (_photo(file).status, _photo(file).attempts) == (AlbumPhotoStatus.PENDING, 0)
        assert queued == [str(file.pk)]
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.READY

    def test_a_suspended_or_disabled_album_is_still_processed(
        self, album_draft, fake_storage, queued
    ):
        file = _add(album_draft, fake_storage)
        _send(album_draft)
        Transfer.objects.filter(pk=album_draft.pk).update(status=TransferStatus.SUSPENDED)
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.READY


class TestLostRaces:
    def _building(self, album_draft, fake_storage):
        return _add(album_draft, fake_storage)

    def _supersede(self, file, status, attempts=2):
        _set(file, status=status, attempts=attempts, started_at=timezone.now())

    @pytest.mark.parametrize('status', [AlbumPhotoStatus.READY, AlbumPhotoStatus.BUILDING])
    def test_a_late_build_leaves_the_keys_of_the_one_that_replaced_it(
        self, album_draft, fake_storage, queued, monkeypatch, status
    ):
        file = self._building(album_draft, fake_storage)
        _render_and(monkeypatch, lambda: self._supersede(file, status))

        album.run_build(file.pk)

        photo = _photo(file)
        assert (photo.status, photo.attempts, photo.low_bytes) == (status, 2, 0)
        assert set(_copies(fake_storage)) == _keys(file)

    def test_a_late_build_deletes_what_it_wrote_when_the_other_one_failed(
        self, album_draft, fake_storage, queued, monkeypatch
    ):
        file = self._building(album_draft, fake_storage)
        _render_and(monkeypatch, lambda: self._supersede(file, AlbumPhotoStatus.FAILED))
        album.run_build(file.pk)
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

    def test_a_photo_removed_while_it_builds(self, album_draft, fake_storage, queued, monkeypatch):
        file = self._building(album_draft, fake_storage)
        _render_and(monkeypatch, lambda: services.remove_file(file, storage=fake_storage))
        album.run_build(TransferFile.objects.get().pk)
        assert not AlbumPhoto.objects.exists()
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

    def test_unticked_while_it_builds(self, album_draft, fake_storage, queued, monkeypatch):
        file = self._building(album_draft, fake_storage)
        _render_and(monkeypatch, lambda: services.set_album(album_draft, False))

        album.run_build(file.pk)

        photo = _photo(file)
        assert (photo.status, photo.attempts) == (AlbumPhotoStatus.PENDING, 0)
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

    def test_a_task_waiting_when_the_box_is_unticked_builds_nothing(
        self, album_draft, fake_storage, queued, run_queue, monkeypatch
    ):
        with run_queue():
            file = _add(album_draft, fake_storage)
        services.set_album(album_draft, False)
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.PENDING
        assert _photo(file).queued_at is None  # so ticking again queues it
        with run_queue():
            services.set_album(album_draft, True)
        assert len(queued) == 2

    @pytest.mark.parametrize('how', ['delete_now', 'expire', 'takedown', 'abort_draft'])
    def test_the_transfer_ending_while_it_builds(
        self, album_draft, fake_storage, queued, monkeypatch, admin_user, how
    ):
        file = self._building(album_draft, fake_storage)
        if how != 'abort_draft':
            _send(album_draft)

        def end():
            transfer = _fresh(album_draft)
            if how == 'delete_now':
                services.delete_transfer_now(transfer)
            elif how == 'expire':
                end_transfer(transfer, TransferStatus.EXPIRED, storage=fake_storage)
            elif how == 'takedown':
                take_down_transfer(transfer, by=admin_user, reason='x')
            else:
                services.abort_draft(transfer, storage=fake_storage)

        _render_and(monkeypatch, end)

        album.run_build(file.pk)

        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0
        # Aborting a draft takes the rows; any other end leaves them `deleted`.
        assert [p.status for p in AlbumPhoto.objects.all()] == (
            [] if how == 'abort_draft' else [AlbumPhotoStatus.DELETED]
        )

    def test_the_transfer_ending_after_the_copies_were_written(
        self, album_draft, fake_storage, queued, monkeypatch
    ):
        file = self._building(album_draft, fake_storage)
        _send(album_draft)
        real = fake_storage.put_object

        def put_then_end(key, body, **kwargs):
            real(key, body, **kwargs)
            if key.endswith('low.webp'):
                # The last download: ended, its files not deleted yet.
                end_transfer(_fresh(album_draft), TransferStatus.EXPIRED, delete_files=False)

        monkeypatch.setattr(fake_storage, 'put_object', put_then_end)
        album.run_build(file.pk)

        assert not _copies(fake_storage)
        assert _photo(file).status == AlbumPhotoStatus.DELETED
        assert _fresh(album_draft).derived_bytes == 0

    def test_a_build_that_fails_after_the_end_is_deleted_too(
        self, album_draft, fake_storage, queued, monkeypatch
    ):
        file = self._building(album_draft, fake_storage)
        _send(album_draft)

        def end_then_fail(data):
            # Ended, its files not deleted yet: nothing else will settle this row.
            end_transfer(_fresh(album_draft), TransferStatus.EXPIRED, delete_files=False)
            raise renditions.RenditionFailed('killed')

        monkeypatch.setattr(album, 'render_photo', end_then_fail)
        album.run_build(file.pk)
        assert _photo(file).status == AlbumPhotoStatus.DELETED


class TestLockOrder:
    """Every path locks the transfer's row before a file's or an album photo's (SQLite has no row
    locks to deadlock on, so the order asked for is what is checked)."""

    @pytest.fixture
    def locked(self, monkeypatch):
        seen: list[str] = []
        real = QuerySet.select_for_update

        def spy(self, *args, **kwargs):
            seen.append(self.model.__name__)
            return real(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', spy)
        return seen

    def test_renaming_a_file(self, draft_transfer, uploaded_file, locked):
        services.rename_file(uploaded_file, 'other')
        assert locked == ['Transfer', 'TransferFile']

    def test_building_and_removing(self, album_draft, fake_storage, queued, locked):
        file = _add(album_draft, fake_storage)
        assert locked == ['Transfer']  # queued by the upload
        locked.clear()
        album.run_build(file.pk)
        assert locked == ['Transfer', 'Transfer']  # the claim and the end
        locked.clear()
        services.remove_file(file, storage=fake_storage)
        assert locked == ['Transfer']


# -- Sending, removing and ending --


class TestSending:
    def test_without_the_box_the_copies_are_deleted(
        self, album_draft, fake_storage, run_queue, django_capture_on_commit_callbacks
    ):
        with run_queue():
            file = _add(album_draft, fake_storage)
        Transfer.objects.filter(pk=album_draft.pk).update(cover_file=file)
        services.set_album(album_draft, False)
        assert _copies(fake_storage)

        with django_capture_on_commit_callbacks(execute=True):
            sent = _send(album_draft)

        assert (sent.is_album, sent.derived_bytes, sent.cover_file_id) == (False, 0, None)
        assert not AlbumPhoto.objects.exists()
        assert not _copies(fake_storage)
        assert fake_storage.objects[file.storage_key]

    def test_an_album_keeps_them_and_size_bytes_is_still_the_files(
        self, album_draft, fake_storage, run_queue
    ):
        with run_queue():
            file = _add(album_draft, fake_storage)
        with run_queue():
            sent = _send(album_draft)
        assert sent.size_bytes == file.size
        assert sent.derived_bytes == _stored_size(fake_storage)
        assert _photo(file).status == AlbumPhotoStatus.READY

    def test_send_does_not_wait_for_the_copies(self, album_draft, fake_storage, queued):
        file = _add(album_draft, fake_storage)
        sent = _send(album_draft)
        assert (sent.status, sent.derived_bytes) == (TransferStatus.ACTIVE, 0)
        album.run_build(file.pk)
        assert _fresh(sent).derived_bytes == _stored_size(fake_storage) > 0

    def test_a_file_that_finishes_after_sending_is_not_added(
        self, album_draft, fake_storage, queued
    ):
        _add(album_draft, fake_storage)
        content = images.jpeg()
        late = services.add_file(album_draft, 'late.jpg', len(content), storage=fake_storage)
        _send(album_draft)
        fake_storage.seed_object(late.storage_key, len(content), content)
        services.complete_file_upload(late, [], storage=fake_storage)
        jobs.resume_album_photos()
        assert not AlbumPhoto.objects.filter(file_id=late.pk).exists()

    def test_a_photo_that_finishes_just_before_the_send_takes_the_lock_is_in_the_album(
        self, album_draft, fake_storage, run_queue, monkeypatch
    ):
        with run_queue():
            _add(album_draft, fake_storage)
        content = images.jpeg(400, 300)
        late = services.add_file(album_draft, 'late.jpg', len(content), storage=fake_storage)
        fake_storage.seed_object(late.storage_key, len(content), content)

        # The upload's own queueing is still waiting for the lock the send takes: it gets there
        # after the send, and finds the transfer sent.
        waiting: list[TransferFile] = []
        photo_uploaded = album.photo_uploaded
        monkeypatch.setattr(album, 'photo_uploaded', waiting.append)
        real_balance = send.get_balance

        def complete_then_balance(owner):
            # The send has the lock and has not listed the files yet.
            services.complete_file_upload(late, [], storage=fake_storage)
            return real_balance(owner)

        monkeypatch.setattr(send, 'get_balance', complete_then_balance)
        with run_queue():
            sent = _send(album_draft)
            for file in waiting:
                photo_uploaded(file)
        with run_queue():
            jobs.resume_album_photos()

        assert sent.size_bytes == sum(f.size for f in sent.files.all())
        assert AlbumPhoto.objects.count() == 2
        assert _photo(late).status == AlbumPhotoStatus.READY

    def test_sending_adds_and_queues_a_photo_that_has_no_row_yet(
        self, album_draft, fake_storage, queued, run_queue
    ):
        file = _add(album_draft, fake_storage)
        AlbumPhoto.objects.all().delete()
        queued.clear()
        with run_queue():
            _send(album_draft)
        assert queued == [str(file.pk)]
        assert _photo(file).status == AlbumPhotoStatus.PENDING


class TestReusedDraft:
    def test_it_starts_as_no_album(self, album_draft):
        Transfer.objects.filter(pk=album_draft.pk).update(album_quality='low', album_sort='name')
        reused = services.get_or_create_draft(album_draft.owner)
        assert reused.pk == album_draft.pk
        for transfer in (reused, _fresh(album_draft)):
            assert (transfer.is_album, transfer.album_quality, transfer.album_sort) == (
                False,
                'both',
                'taken',
            )

    def test_an_api_client_never_gets_an_album_it_did_not_ask_for(
        self, album_draft, client, fake_storage
    ):
        response = client.post(
            '/api/ft/transfers/',
            headers={'Authorization': f'Bearer {CustomAccessToken.for_user(album_draft.owner)}'},
        )
        assert response.json()['id'] == str(album_draft.pk)
        assert _fresh(album_draft).is_album is False


class TestDeleting:
    def _two(self, album_draft, fake_storage, run_queue):
        with run_queue():
            first = _add(album_draft, fake_storage, 'a.jpg')
            second = _add(album_draft, fake_storage, 'b.jpg', images.jpeg(400, 300))
        return first, second

    def test_removing_a_file_takes_its_copies_and_their_bytes(
        self, album_draft, fake_storage, run_queue
    ):
        first, second = self._two(album_draft, fake_storage, run_queue)
        Transfer.objects.filter(pk=album_draft.pk).update(cover_file=first)

        services.remove_file(first, storage=fake_storage)

        assert set(_copies(fake_storage)) == _keys(second)
        transfer = _fresh(album_draft)
        assert transfer.derived_bytes == _stored_size(fake_storage)
        assert transfer.cover_file_id is None

    @pytest.mark.parametrize('how', ['end', 'delete_files', 'abort'])
    def test_ending_takes_the_copies_and_stops_billing_them(
        self, album_draft, fake_storage, run_queue, how
    ):
        first, _ = self._two(album_draft, fake_storage, run_queue)
        if how == 'abort':
            assert services.abort_draft(album_draft, storage=fake_storage)
            assert not AlbumPhoto.objects.exists()
        else:
            _send(album_draft)
            if how == 'end':
                services.delete_transfer_now(_fresh(album_draft))
            else:
                delete_transfer_files(_fresh(album_draft), storage=fake_storage)
            # The record keeps what was read from the photo, without its copies.
            photo = _photo(first)
            assert (photo.status, photo.thumb_bytes, photo.low_bytes) == ('deleted', 0, 0)
            assert (photo.width, photo.height) == (64, 48)
        assert not _copies(fake_storage)
        assert _fresh(album_draft).derived_bytes == 0

    def test_a_deleted_photo_is_never_built_queued_or_counted_again(
        self, album_draft, fake_storage, run_queue, queued, monkeypatch
    ):
        file = _add(album_draft, fake_storage)
        _set(file, status=AlbumPhotoStatus.FAILED, attempts=1, queued_at=None)
        delete_transfer_files(_fresh(album_draft), storage=fake_storage)
        assert _photo(file).status == AlbumPhotoStatus.DELETED
        queued.clear()

        monkeypatch.setattr(album, 'render_photo', lambda data: pytest.fail('built'))
        album.run_build(file.pk)
        later = timezone.now() + timedelta(days=1)
        with run_queue():
            album.resume(now=later)
        assert not AlbumPhoto.objects.filter(album._due(later)).exists()
        assert queued == []
        unfinished = next(
            index
            for index in getattr(AlbumPhoto, '_meta').indexes
            if index.name == 'ft_album_photo_unfinished'
        )
        assert not AlbumPhoto.objects.filter(unfinished.condition).exists()

    def test_a_verdict_survives_the_end(self, album_draft, fake_storage, run_queue):
        with run_queue():
            file = _add(album_draft, fake_storage, 'a.jpg', b'\xff\xd8\xff damaged')
        delete_transfer_files(_fresh(album_draft), storage=fake_storage)
        assert _photo(file).status == AlbumPhotoStatus.UNAVAILABLE


# -- Billing --


class TestBilling:
    def test_billed_bytes_is_the_files_and_the_copies(self):
        assert Transfer(size_bytes=10, derived_bytes=3).billed_bytes == 13
        assert Transfer(size_bytes=10).billed_bytes == 10

    @pytest.fixture
    def active(self, funded_user, billing_settings):
        billing_settings.storage_price_per_gb_per_day = Decimal('1')
        billing_settings.save()
        return Transfer.objects.create(
            owner=funded_user,
            status=TransferStatus.ACTIVE,
            is_album=True,
            size_bytes=2 * _GB,
            derived_bytes=3 * _GB,
        )

    def test_metering_charges_the_copies_too(self, active, funded_user):
        before = get_balance(funded_user)
        meter_transfer(active)
        assert get_balance(funded_user) == before - 5

    def test_a_day_to_re_enable_costs_the_copies_too(self, active):
        assert daily_cost(active) == 5

    def test_the_costs_page_counts_them(self, active, funded_user):
        [line] = [text for text in cost_section(funded_user).usage if 'active transfer' in text]
        assert '5.0\xa0GB' in line
        assert '5 credits' in line


# -- The recovery job --


class TestResume:
    @pytest.fixture
    def resume(self, run_queue):
        def _resume():
            with run_queue():
                jobs.resume_album_photos()

        return _resume

    @pytest.fixture
    def photo(self, album_draft, fake_storage, queued):
        return _add(album_draft, fake_storage)

    def test_registered_with_a_description(self):
        job = get_job('file_transfer.resume_album_photos')
        assert job is not None
        assert job.func is jobs.resume_album_photos
        assert job.interval == timedelta(minutes=5)
        assert job.description

    def test_a_photo_without_a_row_is_added_and_queued(self, photo, queued, resume):
        AlbumPhoto.objects.all().delete()
        resume()
        assert queued == [str(photo.pk)]
        assert _photo(photo).status == AlbumPhotoStatus.PENDING

    def test_a_photo_never_queued_is_queued(self, photo, queued, resume):
        _set(photo, queued_at=None)
        resume()
        assert queued == [str(photo.pk)]
        resume()
        assert len(queued) == 1

    def test_a_photo_queued_a_moment_ago_is_left_alone(self, photo, queued, resume):
        _set(photo, queued_at=_ago(minutes=4))
        resume()
        assert queued == []

    def test_a_task_still_waiting_is_never_doubled(
        self, album_draft, fake_storage, database_queue, resume, run_queue
    ):
        """Behind hours of receipts, with nothing claimed for as long."""
        with run_queue():
            file = _add(album_draft, fake_storage)
        assert DBTaskResult.objects.count() == 1
        for _ in range(3):
            _set(file, queued_at=_ago(hours=5))
            resume()
        assert DBTaskResult.objects.count() == 1

    @pytest.mark.parametrize('lost', ['gone', 'its worker died'])
    def test_a_lost_task_is_queued_again_while_others_are_being_built(
        self, album_draft, fake_storage, database_queue, resume, run_queue, lost
    ):
        with run_queue():
            file = _add(album_draft, fake_storage, 'a.jpg')
            other = _add(album_draft, fake_storage, 'b.jpg')
        rows = [r for r in DBTaskResult.objects.all() if r.args_kwargs['args'] == [str(file.pk)]]
        [row] = rows
        if lost == 'gone':
            row.delete()
        else:
            DBTaskResult.objects.filter(pk=row.pk).update(status='RUNNING')
        _set(file, queued_at=_ago(minutes=6))
        _set(other, status=AlbumPhotoStatus.READY, started_at=_ago(minutes=1), queued_at=None)

        resume()

        ready = DBTaskResult.objects.filter(status='READY')
        assert [r.args_kwargs['args'] for r in ready if r.pk != row.pk].count([str(file.pk)]) == 1

    @pytest.mark.parametrize(
        ('attempts', 'minutes', 'due'),
        [
            (1, 4, False),
            (1, 6, True),
            (2, 29, False),
            (2, 31, True),
            (3, 119, False),
            (3, 121, True),
        ],
    )
    def test_a_failed_photo_waits_longer_each_time(
        self, photo, queued, resume, attempts, minutes, due
    ):
        _set(
            photo,
            status=AlbumPhotoStatus.FAILED,
            attempts=attempts,
            queued_at=None,
            started_at=_ago(minutes=minutes),
        )
        resume()
        assert queued == ([str(photo.pk)] if due else [])

    @pytest.mark.parametrize('attempts', range(6))
    @pytest.mark.parametrize('status', AlbumPhotoStatus.values)
    def test_the_job_and_the_claim_agree_on_when(self, photo, status, attempts):
        now = timezone.now()
        edges = [*album.RETRY_DELAYS, album.BUILD_LEASE]
        ages = [None, timedelta(0)] + [
            edge + timedelta(seconds=step) for edge in edges for step in (-1, 0, 1)
        ]
        for age in ages:
            _set(
                photo,
                status=status,
                attempts=attempts,
                queued_at=None,
                started_at=None if age is None else now - age,
            )
            claimable = album._claimable(_photo(photo), now)
            due = AlbumPhoto.objects.filter(album._due(now), file_id=photo.pk).exists()
            # A row whose attempts are spent is never built; the job settles one that isn't
            # already `failed`.
            spent = attempts >= album.MAX_ATTEMPTS and (
                status == 'pending'
                or (status == 'building' and (age is None or age >= album.BUILD_LEASE))
            )
            assert due == (claimable or spent), age

    def test_a_failed_photo_after_its_cooldown(self, photo, queued, resume):
        _set(
            photo,
            status=AlbumPhotoStatus.FAILED,
            attempts=1,
            queued_at=None,
            started_at=timezone.now(),
        )
        resume()
        assert queued == []
        _set(photo, started_at=_ago(minutes=6))
        resume()
        assert queued == [str(photo.pk)]

    def test_a_photo_that_failed_every_time_is_left(self, photo, queued, resume):
        _set(
            photo,
            status=AlbumPhotoStatus.FAILED,
            attempts=album.MAX_ATTEMPTS,
            queued_at=None,
            started_at=_ago(days=1),
        )
        resume()
        assert queued == []

    def test_a_stuck_build_is_queued_again(self, photo, queued, resume):
        _set(
            photo,
            status=AlbumPhotoStatus.BUILDING,
            attempts=1,
            queued_at=None,
            started_at=_ago(minutes=5),
        )
        resume()
        assert queued == []
        _set(photo, started_at=_ago(minutes=11))
        resume()
        assert queued == [str(photo.pk)]

    def test_a_stuck_build_with_no_attempts_left_fails(self, photo, queued, resume, fake_storage):
        fake_storage.put_object(album.thumb_key(photo.transfer_id, photo.pk), b'half')
        _set(
            photo,
            status=AlbumPhotoStatus.BUILDING,
            attempts=album.MAX_ATTEMPTS,
            started_at=_ago(minutes=11),
        )
        resume()
        assert queued == []
        assert _photo(photo).status == AlbumPhotoStatus.FAILED
        assert not _copies(fake_storage)

    @pytest.mark.parametrize(
        'changes',
        [
            {'is_album': False},
            {'status': TransferStatus.EXPIRED},
            {'status': TransferStatus.TAKEN_DOWN},
            {'files_deleted_at': timezone.now()},
        ],
    )
    def test_transfers_that_need_nothing_are_left_alone(
        self, photo, queued, resume, album_draft, changes
    ):
        _set(photo, queued_at=None)
        Transfer.objects.filter(pk=album_draft.pk).update(**changes)
        resume()
        assert queued == []

    def test_one_failing_transfer_does_not_stop_the_rest(
        self, photo, queued, resume, fake_storage, funded_user, monkeypatch
    ):
        other = Transfer.objects.create(owner=funded_user, status=TransferStatus.DRAFT)
        services.set_album(other, True)
        second = _add(other, fake_storage, 'b.jpg')
        AlbumPhoto.objects.update(queued_at=None)
        real = album._add_rows

        def flaky(transfer, only=None):
            if transfer.pk == photo.transfer_id:
                raise RuntimeError('boom')
            real(transfer, only)

        monkeypatch.setattr(album, '_add_rows', flaky)
        resume()
        assert queued == [str(second.pk)]


# -- The queue --


@task(queue_name='receipts')
def _a_receipt() -> None:
    """Stands for anything else waiting for the receipts worker."""


class TestQueue:
    def test_its_queue_and_priority(self, settings):
        assert album.build_album_photo.queue_name == 'photos'
        assert album.build_album_photo.priority == -10
        assert _a_receipt.priority == 0
        assert 'photos' in settings.TASKS['default']['QUEUES']

    @pytest.mark.django_db(transaction=True)
    def test_the_receipts_worker_takes_everything_else_first(self, database_queue, monkeypatch):
        first = album.build_album_photo.enqueue('00000000-0000-0000-0000-000000000001')
        second = album.build_album_photo.enqueue('00000000-0000-0000-0000-000000000002')
        later = _a_receipt.enqueue()

        rows = DBTaskResult.objects.in_bulk()
        stored = {str(pk): (row.queue_name, row.priority) for pk, row in rows.items()}
        assert stored[str(first.id)] == stored[str(second.id)] == ('photos', -10)
        assert stored[str(later.id)] == ('receipts', 0)

        ran = []
        monkeypatch.setattr(album, 'run_build', lambda file_id: ran.append(file_id[-1]))
        monkeypatch.setattr(
            'django_tasks_db.management.commands.db_worker.Worker.configure_signals',
            lambda self: None,
        )
        ready = DBTaskResult.objects.ready().filter(queue_name__in=['receipts', 'photos'])
        assert ready.first().task_path.endswith('_a_receipt')

        call_command('db_worker', batch=True, queue_name='receipts,photos', interval=0, verbosity=0)

        finished = list(DBTaskResult.objects.order_by('started_at').values_list('pk', flat=True))
        assert [str(pk) for pk in finished] == [str(later.id), str(first.id), str(second.id)]
        assert ran == ['1', '2']


# -- Admin --


class TestAdmin:
    @pytest.fixture
    def ready(self, album_draft, fake_storage, run_queue):
        with run_queue():
            return _add(album_draft, fake_storage, 'holiday.jpg')

    def test_read_only_and_without_object_keys(self, admin_client, ready):
        photo = _photo(ready)
        listing = admin_client.get(reverse('custom_admin:file_transfer_albumphoto_changelist'))
        page = admin_client.get(
            reverse('custom_admin:file_transfer_albumphoto_change', args=[photo.pk])
        )
        for response in (listing, page):
            content = response.content.decode()
            assert response.status_code == 200
            assert 'holiday.jpg' in content
            assert ready.storage_key not in content
            assert '.webp' not in content
        assert 'name="_save"' not in page.content.decode()
        add = admin_client.get(reverse('custom_admin:file_transfer_albumphoto_add'))
        assert add.status_code == 403
        delete = admin_client.post(
            reverse('custom_admin:file_transfer_albumphoto_delete', args=[photo.pk]),
            {'post': 'yes'},
        )
        assert delete.status_code == 403
        assert AlbumPhoto.objects.filter(pk=photo.pk).exists()

    def test_the_transfer_page_shows_the_album_read_only(self, admin_client, ready):
        url = reverse('custom_admin:file_transfer_transfer_change', args=[ready.transfer_id])
        response = admin_client.get(url)
        assert response.status_code == 200
        content = response.content.decode()
        assert 'name="cover_file"' not in content
        assert 'name="is_album"' not in content

    def test_the_switch_is_on_the_settings_page(self, admin_client, ft_settings):
        url = reverse('custom_admin:file_transfer_filetransfersettings_change', args=[1])
        assert 'name="albums_enabled"' in admin_client.get(url).content.decode()

    def test_deleting_the_sender_still_works(self, admin_client, funded_user, ready):
        url = reverse('custom_admin:accounts_user_delete', args=[funded_user.pk])
        assert admin_client.get(url).status_code == 200
        assert admin_client.post(url, {'post': 'yes'}).status_code == 302
        # The transfer outlives its sender, as before, and its photos with it.
        assert _fresh(ready.transfer).owner_id is None
        assert _photo(ready).status == AlbumPhotoStatus.READY

    def test_a_transfer_with_a_cover_can_be_deleted_in_code(self, ready):
        Transfer.objects.filter(pk=ready.transfer_id).update(cover_file=ready)
        Transfer.objects.get(pk=ready.transfer_id).delete()
        assert not AlbumPhoto.objects.exists()


def test_another_users_album_is_billed_apart(albums_on, funded_user):
    """`refresh_derived_bytes` sums one transfer's photos only."""
    other = new_user(email='other@example.com')
    transfers = [
        Transfer.objects.create(owner=owner, status=TransferStatus.DRAFT, is_album=True)
        for owner in (funded_user, other)
    ]
    for number, transfer in enumerate(transfers, start=1):
        file = TransferFile.objects.create(
            transfer=transfer, name='a.jpg', size=1, storage_key='k', uploaded=True
        )
        AlbumPhoto.objects.create(
            file=file, status=AlbumPhotoStatus.READY, thumb_bytes=number, low_bytes=10 * number
        )
    assert [album.refresh_derived_bytes(t.pk) for t in transfers] == [11, 22]
