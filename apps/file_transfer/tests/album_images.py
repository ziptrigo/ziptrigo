"""Real images for the photo album tests (issue #491): formats, orientations, EXIF and colour
profiles."""

import io
import struct

import pillow_heif
from PIL import Image

pillow_heif.register_heif_opener()

RED = (220, 20, 20)
BLUE = (20, 20, 220)

#: A place, as EXIF stores it: 41 8' 30" N, 8 36' 1" W.
LATITUDE = (41.0, 8.0, 30.0)
LONGITUDE = (8.0, 36.0, 1.0)


def encode(image: Image.Image, fmt: str, **options) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, **options)
    return out.getvalue()


def solid(width: int = 64, height: int = 48, color=RED, mode: str = 'RGB') -> Image.Image:
    return Image.new(mode, (width, height), color)


def two_halves(width: int = 80, height: int = 40) -> Image.Image:
    """Left half red, right half blue: a picture whose turning shows."""
    image = Image.new('RGB', (width, height), RED)
    image.paste(Image.new('RGB', (width // 2, height), BLUE), (width // 2, 0))
    return image


def jpeg(width: int = 64, height: int = 48, **options) -> bytes:
    return encode(solid(width, height), 'JPEG', **options)


def png(width: int = 64, height: int = 48) -> bytes:
    return encode(solid(width, height), 'PNG')


def heic(width: int = 64, height: int = 48, **options) -> bytes:
    return encode(solid(width, height), 'HEIF', **options)


def camera_exif(*, orientation: int = 1, place: bool = True, **overrides) -> bytes:
    """The EXIF of a phone photo; `overrides` are tags of the Exif directory by number."""
    exif = Image.Exif()
    exif[0x010F] = 'Apple'
    exif[0x0110] = 'iPhone 15 Pro'
    exif[0x0112] = orientation
    exif[0x0131] = 'SecretSoftware'
    detail = exif.get_ifd(0x8769)
    detail[0x9003] = '2024:05:06 07:08:09'
    detail[0x829A] = 0.008
    detail[0x829D] = 1.8
    detail[0x8827] = 80
    detail[0x920A] = 6.86
    detail[0xA405] = 24
    detail[0xA431] = 'SERIAL-NUMBER-123'
    detail[0xA434] = 'iPhone 15 Pro back camera'
    for tag, value in overrides.items():
        detail[int(tag.removeprefix('tag_'), 0)] = value
    if place:
        gps = exif.get_ifd(0x8825)
        gps[1] = 'N'
        gps[2] = LATITUDE
        gps[3] = 'W'
        gps[4] = LONGITUDE
    return exif.tobytes()


# -- A colour profile ----------------------------------------------------------------------------


def _fixed(value: float) -> bytes:
    return struct.pack('>i', round(value * 65536))


def _xyz(x: float, y: float, z: float) -> bytes:
    return b'XYZ \0\0\0\0' + _fixed(x) + _fixed(y) + _fixed(z)


def display_p3_profile() -> bytes:
    """A small but complete ICC profile of Display P3: its primaries (adapted to D50) and the sRGB
    curve, so converting to sRGB leaves greys alone and moves colours."""
    curve = b'para\0\0\0\0' + struct.pack('>HH', 3, 0)
    for value in (2.4, 1 / 1.055, 0.055 / 1.055, 1 / 12.92, 0.04045):
        curve += _fixed(value)
    name = b'Display P3 (test)\0'
    description = b'desc\0\0\0\0' + struct.pack('>I', len(name)) + name + bytes(4 + 4 + 3 + 67)
    tags = [
        (b'desc', description),
        (b'cprt', b'text\0\0\0\0No copyright\0'),
        (b'wtpt', _xyz(0.9642, 1.0, 0.8249)),
        (b'rXYZ', _xyz(0.515121, 0.241196, -0.001053)),
        (b'gXYZ', _xyz(0.291977, 0.692245, 0.041885)),
        (b'bXYZ', _xyz(0.157104, 0.066574, 0.784073)),
        (b'rTRC', curve),
        (b'gTRC', curve),
        (b'bTRC', curve),
    ]
    offset = 128 + 4 + 12 * len(tags)
    table = struct.pack('>I', len(tags))
    data = b''
    for signature, body in tags:
        body += bytes(-len(body) % 4)
        table += signature + struct.pack('>II', offset + len(data), len(body))
        data += body
    size = 128 + len(table) + len(data)
    header = struct.pack('>I4sI4s4s4s', size, b'', 0x02400000, b'mntr', b'RGB ', b'XYZ ')
    header += bytes(12) + b'acsp' + bytes(28)
    header += _fixed(0.9642) + _fixed(1.0) + _fixed(0.8249)
    header += bytes(128 - len(header))
    return header + table + data
