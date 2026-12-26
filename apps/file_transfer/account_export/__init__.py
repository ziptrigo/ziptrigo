"""File transfer's part of "Download your data" (issue #416). Registered with
`apps.core.account_export` from `FileTransferConfig.ready()`; the long version is CLAUDE.md,
"Download your data" and "File transfer specifics".

**The rule: the export holds what the user can already see in File transfer, and nothing more.**

**Metadata only, no files** (decided on the issue): a transfer's files live there only while the
transfer is available and are deleted when it ends, so the export lists them (name, size, when)
and offers no "Also download files" for this app. The dashboard has the live files.

*Records* (`records.py`; field names follow `/api/ft/` wherever it has the field): `transfers`
(what you sent: title, Markdown message as typed, status, expiry, download limit, whether it has a
password (never the password or its hash), the files listed, the people it was emailed to and
when, the address `/t/<slug>` **in full**: anyone who has it can download, and the reason staff
gave when one was taken down), `requests` (the file requests you made: the audience, limits,
whether it is open or done and by whom, the invited people, and the files people uploaded with the
name and email each uploader gave, as the dashboard shows them) and `downloads` (the download log
of every transfer and request: when and which file, or no file (`kind: zip_or_removed_file`: "Download
all", or a file removed since, which the log cannot tell apart; `photos_zip`: some photos of an
album); **never the visitor's IP address**).

A draft that was abandoned and cleaned up (never sent) is not a transfer you sent and is left out.

A photo album adds its settings to the transfer, and to each photo what was read from it (when it was
taken, the camera, whether it says where: never the place, which isn't kept).

*Held back* (README): reports about your transfers, who made them and what staff wrote, the block
list (staff only), the IP addresses of the people who downloaded or uploaded, password hashes,
storage locations and checksums, and the bookkeeping of anonymous sending.
"""

from apps.core import account_export as registry

from .records import RECORD_TYPES


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='file_transfer',
            name='File Transfer',
            record_types=RECORD_TYPES,
            held_back=(
                'the files themselves, and the smaller copies made for a photo album: File transfer deletes them when a transfer ends, so only '
                'their names, sizes and dates are listed. Download live files from the '
                'dashboard while the transfer is available.',
                'reports other people made about a transfer, who made them and what staff wrote '
                'about them (the reason a transfer was taken down, if one was, is in the '
                'transfer), and the sender block list, which only staff use.',
                'the IP addresses of the people who downloaded your transfers or uploaded to '
                'your requests (the dates and files of each download are in downloads.json).',
                'password hashes, storage locations and checksums of files, and the '
                'bookkeeping of anonymous sending.',
            ),
        )
    )
