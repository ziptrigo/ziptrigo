"""Encrypted notes for the tests: envelopes of the right shape, and real ones where a test opens them
(`crypto_reference`, slow on purpose)."""

import secrets

from apps.accounts.models import User

from ..models import Note
from ..services import create_note
from ..services.envelopes import Encryption
from . import crypto_reference as reference


def fake_text(size: int = 256) -> dict:
    """An encrypted text of `size` padded bytes that nothing opens."""
    return {
        'v': 1,
        'alg': 'A256GCM',
        'iv': reference.b64(secrets.token_bytes(12)),
        'ct': reference.b64(secrets.token_bytes(size + 16)),
    }


def fake_key(**kdf) -> dict:
    parameters = {
        'kdf': 'PBKDF2-SHA256',
        'iterations': 600_000,
        'salt': reference.b64(secrets.token_bytes(16)),
    }
    return {
        'v': 1,
        'alg': 'A256GCM',
        'kdf': {**parameters, **kdf},
        'iv': reference.b64(secrets.token_bytes(12)),
        'ct': reference.b64(secrets.token_bytes(48)),
    }


def make_encrypted(user: User, title: str = 'Office Wi-Fi', **options) -> Note:
    """An encrypted note made by the service (so with its version 1)."""
    return create_note(
        user, title=title, encryption=Encryption(text=fake_text(), key=fake_key()), **options
    )


def really_encrypt(text: str, password: str) -> tuple[dict, dict]:
    """`(encrypted text, wrapped key)` as the browser would make them."""
    note_key = secrets.token_bytes(32)
    kdf = fake_key()['kdf']
    return (
        reference.encrypt_text(note_key, text, secrets.token_bytes(12)),
        reference.wrap(note_key, password, kdf, secrets.token_bytes(12)),
    )
