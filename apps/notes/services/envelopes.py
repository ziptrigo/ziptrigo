"""The shape of what the browser sends for an encrypted note (issue #468), checked before it is stored.

`notes/js/note_crypto.js` makes these values and describes them. The server can't tell whether they
decrypt to anything (only the password can), but it can refuse what is certainly wrong: another
version, a missing part, a length no encryption gives, fewer rounds than the browser would accept
again. Only the known keys are kept, so nothing else can be stored along with them.

    a text         {v: 1, alg: 'A256GCM', iv, ct}
    a wrapped key  {v: 1, alg: 'A256GCM', kdf: {kdf: 'PBKDF2-SHA256', iterations, salt}, iv, ct}
"""

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError

from ..limits import CONTENT_MAX

VERSION = 1
ALGORITHM = 'A256GCM'
KDF = 'PBKDF2-SHA256'
ITERATIONS_MIN = 600_000
ITERATIONS_MAX = 10_000_000
IV_BYTES = 12
TAG_BYTES = 16
KEY_BYTES = 32
PAD_BLOCK = 256
#: The longest text the browser lets through (`CONTENT_MAX` UTF-16 units, at most 3 bytes each in
#: UTF-8), padded, with the tag.
TEXT_BYTES_MAX = ((CONTENT_MAX * 3) // PAD_BLOCK + 1) * PAD_BLOCK + TAG_BYTES

_BASE64URL = re.compile(r'[A-Za-z0-9_-]*')
UNREADABLE_MESSAGE = 'The encrypted text could not be read. Reload the page and try again.'
TOO_LONG_MESSAGE = f'Keep the note to {CONTENT_MAX:,} characters or fewer.'


@dataclass(frozen=True)
class Encryption:
    """An encrypted text and its key, wrapped with the owner's password (both already checked)."""

    text: dict[str, Any]
    key: dict[str, Any]


def _refuse(message: str = UNREADABLE_MESSAGE) -> ValidationError:
    return ValidationError({'content': message})


def _bytes(value: object) -> bytes:
    if not isinstance(value, str) or not _BASE64URL.fullmatch(value):
        raise _refuse()
    try:
        return base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))
    except binascii.Error, ValueError:
        raise _refuse() from None


def _envelope(value: object, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise _refuse()
    # `1.0` and `True` equal 1 in Python, and the browser would refuse both.
    if type(value['v']) is not int or value['v'] != VERSION or value['alg'] != ALGORITHM:
        raise _refuse()
    if len(_bytes(value['iv'])) != IV_BYTES:
        raise _refuse()
    return value


def clean_text(value: object) -> dict[str, Any]:
    """An encrypted text, or a `ValidationError` on `content`."""
    stored = _envelope(value, {'v', 'alg', 'iv', 'ct'})
    # Before decoding: base64 is a third longer than its bytes.
    if isinstance(stored['ct'], str) and len(stored['ct']) > TEXT_BYTES_MAX * 4 // 3 + 4:
        raise _refuse(TOO_LONG_MESSAGE)
    size = len(_bytes(stored['ct'])) - TAG_BYTES
    if size < PAD_BLOCK or size % PAD_BLOCK:
        raise _refuse()
    return {name: stored[name] for name in ('v', 'alg', 'iv', 'ct')}


def clean_key(value: object) -> dict[str, Any]:
    """A wrapped key, or a `ValidationError` on `content`."""
    stored = _envelope(value, {'v', 'alg', 'kdf', 'iv', 'ct'})
    if len(_bytes(stored['ct'])) != KEY_BYTES + TAG_BYTES:
        raise _refuse()
    kdf = stored['kdf']
    if not isinstance(kdf, dict) or set(kdf) != {'kdf', 'iterations', 'salt'} or kdf['kdf'] != KDF:
        raise _refuse()
    rounds = kdf['iterations']
    if type(rounds) is not int or not ITERATIONS_MIN <= rounds <= ITERATIONS_MAX:
        raise _refuse()
    if not 16 <= len(_bytes(kdf['salt'])) <= 64:
        raise _refuse()
    return {
        'v': stored['v'],
        'alg': stored['alg'],
        'kdf': {name: kdf[name] for name in ('kdf', 'iterations', 'salt')},
        'iv': stored['iv'],
        'ct': stored['ct'],
    }


def clean_encryption(text: object, key: object) -> Encryption:
    return Encryption(text=clean_text(text), key=clean_key(key))
