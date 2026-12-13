"""W-9 Tracker's part of "Download your data" (issue #416). Registered with
`apps.core.account_export` from `W9Config.ready()`; the long version is CLAUDE.md, "Download your
data" and "W-9 Tracker".

**The rule: the export holds what the user can already see in W-9 Tracker, and nothing more.**
The full taxpayer ID is never stored by the site, so it is nowhere in the data: a W-9 record has
`tin_type` and `tin_last4`, and every piece of free text (a name, an address, a note, a file name,
a vendor's name) goes through `tin.redact_full_tin`, as the W-9 API does.

*Records* (`records.py`; field names follow `/api/w9/` where it has the field): `forms` (every
field of every W-9, the Trash included, flagged by `deleted_at`, and where its file is in the
export), `decisions` (the 1099 decisions per vendor per tax year), `not_needed` (the vendors marked
"W-9 not needed"), `contacts` (accounting contacts), `shares` (what was sent to accounting: the
link in full, the people it was emailed to and the log of downloads, **without their IP
addresses**), `requests` (the W-9s asked of vendors, the link in full), `vendor_emails` (the
address a vendor was last asked at), `inbox` (the address W-9s are emailed to and the accepted
senders), `inbound_emails` and `exports`.

*Files* (`files.py`): every stored W-9 file, as `<vendor>/<name> - <date>.<ext>` (the paths the
site's own "Download files" gives, under `_Trash/` for the Trash), each costing
`W9Settings.export_price_per_file`. W-9 files hold full taxpayer IDs, so the dialog and the README
**warn** that the zip is not encrypted. W-9 Tracker's storage is optional: while it is not set up
there are no files to offer. A frozen account still exports.

*Held back* (README): abuse reports about requests, the IP addresses of the people who downloaded
what was shared, the codes emailed to them, the storage keys and checksums, the raw emails and the
zip files of past exports.
"""

from apps.billing.account_export import file_charging
from apps.core import account_export as registry

from .files import plan_files, storage
from .records import RECORD_TYPES

WARNING = (
    'The W-9 files contain the full taxpayer ID (SSN or EIN) of the people and companies who '
    'sent them, which the site never shows in its pages. The zip files are not encrypted: keep '
    'them somewhere safe and delete them when you are done.'
)


def register() -> None:
    charge, refund = file_charging('w9')
    registry.register(
        registry.AccountExporter(
            label='w9',
            name='W-9 Tracker',
            record_types=RECORD_TYPES,
            plan_files=plan_files,
            storage=storage,
            charge=charge,
            refund=refund,
            warning=WARNING,
            held_back=(
                'reports made about a W-9 request, the IP addresses of the people who downloaded '
                'W-9s you shared, the codes emailed to them, and the raw emails W-9s arrived in.',
                'storage locations and checksums of the files, and the zip files of your past '
                '"Download files" exports (they are listed).',
                'the taxpayer ID beyond its last 4 digits: the site never stores the rest, it '
                'only exists inside the W-9 files.',
            ),
        )
    )
