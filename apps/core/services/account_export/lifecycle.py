"""The account export's `ExportKind` for the shared lifecycle (issue #416) and the functions that
call the engine with it (the build task, resuming, finishing, failing, downloading, ending), so
the views, jobs and tests don't know about the kind. See `apps.core.services.exports` for what
the lifecycle does and `planning` for what is created.

What differs from a product's export: the zips live in whichever storage the registry holds
(`storage`), the files are read from each app's own storage (`source_storage`), their SHA-256 is
kept for the manifest (`checksum_items`), **the charge is split between apps**, each at its own
price, so the two refunds are the kind's own (`refund_skipped`, `refund_failed`: each app refunds
its share, inside the transaction of the status change that makes them happen once) and storage
that is "paused" never matters (nothing is frozen: the user's right to their data does not depend
on their credits).
"""

import logging
from collections import Counter
from datetime import datetime
from typing import Any
from uuid import UUID

from django.tasks import task
from django.utils import timezone

from apps.core import account_export as registry
from apps.core.models import AccountExport, AccountExportItem, AccountExportPart, CoreSettings
from apps.core.services import exports as engine
from apps.core.services.exports import ExportKind

from . import storage as export_storage
from .content import write_content
from .emails import send_export_ready_email
from .naming import DOWNLOAD_PREFIX, user_zone

logger = logging.getLogger(__name__)

URL_NAME = 'core:account-export-detail'


def _can_notify(user: Any) -> bool:
    """An active account (`is_active` and the model's `STATUS_ACTIVE`): none of the notices go to
    one that can't sign in."""
    active = getattr(type(user), 'STATUS_ACTIVE', 'ACTIVE')
    return bool(user.is_active and getattr(user, 'status', active) == active)


def _retention_days() -> int:
    return CoreSettings.load().account_export_retention_days


def _refund_app(user: Any, label: str, credits: int, description: str) -> int:
    exporter = registry.get_exporter(label)
    if exporter is None or exporter.refund is None:
        logger.error(
            'Cannot refund %s credits of the data export of user %s: no %s', credits, user.pk, label
        )
        return 0
    exporter.refund(user, credits, description)
    return credits


def _refund_skipped(export: AccountExport) -> int:
    """Each app gives back its own price for each of its files that had vanished (once: this runs
    in the compare-and-swap of `building` -> `ready`)."""
    gone = Counter(export.items.filter(skipped=True).values_list('app', flat=True))
    total = 0
    for label, count in gone.items():
        charge = export.charges.get(label)
        if not charge:
            continue  # free files: nothing was charged
        credits = min(count * charge['price_per_file'], charge['credits'])
        if credits:
            exporter = registry.get_exporter(label)
            name = exporter.name if exporter else label
            total += _refund_app(
                export.user, label, credits, f'Data export: {count} {name} file(s) no longer there'
            )
    return total


def _refund_failed(export: AccountExport) -> int:
    """Everything charged goes back, each app its own share."""
    total = 0
    for label, charge in export.charges.items():
        if charge.get('credits'):
            total += _refund_app(
                export.user, label, charge['credits'], 'Data export could not be prepared'
            )
    return total


def _ready_body(export: AccountExport) -> str:
    from apps.core.datetime_format import PUBLIC, format_date

    parts = engine.plural(export.part_count, 'zip file')
    files = export.file_count - export.skipped_count
    with_files = f', with {engine.plural(files, "stored file")}' if files else ''
    available = (
        f' Available until {format_date(export.expires_at.date(), "full", PUBLIC)}.'
        if export.expires_at
        else ''
    )
    return f'Your data is in {parts}{with_files}.{available}'


def _source_storage(export: AccountExport, item: AccountExportItem) -> Any:
    exporter = registry.get_exporter(item.app)
    if exporter is None or exporter.storage is None:
        return None
    return exporter.storage()


def _no_refund(user: Any, credits: int, description: str) -> None:  # pragma: no cover
    raise RuntimeError('Account exports refund through refund_skipped and refund_failed')


@task(queue_name='default')
def build_part(export_id: str, number: int) -> None:
    """Build one zip file of an export, then queue the next, or finish the export. Never raises:
    a failure is retried (`resume_stalled`) until the attempts run out, then fails the export."""
    engine.build_part(KIND, export_id, number)


KIND = ExportKind(
    source='core',
    label='Data export',
    ready_title='Your data export is ready',
    failed_title='Your data export could not be prepared',
    file_noun='stored file',
    download_prefix=DOWNLOAD_PREFIX,
    detail_url_name=URL_NAME,
    export_model=AccountExport,
    part_model=AccountExportPart,
    item_model=AccountExportItem,
    build_task=build_part,
    send_ready_email=send_export_ready_email,
    load_config=CoreSettings.load,
    get_storage=export_storage.require_storage,
    export_prefix=export_storage.export_prefix,
    is_frozen=lambda user: False,
    frozen_error=lambda: RuntimeError('Account exports are never frozen'),
    refund=_no_refund,
    can_notify=_can_notify,
    write_index=write_content,
    timezone_of=user_zone,
    retention_days=_retention_days,
    source_storage=_source_storage,
    checksum_items=True,
    refund_skipped=_refund_skipped,
    refund_failed=_refund_failed,
    ready_body=_ready_body,
)


def notice_key(export_id: object) -> str:
    return engine.notice_key(KIND, export_id)


def export_url_path(export_id: object) -> str:
    return engine.export_url_path(KIND, export_id)


def next_part_to_build(export: AccountExport) -> int | None:
    return engine.next_part_to_build(export)


def resume_stalled(now: datetime | None = None) -> int:
    """Queue the next part of every build nobody is working on (`core.retry_account_exports`)."""
    return engine.resume_stalled(KIND, now)


def finish_export(export_id: UUID) -> bool:
    return engine.finish_export(KIND, export_id)


def fail_export(export_id: UUID, reason: str = '') -> bool:
    return engine.fail_export(KIND, export_id, reason)


def part_name(export: AccountExport, number: int) -> str:
    return engine.part_name(KIND, export, number)


def part_download(export: AccountExport, number: int) -> tuple[str, AccountExportPart]:
    """A short-lived "Save As" URL for one zip of a ready export, with that zip's row."""
    return engine.part_download(KIND, export, number)


def part_download_url(export: AccountExport, number: int) -> str:
    return engine.part_download_url(KIND, export, number)


def discard(export: AccountExport) -> bool:
    return engine.discard(KIND, export)


def delete_export(export: AccountExport) -> bool:
    """The user deletes an export: its zips go now. No refund. Idempotent."""
    return engine.delete_export(KIND, export)


def expire_exports(now: datetime | None = None) -> int:
    """Daily: exports past `expires_at` are marked expired and their zips deleted."""
    return engine.expire_exports(KIND, now)


def delete_all_for_user(user_id: object) -> None:
    """Every zip of a user's, whatever the export's state: what deleting an account does (issue
    #417), since the prefix is not under the user's own."""
    storage = export_storage.get_storage()
    if storage is not None:
        storage.delete_prefix(export_storage.user_prefix(user_id))


def now() -> datetime:  # pragma: no cover - a seam tests don't need
    return timezone.now()
