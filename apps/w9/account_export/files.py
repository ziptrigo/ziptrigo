"""The files W-9 Tracker puts in "Download your data" (issue #416): what `plan_files` offers.

One entry per stored W-9 file (finished uploads only, the Trash included, flagged by a `_Trash/`
folder). Paths are the ones the site's own "Download files" gives (`export_plan.plan_export`:
`<vendor>/<name on the form> - <signed date>.<ext>`, made safe: a whole taxpayer ID in a name is
masked and nothing a spreadsheet would run starts a component). There are no kept originals (W-9
files are never shrunk), so ticking only "Kept originals" offers nothing. Each file costs
`W9Settings.export_price_per_file`. A frozen account still plans; **storage not being set up
means there are no files to offer** (`storage()` answers `None`).
"""

from apps.accounts.models import User
from apps.core import account_export as registry

from ..models import W9Form, W9Settings
from ..services import storage as w9_storage
from ..services.export_plan import ExportRow, plan_export

#: One part, whatever the size: core packs the zips itself.
_ONE_PART = 1 << 60


def storage():
    return w9_storage.get_storage() if w9_storage.is_configured() else None


def ref(form_id) -> str:
    return f'w9:{form_id}'


def _path(path: str, *, trashed: bool) -> str:
    """The site's path for the file, under `_Trash/` for the Trash. A live file's first folder is
    the vendor: one named like a special folder is never taken for it."""
    if trashed:
        return f'{registry.TRASH_FOLDER}/{path}'
    first, slash, rest = path.partition('/')
    return f'{registry.unreserved(first)}{slash}{rest}' if slash else path


def plan_files(user: User, choices: registry.FileChoices) -> registry.FilesPlan:
    config = W9Settings.load()
    if not choices.current:
        return registry.FilesPlan(entries=[], price_per_file=config.export_price_per_file)
    queryset = (
        W9Form.objects.filter(user=user, uploaded=True)
        .exclude(file_key='')
        .order_by()
        .values_list(
            'id',
            'vendor__name',
            'legal_name',
            'business_name',
            'signed_on',
            'created_at',
            'content_type',
            'original_filename',
            'file_key',
            'size_bytes',
            'deleted_at',
        )
    )
    rows: dict = {}
    trashed: set = set()
    for (
        form_id,
        vendor,
        legal_name,
        business_name,
        signed_on,
        created_at,
        content_type,
        original_filename,
        file_key,
        size_bytes,
        deleted_at,
    ) in queryset.iterator(chunk_size=1000):
        rows[form_id] = ExportRow(
            form_id=form_id,
            vendor=vendor or '',
            legal_name=legal_name,
            business_name=business_name,
            signed_on=signed_on,
            created_at=created_at,
            content_type=content_type,
            original_filename=original_filename,
            file_key=file_key,
            size_bytes=size_bytes,
        )
        if deleted_at is not None:
            trashed.add(form_id)
    plan = plan_export(list(rows.values()), _ONE_PART)
    entries = [
        registry.FileEntry(
            ref=ref(item.row.form_id),
            key=item.row.file_key,
            path=_path(item.path, trashed=item.row.form_id in trashed),
            size_bytes=item.row.size_bytes,
            kind=registry.KIND_CURRENT,
        )
        for item in plan.items
    ]
    return registry.FilesPlan(entries=entries, price_per_file=config.export_price_per_file)
