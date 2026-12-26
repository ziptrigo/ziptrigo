"""The cover of a photo album in the recipient's email (issue #491).

The email links to `/t/<slug>/cover.jpg`, which is made when it is asked for: a send doesn't wait
for the photos, so at that moment there may be no copy to make it from. It comes from the cover's
low-res copy, never the original, and is a JPEG because some mail apps show no WebP.

**An album with a password has no cover**, in the email or at the address, whoever asks: a mail
app can't enter one.
"""

import io
import logging

from django.core.cache import cache
from PIL import Image

from ..models import Transfer
from . import album, album_choices
from .album_render import LOW_MAX_SIDE_PX
from .storage import S3Storage, get_storage

logger = logging.getLogger(__name__)

#: Twice the width the email shows it at, for sharp screens.
MAX_WIDTH_PX = 1200
QUALITY = 80
#: One email goes to many people, who open it at about the same time.
CACHE_SECONDS = 300


def is_expected(transfer: Transfer) -> bool:
    """Whether the email should have a cover: one can be made now, or once a photo is ready."""
    return not transfer.password_hash and any(
        album_choices.tile_state(photo) != 'none'
        for photo in album_choices.ordered_photos(transfer)
    )


def render(transfer: Transfer, *, storage: S3Storage | None = None) -> bytes | None:
    """The cover as a JPEG, or `None` when there is none to show (yet). While the cover itself is
    being prepared, the first photo that is ready stands in for it."""
    if not transfer.is_album or transfer.password_hash:
        return None
    photos = album_choices.ordered_photos(transfer)
    ready = [photo for photo in photos if album_choices.tile_state(photo) == 'ready']
    if not ready:
        return None
    chosen = album_choices.cover_photo(transfer, photos)
    cover = next((photo for photo in ready if photo == chosen), ready[0])
    # A copy never changes, and who may see it was decided above and by the caller.
    key = f'ft-album-cover:{cover.file_id}'
    if (made := cache.get(key)) is not None:
        return made
    try:
        data = (storage or get_storage()).get_object_bytes(
            album.low_key(transfer.pk, cover.file_id), max_bytes=album.MAX_LOW_BYTES
        )
        made = _jpeg(data)
    except Exception:
        logger.exception('Could not make the cover of album %s', transfer.pk)
        return None
    cache.set(key, made, CACHE_SECONDS)
    return made


def _jpeg(data: bytes) -> bytes:
    # Our own copy, but made by a process that had just decoded a stranger's file.
    image = Image.open(io.BytesIO(data), formats=('WEBP',))
    if max(image.size) > LOW_MAX_SIDE_PX:
        raise ValueError('The low-res copy is larger than one can be.')
    if image.mode == 'RGBA':
        page = Image.new('RGB', image.size, 'white')
        page.paste(image, mask=image.getchannel('A'))
        image = page
    image = image.convert('RGB')
    width, height = image.size
    shown = min(height, max(1, width * 3 // 4))  # A tall photo would push the text off the screen.
    top = (height - shown) // 2
    image = image.crop((0, top, width, top + shown))
    image.thumbnail((MAX_WIDTH_PX, MAX_WIDTH_PX), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=QUALITY, optimize=True)
    return out.getvalue()
