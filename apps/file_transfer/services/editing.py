"""Changing what a transfer holds after it was sent: adding and removing files and, for a photo album,
the order and the cover. (Its title and message are `actions.set_details`.)

Only while the link works (`require_editable`): a send that is active and not on hold. Every change is
decided again and written under the transfer's row lock, and is what people with the link see from
then on. Nobody is emailed; `actions.email_recipients_again` is the sender's to press.

**Adding a file** is publishing, like sending: the block list, the limits of a send over all of the
transfer's files, and the balance a send needs. It uploads as a request's does (`request_upload`):
S3 assembles it outside the lock, and one that finishes when the transfer can no longer be changed is
deleted again. `size_bytes` follows the files, so the daily storage charge does too, and an album's
new photo gets its copies (`album.add_to_sent`) in the same transaction.

**Removing one** is for good. The last file stays, and so does an album's last photo: a page with
nothing on it is a transfer to delete.
"""

from collections.abc import Generator
from contextlib import contextmanager
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.billing.services import get_balance

from ..models import FileTransferSettings, Transfer, TransferFile
from . import album, album_choices, file_removal, limits, uploads
from .actions import _require_not_held
from .blocklist import check_not_blocked
from .downloads import is_available
from .send import MIN_BALANCE_TO_SEND
from .storage import S3Storage, get_storage
from .zip import invalidate_zip

NOT_ACTIVE_MESSAGE = 'Files can only be changed while the transfer is active.'
NOT_ALBUM_MESSAGE = 'This transfer is not a photo album.'
LAST_FILE_MESSAGE = (
    'A transfer needs at least one file. Add another one first, or delete the whole transfer.'
)
LAST_PHOTO_MESSAGE = (
    'An album needs at least one photo. Add another one first, or delete the whole transfer.'
)
NO_CREDITS_MESSAGE = f'You need at least {MIN_BALANCE_TO_SEND} credit to add files.'
GONE_MESSAGE = 'This file is no longer being uploaded.'


def is_editable(transfer: Transfer) -> bool:
    return not transfer.is_request and transfer.owner_id is not None and is_available(transfer)


def require_editable(transfer: Transfer) -> None:
    """Raises `TransferHeldError` while on hold, else `ValidationError` unless its link works."""
    _require_not_held(transfer)
    if not is_editable(transfer):
        raise ValidationError(NOT_ACTIVE_MESSAGE)


# -- Files -----------------------------------------------------------------------------------------


def add_file(
    transfer: Transfer,
    name: str,
    size: int,
    *,
    ip: str | None = None,
    client_last_modified: int | None = None,
    storage: S3Storage | None = None,
) -> TransferFile:
    """Register a file on a sent transfer and start its upload; the caller still needs
    `uploads.presign_parts`.

    Raises:
        ValidationError: the transfer can't be changed, the file is empty or over a limit, or the
            balance is under what sending needs.
        blocklist.BlockedSenderError: the owner's email or this IP is on the block list.
    """
    require_editable(transfer)
    owner = transfer.owner
    assert owner is not None  # `is_editable`
    check_not_blocked(email=owner.email, ip=ip)
    name = limits.validate_filename(name)
    if get_balance(owner) < MIN_BALANCE_TO_SEND:
        raise ValidationError(NO_CREDITS_MESSAGE)
    settings_row = FileTransferSettings.load()
    with transaction.atomic():
        locked = Transfer.objects.select_for_update().get(pk=transfer.pk)
        require_editable(locked)
        limits.validate_new_file(locked, size, settings_row)
        return uploads.start_file(
            locked, name, size, client_last_modified=client_last_modified, storage=storage
        )


def presign_parts(
    transfer: Transfer, file: TransferFile, parts: list[dict], *, storage: S3Storage | None = None
) -> dict[int, str]:
    require_editable(transfer)
    return uploads.presign_parts(file, parts, storage=storage)


def resume_file(
    transfer: Transfer, file: TransferFile, *, storage: S3Storage | None = None
) -> tuple[TransferFile, list[dict], bool]:
    require_editable(transfer)
    return uploads.resume_upload(file, storage=storage)


def complete_file(
    transfer: Transfer,
    file: TransferFile,
    parts: list[dict],
    *,
    ip: str | None = None,
    storage: S3Storage | None = None,
) -> TransferFile:
    """Complete an upload; from then on the file is on the page. Raises as `add_file`, and
    `ValidationError` when S3 refuses it or the file was removed meanwhile."""
    require_editable(transfer)
    check_not_blocked(email=transfer.owner.email if transfer.owner else None, ip=ip)
    storage = storage or get_storage()
    fresh = TransferFile.objects.filter(pk=file.pk, transfer=transfer, uploaded=False).first()
    if fresh is None:
        raise ValidationError(GONE_MESSAGE)
    upload_id = fresh.upload_id
    info = uploads.finish_upload_in_storage(fresh, parts, storage=storage)

    refused: ValidationError | None = None
    with transaction.atomic():
        locked = Transfer.objects.select_for_update().get(pk=transfer.pk)
        try:
            require_editable(locked)
        except ValidationError as exc:
            # Ended, disabled or held while S3 was working: the row would never be uploaded.
            refused = exc
            TransferFile.objects.filter(pk=fresh.pk, uploaded=False).delete()
        else:
            if uploads.record_upload(locked, fresh, upload_id, info, timezone.now()):
                uploads.refresh_size(locked)
                invalidate_zip(locked, storage=storage)
                album.add_to_sent(locked)
            else:
                refused = ValidationError(GONE_MESSAGE)
    if refused is not None:
        # Not when another request completed this very upload: the object is the file.
        if not TransferFile.objects.filter(pk=fresh.pk, uploaded=True).exists():
            file_removal.delete_object(fresh.storage_key, storage)
        raise refused
    return fresh


def _check_not_last(locked: Transfer, file: TransferFile) -> None:
    require_editable(locked)
    if not file.uploaded:
        return
    others = locked.files.filter(uploaded=True).exclude(pk=file.pk)
    if locked.is_album and album.is_photo(file):
        if not others.filter(photo_type__in=album.PHOTO_TYPES).exists():
            raise ValidationError(LAST_PHOTO_MESSAGE)
    elif not others.exists():
        raise ValidationError(LAST_FILE_MESSAGE)


def remove_file(
    transfer: Transfer, file: TransferFile, *, storage: S3Storage | None = None
) -> None:
    """Remove a file for good, or an upload that isn't finished. A removed cover makes the first photo
    the cover. Raises `ValidationError` for the last file, or an album's last photo."""
    require_editable(transfer)
    file_removal.remove(transfer, file, check=_check_not_last, storage=storage)


# -- A photo album's order and cover ----------------------------------------------------------------


@contextmanager
def _sent_album(transfer: Transfer) -> Generator[Transfer]:
    with transaction.atomic():
        locked = Transfer.objects.select_for_update().get(pk=transfer.pk)
        require_editable(locked)
        if not locked.is_album:
            raise ValidationError(NOT_ALBUM_MESSAGE)
        yield locked


def set_sort(transfer: Transfer, sort: str) -> None:
    with _sent_album(transfer) as locked:
        album_choices.apply_sort(locked, sort)


def set_order(transfer: Transfer, file_ids: list[UUID]) -> None:
    with _sent_album(transfer) as locked:
        album_choices.apply_order(locked, file_ids)


def set_cover(transfer: Transfer, file_id: UUID | None) -> None:
    with _sent_album(transfer) as locked:
        album_choices.apply_cover(locked, file_id)
