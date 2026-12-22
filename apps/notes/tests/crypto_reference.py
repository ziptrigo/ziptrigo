"""An independent implementation of the encryption of encrypted notes (issue #468), for the tests.

`notes/js/note_crypto.js` is what runs in the browser; this is the same format written again from its
description with the `cryptography` package, so a mistake in one is a disagreement between the two.
Nothing on the site uses it: the server never encrypts or decrypts a note.

`python -m apps.notes.tests.crypto_reference` prints `crypto_vectors.json` again. **The vectors must
never change**: notes encrypted with version 1 have to stay readable. A new version gets new vectors
next to them.
"""

import base64
import json
import unicodedata
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

VECTORS = Path(__file__).with_name('crypto_vectors.json')
ITERATIONS = 600_000
PAD_BLOCK = 256


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def pad(text: str) -> bytes:
    data = text.encode() + b'\x80'
    return data + bytes(-len(data) % PAD_BLOCK)


def unpad(data: bytes) -> str:
    body = data.rstrip(b'\x00')
    assert body[-1:] == b'\x80' and len(data) % PAD_BLOCK == 0
    return body[:-1].decode()


def derive(password: str, kdf: dict) -> tuple[bytes, str]:
    """The wrapping key and the access token of a password."""
    assert kdf['kdf'] == 'PBKDF2-SHA256'
    typed = unicodedata.normalize('NFKC', password).encode()
    master = PBKDF2HMAC(SHA256(), 32, unb64(kdf['salt']), kdf['iterations']).derive(typed)

    def expand(label: str) -> bytes:
        return HKDF(SHA256(), 32, None, f'ziptrigo/notes/v1/{label}'.encode()).derive(master)

    return expand('wrapping-key'), b64(expand('access-token'))


def key_label(kdf: dict) -> bytes:
    return f'ziptrigo/notes/v1/key|{kdf["kdf"]}|{kdf["iterations"]}|{kdf["salt"]}'.encode()


def encrypt_text(note_key: bytes, text: str, iv: bytes) -> dict:
    ct = AESGCM(note_key).encrypt(iv, pad(text), b'ziptrigo/notes/v1/text')
    return {'v': 1, 'alg': 'A256GCM', 'iv': b64(iv), 'ct': b64(ct)}


def decrypt_text(note_key: bytes, stored: dict) -> str:
    assert (stored['v'], stored['alg']) == (1, 'A256GCM')
    return unpad(
        AESGCM(note_key).decrypt(
            unb64(stored['iv']), unb64(stored['ct']), b'ziptrigo/notes/v1/text'
        )
    )


def wrap(note_key: bytes, password: str, kdf: dict, iv: bytes) -> dict:
    ct = AESGCM(derive(password, kdf)[0]).encrypt(iv, note_key, key_label(kdf))
    return {'v': 1, 'alg': 'A256GCM', 'kdf': kdf, 'iv': b64(iv), 'ct': b64(ct)}


def unwrap(wrapped: dict, password: str) -> bytes:
    key = derive(password, wrapped['kdf'])[0]
    return AESGCM(key).decrypt(
        unb64(wrapped['iv']), unb64(wrapped['ct']), key_label(wrapped['kdf'])
    )


#: What each vector is for, its password and its text. The keys, salts and IVs are fixed bytes made
#: from its position: fine for a test, never for a note.
CASES = [
    ('a plain secret', 'copper-lantern-river-oboe-thistle', 'Wi-Fi password: example-only-4821'),
    ('an empty note', 'copper-lantern-river-oboe-thistle', ''),
    ('one byte short of a block', 'a password of 12+', 'x' * (PAD_BLOCK - 1)),
    ('exactly a block, which needs another for the padding', 'a password of 12+', 'x' * PAD_BLOCK),
    (
        'accents and emoji',
        'cora\u00e7\u00e3o-e-caf\u00e9',
        'S\u00e3o Jo\u00e3o \U0001f511\r\n\tfim\n',
    ),
    ('a text ending in zeros and starting with a BOM', 'spaces  matter ', '\ufeffx\x00\x00'),
]


def make_vectors() -> list[dict]:
    vectors = []
    for index, (name, password, text) in enumerate(CASES):
        note_key = bytes((index * 16 + n) % 256 for n in range(32))
        kdf = {
            'kdf': 'PBKDF2-SHA256',
            'iterations': ITERATIONS + index,
            'salt': b64(bytes([0xA0 + index]) * 16),
        }
        vectors.append(
            {
                'name': name,
                'password': password,
                'text': text,
                'note_key': b64(note_key),
                'access_token': derive(password, kdf)[1],
                'wrapped': wrap(note_key, password, kdf, bytes([0xB0 + index]) * 12),
                'encrypted': encrypt_text(note_key, text, bytes([0xC0 + index]) * 12),
            }
        )
    return vectors


if __name__ == '__main__':
    print(json.dumps(make_vectors(), indent=2, ensure_ascii=True))
