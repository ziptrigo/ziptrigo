"""The files Receipts puts in "Download your data" (issue #416): what `plan_files` offers.

One entry per stored file: a receipt's own file (page 1), every page of a merged receipt, an
emailed body (`email.html` / `email.txt`), the receipts in the Trash too; **never an upload still
in flight** (`uploaded=False`: invisible in the site). `kind='current'` is the file the site
shows now (a shrunk file is the smaller one); `kind='original'` is the kept original of a shrunk
file, while it is kept. A HEIC's JPEG rendering is a derivative and is not offered. Each entry
costs `ReceiptsSettings.export_price_per_file`.

Paths (under `receipts/files/` in the zip): `<vendor>/<date> - <name>` (`Page 2 of 3 - ` in front
for a merged receipt's pages), under `_Trash/` for a receipt in the Trash and `_Originals/` for kept
originals. The vendor is one folder (a `/` in it is `_`) that can never be one of those two
(`registry.folder_text`). `core` cleans every component and keeps them unique. The `ref`s are
`receipt:<id>:<page>` and `receipt:<id>:<page>:original`, which the records look the written path
up by.

**A frozen account still plans** (its storage is unpaid, but the files are the user's own), and
the storage answers like the site's: `get_storage()`.
"""

from collections.abc import Iterator
from datetime import date

from apps.accounts.models import User
from apps.core import account_export as registry

from ..models import Receipt, ReceiptPage, ReceiptsSettings
from ..services import storage as receipts_storage
from ..services.files import default_name_for

NO_VENDOR = 'No vendor'
UNDATED = 'undated'


def storage():
    return receipts_storage.get_storage()


def current_ref(receipt_id, number: int) -> str:
    return f'receipt:{receipt_id}:{number}'


def original_ref(receipt_id, number: int) -> str:
    return f'receipt:{receipt_id}:{number}:original'


def _path(
    *,
    vendor: str,
    receipt_date: date | None,
    name: str,
    number: int,
    page_total: int,
    trashed: bool,
    original: bool,
) -> str:
    folders = registry.special_folders(trashed=trashed, original=original)
    folders.append(registry.folder_text(vendor or NO_VENDOR, NO_VENDOR))
    when = receipt_date.isoformat() if receipt_date else UNDATED
    prefix = f'Page {number} of {page_total} - ' if page_total > 1 else ''
    return '/'.join([*folders, f'{prefix}{when} - {name}'])


def _entries(
    *,
    receipt_id,
    number: int,
    page_total: int,
    vendor: str,
    receipt_date: date | None,
    trashed: bool,
    file_key: str,
    size_bytes: int,
    filename: str,
    content_type: str,
    kept_file_key: str,
    kept_size_bytes: int,
    kept_filename: str,
    kept_content_type: str,
    choices: registry.FileChoices,
) -> Iterator[registry.FileEntry]:
    common = {
        'vendor': vendor,
        'receipt_date': receipt_date,
        'number': number,
        'page_total': page_total,
        'trashed': trashed,
    }
    if choices.current and file_key:
        yield registry.FileEntry(
            ref=current_ref(receipt_id, number),
            key=file_key,
            path=_path(name=filename or default_name_for(content_type), original=False, **common),
            size_bytes=size_bytes,
            kind=registry.KIND_CURRENT,
        )
    if choices.originals and kept_file_key:
        yield registry.FileEntry(
            ref=original_ref(receipt_id, number),
            key=kept_file_key,
            path=_path(
                name=kept_filename or default_name_for(kept_content_type),
                original=True,
                **common,
            ),
            size_bytes=kept_size_bytes,
            kind=registry.KIND_ORIGINAL,
        )


def plan_files(user: User, choices: registry.FileChoices) -> registry.FilesPlan:
    """Every file the user's receipts store that the choices want. Two queries (the receipts, and
    the pages after the first), read as streams."""
    config = ReceiptsSettings.load()
    entries: list[registry.FileEntry] = []
    receipts = (
        Receipt.objects.filter(user=user, uploaded=True)
        .order_by()
        .values_list(
            'id',
            'vendor',
            'receipt_date',
            'deleted_at',
            'page_count',
            'file_key',
            'size_bytes',
            'original_filename',
            'content_type',
            'kept_file_key',
            'kept_size_bytes',
            'kept_filename',
            'kept_content_type',
        )
    )
    info: dict = {}
    for row in receipts.iterator(chunk_size=1000):
        (receipt_id, vendor, receipt_date, deleted_at, page_count, *file) = row
        info[receipt_id] = (vendor, receipt_date, deleted_at is not None, page_count)
        entries += _entries(
            receipt_id=receipt_id,
            number=1,
            page_total=page_count,
            vendor=vendor,
            receipt_date=receipt_date,
            trashed=deleted_at is not None,
            file_key=file[0],
            size_bytes=file[1],
            filename=file[2],
            content_type=file[3],
            kept_file_key=file[4],
            kept_size_bytes=file[5],
            kept_filename=file[6],
            kept_content_type=file[7],
            choices=choices,
        )
    pages = (
        ReceiptPage.objects.filter(receipt__user=user, receipt__uploaded=True)
        .order_by()
        .values_list(
            'receipt_id',
            'number',
            'file_key',
            'size_bytes',
            'original_filename',
            'content_type',
            'kept_file_key',
            'kept_size_bytes',
            'kept_filename',
            'kept_content_type',
        )
    )
    for receipt_id, number, *file in pages.iterator(chunk_size=1000):
        if receipt_id not in info:  # pragma: no cover - a page of a receipt just made
            continue
        vendor, receipt_date, trashed, page_count = info[receipt_id]
        entries += _entries(
            receipt_id=receipt_id,
            number=number,
            page_total=max(page_count, number),
            vendor=vendor,
            receipt_date=receipt_date,
            trashed=trashed,
            file_key=file[0],
            size_bytes=file[1],
            filename=file[2],
            content_type=file[3],
            kept_file_key=file[4],
            kept_size_bytes=file[5],
            kept_filename=file[6],
            kept_content_type=file[7],
            choices=choices,
        )
    return registry.FilesPlan(entries=entries, price_per_file=config.export_price_per_file)
