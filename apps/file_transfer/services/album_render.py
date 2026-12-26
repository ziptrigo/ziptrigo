"""Making a photo album's copies of one photo (issue #491): a low-res WebP, a thumbnail and the
few facts read from its EXIF.

Like `rendition_render`, this file is **both** a library (`render`, called in-process by the tests
and when the sandbox is off) **and the script the sandboxed child runs** (`python -I
album_render.py`), so it has no relative import that the child needs and nothing of the project:
only Pillow and `pillow-heif`. The child side of the protocol (limits, the marker, the reply
stream) is `rendition_render`'s, loaded by its path there; the parent side (the budget, how the
child's death is read) is `renditions.run_sandboxed`, and `services.album` owns the state.

**What is produced**, from one decode of a JPEG (multi-picture ones included), PNG, WebP, GIF (the
first frame) or HEIC:

- `low`: a WebP, quality `LOW_QUALITY`, longest side at most `LOW_MAX_SIDE_PX`, never enlarged;
- `thumb`: the same at `THUMB_MAX_SIDE_PX` and `THUMB_QUALITY`;
- `width` / `height` of the **original**, after its orientation;
- `taken_at` (the camera's own wall clock as ISO text, never converted between time zones), `info`
  (camera, lens, exposure) and `has_location` (whether it says where it was taken; the
  coordinates themselves are never read out).

Both copies are **converted to sRGB before the colour profile is dropped** (an iPhone photo is
Display P3: dropping the profile alone would show it dull), have the EXIF orientation applied,
keep transparency, and carry **no metadata at all** (no EXIF, XMP or ICC profile).

**EXIF is text a stranger wrote.** Every value is type checked, stripped of control and format
characters, capped, and numbers must be finite and in range (`clean_info`, `clean_taken_at`: the
parent runs the same two on the child's reply). A value that can't be read is left out; it never
fails the photo.

**Limits.** A file over `MAX_SOURCE_BYTES` is never read (the parent's check), and an image whose
header claims more pixels than its type's limit (`MAX_PIXELS`) is refused before it is decoded.
"""

import base64
import importlib.util
import io
import math
import re
import sys
import unicodedata
import warnings
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageCms


def _protocol():
    """`rendition_render`: imported normally with the app loaded, else (the child, which runs with
    `python -I`, so not even this folder is on the path) by its path."""
    if __package__:
        from . import rendition_render

        return rendition_render
    spec = importlib.util.spec_from_file_location(
        'album_rendition_protocol', Path(__file__).resolve().with_name('rendition_render.py')
    )
    if spec is None or spec.loader is None:
        raise ImportError('rendition_render.py could not be found.')
    module = importlib.util.module_from_spec(spec)
    sys.modules['album_rendition_protocol'] = module
    spec.loader.exec_module(module)
    return module


protocol = _protocol()

LOW_MAX_SIDE_PX = 1600
LOW_QUALITY = 85
THUMB_MAX_SIDE_PX = 480
THUMB_QUALITY = 75

#: The most pixels a photo may claim to have, by the format Pillow recognises. A JPEG is decoded at
#: a reduced size (`Image.draft`), so it can be the full 100 megapixels; the others are decoded
#: whole, so their limits are what fits the child's memory budget
#: (`FILE_TRANSFER_ALBUM_MEMORY_MB`, 768 MB). Measured in `python:3.14-slim` with `RLIMIT_AS`
#: enforced (Pillow 13.0, libheif 1.23; peak address space): a 100 MP progressive 4:4:4 JPEG 646 MB,
#: a 48 MP HEIC 511 MB and 63 MP 598 MB, a 49 MP transparent PNG 592 MB, a 30 MP transparent WebP
#: 563 MB (at 49 MP it needs 907 MB, so WebP's limit is the lowest), a 49 MP GIF 157 MB. A 48 MP
#: JPEG needs 87 MB (progressive: 203 MB).
MAX_PIXELS = {
    'JPEG': 100_000_000,
    'MPO': 100_000_000,
    'PNG': 50_000_000,
    'WEBP': 30_000_000,
    'GIF': 50_000_000,
    'HEIF': 64_000_000,
}
#: The largest of the limits: what a reply's `width x height` may claim at most.
MAX_IMAGE_PIXELS = max(MAX_PIXELS.values())

#: The decoders `Image.open` may use on a stranger's file (a multi-picture JPEG comes through JPEG).
_FORMATS = ('JPEG', 'PNG', 'WEBP', 'GIF', 'HEIF')

#: The longest text kept from EXIF (camera, lens, exposure time).
MAX_TEXT_CHARS = 100

_EXIF_IFD = 0x8769
_GPS_IFD = 0x8825
_MAKE, _MODEL, _ORIENTATION = 0x010F, 0x0110, 0x0112
_EXPOSURE_TIME, _F_NUMBER, _ISO = 0x829A, 0x829D, 0x8827
_DATE_ORIGINAL, _DATE_DIGITIZED = 0x9003, 0x9004
_FOCAL_LENGTH, _FOCAL_LENGTH_35, _LENS_MODEL = 0x920A, 0xA405, 0xA434
#: GPS tags that say *where*: latitude, longitude, the destination's and a named area. A block
#: with only a version, a time or a compass direction doesn't.
_PLACE_TAGS = (2, 4, 20, 22, 28)

_TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}

#: `info` keys that are numbers: lowest and highest value accepted, and decimals kept.
_NUMBERS = {
    'f_number': (0.1, 1000, 1),
    'iso': (1, 10_000_000, 0),
    'focal_length': (0.1, 100_000, 1),
    'focal_length_35mm': (1, 100_000, 0),
}
_TEXTS = ('camera', 'lens', 'exposure_time')

_TAKEN_AT = re.compile(
    r'([0-9]{4})[:-]([0-9]{2})[:-]([0-9]{2})[ T]([0-9]{2}):([0-9]{2}):([0-9]{2})'
)


# -- Hostile values ------------------------------------------------------------------------------


def clean_text(value: object) -> str:
    """`value` as one short line of printable text, or `''`: control, format (zero-width and
    bidirectional overrides), surrogate and unassigned characters are dropped, white space is
    collapsed and the result capped at `MAX_TEXT_CHARS`."""
    if isinstance(value, bytes):
        value = value[:1000].decode('utf-8', 'replace')
    if not isinstance(value, str):
        return ''
    kept = ''.join(
        ' ' if char.isspace() else char
        for char in value[:1000]
        if char.isspace() or not unicodedata.category(char).startswith('C')
    )
    return ' '.join(kept.split())[:MAX_TEXT_CHARS].strip()


def _number(value: object, low: float, high: float) -> float | None:
    """`value` as a finite number in `low..high`, else `None` (a zero denominator reads as NaN)."""
    if isinstance(value, tuple):
        value = value[0] if value else None
    if value is None or isinstance(value, bool | str | bytes):
        return None
    try:
        number = float(value)  # ty: ignore[invalid-argument-type]
    except TypeError, ValueError, ZeroDivisionError, OverflowError:
        return None
    if not math.isfinite(number) or not low <= number <= high:
        return None
    return number


def clean_taken_at(value: object) -> str:
    """An EXIF (or already ISO) date-time as `YYYY-MM-DDTHH:MM:SS`, or `''` when it is not a real
    one (`0000:00:00 00:00:00` is what a camera with no clock writes). No time zone: it is the
    camera's wall clock."""
    match = _TAKEN_AT.match(clean_text(value))
    if match is None:
        return ''
    try:
        year, month, day, hour, minute, second = (int(part) for part in match.groups())
        taken = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return ''
    if not 1826 <= taken.year <= 2200:  # the first photograph; a clock set absurdly ahead
        return ''
    return taken.isoformat()


def clean_info(info: object) -> dict:
    """Only the known camera facts, each cleaned; safe to store as JSON."""
    if not isinstance(info, dict):
        return {}
    cleaned: dict = {}
    for key in _TEXTS:
        if text := clean_text(info.get(key)):
            cleaned[key] = text
    for key, (low, high, decimals) in _NUMBERS.items():
        number = _number(info.get(key), low, high)
        if number is not None:
            cleaned[key] = round(number, decimals) if decimals else round(number)
    return cleaned


# -- Reading the metadata -------------------------------------------------------------------------


def _read_exif(image: Image.Image) -> tuple[dict, dict, dict]:
    """The main, Exif and GPS tag directories, each `{}` when it can't be read."""
    try:
        exif = image.getexif()
    except Exception:
        return {}, {}, {}
    top: dict = {}
    for tag in (_MAKE, _MODEL, _ORIENTATION):
        try:
            top[tag] = exif.get(tag)
        except Exception:
            pass
    directories = []
    for tag in (_EXIF_IFD, _GPS_IFD):
        try:
            directories.append(dict(exif.get_ifd(tag)))
        except Exception:
            directories.append({})
    return top, directories[0], directories[1]


def _orientation(value: object) -> int:
    if isinstance(value, tuple):
        value = value[0] if value else 1
    return value if type(value) is int and 1 <= value <= 8 else 1


def _camera(make: str, model: str) -> str:
    """Make and model as one name, without saying the maker twice (`Canon Canon EOS R5`)."""
    if not make or not model:
        return model or make
    if model.lower().startswith(make.lower().split()[0]):
        return model
    return f'{make} {model}'


def _exposure_time(value: object) -> str:
    seconds = _number(value, 0.000_001, 86_400)
    if seconds is None:
        return ''
    if seconds < 0.3:
        return f'1/{round(1 / seconds)}'
    return f'{round(seconds, 1):g}'


def _info(top: dict, detail: dict) -> dict:
    return clean_info(
        {
            'camera': _camera(clean_text(top.get(_MAKE)), clean_text(top.get(_MODEL))),
            'lens': detail.get(_LENS_MODEL),
            'exposure_time': _exposure_time(detail.get(_EXPOSURE_TIME)),
            'f_number': detail.get(_F_NUMBER),
            'iso': detail.get(_ISO),
            'focal_length': detail.get(_FOCAL_LENGTH),
            'focal_length_35mm': detail.get(_FOCAL_LENGTH_35),
        }
    )


def _has_location(image: Image.Image, gps: dict) -> bool:
    """Whether the file says where the photo was taken: a GPS block with a place in it, or the
    same in XMP (some editors write it only there). Nothing of the place is read out."""
    if any(tag in gps for tag in _PLACE_TAGS):
        return True
    for key in ('xmp', 'XML:com.adobe.xmp'):
        xmp = image.info.get(key)
        if isinstance(xmp, str):
            xmp = xmp.encode('utf-8', 'replace')
        if isinstance(xmp, bytes) and b'GPSLatitude' in xmp:
            return True
    return False


# -- The pixels ---------------------------------------------------------------------------------


def _fit(width: int, height: int, side: int) -> tuple[int, int]:
    scale = min(1.0, side / max(width, height, 1))
    return max(1, int(width * scale)), max(1, int(height * scale))


def _reduce(image: Image.Image) -> Image.Image:
    """`image` shrunk to the low-res size, in a mode that resizes well. Orientation and colour
    come after, on the small bitmap."""
    if image.mode in ('RGBa', 'La'):  # premultiplied alpha (some HEIC files)
        image = image.convert('RGBA' if image.mode == 'RGBa' else 'LA')
    if image.mode in ('1', 'P', 'PA'):
        # A bilevel or palette image can only be resampled with NEAREST: cut it to at most twice
        # the target that way first, so the expansion below is small whatever its size.
        image.thumbnail((2 * LOW_MAX_SIDE_PX, 2 * LOW_MAX_SIDE_PX), Image.Resampling.NEAREST)
        has_alpha = image.mode == 'PA' or 'transparency' in image.info
        image = image.convert('RGBA' if has_alpha else 'RGB')
    elif image.mode.startswith(('I', 'F')):
        # 16 and 32 bit greyscale: scaled to 8 bits (a plain conversion would clip to white).
        scale = 1 / 256 if image.mode.startswith('I') else 1
        image = image.convert('F').point(lambda value: value * scale).convert('L')
        image.info.pop('transparency', None)
    elif image.mode in ('L', 'RGB') and 'transparency' in image.info:
        image = image.convert('LA' if image.mode == 'L' else 'RGBA')
    image.thumbnail((LOW_MAX_SIDE_PX, LOW_MAX_SIDE_PX), Image.Resampling.LANCZOS)
    return image


def _to_srgb(image: Image.Image, profile: object) -> Image.Image:
    """`image` as sRGB (`RGB`, or `RGBA` with its transparency untouched), converted from its
    colour profile. A profile that is damaged, or is not one for these pixels, is ignored."""
    alpha = None
    if image.mode in ('RGBA', 'LA'):
        alpha = image.getchannel('A')
        image = image.convert('L' if image.mode == 'LA' else 'RGB')
    converted = None
    if isinstance(profile, bytes) and profile and image.mode in ('RGB', 'L', 'CMYK'):
        try:
            converted = ImageCms.profileToProfile(
                image,
                ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                ImageCms.createProfile('sRGB'),
                outputMode='RGB',
            )
        except MemoryError:
            raise
        except Exception:
            converted = None
    if converted is None:
        converted = image.convert('RGB')
    if alpha is not None:
        converted.putalpha(alpha)
    return converted


def _encode(image: Image.Image, quality: int) -> bytes:
    # No `exif`, `xmp` or `icc_profile` argument, and nothing left in `info` to fall back to.
    image.info = {}
    out = io.BytesIO()
    image.save(out, format='WEBP', quality=quality, method=4)
    return out.getvalue()


def _register_heif() -> None:
    import pillow_heif

    pillow_heif.register_heif_opener()


def _render(data: bytes) -> dict:
    image = Image.open(io.BytesIO(data), formats=_FORMATS)
    width, height = image.size
    limit = MAX_PIXELS.get(image.format or '')
    if limit is None:
        raise protocol.UnreadableError('This kind of image is not supported.')
    if width * height > limit:
        raise protocol.TooComplexError('The image is too large to reduce.')
    if image.format in ('JPEG', 'MPO'):
        # Lets libjpeg decode at a reduced size, which keeps a big photo's memory down.
        image.draft(image.mode, _fit(width, height, LOW_MAX_SIDE_PX))
    image.load()

    # Everything about the original is read now, before the bitmap is replaced below.
    top, detail, gps = _read_exif(image)
    orientation = _orientation(top.get(_ORIENTATION))
    if orientation >= 5:  # turned a quarter: the picture's width is the file's height
        width, height = height, width
    taken_at = clean_taken_at(detail.get(_DATE_ORIGINAL)) or clean_taken_at(
        detail.get(_DATE_DIGITIZED)
    )
    info = _info(top, detail)
    has_location = _has_location(image, gps)
    profile = image.info.get('icc_profile')

    image = _reduce(image)
    if orientation in _TRANSPOSE:
        # Not `ImageOps.exif_transpose`: it rewrites the EXIF block, which a damaged one breaks.
        image = image.transpose(_TRANSPOSE[orientation])
    image = _to_srgb(image, profile)
    low = _encode(image, LOW_QUALITY)
    image.thumbnail((THUMB_MAX_SIDE_PX, THUMB_MAX_SIDE_PX), Image.Resampling.LANCZOS)
    return {
        'low': low,
        'thumb': _encode(image, THUMB_QUALITY),
        'width': width,
        'height': height,
        'taken_at': taken_at,
        'info': info,
        'has_location': has_location,
    }


def render(data: bytes) -> dict:
    """`{low, thumb, width, height, taken_at, info, has_location}` of the photo `data`. Raises
    `rendition_render.UnreadableError` or `TooComplexError`; a `MemoryError` is the caller's to
    map (it means the file is over the memory budget)."""
    _register_heif()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        try:
            return _render(data)
        except protocol.RenderError:
            raise
        except Image.DecompressionBombError as exc:
            raise protocol.TooComplexError('The image is too large to reduce.') from exc
        except MemoryError, ImportError:
            raise
        except Exception as exc:  # Pillow raises a wide variety of errors on damaged files
            raise protocol.UnreadableError(
                f'The image could not be read: {type(exc).__name__}'
            ) from exc


# -- The child process --------------------------------------------------------------------------


def _reply_for(data: bytes, request: dict) -> dict:
    try:
        result = render(data)
    except protocol.TooComplexError as exc:
        return {'error': 'too_complex', 'message': str(exc)}
    except protocol.UnreadableError as exc:
        return {'error': 'unreadable', 'message': str(exc)}
    for key in ('low', 'thumb'):
        result[key] = base64.b64encode(result[key]).decode('ascii')
    return {'ok': result}


if __name__ == '__main__':
    protocol._child_main(_reply_for)
