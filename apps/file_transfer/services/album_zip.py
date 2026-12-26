"""Zips of some of a photo album's photos (issue #491), in low or high res, without compression.

The zip of every original is the transfer's own `all.zip` (`services.zip`). Any other is an
`AlbumZip`, found by its photos and reused when the same ones are asked for again. A selection can
be nearly as large as the album and isn't billed, so what is kept is bounded: at most
`MAX_ZIPS` an album (asking for one more removes the one unused for longest) and none for more than
`KEEP_UNUSED` after its last use. **A zip used within `IN_USE` is never removed**: the address
handed out for it has to work for as long as it lasts.

Each build writes an object of its own, so one that took over from a stuck build and the stuck one
never touch each other's; a build that finds it was replaced, or that the transfer is over, deletes
what it wrote. Everything is under the transfer's prefix and goes with it. Removing a zip deletes
the row first, on the same condition, then the object: a failure leaves an object for that sweep.

Builds share the `default` queue with the emails, at a priority below them. A build has
`BUILD_LEASE` from the moment it starts; one still waiting in the queue is never taken over.
"""

import hashlib
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.tasks import TaskResultStatus, task
from django.utils import timezone
from django.utils.text import slugify
from django_tasks_db.models import DBTaskResult

from apps.core.services.queue import enqueue_after_commit

from ..models import (
    AlbumPhoto,
    AlbumZip,
    AlbumZipQuality,
    Transfer,
    TransferStatus,
    ZipStatus,
)
from . import album, album_choices
from .storage import GET_URL_EXPIRES_SECONDS, S3Storage, get_storage, transfer_prefix
from .zip import BUILD_LEASE, ZipEntry, write_zip

logger = logging.getLogger(__name__)

MAX_ZIPS = 10
KEEP_UNUSED = timedelta(hours=24)
IN_USE = timedelta(seconds=GET_URL_EXPIRES_SECONDS)
#: Of a build in its queue: an email, a sign-in code say, waits for one zip at most.
PRIORITY = -10

NO_ORIGINALS_MESSAGE = 'The sender shares these photos in low res only.'
UNKNOWN_PHOTOS_MESSAGE = 'Some of these photos are no longer here. Reload the page and try again.'
NO_COPIES_MESSAGE = 'None of these photos can be downloaded in low res.'
PREPARING_MESSAGE = 'These photos are still being prepared. Try again in a few minutes.'
TOO_MANY_MESSAGE = 'Too many zips were made of this album just now. Try again in 15 minutes.'
GONE_MESSAGE = 'This zip is no longer here. Ask for it again.'


@dataclass(frozen=True, slots=True)
class ZipRequest:
    """A zip that was asked for. Of the photos chosen, `left_out` have no low-res copy and
    `preparing` don't have theirs yet."""

    zip: AlbumZip
    left_out: int = 0
    preparing: int = 0


def low_name(name: str) -> str:
    """The name a photo's low-res copy is downloaded under: the original's, as a WebP."""
    stem, dot, _ = name.rpartition('.')
    return f'{stem if dot and stem else name}.webp'


def file_name(transfer: Transfer, quality: str) -> str:
    """What a zip of this album is downloaded as."""
    return f'{slugify(transfer.title) or "photos"}-{quality}-res.zip'


def _hash(file_ids: Iterable[object]) -> str:
    return hashlib.sha256(','.join(sorted(map(str, file_ids))).encode()).hexdigest()


# -- Asking for one --------------------------------------------------------------------------------


def request_zip(transfer: Transfer, quality: str, file_ids: list[UUID]) -> ZipRequest:
    """The zip of these photos, its build queued unless one is on its way or done.

    Raises:
        ValidationError: the album is low res only, a file isn't one of its photos, none has a
            low-res copy, or too many zips are in use to make room for another.
    """
    if quality == AlbumZipQuality.HIGH and not album_choices.allows_originals(transfer):
        raise ValidationError(NO_ORIGINALS_MESSAGE)
    wanted = set(file_ids)
    preparing = 0
    photos = {
        photo.file_id: album_choices.tile_state(photo)
        for photo in AlbumPhoto.objects.filter(file__transfer=transfer, file_id__in=wanted)
    }
    if not wanted or len(photos) != len(wanted):
        raise ValidationError(UNKNOWN_PHOTOS_MESSAGE)
    if quality == AlbumZipQuality.LOW:
        wanted = {file_id for file_id in wanted if photos[file_id] == 'ready'}
        preparing = sum(state == 'preparing' for state in photos.values())
        if not wanted:
            raise ValidationError(PREPARING_MESSAGE if preparing else NO_COPIES_MESSAGE)

    now = timezone.now()
    with transaction.atomic():
        # One request at a time per album, so together they can't pass the limit.
        locked = album.lock_transfer(transfer.pk)
        if locked is None or locked.status != TransferStatus.ACTIVE:
            raise ValidationError(GONE_MESSAGE)
        found, created = AlbumZip.objects.get_or_create(
            transfer=locked,
            quality=quality,
            selection_hash=_hash(wanted),
            defaults={'file_ids': sorted(map(str, wanted)), 'last_used_at': now},
        )
        if created:
            _make_room(locked, found)
        else:
            AlbumZip.objects.filter(pk=found.pk).update(last_used_at=now)
        _start(found, now)
    found.refresh_from_db()
    return ZipRequest(
        zip=found, left_out=len(photos) - len(wanted) - preparing, preparing=preparing
    )


def _lost(now: datetime) -> Q:
    """Builds whose worker is gone: long started, and no longer waiting in the queue."""
    waiting = DBTaskResult.objects.filter(
        status=TaskResultStatus.READY, task_path=build_album_zip.module_path
    ).values_list('args_kwargs', flat=True)
    keys = [call['args'][1] for call in waiting.iterator()]
    return Q(status=ZipStatus.BUILDING, build_started_at__lt=now - BUILD_LEASE) & ~Q(key__in=keys)


def _removable(now: datetime) -> Q:
    """Zips nobody can be downloading or waiting for; a failed one is no use to anybody."""
    return Q(status=ZipStatus.FAILED) | (
        Q(last_used_at__lt=now - IN_USE) & (~Q(status=ZipStatus.BUILDING) | _lost(now))
    )


def _make_room(transfer: Transfer, new: AlbumZip) -> None:
    now = timezone.now()
    others = AlbumZip.objects.filter(transfer=transfer).exclude(pk=new.pk)
    surplus = others.count() + 1 - MAX_ZIPS
    if surplus <= 0:
        return
    removable = others.filter(_removable(now))
    oldest = list(removable.order_by('last_used_at')[:surplus])
    if len(oldest) < surplus:
        raise ValidationError(TOO_MANY_MESSAGE)
    for old in oldest:
        # On the same condition: a download may have started since they were listed.
        if not removable.filter(pk=old.pk).delete()[0]:
            raise ValidationError(TOO_MANY_MESSAGE)
        transaction.on_commit(lambda key=old.key: _delete_object(key))


def _start(found: AlbumZip, now: datetime) -> None:
    """Claim and queue a build, unless one is running or done."""
    key = f'{transfer_prefix(found.transfer_id)}album-zips/{uuid4()}.zip'
    claimed = AlbumZip.objects.filter(
        Q(status__in=[ZipStatus.NONE, ZipStatus.FAILED]) | _lost(now), pk=found.pk
    ).update(status=ZipStatus.BUILDING, build_started_at=now, key=key)
    if claimed:
        enqueue_after_commit(build_album_zip, str(found.pk), key)


def forget_with_file(
    locked: Transfer, file_id: object, *, storage: S3Storage | None = None
) -> None:
    """Remove every zip that holds this photo, which is being removed from the album: also one just
    asked for, since its photo is no longer to be had. A build still running finds its row gone and
    deletes what it wrote. The caller holds the transfer's row lock."""
    for found in AlbumZip.objects.filter(transfer=locked):
        if str(file_id) in found.file_ids:
            found.delete()
            transaction.on_commit(lambda key=found.key: _delete_object(key, storage=storage))


# -- Building --------------------------------------------------------------------------------------


@task(priority=PRIORITY)
def build_album_zip(zip_id: str, key: str) -> None:
    """Build the zip at `key`; nothing for a build that was replaced, or a zip removed since."""
    mine = AlbumZip.objects.filter(pk=zip_id, key=key, status=ZipStatus.BUILDING)
    found = mine.select_related('transfer').first()
    # The lease runs from here: the wait in the queue isn't the build's.
    if found is None or not mine.update(build_started_at=timezone.now()):
        return
    storage = get_storage()
    try:
        size = write_zip(storage, key, _entries(found))
    except Exception:
        logger.exception('Failed to build album zip %s', zip_id)
        mine.update(status=ZipStatus.FAILED)
        return
    ready = mine.update(status=ZipStatus.READY, size_bytes=size, last_used_at=timezone.now())
    transfer = Transfer.objects.filter(pk=found.transfer_id).first()
    if not ready or transfer is None or transfer.is_ended or transfer.files_deleted_at:
        # Replaced, removed, or the album ended meanwhile: nobody else knows of this object.
        AlbumZip.objects.filter(pk=zip_id, key=key).delete()
        _delete_object(key, storage=storage)


def _entries(found: AlbumZip) -> list[ZipEntry]:
    transfer: Transfer = found.transfer  # ty: ignore[invalid-assignment]
    chosen = set(found.file_ids)
    low = found.quality == AlbumZipQuality.LOW
    photos = [p for p in album_choices.ordered_photos(transfer) if str(p.file_id) in chosen]
    if len(photos) != len(chosen):
        raise ValueError('A photo of this zip is gone.')
    return [
        ZipEntry(
            name=low_name(str(photo.file.name)) if low else str(photo.file.name),
            key=album.low_key(transfer.pk, photo.file_id) if low else str(photo.file.storage_key),  # ty: ignore[missing-attribute]
            created_at=photo.file.created_at,  # ty: ignore[missing-attribute]
        )
        for photo in photos
    ]


# -- Downloading and removing ------------------------------------------------------------------------


def touch(found: AlbumZip) -> bool:
    """Keep a finished zip for as long as an address handed out now lasts. Whether it is there."""
    return bool(
        AlbumZip.objects.filter(pk=found.pk, status=ZipStatus.READY).update(
            last_used_at=timezone.now()
        )
    )


def download_url(found: AlbumZip, *, storage: S3Storage | None = None) -> str:
    """A short-lived address of a finished zip. The caller has checked and `touch`ed it."""
    transfer: Transfer = found.transfer  # ty: ignore[invalid-assignment]
    return (storage or get_storage()).presigned_get_url(
        found.key, file_name(transfer, found.quality)
    )


def _delete_object(key: str, *, storage: S3Storage | None = None) -> None:
    if not key:
        return
    try:
        (storage or get_storage()).delete_object(key)
    except Exception:
        logger.exception('Could not delete the album zip %s', key)


def purge_unused(now: datetime | None = None) -> int:
    """The hourly job: remove every zip nobody used for `KEEP_UNUSED`. Returns how many."""
    now = now or timezone.now()
    unused = _removable(now) & Q(last_used_at__lt=now - KEEP_UNUSED)
    count = 0
    for pk, key in list(AlbumZip.objects.filter(unused).values_list('pk', 'key')):
        try:
            deleted, _ = AlbumZip.objects.filter(unused, pk=pk).delete()
        except Exception:
            logger.exception('Could not remove album zip %s', pk)
            continue
        if deleted:
            _delete_object(key)
            count += 1
    return count
