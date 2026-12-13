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
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.tasks import task
from django.utils import timezone

from apps.core import account_export as registry
from apps.core.models import AccountExport, AccountExportItem, AccountExportPart, CoreSettings
from apps.core.models.exports import ExportStatus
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
    """Give `credits` back to `user` for app `label`: through the app's own `refund` hook, else
    (its exporter is no longer registered: an app removed or renamed while an export was being
    built) through billing's registered `Credits.refund` with `source=<label>`, so the credits
    are never swallowed. Returns how many were refunded (0 only when neither hook exists, which
    logs an error with everything needed to refund by hand)."""
    exporter = registry.get_exporter(label)
    if exporter is not None and exporter.refund is not None:
        exporter.refund(user, credits, description)
        return credits
    credit_hooks = registry.get_credits()
    if credit_hooks is not None and credit_hooks.refund is not None:
        logger.warning(
            'The %s exporter is no longer registered: refunding %s credits of the data export '
            'of user %s through billing',
            label,
            credits,
            user.pk,
        )
        credit_hooks.refund(user, credits, description, label)
        return credits
    logger.error(
        'Cannot refund %s credits (source %s) of the data export of user %s: no refund hook',
        credits,
        label,
        user.pk,
    )
    return 0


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
    """Where an item's file is read from: its app's own storage, `None` when it has none (the
    file is then skipped and refunded). The engine asks for every item, so the answer is kept
    per `(export, app)` for the length of one part's build rather than asking the app's factory
    once per file."""
    key = (export.pk, item.app)
    if key not in _source_storages:
        exporter = registry.get_exporter(item.app)
        _source_storages[key] = (
            exporter.storage() if exporter is not None and exporter.storage is not None else None
        )
    return _source_storages[key]


#: `(export id, app label) -> storage`, cleared by `build_part` when it ends (a build is one
#: task on one thread; a factory that builds a client builds one per part, not one per file).
_source_storages: dict[tuple[Any, str], Any] = {}


def _no_refund(user: Any, credits: int, description: str) -> None:  # pragma: no cover
    raise RuntimeError('Account exports refund through refund_skipped and refund_failed')


@task(queue_name='default')
def build_part(export_id: str, number: int) -> None:
    """Build one zip file of an export, then queue the next, or finish the export. Never raises:
    a failure is retried (`resume_stalled`) until the attempts run out, then fails the export."""
    try:
        engine.build_part(KIND, export_id, number)
    finally:
        _source_storages.clear()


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


def expire_without_storage(now: datetime | None = None) -> int:
    """No storage is registered (the feature is off in this environment): the ready exports past
    `expires_at` are marked expired anyway (a status change only), so their pages stop offering
    Download buttons that could only fail. Their zips and rows are left for `expire_exports`,
    which finishes any ended export that still has some once storage is back. Returns how many
    were marked."""
    return AccountExport.objects.filter(
        status=ExportStatus.READY, expires_at__lte=now or timezone.now()
    ).update(status=ExportStatus.EXPIRED)


def fail_without_storage() -> int:
    """No storage is registered: a build can never finish, so every export still being built is
    failed, refunded in full and its user told, instead of staying charged and stuck. Returns how
    many were failed."""
    failed = 0
    for export_id in list(
        AccountExport.objects.filter(status=ExportStatus.BUILDING).values_list('pk', flat=True)
    ):
        try:
            if fail_export(export_id, 'Storage for data exports is not set up.'):
                failed += 1
        except Exception:
            logger.exception('Could not fail export %s', export_id)
    return failed


def delete_all_for_user(user_id: object) -> None:
    """Every zip of a user's, whatever the export's state, in one `delete_prefix` (raises when S3
    refuses an object). The prefix is not under the user's own, so deleting an account has to do
    this itself: `delete_user_exports` below, queued by the `pre_delete(User)` receiver in
    `apps.core.apps`. Does nothing while no storage is registered."""
    storage = export_storage.get_storage()
    if storage is not None:
        storage.delete_prefix(export_storage.user_prefix(user_id))


#: How long to wait before each retry of `delete_user_exports` (so it runs at most one more time
#: than there are delays). The `User` row, and with it the `AccountExport` rows that would let
#: the daily job find the zips, is gone by then: the task itself has to keep trying.
USER_EXPORTS_RETRY_DELAYS = (
    timedelta(minutes=5),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
)


@task(queue_name='default')
def delete_user_exports(user_id: str, attempt: int = 1) -> None:
    """Delete every data-export zip of a (deleted) user. Queued on commit by the
    `pre_delete(User)` receiver of `CoreConfig.ready()`; receives the plain id (the row is gone).

    `delete_prefix` raises when S3 refuses any object, and the task queue never retries a failed
    task, so a failure queues this task again (`attempt` + 1) after the next of
    `USER_EXPORTS_RETRY_DELAYS`, like Receipts' and To-do's `delete_user_storage`: bounded, and
    durable because the retry is a queued task. After the last try it logs an error with the
    prefix and gives up (the objects then need removing by hand)."""
    prefix = export_storage.user_prefix(user_id)
    try:
        delete_all_for_user(user_id)
    except Exception:
        if attempt > len(USER_EXPORTS_RETRY_DELAYS):
            logger.exception(
                'Giving up deleting the data export zips under %s after %s attempts: '
                'they remain in the bucket',
                prefix,
                attempt,
            )
            return
        delay = USER_EXPORTS_RETRY_DELAYS[attempt - 1]
        logger.warning(
            'Deleting the data export zips under %s failed (attempt %s); retrying in %s',
            prefix,
            attempt,
            delay,
            exc_info=True,
        )
        _requeue_user_exports(user_id, attempt + 1, delay)
        return
    logger.info('Deleted the data export zips under %s', prefix)


def _requeue_user_exports(user_id: str, attempt: int, delay: timedelta) -> None:
    """Queue `delete_user_exports` again to run after `delay`. A backend that cannot defer a task
    (the immediate one the tests run on) runs it at once."""
    retry = delete_user_exports
    if retry.get_backend().supports_defer:
        retry = retry.using(run_after=timezone.now() + delay)
    retry.enqueue(user_id, attempt)


def now() -> datetime:  # pragma: no cover - a seam tests don't need
    return timezone.now()
