"""Planning and creating an account export (issue #416): reading what each app would put in, the
quote, the refusals and the charge. The lifecycle from the moment the rows are written (the
build, the refunds, the resilience, the download and the ending) is the shared engine's
(`apps.core.services.exports`, driven by `lifecycle.KIND`).

**What is planned** is only the stored files: the data (JSON, XLSX, the manifest and the README)
is generated when part 1 is built. Each app that has files (`AccountExporter.plan_files`) is asked
for its entries when the user ticked "Also download files" (even for apps they have not ticked,
so the dialog can say how many files and how much each would add); the entries of the ticked apps
become the export's items, packed into zips of about `CoreSettings.account_export_part_bytes`,
under `<app label>/files/<path>`: **core puts every stored file under `files/` itself**, so the
app's `FileEntry.path` is relative to that folder (`Acme/x.pdf`) and can't collide with the
generated files. An app whose storage is not set up (`storage()` answers `None`) or
whose planning raises is left out and recorded in `options['unavailable']`; the README says so.

**Charging.** Every file costs its app's `price_per_file` (current + original of one file = 2).
`create_export` writes the export and charges every app (`AccountExporter.charge`, which spends
`source='<label>'`) in **one transaction opened here**, so the charge across apps is
all-or-nothing; an app's `charge` raises the exception billing registered when the balance can't
cover it, which becomes `NotEnoughCreditsError` with nothing charged or created.

**Flow.** `prepare_export` reads and plans with no lock; `check_export` is `create_export`'s
refusals with no write (a view runs it before it spends a rate-limit hit and before it consumes
the emailed code); `create_export` decides again under the transaction, re-reading the plan: if a
file, a size or a price differs from what the user confirmed it raises `ExportCostChangedError`
(nothing charged) when the cost differs, else uses the fresh plan. **It takes the user's row
lock only for the write** (after the plan was re-read, so the lock is held for the charge and a
few inserts), so the quota (`limits`) is counted after any concurrent start's commit; "one at a
time" is the partial unique constraint `core_account_export_one_building_per_user`.
"""

import logging
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any

from django.db import IntegrityError, transaction

from apps.core import account_export as registry
from apps.core.models import AccountExport, AccountExportItem, AccountExportPart, CoreSettings
from apps.core.models.exports import ExportStatus
from apps.core.services.export_errors import ExportCostChangedError, ExportInProgressError
from apps.core.services.export_names import (
    clean_file_name,
    clean_folder_name,
    pack_parts,
    unique_path,
)
from apps.core.services.exports import build_order

from . import limits
from . import storage as export_storage
from .errors import ExportsOffError, NotEnoughCreditsError
from .options import ExportOptions

logger = logging.getLogger(__name__)

#: The folder, inside an app's, every stored file is written to.
STORED_FILES_FOLDER = 'files'

_KIND_ORDER = {registry.KIND_CURRENT: 0, registry.KIND_ORIGINAL: 1}


@dataclass(frozen=True, slots=True)
class AppFiles:
    """One app with files, as the dialog lists it."""

    label: str
    name: str
    warning: str
    file_count: int = 0
    total_bytes: int = 0
    price_per_file: int = 0
    selected: bool = False
    available: bool = True
    """False while the app's storage is not set up here, or its planning failed."""

    @property
    def cost(self) -> int:
        return self.file_count * self.price_per_file


@dataclass(frozen=True, slots=True)
class PlannedFile:
    app: str
    ref: str
    key: str
    path: str
    """The final path in the zip: `<app label>/files/<path>`."""
    size_bytes: int
    kind: str
    part_number: int


@dataclass(frozen=True, slots=True)
class Quote:
    """What an export of these options would be (no writes)."""

    file_count: int
    total_bytes: int
    part_count: int
    cost: int
    balance: int
    retention_days: int
    part_bytes: int
    apps: tuple[AppFiles, ...]
    """Every app that has files, when the user ticked files (selected or not)."""

    @property
    def affordable(self) -> bool:
        return self.balance >= self.cost


@dataclass(frozen=True, slots=True)
class Prepared:
    """What reading and planning came to: made once per request, outside any lock, and handed
    from `check_export` to `create_export` (which decides again before it writes)."""

    options: ExportOptions
    files: tuple[PlannedFile, ...]
    quote: Quote
    charges: dict[str, dict[str, int]]
    """`{label: {files, price_per_file, credits}}` for the apps that charge something."""

    @property
    def cost(self) -> int:
        return self.quote.cost

    def fingerprint(self) -> tuple:
        """What must still be true when the export is written for the user's confirmation to
        hold: the files (and so their sizes, paths and zips) and what each app charges."""
        return (
            tuple(
                (f.app, f.ref, f.key, f.kind, f.size_bytes, f.path, f.part_number)
                for f in self.files
            ),
            tuple(
                sorted(
                    (label, tuple(sorted(charge.items()))) for label, charge in self.charges.items()
                )
            ),
            self.quote.part_bytes,
        )


def file_apps() -> list[registry.AccountExporter]:
    """The apps that can have files."""
    return registry.exporters_with_files()


def _clean_path(path: str) -> tuple[str, str]:
    """`(directory, file name)` of an app's relative path, every component cleaned so nothing can
    climb out of the app's folder or break an extractor: no `..`, no empty parts."""
    parts = [part for part in path.replace('\\', '/').split('/') if part not in ('', '.', '..')]
    if not parts:
        return '', clean_file_name('file')
    *folders, name = parts
    clean_folders = [clean_folder_name(folder, '_') for folder in folders]
    return '/'.join(clean_folders), clean_file_name(name)


def _planned_for(
    exporter: registry.AccountExporter, entries: list[registry.FileEntry], used: set[str]
) -> list[tuple[registry.FileEntry, str]]:
    result = []
    for entry in sorted(
        entries,
        key=lambda e: (e.path.casefold(), _KIND_ORDER.get(e.kind, 2), e.ref),
    ):
        directory, name = _clean_path(entry.path)
        # Always under `<label>/files/`: no stored file can share a name with a generated one
        # (`<name>.json`, `<label>.xlsx`, `schemas/...`, an app's extra files, which `content`
        # de-duplicates against these).
        root = f'{exporter.label}/{STORED_FILES_FOLDER}'
        folder = f'{root}/{directory}' if directory else root
        result.append((entry, unique_path(folder, name, used)))
    return result


def _plan_app(
    user: Any, exporter: registry.AccountExporter, options: ExportOptions
) -> registry.FilesPlan | None:
    """The app's plan, or `None` when it can't be made (no storage, or the hook raised)."""
    try:
        if exporter.storage is not None and exporter.storage() is None:
            return None
        assert exporter.plan_files is not None
        return exporter.plan_files(user, options.choices)
    except Exception:
        logger.exception('Planning the files of %s for a data export failed', exporter.label)
        return None


def prepare_export(user: Any, options: ExportOptions) -> Prepared:
    """Read what the options select and plan it. No writes, no locks."""
    config = CoreSettings.load()
    planned: list[PlannedFile] = []
    app_files: list[AppFiles] = []
    charges: dict[str, dict[str, int]] = {}
    unavailable: list[str] = []
    used: set[str] = set()
    sizes: list[int] = []

    if options.files:
        for exporter in file_apps():
            selected = exporter.label in options.apps
            plan = _plan_app(user, exporter, options)
            if plan is None:
                app_files.append(
                    AppFiles(
                        exporter.label,
                        exporter.name,
                        exporter.warning,
                        selected=selected,
                        available=False,
                    )
                )
                if selected:
                    unavailable.append(exporter.label)
                continue
            entries = [entry for entry in plan.entries if options.choices.wants(entry.kind)]
            price = max(int(plan.price_per_file), 0)
            total = sum(entry.size_bytes for entry in entries)
            app_files.append(
                AppFiles(
                    exporter.label,
                    exporter.name,
                    exporter.warning,
                    file_count=len(entries),
                    total_bytes=total,
                    price_per_file=price,
                    selected=selected,
                )
            )
            if not selected or not entries:
                continue
            if price:
                charges[exporter.label] = {
                    'files': len(entries),
                    'price_per_file': price,
                    'credits': len(entries) * price,
                }
            for entry, path in _planned_for(exporter, list(entries), used):
                planned.append(
                    PlannedFile(
                        exporter.label, entry.ref, entry.key, path, entry.size_bytes, entry.kind, 0
                    )
                )
                sizes.append(entry.size_bytes)

    numbers = pack_parts(sizes, config.account_export_part_bytes)
    files = tuple(
        replace(file, part_number=number) for file, number in zip(planned, numbers, strict=True)
    )
    quote = Quote(
        file_count=len(files),
        total_bytes=sum(sizes),
        part_count=max(numbers, default=1),
        cost=sum(charge['credits'] for charge in charges.values()),
        balance=registry.get_balance(user),
        retention_days=config.account_export_retention_days,
        part_bytes=config.account_export_part_bytes,
        apps=tuple(app_files),
    )
    return Prepared(
        options=replace(options, unavailable=tuple(unavailable)),
        files=files,
        quote=quote,
        charges=charges,
    )


def quote_export(user: Any, options: ExportOptions) -> Quote:
    """The files, their size, the zips and the cost. No writes."""
    return prepare_export(user, options).quote


def building(user: Any) -> bool:
    return AccountExport.objects.filter(user=user, status=ExportStatus.BUILDING).exists()


def _refuse_early(user: Any) -> None:
    """The refusals that need no plan: the feature off, an export being built, the quota used
    (`ExportQuotaError`, three started in the last 30 days)."""
    if not export_storage.is_available():
        raise ExportsOffError()
    if building(user):
        raise ExportInProgressError()
    limits.check_quota(user)


def _lock_user(user: Any) -> None:
    """Take the user's row lock (`FOR NO KEY UPDATE`: it does not stop others inserting rows that
    point at the user) for the rest of the transaction, so two starts for one user take turns and
    the quota is counted after the first's commit. `core` can't import `accounts`, so the model
    is the user's own class. Lock order: this first, then the credit account (`_charge`)."""
    # `user.__class__`, not `type(user)`: a request's user is a `SimpleLazyObject`.
    user.__class__._default_manager.select_for_update(no_key=True).filter(pk=user.pk).first()


def _refuse_for(prepared: Prepared, expected_cost: int | None) -> None:
    if expected_cost is not None and expected_cost != prepared.cost:
        raise ExportCostChangedError(prepared.cost)


def check_export(
    user: Any,
    options: ExportOptions,
    *,
    expected_cost: int | None = None,
    prepared: Prepared | None = None,
) -> Prepared:
    """`create_export`'s refusals, told without locks or writes, so a view can refuse before it
    spends a rate-limit hit or consumes the emailed code: the feature off (`ExportsOffError`), an
    export being built (`ExportInProgressError`), the quota used (`ExportQuotaError`: three
    started in the last 30 days, see `limits`), the cost not being `expected_cost`
    (`ExportCostChangedError`, nothing charged; `None` accepts any) and a balance that can't pay
    (`NotEnoughCreditsError`). Returns what it read, to pass on as `prepared`."""
    _refuse_early(user)
    prepared = prepared or prepare_export(user, options)
    _refuse_for(prepared, expected_cost)
    if prepared.cost and prepared.quote.balance < prepared.cost:
        raise NotEnoughCreditsError()
    return prepared


def create_export(
    user: Any,
    options: ExportOptions,
    *,
    expected_cost: int | None = None,
    prepared: Prepared | None = None,
) -> AccountExport:
    """Charge for and start an export of `options`.

    Raises `ExportsOffError`, `ExportInProgressError`, `ExportQuotaError`,
    `ExportCostChangedError` (the cost is not `expected_cost`) and `NotEnoughCreditsError`. A
    refusal changes and charges nothing, and spends none of the quota: it is a count of the
    exports written (`limits`).
    `prepared` is what `check_export` returned; it is re-read, not trusted.
    """
    from .lifecycle import build_part

    _refuse_early(user)
    prepared = prepared or prepare_export(user, options)
    _refuse_for(prepared, expected_cost)
    try:
        with transaction.atomic():
            fresh = prepare_export(user, options)
            if fresh.fingerprint() != prepared.fingerprint():
                prepared = fresh
            _refuse_for(prepared, expected_cost)
            # Decided again under the user's lock: two starts at once can't both pass.
            _lock_user(user)
            limits.check_quota(user)
            export = _write_export(user, prepared)
            _charge(user, prepared)
            from apps.core.services.queue import enqueue_after_commit

            enqueue_after_commit(build_part, str(export.pk), build_order(export.part_count)[0])
    except IntegrityError:
        # Two requests passed the early check together: the constraint lets one through.
        if building(user):
            raise ExportInProgressError() from None
        raise
    return export


def _charge(user: Any, prepared: Prepared) -> None:
    """Every app charges its own files, inside the caller's transaction (so all or nothing)."""
    insufficient = registry.insufficient_credits_error()
    for label, charge in prepared.charges.items():
        exporter = registry.get_exporter(label)
        if exporter is None or exporter.charge is None:
            raise ExportsOffError()
        description = f'Data export: {charge["files"]} {exporter.name} file(s)'
        try:
            exporter.charge(user, charge['credits'], description)
        except Exception as exc:
            if insufficient is not None and isinstance(exc, insufficient):
                raise NotEnoughCreditsError() from exc
            raise


def _write_export(user: Any, prepared: Prepared) -> AccountExport:
    export = AccountExport.objects.create(
        user=user,
        options=prepared.options.to_dict(),
        charges=prepared.charges,
        file_count=len(prepared.files),
        total_bytes=prepared.quote.total_bytes,
        part_count=prepared.quote.part_count,
        price_per_file=0,
        charged_credits=prepared.cost,
    )
    per_part = Counter(file.part_number for file in prepared.files)
    AccountExportPart.objects.bulk_create(
        AccountExportPart(
            export=export,
            number=number,
            key=export_storage.part_key(user.pk, export.pk, number),
            file_count=per_part[number],
        )
        for number in range(1, prepared.quote.part_count + 1)
    )
    AccountExportItem.objects.bulk_create(
        (
            AccountExportItem(
                export=export,
                part_number=file.part_number,
                app=file.app,
                kind=file.kind,
                ref=file.ref,
                file_key=file.key,
                path=file.path,
                size_bytes=file.size_bytes,
            )
            for file in prepared.files
        ),
        batch_size=1000,
    )
    return export
