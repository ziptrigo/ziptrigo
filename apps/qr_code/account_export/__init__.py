"""QR Codes' part of "Download your data" (issue #416). Registered with `apps.core.account_export`
from `QrCodeConfig.ready()`; the long version is CLAUDE.md, "Download your data" and "QR code
specifics".

**The rule: the export holds what the user can already see in QR Codes, and nothing more.**

*Records* (`records.py`; field names follow `/api/qr/` wherever it has the field): `qr_codes`
(what the code says, its type, the `/go/<code>` address of a tracked one, every image setting, the
scan count, and whether it is deleted (`deleted_at`) or was taken down, with the reason the owner
sees) and `share_links` (every share link **with its code and address in full**: anyone who has
it can see the QR code, with the people it was emailed to and when).

*Generated files* (`images.py`): the picture of every code as a PNG, `qr_code/images/<name> -
<id>.png` (`_Trash/` for a deleted code), drawn from the code's own settings by the same
`QRCodeGenerator.render_png` the dashboard and the shared page use. They are made when the export
is built, from the row: nothing is stored or priced, so they come with the data whatever was
ticked under "Also download files" (a QR code has no files of its own to download). A code that
can't be drawn at all (too large, colours not accepted) has `image: null` and no picture; the
README says so.

*Held back* (README): reports about shared QR codes, who made them and what staff wrote about
them (the reason a code was taken down, if one was, is in the code).
"""

from apps.core import account_export as registry

from .images import extra_files
from .records import RECORD_TYPES


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='qr_code',
            name='QR Codes',
            record_types=RECORD_TYPES,
            extra_files=extra_files,
            held_back=(
                'reports other people made about a QR code you shared, who made them and what '
                'staff wrote about them (the reason a code was taken down, if one was, is in the '
                'code).',
                'the image files the site once wrote to its own disk: every code is drawn again '
                'from its settings into qr_code/images, as PNG whatever format the code uses. A '
                'code that cannot be drawn (too large, colours not accepted) has no picture: its '
                'record in qr_codes.json says "image": null.',
            ),
        )
    )
