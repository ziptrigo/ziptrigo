"""The account-wide data export (issue #416): `AccountExport` is one "download your data"
request, its `AccountExportPart`s the zip files in S3 and its `AccountExportItem`s the stored files
that go into them (the plan). The data itself (the JSON, XLSX, manifest and README) is generated
when part 1 is built, so it has no rows. Items and parts are deleted when the export ends (expired,
failed or deleted); the export row stays, as the log of what was asked for and charged.

The shared lifecycle columns are `apps.core.models.exports`' bases (Receipts', To-do's and W-9
Tracker's exports use them too). What is this export's own: the options chosen, what each app
charged (the files are charged to the app that holds them, each at its own price), and on an item
the app it belongs to, which kind of file it is (what the app shows now or a kept original) and
its SHA-256, written as it was copied into a zip, for the manifest.

Every new column has a `db_default` (the container still serving during the migration doesn't know
them).
"""

import uuid
from typing import TYPE_CHECKING, ClassVar, cast

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from .exports import BaseExport, BaseExportItem, BaseExportPart, ExportStatus

if TYPE_CHECKING:
    from django.db.models import Manager

__all__ = ['AccountExport', 'AccountExportItem', 'AccountExportPart', 'ExportStatus']


class AccountExport(BaseExport):
    """One "download your data" request (the shared lifecycle columns are `BaseExport`'s)."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]
    # The reverse accessors (`related_name`), declared for the type checker.
    parts: ClassVar['Manager']
    items: ClassVar['Manager']

    # `ty` types `user` as the field; the real type is the user model, which `core` can't import.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='account_exports'
    )
    user_id: uuid.UUID
    options = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What the user chose: `json` and `xlsx` (the formats), `files` (also '
            'download files), `current` and `originals` (which files) and `apps` (the apps whose '
            'files were ticked).',
        ),
    )
    charges = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='What each app charged for its files: `{label: {files, price_per_file, '
            'credits}}`. A refund is worked out from it, per app.',
        ),
    )

    class Meta:
        indexes = [
            models.Index(fields=['user', 'status']),
            models.Index(fields=['user', 'created_at']),
            models.Index(fields=['status', 'expires_at']),
        ]
        constraints = [
            # One export being prepared per user, whatever races: what lets `create_export` take no
            # lock on the user while it writes the (possibly large) plan.
            models.UniqueConstraint(
                fields=['user'],
                condition=models.Q(status='building'),
                name='core_account_export_one_building_per_user',
            )
        ]
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'Data export {self.pk} ({self.status})'


class AccountExportPart(BaseExportPart):
    """One zip file of an export. `built_at` is null until it is written."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    export = cast(
        'AccountExport',
        models.ForeignKey(AccountExport, on_delete=models.CASCADE, related_name='parts'),
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['export', 'number'], name='core_account_export_part_unique'
            )
        ]
        ordering = ['number']


class AccountExportItem(BaseExportItem):
    """One stored file in an export. `ref` is the owning app's own id for it (what its records
    find the path by), a plain string, never a foreign key: the record may be deleted for good
    meanwhile, and the file is then simply `skipped`."""

    objects: ClassVar['Manager']

    export = cast(
        'AccountExport',
        models.ForeignKey(AccountExport, on_delete=models.CASCADE, related_name='items'),
    )
    app = cast(str, models.CharField(max_length=64, default='', db_default=''))
    kind = cast(
        str,
        models.CharField(
            max_length=16,
            default='current',
            db_default='current',
            help_text='`current` (what the app shows now) or `original` (the kept original of a '
            'shrunk file).',
        ),
    )
    ref = cast(str, models.CharField(max_length=255, blank=True, default='', db_default=''))
    sha256 = cast(
        str,
        models.CharField(
            max_length=64,
            blank=True,
            default='',
            db_default='',
            help_text='Of the file as it was copied into the zip.',
        ),
    )

    class Meta:
        indexes = [models.Index(fields=['export', 'part_number'])]
        ordering = ['part_number', 'path']
