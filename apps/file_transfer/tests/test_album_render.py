"""The photo album renderer (issue #491): the copies it makes of every accepted format, what it
reads from EXIF (which a stranger wrote), its limits, and the child process it runs in."""

import base64
import io
import json
import sys
from typing import Any

import pytest
from PIL import Image, ImageOps, TiffImagePlugin

from ..services import album, album_render, rendition_render, renditions
from . import album_images as images

pytestmark = pytest.mark.unit

_METADATA_MARKERS = (b'EXIF', b'Exif', b'ICCP', b'XMP ', b'SecretSoftware', b'iPhone', b'acsp')


def _open(data: bytes) -> Any:
    """The decoded image (`Any`: Pillow types a pixel and an image's extras too loosely to say)."""
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def _close(pixel, expected, tolerance: int = 12) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, expected, strict=False))


class TestCopies:
    def test_a_big_photo_becomes_a_low_res_copy_and_a_thumbnail(self):
        result = album_render.render(images.jpeg(4000, 3000))

        low, thumb = _open(result['low']), _open(result['thumb'])
        assert (low.format, low.size) == ('WEBP', (1600, 1200))
        assert (thumb.format, thumb.size) == ('WEBP', (480, 360))
        # The dimensions are the original's, not the copy's (it is decoded at a reduced size).
        assert (result['width'], result['height']) == (4000, 3000)

    def test_never_enlarged(self):
        result = album_render.render(images.png(40, 30))
        assert _open(result['low']).size == (40, 30)
        assert _open(result['thumb']).size == (40, 30)

    @pytest.mark.parametrize(
        ('size', 'low', 'thumb'),
        [((300, 3000), (160, 1600), (48, 480)), ((9000, 3), (1600, 1), (480, 1))],
    )
    def test_the_proportions_are_kept(self, size, low, thumb):
        result = album_render.render(images.png(*size))
        assert (_open(result['low']).size, _open(result['thumb']).size) == (low, thumb)

    @pytest.mark.parametrize('fmt', ['JPEG', 'PNG', 'WEBP', 'GIF', 'HEIF'])
    def test_every_accepted_format(self, fmt):
        data = images.encode(images.solid(), fmt)
        result = album_render.render(data)
        assert _close(_open(result['low']).convert('RGB').getpixel((5, 5)), images.RED)
        assert (result['width'], result['height']) == (64, 48)

    def test_a_multi_picture_jpeg(self):
        data = images.encode(
            images.solid(), 'MPO', save_all=True, append_images=[images.solid(color=images.BLUE)]
        )
        assert Image.open(io.BytesIO(data)).format == 'MPO'
        result = album_render.render(data)
        assert _close(_open(result['low']).getpixel((5, 5)), images.RED)

    @pytest.mark.parametrize('fmt', ['GIF', 'WEBP', 'PNG'])
    def test_an_animation_is_a_still_of_its_first_frame(self, fmt):
        data = images.encode(
            images.solid(),
            fmt,
            save_all=True,
            append_images=[images.solid(color=images.BLUE)],
            duration=100,
            loop=0,
        )
        assert getattr(Image.open(io.BytesIO(data)), 'is_animated', False)

        result = album_render.render(data)

        low = _open(result['low'])
        assert getattr(low, 'n_frames', 1) == 1
        assert _close(low.convert('RGB').getpixel((5, 5)), images.RED)

    @pytest.mark.parametrize('mode', ['RGBA', 'LA'])
    def test_transparency_is_kept(self, mode):
        color = (200, 10, 10, 0) if mode == 'RGBA' else (90, 0)
        data = images.encode(images.solid(2000, 1000, color, mode), 'PNG')
        result = album_render.render(data)
        for copy in (result['low'], result['thumb']):
            image = _open(copy)
            assert image.mode == 'RGBA'
            assert image.getpixel((3, 3))[3] == 0

    def test_transparency_by_palette_and_by_colour_key(self):
        palette = Image.new('P', (20, 20), 0)
        palette.putpalette([255, 0, 0, 0, 255, 0])
        for data in (
            images.encode(palette, 'PNG', transparency=0),
            images.encode(images.solid(), 'PNG', transparency=images.RED),
        ):
            low = _open(album_render.render(data)['low'])
            assert low.mode == 'RGBA'
            assert low.getpixel((1, 1))[3] == 0

    def test_premultiplied_alpha_stays_transparent(self):
        image = Image.new('RGBa', (20, 20), (0, 0, 0, 0))
        result = album_render._to_srgb(album_render._reduce(image), None)
        assert result.mode == 'RGBA'
        assert result.getchannel('A').getextrema() == (0, 0)

    def test_16_bit_greyscale_is_scaled_not_clipped(self):
        data = images.encode(Image.new('I;16', (20, 20), 30_000), 'PNG')
        low = _open(album_render.render(data)['low'])
        assert _close(low.getpixel((1, 1)), (117, 117, 117))

    @pytest.mark.parametrize(
        ('image', 'expected'),
        [
            (Image.new('L', (20, 20), 128), (128, 128, 128)),
            (Image.new('CMYK', (20, 20), (0, 255, 255, 0)), (255, 0, 0)),
            (Image.new('1', (20, 20), 1), (255, 255, 255)),
        ],
    )
    def test_other_colour_modes(self, image, expected):
        fmt = 'PNG' if image.mode == '1' else 'JPEG'
        low = _open(album_render.render(images.encode(image, fmt))['low'])
        assert low.mode == 'RGB'
        assert _close(low.getpixel((1, 1)), expected)


class TestOrientation:
    @pytest.mark.parametrize('orientation', range(1, 9))
    @pytest.mark.parametrize('fmt', ['JPEG', 'PNG', 'WEBP'])
    def test_every_orientation_is_applied(self, orientation, fmt):
        exif = images.camera_exif(orientation=orientation)
        data = images.encode(images.two_halves(), fmt, exif=exif)
        expected = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')

        result = album_render.render(data)

        low = _open(result['low']).convert('RGB')
        assert low.size == expected.size
        assert (result['width'], result['height']) == expected.size
        for point in ((5, 5), (low.width - 6, low.height - 6)):
            assert _close(low.getpixel(point), expected.getpixel(point), 40)

    def test_turned_a_quarter_clockwise(self):
        # Orientation 6: the stored left edge is the top of the picture.
        exif = images.camera_exif(orientation=6)
        data = images.encode(images.two_halves(3000, 2000), 'JPEG', exif=exif)

        result = album_render.render(data)

        assert (result['width'], result['height']) == (2000, 3000)
        for name, side in (('low', 1600), ('thumb', 480)):
            copy = _open(result[name])
            assert copy.size == (round(side * 2 / 3), side)
            assert _close(copy.getpixel((copy.width // 2, 5)), images.RED, 30)
            assert _close(copy.getpixel((copy.width // 2, copy.height - 6)), images.BLUE, 30)

    def test_a_heic_is_turned_once(self):
        data = images.encode(images.two_halves(), 'HEIF', exif=images.camera_exif(orientation=6))

        result = album_render.render(data)

        assert (result['width'], result['height']) == (40, 80)
        low = _open(result['low'])
        assert low.size == (40, 80)
        assert _close(low.getpixel((20, 5)), images.RED, 30)
        assert _close(low.getpixel((20, 75)), images.BLUE, 30)
        assert result['taken_at'] == '2024-05-06T07:08:09'
        assert result['info']['camera'] == 'Apple iPhone 15 Pro'
        assert result['has_location'] is True


class TestColour:
    ORANGE = (200, 100, 50)

    def _render(self, profile: bytes, fmt: str = 'PNG', color=ORANGE) -> Any:
        data = images.encode(images.solid(color=color), fmt, icc_profile=profile)
        assert Image.open(io.BytesIO(data)).info.get('icc_profile') == profile
        low = _open(album_render.render(data)['low'])
        assert 'icc_profile' not in low.info
        return low.convert('RGB')

    @pytest.mark.parametrize('fmt', ['PNG', 'JPEG', 'WEBP', 'HEIF'])
    def test_display_p3_pixels_are_converted_to_srgb(self, fmt):
        red, green, blue = self._render(images.display_p3_profile(), fmt).getpixel((5, 5))
        # The same orange in sRGB's numbers is more saturated: about (216, 96, 36).
        assert red >= 208
        assert blue <= 44
        assert abs(green - 97) <= 6

    def test_grey_is_left_alone(self):
        low = self._render(images.display_p3_profile(), color=(128, 128, 128))
        assert _close(low.getpixel((5, 5)), (128, 128, 128), 3)

    def test_without_a_profile_the_numbers_are_kept(self):
        data = images.encode(images.solid(color=self.ORANGE), 'PNG')
        low = _open(album_render.render(data)['low'])
        assert _close(low.getpixel((5, 5)), self.ORANGE, 4)

    @pytest.mark.parametrize('profile', [b'ICCPROFILE' * 20, b'\0' * 200, b'x'])
    def test_a_damaged_profile_is_ignored(self, profile):
        assert _close(self._render(profile).getpixel((5, 5)), self.ORANGE, 4)

    def test_a_profile_that_is_not_for_these_pixels_is_ignored(self):
        data = images.encode(
            Image.new('L', (20, 20), 90), 'PNG', icc_profile=images.display_p3_profile()
        )
        assert _close(_open(album_render.render(data)['low']).getpixel((5, 5)), (90, 90, 90), 3)

    def test_converted_with_transparency(self):
        data = images.encode(
            images.solid(color=(*self.ORANGE, 100), mode='RGBA'),
            'PNG',
            icc_profile=images.display_p3_profile(),
        )
        red, _, blue, alpha = _open(album_render.render(data)['low']).getpixel((5, 5))
        assert red >= 208
        assert blue <= 48
        assert alpha == 100


class TestMetadata:
    @pytest.mark.parametrize('fmt', ['JPEG', 'PNG', 'WEBP', 'HEIF'])
    def test_nothing_of_the_original_travels(self, fmt):
        options = {'exif': images.camera_exif(), 'icc_profile': images.display_p3_profile()}
        if fmt in ('JPEG', 'WEBP'):
            options['xmp'] = b'<x:xmpmeta><exif:GPSLatitude>41,8N</exif:GPSLatitude></x:xmpmeta>'
        data = images.encode(images.solid(), fmt, **options)

        result = album_render.render(data)

        for copy in (result['low'], result['thumb']):
            for marker in _METADATA_MARKERS:
                assert marker not in copy
            image = _open(copy)
            assert not {'exif', 'xmp', 'icc_profile'} & set(image.info)
            assert dict(image.getexif()) == {}

    def test_the_camera_facts(self):
        result = album_render.render(images.jpeg(exif=images.camera_exif()))

        assert result['taken_at'] == '2024-05-06T07:08:09'
        assert result['info'] == {
            'camera': 'Apple iPhone 15 Pro',
            'lens': 'iPhone 15 Pro back camera',
            'exposure_time': '1/125',
            'f_number': 1.8,
            'iso': 80,
            'focal_length': 6.9,
            'focal_length_35mm': 24,
        }
        assert result['has_location'] is True

    def test_never_a_serial_number_or_a_place(self):
        result = album_render.render(images.jpeg(exif=images.camera_exif()))
        stored = json.dumps({**result, 'low': None, 'thumb': None})
        assert 'SERIAL' not in stored
        for coordinate in ('41', '8.6', '36'):
            assert coordinate not in json.dumps(result['info'])
        assert 'gps' not in stored.lower()

    def test_a_photo_without_any_has_none(self):
        result = album_render.render(images.jpeg())
        assert (result['taken_at'], result['info'], result['has_location']) == ('', {}, False)

    def test_the_time_is_the_cameras_clock_whatever_the_offset_says(self):
        exif = images.camera_exif(tag_0x9011='+09:00')
        assert album_render.render(images.jpeg(exif=exif))['taken_at'] == '2024-05-06T07:08:09'

    def test_the_digitised_time_stands_in_for_a_missing_original(self):
        exif = images.camera_exif(
            tag_0x9003='0000:00:00 00:00:00', tag_0x9004='2020:01:02 03:04:05'
        )
        assert album_render.render(images.jpeg(exif=exif))['taken_at'] == '2020-01-02T03:04:05'

    @pytest.mark.parametrize(
        ('make', 'model', 'camera'),
        [
            ('Canon', 'Canon EOS R5', 'Canon EOS R5'),
            ('NIKON CORPORATION', 'NIKON D850', 'NIKON D850'),
            ('Apple', 'iPhone 15', 'Apple iPhone 15'),
            ('', 'Pixel 9', 'Pixel 9'),
            ('Leica', '', 'Leica'),
        ],
    )
    def test_the_camera_name_says_the_maker_once(self, make, model, camera):
        assert album_render._camera(make, model) == camera

    def test_a_location_is_a_place_not_just_a_gps_block(self):
        exif = Image.Exif()
        exif.get_ifd(0x8825)[0] = b'\x02\x03\x00\x00'
        exif.get_ifd(0x8825)[7] = (12.0, 0.0, 0.0)
        assert album_render.render(images.jpeg(exif=exif.tobytes()))['has_location'] is False

    @pytest.mark.parametrize('fmt', ['JPEG', 'WEBP'])
    def test_a_location_written_only_in_xmp_counts(self, fmt):
        xmp = b'<x:xmpmeta><rdf:Description exif:GPSLatitude="41,8.5N"/></x:xmpmeta>'
        data = images.encode(images.solid(), fmt, xmp=xmp)
        assert album_render.render(data)['has_location'] is True


class TestHostileExif:
    def test_control_and_format_characters_are_dropped_and_text_is_capped(self):
        exif = images.camera_exif(
            tag_0xA434='lens\x00\x1b[31m\u202egpj.exe\u200b\nnext' + 'x' * 500
        )
        lens = album_render.render(images.encode(images.solid(), 'PNG', exif=exif))['info']['lens']
        assert len(lens) <= album_render.MAX_TEXT_CHARS
        assert not [c for c in lens if ord(c) < 32 or c in '\u202e\u200b']

    @pytest.mark.parametrize(
        ('value', 'expected'),
        [
            ('a\u202eb\u200bc\x00d', 'abcd'),
            ('  two \t\n words ', 'two words'),
            (b'bytes\x00', 'bytes'),
            ('\ud800lone', 'lone'),
            (12, ''),
            (None, ''),
            (('tuple',), ''),
            ('y' * 5000, 'y' * 100),
        ],
    )
    def test_clean_text(self, value, expected):
        assert album_render.clean_text(value) == expected

    @pytest.mark.parametrize(
        'value',
        [
            TiffImagePlugin.IFDRational(1, 0),
            TiffImagePlugin.IFDRational(0, 0),
            float('nan'),
            float('inf'),
            -4.0,
            0,
            1e30,
            'f/1.8',
            (),
            True,
            object(),
        ],
    )
    def test_a_number_that_is_not_one_is_left_out(self, value):
        assert album_render.clean_info({'f_number': value, 'iso': value}) == {}

    def test_zero_denominators_in_a_file(self):
        exif = images.camera_exif(
            tag_0x829A=TiffImagePlugin.IFDRational(1, 0),
            tag_0x829D=TiffImagePlugin.IFDRational(0, 0),
            tag_0x920A=TiffImagePlugin.IFDRational(5, 0),
        )
        info = album_render.render(images.jpeg(exif=exif))['info']
        assert not {'exposure_time', 'f_number', 'focal_length'} & set(info)
        json.dumps(info, allow_nan=False)

    @pytest.mark.parametrize(
        ('value', 'expected'),
        [
            ('2024:02:29 23:59:59', '2024-02-29T23:59:59'),
            ('2024-02-29T23:59:59.123+02:00', '2024-02-29T23:59:59'),
            ('2023:02:29 10:00:00', ''),
            ('2024:13:01 10:00:00', ''),
            ('2024:01:01 24:00:00', ''),
            ('0000:00:00 00:00:00', ''),
            ('1700:01:01 00:00:00', ''),
            ('9999:01:01 00:00:00', ''),
            ('    :  :     :  :  ', ''),
            ('yesterday', ''),
            ('\u0662\u0660\u0662\u0664:01:01 00:00:00', ''),
            (None, ''),
        ],
    )
    def test_clean_taken_at(self, value, expected):
        assert album_render.clean_taken_at(value) == expected

    def test_only_known_facts_are_kept(self):
        assert album_render.clean_info({'gps': 1, 'serial': 'x', 'camera': 'C'}) == {'camera': 'C'}
        assert album_render.clean_info(['camera']) == {}

    @pytest.mark.parametrize(
        'exif',
        [
            b'Exif\x00\x00garbage',
            b'Exif\x00\x00II*\x00\xff\xff\xff\x7f',
            b'Exif\x00\x00MM\x00*\x00\x00\x00\x08\xff\xff' + b'\x87\x69' * 40,
        ],
    )
    def test_a_broken_exif_block_still_renders(self, exif):
        result = album_render.render(images.jpeg(exif=exif))
        assert _open(result['low']).size == (64, 48)
        assert (result['taken_at'], result['info']) == ('', {})

    def test_an_orientation_that_is_not_one_is_ignored(self):
        for value in (0, 9, 'six', (6, 6), 2**31):
            assert album_render._orientation(value) == (6 if value == (6, 6) else 1)


class TestRefused:
    @pytest.mark.parametrize(
        'data',
        [
            b'',
            b'junk',
            images.jpeg(400, 300)[:300],
            b'\x89PNG\r\n\x1a\n' + b'garbage' * 20,
            images.encode(images.solid(), 'BMP'),
            images.encode(images.solid(), 'TIFF'),
            b'<svg xmlns="http://www.w3.org/2000/svg"/>',
        ],
    )
    def test_damaged_or_unsupported_is_unreadable(self, data):
        with pytest.raises(rendition_render.UnreadableError):
            album_render.render(data)

    def test_the_limits(self):
        assert album_render.MAX_PIXELS == {
            'JPEG': 100_000_000,
            'MPO': 100_000_000,
            'PNG': 50_000_000,
            'WEBP': 30_000_000,
            'GIF': 50_000_000,
            'HEIF': 64_000_000,
        }
        assert album.MAX_SOURCE_BYTES == 50 * 1024 * 1024

    @pytest.mark.parametrize('fmt', ['JPEG', 'PNG', 'WEBP', 'GIF', 'HEIF'])
    def test_over_the_pixel_limit_is_refused_before_it_is_decoded(self, fmt, monkeypatch):
        data = images.encode(images.solid(), fmt)
        key = 'HEIF' if fmt == 'HEIF' else fmt
        monkeypatch.setitem(album_render.MAX_PIXELS, key, 100)
        decoded = []
        real_load = Image.Image.load
        monkeypatch.setattr(Image.Image, 'load', lambda self: decoded.append(1) or real_load(self))
        with pytest.raises(rendition_render.TooComplexError):
            album_render.render(data)
        assert decoded == []

    def test_a_decompression_bomb_header_is_too_complex(self):
        # A PNG claiming 30000 x 30000: Pillow refuses it on opening.
        data = images.encode(Image.new('1', (30_000, 30_000)), 'PNG')
        with pytest.raises(rendition_render.TooComplexError):
            album_render.render(data)


def _render_child(data: bytes, **overrides) -> dict:
    options: dict[str, Any] = {
        'memory_mb': 768,
        'cpu_seconds': 25,
        'timeout': 60,
        'child_user': '',
    } | overrides
    return renditions.run_sandboxed(
        data,
        {},
        script=album_render.__file__,
        what='photo',
        ok_is_valid=album._is_photo_reply,
        **options,
    )


class TestChildProcess:
    @pytest.fixture(autouse=True)
    def sandbox_on(self, settings):
        settings.FILE_TRANSFER_PREVIEW_SANDBOX = True

    def test_the_real_child_makes_the_copies(self):
        data = images.jpeg(2000, 1500, exif=images.camera_exif(orientation=6))

        photo = album.render_photo(data)

        assert _open(photo.low).size == (1200, 1600)
        assert _open(photo.thumb).size == (360, 480)
        assert (photo.width, photo.height) == (1500, 2000)
        assert photo.taken_at == '2024-05-06T07:08:09'
        assert photo.info['camera'] == 'Apple iPhone 15 Pro'
        assert photo.has_location is True

    def test_the_real_child_converts_a_heic_from_display_p3(self):
        data = images.encode(
            images.solid(color=(200, 100, 50)), 'HEIF', icc_profile=images.display_p3_profile()
        )
        low = _open(album.render_photo(data).low).convert('RGB')
        assert low.getpixel((5, 5))[0] >= 208

    def test_the_real_child_reports_a_corrupt_file_as_unavailable(self):
        with pytest.raises(renditions.RenditionUnavailable):
            album.render_photo(b'\xff\xd8\xff junk')

    def test_a_child_over_the_wall_clock_is_killed(self):
        with pytest.raises(renditions.RenditionFailed):
            _render_child(images.jpeg(), timeout=0.05)

    def test_it_runs_with_the_albums_memory_and_the_previews_other_limits(
        self, settings, monkeypatch
    ):
        seen = {}

        def fake(data, request, **options):
            seen.update(options)
            raise renditions.RenditionFailed('stop here')

        monkeypatch.setattr(renditions, 'run_sandboxed', fake)
        with pytest.raises(renditions.RenditionFailed):
            album.render_photo(b'x')
        assert seen['memory_mb'] == settings.FILE_TRANSFER_ALBUM_MEMORY_MB == 768
        assert seen['cpu_seconds'] == settings.FILE_TRANSFER_PREVIEW_CPU_SECONDS
        assert seen['timeout'] == settings.FILE_TRANSFER_PREVIEW_TIMEOUT_SECONDS
        assert seen['child_user'] == settings.FILE_TRANSFER_PREVIEW_CHILD_USER
        assert seen['script'] == album_render.__file__

    def test_the_script_runs_isolated_from_the_project(self):
        import subprocess

        request = json.dumps({'memory_mb': 768, 'cpu_seconds': 25}).encode()
        result = subprocess.run(
            [sys.executable, '-I', album_render.__file__],
            input=request + b'\n' + images.png(),
            capture_output=True,
            check=True,
            env={},
        )
        assert result.stdout.startswith(rendition_render.STARTED_MARKER)
        reply = json.loads(result.stdout[len(rendition_render.STARTED_MARKER) :])
        assert base64.b64decode(reply['ok']['low'])[:4] == b'RIFF'


class TestTheReplyIsNotTrusted:
    @pytest.fixture(autouse=True)
    def sandbox_on(self, settings):
        settings.FILE_TRANSFER_PREVIEW_SANDBOX = True

    def _reply(self, **changes) -> dict:
        webp = base64.b64encode(images.encode(images.solid(), 'WEBP')).decode()
        reply = {
            'low': webp,
            'thumb': webp,
            'width': 64,
            'height': 48,
            'taken_at': '',
            'info': {},
            'has_location': False,
        }
        return reply | changes

    def _render(self, monkeypatch, reply):
        monkeypatch.setattr(renditions, 'run_sandboxed', lambda *a, **k: reply)
        return album.render_photo(b'x')

    @pytest.mark.parametrize(
        'changes',
        [
            {'width': 0},
            {'height': -1},
            {'width': 100_000, 'height': 100_000},
            {'low': '!!'},
            {'low': ''},
            {'thumb': base64.b64encode(b'<html>not a picture</html>').decode()},
        ],
    )
    def test_an_unusable_answer_is_a_failure(self, monkeypatch, changes):
        with pytest.raises(renditions.RenditionFailed):
            self._render(monkeypatch, self._reply(**changes))

    def test_text_is_cleaned_again(self, monkeypatch):
        photo = self._render(
            monkeypatch,
            self._reply(taken_at='<script>', info={'camera': 'a\u202eb', 'serial': '1', 'iso': -1}),
        )
        assert (photo.taken_at, photo.info) == ('', {'camera': 'ab'})

    @pytest.mark.parametrize(
        'changes',
        [
            {'width': '64'},
            {'width': True},
            {'info': []},
            {'has_location': 1},
            {'low': 5},
            {'taken_at': None},
        ],
    )
    def test_the_wrong_shape_is_no_answer(self, changes):
        assert not album._is_photo_reply(self._reply(**changes))
        assert album._is_photo_reply(self._reply())

    @pytest.mark.parametrize(
        'code',
        [
            'import sys; sys.stdout.write(\'#started\\n{"ok": {"low": "x"}}\')',
            "import sys; sys.stdout.write('#started\\n' + '[' * 100000)",
        ],
    )
    def test_a_child_that_answers_nonsense(self, code):
        with pytest.raises(renditions.RenditionFailed):
            _render_child(b'x', command=[sys.executable, '-c', code])
