"""Encrypted notes (issue #468): encrypting an existing note and changing its owner's password.

The browser encrypts and decrypts (`notes/js/note_crypto.js`); this only stores what it sends, after
checking its shape (`services.envelopes`). The password never reaches the server, so nothing here can
tell whether a key opens a text, reset a password or recover a note. Creating and saving are
`services.notes.create_note(encryption=)` and `save_note(encrypted=)`; there is no way back to a
readable note.
"""

from dataclasses import dataclass

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AccountExport, ExportStatus

from ..models import Note, NoteImage, NoteVersion, ShareLink
from . import envelopes, links, versions
from .accounts import get_account, lock_account
from .errors import NoteConflictError
from .guards import require_not_encrypted, require_writable
from .versions import Editor

ALREADY_ENCRYPTED_MESSAGE = 'This note is already encrypted.'
NOT_ENCRYPTED_MESSAGE = 'This note is not encrypted.'


@dataclass(frozen=True)
class Consequences:
    """What encrypting a note takes away, for the page that asks: earlier versions (they hold
    readable text), working share links, and the images that have to go first. `exports` is what
    stays: the "Download your data" zips that hold the readable note (they always have every
    note's text), which the owner has to delete themselves."""

    versions: int
    links: int
    images: int
    exports: int


def consequences(note: Note) -> Consequences:
    return Consequences(
        # The newest version is the note as it is now, which is not something the owner loses.
        versions=max(NoteVersion.objects.filter(note=note).count() - 1, 0),
        links=links.active_links(note).count(),
        images=NoteImage.objects.filter(note=note).count(),
        exports=AccountExport.objects.filter(
            # One finished before the note existed can't hold it.
            Q(status=ExportStatus.BUILDING)
            | Q(status=ExportStatus.READY, ready_at__gte=note.created_at),
            user=note.user_id,
        ).count(),
    )


def images_message(count: int) -> str:
    return (
        f'Remove its {count} image{"" if count == 1 else "s"} first: '
        "an encrypted note can't have images yet."
    )


def check_encryptable(note: Note) -> None:
    """The refusals of `encrypt_note` for the note's state, without locking or writing. An upload
    still in progress counts as an image."""
    require_writable(note)
    require_not_encrypted(note, ALREADY_ENCRYPTED_MESSAGE)
    images = NoteImage.objects.filter(note=note).count()
    if images:
        raise ValidationError({NON_FIELD_ERRORS: images_message(images)})


def encrypt_note(note: Note, encryption: envelopes.Encryption, *, base_version: int) -> Note:
    """Replace the note's readable text with what the browser encrypted, in one transaction with
    everything that held it: the search copy is emptied, **every version is deleted** and every
    share link revoked. `base_version` is the version the browser encrypted; another one stored
    is a `NoteConflictError` and nothing changes, so an edit made meanwhile is never lost.
    (Backups and data exports made before, and copies other people made of a shared note, still
    hold the text: the page says so.)

    Raises:
        ValidationError: the note is read-only, already encrypted or has images.
        NoteConflictError
    """
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = Note.objects.select_for_update().get(pk=note.pk)
        check_encryptable(locked)
        if base_version != locked.version:
            raise NoteConflictError(
                current_version=locked.version,
                current_title=locked.title,
                current_content=locked.content,
            )
        now = timezone.now()
        NoteVersion.objects.filter(note=locked).delete()
        ShareLink.objects.filter(note=locked, revoked_at__isnull=True).update(revoked_at=now)
        locked.content = ''
        locked.is_encrypted = True
        locked.encrypted_content = encryption.text
        locked.wrapped_key = encryption.key
        locked.version += 1
        locked.updated_at = now
        locked.save(
            update_fields=[
                'content',
                'is_encrypted',
                'encrypted_content',
                'wrapped_key',
                'version',
                'updated_at',
            ]
        )
        versions.record(locked, Editor.for_user(locked, note.user))
    return locked


def check_password_change(note: Note) -> None:
    require_writable(note)
    if not note.is_encrypted:
        raise ValidationError({NON_FIELD_ERRORS: NOT_ENCRYPTED_MESSAGE})


def change_password(note: Note, key: dict) -> Note:
    """Store the note's key wrapped with a new password (`key` as `envelopes.clean_key` returned
    it). The text and its versions aren't touched: the key inside is the same. It is not an edit,
    so neither the version nor `updated_at` moves.

    **So a new password doesn't shut out someone who already had the key** (from the old password
    or a share link) and who gets a copy of the database later; the page says so. A new key would,
    but every version would have to be encrypted again and every share link would stop working."""
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = Note.objects.select_for_update().get(pk=note.pk)
        check_password_change(locked)
        locked.wrapped_key = key
        locked.save(update_fields=['wrapped_key'])
    return locked
