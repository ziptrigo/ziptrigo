"""Decrypting an encrypted note on this computer, for the Notes CLI (issue #468).

The format is described in `apps/notes/static/notes/js/note_crypto.js`, which writes it in the
browser; this only reads it. Nothing here talks to the site: the password never leaves the machine.
What the API returned is not trusted: another version, or fewer rounds than the browser uses, is
refused rather than tried.
"""

import base64
import hashlib
import hmac
import unicodedata

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ITERATIONS_MIN = 600_000
ITERATIONS_MAX = 10_000_000
PAD_BLOCK = 256


class NoteCryptoError(Exception):
    """Why a note could not be decrypted, in words for the person."""


class WrongPassword(NoteCryptoError):
    def __init__(self) -> None:
        super().__init__('That password does not open this note.')


class Unsupported(NoteCryptoError):
    def __init__(self) -> None:
        super().__init__(
            'This note is encrypted in a way this version of the command line does not know: open '
            'it on the website.'
        )


class Damaged(NoteCryptoError):
    def __init__(self) -> None:
        super().__init__('This note could not be decrypted: what is stored is damaged.')


def _unb64(text: str) -> bytes:
    return base64.b64decode(text + '=' * (-len(text) % 4), altchars=b'-_', validate=True)


def _check_format(envelope: dict) -> None:
    if (envelope['v'], envelope['alg']) != (1, 'A256GCM'):
        raise Unsupported


def _wrapping_key(password: str, kdf: dict) -> bytes:
    if kdf['kdf'] != 'PBKDF2-SHA256' or not ITERATIONS_MIN <= kdf['iterations'] <= ITERATIONS_MAX:
        raise Unsupported
    typed = unicodedata.normalize('NFKC', password).encode()
    master = hashlib.pbkdf2_hmac('sha256', typed, _unb64(kdf['salt']), kdf['iterations'])
    # HKDF-SHA256 for one block, with no salt (RFC 5869).
    pseudorandom = hmac.digest(bytes(32), master, 'sha256')
    return hmac.digest(pseudorandom, b'ziptrigo/notes/v1/wrapping-key\x01', 'sha256')


def decrypt_note(encrypted: dict, wrapped: dict, password: str) -> str:
    """The text of a note, from its `encrypted_content` and `wrapped_key`.

    Raises:
        NoteCryptoError: `WrongPassword`, `Unsupported` or `Damaged`.
    """
    try:
        _check_format(wrapped)
        _check_format(encrypted)
        kdf = wrapped['kdf']
        label = f'ziptrigo/notes/v1/key|{kdf["kdf"]}|{kdf["iterations"]}|{kdf["salt"]}'
        opener = AESGCM(_wrapping_key(password, kdf))
        try:
            key = opener.decrypt(_unb64(wrapped['iv']), _unb64(wrapped['ct']), label.encode())
        except InvalidTag:
            raise WrongPassword from None
        padded = AESGCM(key).decrypt(
            _unb64(encrypted['iv']), _unb64(encrypted['ct']), b'ziptrigo/notes/v1/text'
        )
        body = padded.rstrip(b'\x00')
        if len(padded) % PAD_BLOCK or body[-1:] != b'\x80':
            raise Damaged
        return body[:-1].decode()
    except InvalidTag, KeyError, TypeError, ValueError:
        raise Damaged from None
