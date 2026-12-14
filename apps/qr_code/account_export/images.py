"""The picture of every QR code as a PNG in "Download your data" (issue #416): the generated files
of QR Codes' folder. They are drawn when part 1 is built, one at a time, from the row, exactly as
the dashboard and the shared page draw it (`QRCodeGenerator.render_png`: always a PNG, in the
code's colours, size and border). Nothing is stored and nothing costs credits.

**What the record says is what the zip holds.** Whether a code can be drawn is decided up front and
deterministically (`drawable`: its content fits, its colours are accepted, and the picture would
not be bigger than `MAX_SIDE_PX` a side, which the services' bounds already guarantee for every
code made in the site: the biggest valid one is about 10,850 px), before anything is drawn, so a
code that can't be drawn has `image: null` in its record and no file. The path is decided by
`PicturePaths`, which both the record stream and the picture stream walk in the same order and
which makes every path unique ignoring case itself, so core never has to rename one. Only a
failure that no check can foresee (a bug, an out-of-memory) loses a picture the record names; the
generator then raises after the rest were written, so core marks the app "partial" and the README
says some generated files could not be written.

The name is `<name> - <first 8 characters of the id>.png`: the id part keeps two codes with one
name apart, and the name is cut before it so the id survives a long one. A code that is deleted
has its picture under `_Trash/`."""

import io
import logging
from collections.abc import Iterator
from typing import cast

import segno

from apps.core import account_export as registry
from apps.core.services.export_names import clean_file_name, unique_path

from ..models import QRCode
from ..services import QRCodeGenerator

logger = logging.getLogger(__name__)

FOLDER = 'images'
NAME_MAX = 60
#: A picture wider or taller than this is not drawn (it would take a long time and a lot of memory
#: to make). Every code the site accepts is under it: 177+ modules x scale 50 + 2 x border 20.
MAX_SIDE_PX = 12_000
NO_NAME = 'QR code'


def drawable(qrcode: QRCode) -> bool:
    """Whether `QRCodeGenerator.render_png` will draw this code, found without drawing it: the
    content fits a QR code, the colours are accepted (one tiny dry render, as the services do when a
    code is saved) and the picture is at most `MAX_SIDE_PX` a side. A row from before the services'
    bounds, or damaged, can fail any of these; never raises."""
    try:
        symbol = segno.make(qrcode.content, error=qrcode.error_correction, micro=False)
        scale, border = cast(int, qrcode.size), cast(int, qrcode.border)  # the field's value
        width, height = symbol.symbol_size(scale=scale, border=border)
        if max(width, height) > MAX_SIDE_PX:
            return False
        symbol.save(
            io.BytesIO(),
            kind='png',
            scale=1,
            border=0,
            dark=QRCodeGenerator._parse_color(qrcode.foreground_color),
            light=QRCodeGenerator._parse_color(qrcode.background_color),
        )
    except Exception:
        return False
    return True


def image_path(qrcode: QRCode) -> str:
    """Where the code's picture is in QR Codes' folder before two names are told apart:
    `images/<name> - <id>.png`."""
    directory, name = _directory_and_name(qrcode)
    return f'{directory}/{name}'


def _directory_and_name(qrcode: QRCode) -> tuple[str, str]:
    name = ' '.join(str(qrcode.name or '').split())[:NAME_MAX].strip() or NO_NAME
    folder = '/'.join(
        [FOLDER, *registry.special_folders(trashed=bool(qrcode.deleted_at), original=False)]
    )
    return folder, clean_file_name(f'{name} - {str(qrcode.pk)[:8]}.png')


class PicturePaths:
    """Where each of a user's codes' pictures is, or `None` when it can't be drawn. Feed it the
    user's codes **in the same order** every time (`created_at`, `pk`): the record stream and the
    picture stream each make one, and they agree because the answer for a code depends only on
    the codes before it. Paths are unique ignoring case (two codes can share a name and the first 8
    characters of an id, or differ in case only)."""

    def __init__(self) -> None:
        self._used: set[str] = set()

    def assign(self, qrcode: QRCode) -> str | None:
        if not drawable(qrcode):
            return None
        directory, name = _directory_and_name(qrcode)
        return unique_path(directory, name, self._used)


def user_codes(user) -> Iterator[QRCode]:
    """The user's codes in the order both streams must walk them in."""
    return (
        QRCode.objects.filter(created_by=user).order_by('created_at', 'pk').iterator(chunk_size=200)
    )


def extra_files(context: registry.ExportContext) -> Iterator[registry.ExtraFile]:
    paths = PicturePaths()
    failed = 0
    for qrcode in user_codes(context.user):
        path = paths.assign(qrcode)
        if path is None:
            continue
        try:
            png = QRCodeGenerator.render_png(qrcode)
        except Exception:
            # Nothing foresaw this: the rest is still written, and core reports the app partial.
            logger.exception('Data export: could not draw the QR code %s', qrcode.pk)
            failed += 1
            continue
        yield registry.ExtraFile(path=path, chunks=png)
    if failed:
        raise RuntimeError(f'{failed} QR code picture(s) could not be drawn')
