"""Removing one file from a transfer that is already in use: a file request (`request_upload`) or a
sent transfer being edited (`editing`). A draft's files go through `uploads.remove_file`.

The rows change under the transfer's row lock; the storage calls follow the commit and are best
effort. What a failed one leaves is not billed, and goes with the transfer's prefix when it ends.
"""

import logging
from collections.abc import Callable

from django.db import transaction

from ..models import DownloadEvent, PreviewStatus, Transfer, TransferFile
from . import album, album_zip, renditions, uploads
from .storage import S3Storage, get_storage
from .zip import invalidate_zip

logger = logging.getLogger(__name__)


def delete_object(key: str, storage: S3Storage) -> None:
    try:
        storage.delete_object(key)
    except Exception:
        logger.exception('Could not delete the object %s', key)


def discard_upload(file: TransferFile, storage: S3Storage) -> None:
    """Delete what S3 assembled for an upload that was refused. Not when another request completed
    this very upload meanwhile (a retry whose first answer was lost): the object is the file."""
    if not TransferFile.objects.filter(pk=file.pk, uploaded=True).exists():
        delete_object(file.storage_key, storage)


def remove(
    transfer: Transfer,
    file: TransferFile,
    *,
    check: Callable[[Transfer, TransferFile], None] | None = None,
    storage: S3Storage | None = None,
) -> None:
    """Remove `file`, unless `check(locked transfer, fresh file)` raises: called under the lock, so
    what it decides on can't change. A file already gone is no error.

    With the row go its copies in an album, what they are billed for, and every zip that holds it.
    The download log keeps its name."""
    storage = storage or get_storage()
    with transaction.atomic():
        locked = Transfer.objects.select_for_update().get(pk=transfer.pk)
        fresh = TransferFile.objects.filter(pk=file.pk, transfer=locked).first()
        if fresh is None:
            return
        if check is not None:
            check(locked, fresh)
        key, upload_id, uploaded = fresh.storage_key, fresh.upload_id, fresh.uploaded
        previews = (
            renditions.preview_prefix(locked.pk, fresh.pk)
            if fresh.preview_status in (PreviewStatus.READY, PreviewStatus.BUILDING)
            else ''
        )
        had_copies = album.forget_photo(locked.pk, fresh.pk)
        album_zip.forget_with_file(locked, fresh.pk, storage=storage)
        DownloadEvent.objects.filter(file=fresh).update(file_name=fresh.name)
        fresh.delete()
        if uploaded:
            uploads.refresh_size(locked)
            invalidate_zip(locked, storage=storage)
    transfer.size_bytes = locked.size_bytes
    if upload_id:
        try:
            storage.abort_multipart_upload(key, upload_id)
        except Exception:
            logger.exception('Could not abort the unfinished upload of %s', key)
    if uploaded:
        delete_object(key, storage)
    if had_copies:
        album.delete_copies(locked.pk, file.pk, storage=storage)
    if previews:
        # A build still running deletes its own output when it finds the row gone.
        try:
            storage.delete_prefix(previews)
        except Exception:
            logger.exception('Could not delete the preview pages under %s', previews)
