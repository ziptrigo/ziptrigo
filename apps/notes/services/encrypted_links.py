"""Share links of encrypted notes (issue #468): each has a password of its own, may be opened a limited
number of times, and is read-only.

**The server never receives the link's password.** The owner's browser wraps the note's key with it
and derives an *access token* from it (`notes/js/note_crypto.js`); this stores the wrapped key and a
hash of the token. A visitor's browser asks for the password's parameters (a salt and a number of
rounds, `parameters`), derives the same token and sends it: `open_link` answers with the encrypted
text and the wrapped key only for the right one. So wrong passwords can be counted and limited, and
an opening is used up only by someone who can read the note, never by a link preview or a guess.

A stolen database still lets someone guess the password of a link offline, as it does for the
owner's: that is why both are generated from many words. It is also why the key and the hash are
**erased as soon as the link is dead**: revoked and used-up links at once, expired ones by the daily
`notes.erase_link_keys` job.

A link can delete its note with the last opening (`deletes_note`). Abuse reports go with the note, as
when its owner deletes it for good: accepted, since the text couldn't be read by staff anyway.

Lock order as everywhere: the owner's `NotesAccount` row, the note, the link.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from apps.accounts.services.timezones import local_datetime, user_today

from ..models import LinkMode, Note, NotesSettings, ShareLink
from . import envelopes, links, notices
from .accounts import get_account, lock_account
from .errors import LinkUnavailableError
from .guards import require_writable

#: The most openings a link can be given.
MAX_VIEWS_LIMIT = 1000
#: The longest expiry, in days.
MAX_EXPIRY_DAYS = 365
#: How long after the last opening a note can still be reported through the link: whoever read a
#: note that opens once has no other way to.
REPORT_WINDOW = timedelta(days=1)

NOT_ENCRYPTED_MESSAGE = 'This note is not encrypted.'
UNREADABLE_MESSAGE = 'The link could not be created. Reload the page and try again.'
#: 32 bytes in base64url without padding.
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')


def _hash(token: str) -> str:
    # The token is 256 random-looking bits already stretched by PBKDF2: a plain hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


def _clean_token(value: object) -> str:
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValidationError({NON_FIELD_ERRORS: UNREADABLE_MESSAGE})
    return value


@dataclass(frozen=True)
class NewLink:
    """A link as the owner's browser asked for it, checked."""

    label: str
    key: dict[str, Any]
    access_hash: str
    max_views: int | None
    deletes_note: bool
    expiry_days: int | None


def _clean_number(value: object, field: str, limit: int, message: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= limit:
        raise ValidationError({field: message})
    return value


def clean_new_link(
    *,
    label: object,
    key: object,
    access_token: object,
    max_views: object,
    deletes_note: object,
    expiry_days: object,
) -> NewLink:
    """The fields of a new link, or a `ValidationError`."""
    views = _clean_number(
        max_views, 'max_views', MAX_VIEWS_LIMIT, 'Choose how many times it can be opened.'
    )
    if type(deletes_note) is not bool or (deletes_note and views is None):
        raise ValidationError(
            {'deletes_note': 'Deleting the note needs a limit on how often it can be opened.'}
        )
    return NewLink(
        label=links.clean_label(label),
        key=envelopes.clean_key(key),
        access_hash=_hash(_clean_token(access_token)),
        max_views=views,
        deletes_note=deletes_note,
        expiry_days=_clean_number(
            expiry_days, 'expires_on', MAX_EXPIRY_DAYS, 'Choose when the link expires.'
        ),
    )


def check_shareable(note: Note) -> None:
    """The refusals of `create_link` for the note's state and the cap, without locks or writes."""
    require_writable(note)
    if not note.is_encrypted:
        raise ValidationError({NON_FIELD_ERRORS: NOT_ENCRYPTED_MESSAGE})
    links.check_cap(note, NotesSettings.load())


def create_link(note: Note, new: NewLink) -> ShareLink:
    """Make a link. It expires at the end of the day `expiry_days` from today in the owner's
    zone."""
    get_account(note.user)
    with transaction.atomic():
        lock_account(note.user_id)
        locked = Note.objects.select_for_update().get(pk=note.pk)
        locked.user = note.user
        check_shareable(locked)
        expires_at = None
        if new.expiry_days is not None:
            day = user_today(note.user) + timedelta(days=new.expiry_days)
            expires_at = local_datetime(note.user, day, time(23, 59, 59))
        return ShareLink.objects.create(
            note=locked,
            code=links.new_code(),
            mode=LinkMode.READ,
            label=new.label,
            wrapped_key=new.key,
            access_hash=new.access_hash,
            max_views=new.max_views,
            deletes_note=new.deletes_note,
            expires_at=expires_at,
        )


# -- A visitor ---------------------------------------------------------------------------------


def _note_is_shown(note: Note) -> bool:
    return note.is_encrypted and not (note.is_trashed or note.is_locked or note.is_taken_down)


def is_openable(link: ShareLink) -> bool:
    """Whether the link of an encrypted note works now (`links.is_available`'s counterpart)."""
    return link.is_active() and link.wrapped_key is not None and _note_is_shown(link.note)


def is_reportable(link: ShareLink) -> bool:
    """Whether the note can be reported through the link: while it works, and for a day after its
    last opening."""
    if is_openable(link):
        return True
    return (
        link.is_used_up
        and not link.is_revoked
        and link.last_viewed_at is not None
        and link.last_viewed_at > timezone.now() - REPORT_WINDOW
        and _note_is_shown(link.note)
    )


def parameters(link: ShareLink) -> dict[str, Any]:
    """What the visitor's browser needs to turn the password into the token: a salt and a number of
    rounds, which are not secret. The key itself is not handed out before the token matches."""
    assert link.wrapped_key is not None
    return link.wrapped_key['kdf']


def check_token(link: ShareLink, token: object) -> bool:
    if not link.access_hash or not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return False
    return constant_time_compare(_hash(token), link.access_hash)


@dataclass(frozen=True)
class Opened:
    """What a visitor with the right password gets."""

    title: str
    text: dict[str, Any]
    key: dict[str, Any]
    views_left: int | None
    note_deleted: bool


def open_link(link: ShareLink) -> Opened:
    """Use up one opening and return the encrypted note. The caller has checked the token against
    `link`; whether the link still works, with that same password, is decided again here under
    the locks, so of two people opening it for the last time exactly one succeeds. The last
    opening erases the link's key and, if the owner chose so, deletes the note for good, its
    versions and other links included.

    Raises:
        LinkUnavailableError
    """
    owner = link.note.user
    get_account(owner)
    with transaction.atomic():
        lock_account(owner.pk)
        note = Note.objects.select_for_update().filter(pk=link.note_id).first()
        fresh = ShareLink.objects.select_for_update().filter(pk=link.pk).first()
        if note is None or fresh is None:
            raise LinkUnavailableError
        fresh.note = note
        if not is_openable(fresh) or fresh.access_hash != link.access_hash:
            raise LinkUnavailableError
        assert note.encrypted_content is not None and fresh.wrapped_key is not None
        fresh.view_count += 1
        fresh.last_viewed_at = timezone.now()
        last = fresh.is_used_up
        opened = Opened(
            title=note.title,
            text=note.encrypted_content,
            key=fresh.wrapped_key,
            views_left=fresh.views_left,
            note_deleted=last and fresh.deletes_note,
        )
        if opened.note_deleted:
            note.delete()  # an encrypted note has no images, so nothing is left in storage
            notices.notify_opened(owner, link.pk, None, opened.title, fresh.label)
            notices.clear_locked(link.note.user_id, link.note_id)
        else:
            if last:
                fresh.wrapped_key, fresh.access_hash = None, ''
            fresh.save(update_fields=['view_count', 'last_viewed_at', 'wrapped_key', 'access_hash'])
            if last:
                notices.notify_opened(owner, link.pk, note.pk, opened.title, fresh.label)
    return opened


# -- Dead links ----------------------------------------------------------------------------------


def erase_dead_keys(now: datetime | None = None) -> int:
    """Erase the key and the token's hash of every link that can't be opened any more (the daily
    job; revoking and the last opening do it at once). Returns how many."""
    dead = (
        Q(revoked_at__isnull=False)
        | Q(expires_at__lte=now or timezone.now())
        | Q(max_views__isnull=False, view_count__gte=F('max_views'))
    )
    return ShareLink.objects.filter(dead, wrapped_key__isnull=False).update(
        wrapped_key=None, access_hash=''
    )
