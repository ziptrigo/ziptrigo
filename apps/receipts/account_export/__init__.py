"""Receipts' part of "Download your data" (issue #416). Registered with `apps.core.account_export`
from `ReceiptsConfig.ready()`; the long version is CLAUDE.md, "Download your data" and "Receipts".

**The rule: the export holds what the user can already see in Receipts, and nothing more.**

*Records* (`records.py`; field names follow the JWT API's `/api/receipts/` wherever it has the
field): `receipts` (everything extracted and everything the user typed, the status and why it
failed, the vendor, the category, the duplicate flag, **every page of a merged receipt** with its
crop and rotation, what shrinking it came to and where the file and its kept original are in the
export; the Trash included, flagged by `deleted_at`), `categories`, `inbox` (the address, accepted
senders, default currency, the auto-crop and shrink choices), `inbound_emails` (who emailed, the
subject, the outcome) and `exports` (the metadata of past "Download files" exports).

*Files* (`files.py`): every stored file of every receipt (a merged receipt's every page, an emailed
body, the Trash's), as the site shows it now (a shrunk file is the smaller one) and, ticked
separately, the kept originals of shrunk files. Each file costs
`ReceiptsSettings.export_price_per_file`. A frozen (unpaid) account still exports: it is the
user's data.

*Held back* (README): the raw AI answers, the stripped copies of emails, the S3 keys, checksums of
uploads, Gmail forwarding codes, and the receipts' own export zips.
"""

from apps.billing.account_export import file_charging
from apps.core import account_export as registry

from .files import plan_files, storage
from .records import RECORD_TYPES


def register() -> None:
    charge, refund = file_charging('receipts')
    registry.register(
        registry.AccountExporter(
            label='receipts',
            name='Receipts',
            record_types=RECORD_TYPES,
            plan_files=plan_files,
            storage=storage,
            charge=charge,
            refund=refund,
            held_back=(
                'what the AI answered about each receipt (a raw reply is kept for support, not '
                'for you), the shortened copies of emails kept for their senders and subjects, '
                'storage locations and upload checksums, and the codes Gmail sends to confirm a '
                'forwarding address.',
                'the zip files of your past "Download files" exports (they are listed, and '
                'deleted by themselves after a while).',
                'the files themselves, unless you ticked "Also download files": a receipt record '
                'then says where its file is.',
            ),
        )
    )
