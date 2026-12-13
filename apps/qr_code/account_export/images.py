"""The picture of every QR code as a PNG in "Download your data" (issue #416): the generated files
of QR Codes' folder. They are drawn when part 1 is built, one at a time (a code's image is a few
KB: the settings are validated at most 1,000 characters and a scale of 50), from the row, exactly
as the dashboard and the shared page draw it (`QRCodeGenerator.render_png`: always a PNG, in the
code's colours, size and border). Nothing is stored and nothing costs credits.

The name is `<name> - <first 8 characters of the id>.png`: the id part keeps two codes with one
name apart, and the name is cut before it so the id survives a long one. The record of the code
(`records.py`) computes the very same path with `image_path`, so the JSON says where each picture
is. A code that is deleted has its picture under `_Trash/`."""

import logging
from collections.abc import Iterator

from apps.core import account_export as registry
from apps.core.services.export_names import clean_file_name

from ..models import QRCode
from ..services import QRCodeGenerator

logger = logging.getLogger(__name__)

FOLDER = 'images'
NAME_MAX = 60
#: A picture bigger than this is left out rather than held in memory (the real ones are a few
#: KB: the services bound the content, the scale and the border).
MAX_IMAGE_BYTES = 10 * 1024 * 1024
NO_NAME = 'QR code'


def image_path(qrcode: QRCode) -> str:
    """Where the code's picture is in QR Codes' folder: `images/<name> - <id>.png`."""
    name = ' '.join(str(qrcode.name or '').split())[:NAME_MAX].strip() or NO_NAME
    folder = '/'.join(
        [FOLDER, *registry.special_folders(trashed=bool(qrcode.deleted_at), original=False)]
    )
    return f'{folder}/{clean_file_name(f"{name} - {str(qrcode.pk)[:8]}.png")}'


def extra_files(context: registry.ExportContext) -> Iterator[registry.ExtraFile]:
    queryset = (
        QRCode.objects.filter(created_by=context.user)
        .order_by('created_at', 'pk')
        .iterator(chunk_size=200)
    )
    for qrcode in queryset:
        try:
            png = QRCodeGenerator.render_png(qrcode)
        except Exception:
            # A code that can't be drawn is left out and logged, never the whole export.
            logger.exception('Data export: could not draw the QR code %s', qrcode.pk)
            continue
        if len(png) > MAX_IMAGE_BYTES:
            logger.warning('Data export: the picture of QR code %s is too big, left out', qrcode.pk)
            continue
        yield registry.ExtraFile(path=image_path(qrcode), chunks=png)
