"""Building the "download all" zip lazily (spec section 5): the first request for it claims the
build, a queued task streams every uploaded file straight into a single S3 object at
`transfers/<transfer_id>/all-<build>.zip`, and the download page polls a status partial until it's
ready.

**Each build has a key of its own** (`Transfer.zip_key`, set by the claim), because a transfer's files
can change after it was sent (`services.editing`) and a request's any time: `invalidate_zip` forgets
the zip whatever its state, a build that finds it was replaced deletes what it wrote, and it can never
touch the object of the build that replaced it.

Streamed both ways, so this never holds a whole file -- let alone the whole zip -- in memory
(the streaming helpers moved to `apps.core.services.zip_stream` so Receipts' exports share them):
`S3Storage.get_object_stream` reads a source file a chunk at a time, and `S3MultipartWriter`
turns `zipfile`'s output into an S3 multipart upload, buffering `PART_SIZE_BYTES` (the same
64 MB the browser's own direct uploads use) at a time before each part goes out -- large enough
that even a many-GB zip stays comfortably under S3's 10,000-part ceiling, without ever buffering
the whole thing.

Not billed and not part of `size_bytes` (spec section 5): the zip is a derived, deletable
convenience, not new stored content the sender is being charged for.
"""

import logging
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from django.db import transaction
from django.db.models import Q
from django.tasks import task
from django.utils import timezone

from apps.core.services.zip_stream import S3MultipartWriter as _S3MultipartWriter
from apps.core.services.zip_stream import copy_stream as _copy_stream
from apps.core.services.zip_stream import dedupe_entry_name as _dedupe_entry_name
from apps.core.services.zip_stream import safe_entry_name as _safe_entry_name

from ..models import Transfer, ZipStatus
from . import album
from .storage import PART_SIZE_BYTES, S3Storage, get_storage

logger = logging.getLogger(__name__)

#: How long a build may sit `BUILDING` before another request is allowed to re-claim it (a worker
#: that died mid-build, say). Comfortably longer than any real build should ever take, but short
#: enough that a genuinely stuck build doesn't poll forever (see `_try_claim_build`).
BUILD_LEASE = timedelta(minutes=30)

#: Where the zip of a photo album keeps the files that aren't photos.
OTHER_FILES_FOLDER = 'Other files/'


def new_zip_key(transfer_id: object) -> str:
    """A key for one build of a transfer's "download all" zip."""
    return f'transfers/{transfer_id}/all-{uuid4().hex}.zip'


def _try_claim_build(transfer: Transfer) -> bool:
    """Atomically flip `zip_status` to `BUILDING`, so that of any number of concurrent requests
    for the same transfer's zip, only one actually enqueues a build (spec section 5). Returns
    whether *this* call won the claim.

    Also reclaims a `BUILDING` row whose `zip_build_started_at` is older than `BUILD_LEASE`: a
    worker that died mid-build (or a task that got redelivered and is still running when the
    process is killed) would otherwise leave `zip_status` stuck at `BUILDING` forever, with
    nothing to move it back to `NONE`/`FAILED` and the download page polling indefinitely.
    """
    now = timezone.now()
    stale_cutoff = now - BUILD_LEASE
    updated = Transfer.objects.filter(
        Q(zip_status__in=[ZipStatus.NONE, ZipStatus.FAILED])
        | Q(zip_status=ZipStatus.BUILDING, zip_build_started_at__lte=stale_cutoff),
        pk=transfer.pk,
    ).update(
        zip_status=ZipStatus.BUILDING,
        zip_build_started_at=now,
        zip_key=new_zip_key(transfer.pk),
    )
    return updated == 1


def ensure_zip_build_started(transfer: Transfer) -> None:
    """Called from the download page the moment "download all" is asked for: claim and enqueue
    the build if one isn't already in flight or done, otherwise do nothing (a concurrent request,
    or a page reload while "preparing" is still showing, must not start a second build)."""
    if _try_claim_build(transfer):
        transfer_id = str(transfer.id)
        transaction.on_commit(lambda: build_zip.enqueue(transfer_id))


def invalidate_zip(transfer: Transfer, *, storage: S3Storage | None = None) -> None:
    """Forget the "download all" zip: the files changed, so the next request for it builds a new one.
    A finished zip's object is deleted once the surrounding transaction commits; a build still
    running finds it was replaced and deletes its own."""
    row = Transfer.objects.filter(pk=transfer.pk)
    key = row.filter(zip_status=ZipStatus.READY).values_list('zip_key', flat=True).first()
    row.exclude(zip_status=ZipStatus.NONE).update(zip_status=ZipStatus.NONE, zip_key='')
    transfer.zip_status = ZipStatus.NONE
    transfer.zip_key = ''
    if key:

        def _delete() -> None:
            try:
                (storage or get_storage()).delete_object(key)
            except Exception:
                logger.exception('Could not delete the stale zip %s', key)

        transaction.on_commit(_delete)


@dataclass(frozen=True, slots=True)
class ZipEntry:
    """One file of a zip: the object at `key`, called `name` (made safe and unique) in `folder`."""

    name: str
    key: str
    created_at: datetime | None
    folder: str = ''


def write_zip(storage: S3Storage, key: str, entries: Iterable[ZipEntry]) -> int:
    """Stream `entries` into an uncompressed zip at `key`; returns its size. A failure leaves no
    upload behind and is raised, one while starting it included."""
    writer = _S3MultipartWriter(storage, key, part_size=PART_SIZE_BYTES)
    try:
        # `_S3MultipartWriter` deliberately doesn't structurally match any of `ZipFile`'s typed
        # overloads (no `tell`/`seekable` -- see its docstring for why that's the point), so `ty`
        # can't match this call against them.
        with zipfile.ZipFile(  # ty: ignore[no-matching-overload]
            writer, mode='w', compression=zipfile.ZIP_STORED, allowZip64=True
        ) as zf:
            used_names: set[str] = set()
            for entry in entries:
                name = _dedupe_entry_name(entry.folder + _safe_entry_name(entry.name), used_names)
                date_time = (entry.created_at or timezone.now()).timetuple()[:6]
                info = zipfile.ZipInfo(name, date_time=date_time)
                info.compress_type = zipfile.ZIP_STORED
                with zf.open(info, mode='w', force_zip64=True) as dest:
                    _copy_stream(storage.get_object_stream(entry.key), dest)
        writer.finish()
    except Exception:
        try:
            writer.abort()
        except Exception:
            logger.exception('Failed to abort the zip upload %s', key)
        raise
    return writer.size


def _entries(transfer: Transfer) -> list[ZipEntry]:
    """Every file. An album's page doesn't show the files that aren't photos, so its zip keeps them
    in a folder of their own (issue #491)."""
    return [
        ZipEntry(
            name=file.name,
            key=file.storage_key,
            created_at=file.created_at,
            folder=OTHER_FILES_FOLDER if transfer.is_album and not album.is_photo(file) else '',
        )
        for file in transfer.files.filter(uploaded=True).order_by('name')
    ]


@task
def build_zip(transfer_id: str) -> None:
    """Build `transfer`'s "download all" zip and mark it `READY` (or `FAILED`, if anything goes
    wrong -- retriable by simply asking for the zip again, which re-claims it from `FAILED`).

    Only ever does real work for the request that actually claimed the build (`zip_status` was
    `BUILDING` because *this* task's own `ensure_zip_build_started` call put it there): an
    at-least-once redelivery of the same task, or one running for a transfer whose build already
    finished or was reset, is a no-op.
    """
    try:
        transfer = Transfer.objects.get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if transfer.zip_status != ZipStatus.BUILDING:
        return
    if transfer.is_ended:
        # Ended (deleted/expired) while this was queued: its files are already gone or going, so
        # there's nothing left to zip. Leave it as a (retriable, but pointless) failure rather
        # than block on files that no longer exist.
        Transfer.objects.filter(pk=transfer.pk, zip_status=ZipStatus.BUILDING).update(
            zip_status=ZipStatus.FAILED
        )
        return

    storage = get_storage()
    key = transfer.zip_key
    if not key:
        # Claimed by a release that didn't choose the key when claiming.
        key = new_zip_key(transfer.pk)
        Transfer.objects.filter(pk=transfer.pk, zip_status=ZipStatus.BUILDING, zip_key='').update(
            zip_key=key
        )
    mine = Transfer.objects.filter(pk=transfer.pk, zip_status=ZipStatus.BUILDING, zip_key=key)
    try:
        write_zip(storage, key, _entries(transfer))
    except Exception:
        logger.exception('Failed to build zip for transfer %s', transfer.pk)
        mine.update(zip_status=ZipStatus.FAILED)
        return

    mine.update(zip_status=ZipStatus.READY)
    fresh = Transfer.objects.get(pk=transfer.pk)
    if fresh.zip_key != key or fresh.is_ended or fresh.files_deleted_at:
        # Either this build was replaced (the files changed, or it outlived its lease and another
        # one was claimed), or the transfer ended while this build was
        # running: `services.lifecycle.delete_transfer_files`'s prefix sweep runs at end-of-life,
        # but an in-progress multipart upload isn't an object yet, so a sweep that ran *before*
        # `writer.finish()` completed it above finds nothing here to delete -- leaving this
        # freshly-written object an orphan nobody else will ever clean up. Delete it now (harmless
        # if it's already gone) and make sure `zip_status` doesn't keep claiming it's ready.
        storage.delete_object(key)
        Transfer.objects.filter(pk=transfer.pk, zip_status=ZipStatus.READY, zip_key=key).update(
            zip_status=ZipStatus.NONE, zip_key=''
        )
