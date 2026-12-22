"""A share link's optional password (issue #468): set by the note's owner, asked of every visitor
before anything of the note is shown.

It guards the *link*: the note is stored as usual and its owner never needs the password. Stored
hashed with Django's own password hasher, like Short URLs' and file transfer's. A visitor who
enters it correctly is remembered in their session *for that link*; the session holds a
fingerprint of the hash rather than a bare flag, so changing or removing the password locks out
everyone who had entered the old one.
"""

from collections.abc import Callable

from django.contrib.auth.hashers import check_password as _check_password
from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.core import ratelimit
from apps.core.ratelimit import RateLimitResult

from ..models import ShareLink

MAX_PASSWORD_LENGTH = 128

#: The session key: `{link id: fingerprint}`. Kept to the last `MAX_REMEMBERED` links so a visitor
#: who opens many protected links can't grow their session without bound.
SESSION_KEY = 'notes_unlocked'
MAX_REMEMBERED = 100


def clean_password(raw: str) -> str:
    """The password as given (spaces included), or a `ValidationError` on `password`: it must have
    something other than spaces in it and at most `MAX_PASSWORD_LENGTH` characters."""
    if not raw.strip():
        raise ValidationError({'password': 'Enter a password.'})
    if len(raw) > MAX_PASSWORD_LENGTH:
        raise ValidationError({'password': f'Use at most {MAX_PASSWORD_LENGTH} characters.'})
    return raw


def hash_password(raw: str) -> str:
    return make_password(clean_password(raw))


def check_password(link: ShareLink, raw: str) -> bool:
    """Whether `raw` is the link's password (False for a link without one, or for an over-long
    guess, which is refused before it is hashed)."""
    if not link.password_hash or len(raw) > MAX_PASSWORD_LENGTH:
        return False
    return _check_password(raw, link.password_hash)


def try_password(request, link: ShareLink, raw: str) -> tuple[bool, RateLimitResult | None]:
    """One attempt at the link's password, rate limited: `(right, limited)`, where `limited` is the
    result that refused the attempt (the password was then not even checked) or `None`.

    `NOTES_PASSWORD_IP` is strict and counts every attempt; `NOTES_PASSWORD_LINK` is looser, spans
    every address and counts only *wrong* passwords (peeked before the attempt, hit after it
    fails). Accepted: someone who has the link and guesses from several addresses can use that up,
    and then the right password has to wait too, for at most ten minutes. Shared by the
    website and the JWT API, so one surface can't double the other's budget."""
    return attempt(request, link, lambda: check_password(link, raw))


def attempt(
    request, link: ShareLink, check: Callable[[], bool]
) -> tuple[bool, RateLimitResult | None]:
    """`try_password` for any way of checking: a link of an encrypted note checks the token made
    from its password (`encrypted_links.check_token`) under the same two limits."""
    limited = ratelimit.hit_ip(request, 'NOTES_PASSWORD_IP')
    if limited.allowed:
        limited = ratelimit.peek_value(str(link.pk), 'NOTES_PASSWORD_LINK')
    if not limited.allowed:
        return False, limited
    if check():
        return True, None
    ratelimit.hit_value(str(link.pk), 'NOTES_PASSWORD_LINK')
    return False, None


def _fingerprint(password_hash: str) -> str:
    return salted_hmac('notes.link_unlock', password_hash, algorithm='sha256').hexdigest()


def is_unlocked(session, link: ShareLink) -> bool:
    """Whether this session may see the note: the link has no password (the session is then not
    even read), or its *current* one was entered."""
    if not link.password_hash:
        return True
    remembered = session.get(SESSION_KEY)
    if not isinstance(remembered, dict):
        return False
    return constant_time_compare(
        str(remembered.get(str(link.pk), '')), _fingerprint(link.password_hash)
    )


def unlock(session, link: ShareLink) -> None:
    """Remember in `session` that `link`'s password was entered correctly."""
    remembered = session.get(SESSION_KEY)
    remembered = dict(remembered) if isinstance(remembered, dict) else {}
    remembered.pop(str(link.pk), None)  # re-insert last, so it is the newest
    remembered[str(link.pk)] = _fingerprint(link.password_hash)
    while len(remembered) > MAX_REMEMBERED:
        del remembered[next(iter(remembered))]
    session[SESSION_KEY] = remembered
