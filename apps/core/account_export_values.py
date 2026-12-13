"""Small helpers the exporters of "Download your data" share (issue #416): turning model values into
JSON-ready ones, and the record of an app's own "Download files" export (receipts', To-do's and
W-9 Tracker's metadata: status, counts, dates; never the zips, their keys or the plan).

They live in `core` because the products may not import each other, and the exporters of PR 2
(Receipts, Vendors, W-9 Tracker, To-do and Notes) all need the same few of them.
"""

from collections.abc import Iterable
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from . import account_export_schema as s


def iso(value: date | datetime | time | None) -> str | None:
    """An ISO 8601 text for a date, time or instant, `None` for none."""
    return value.isoformat() if value is not None else None


def text(value: Any) -> str | None:
    """`str(value)` (a UUID), `None` for none."""
    return None if value is None else str(value)


def money(value: Decimal | None) -> str | None:
    """An amount as the API writes it: two decimals as text (`"42.10"`), never a float."""
    return None if value is None else f'{value:.2f}'


def lines(value: Any) -> list[str]:
    """What an export row kept of what was listed: a list of lines (`filters['summary']`), or the
    text of one."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, Iterable):
        return [str(item) for item in value]
    return []


#: The properties of the record of one past "Download files" export, in column order.
FILE_EXPORT_PROPERTIES: dict[str, dict[str, Any]] = {
    'id': s.uuid(),
    'status': s.string(enum=['building', 'ready', 'failed', 'expired', 'deleted']),
    'selection': s.array(s.string(), description='What was listed, in words.'),
    'file_count': s.integer(),
    'total_bytes': s.integer(),
    'part_count': s.integer(),
    'price_per_file': s.integer(description='Credits per file.'),
    'charged_credits': s.integer(),
    'refunded_credits': s.integer(),
    'skipped_count': s.integer(description='Files that were gone when the export ran.'),
    'created_at': s.datetime(),
    'ready_at': s.datetime(nullable=True),
    'expires_at': s.datetime(nullable=True, description='When the zip files are deleted.'),
}


def file_export_record(export: Any) -> dict[str, Any]:
    """The metadata of one `BaseExport` (the same columns in every product's table). The zip
    files, their storage keys and the plan are not part of it."""
    filters = getattr(export, 'filters', None) or {}
    return {
        'id': str(export.pk),
        'status': export.status,
        'selection': lines(filters.get('summary') if isinstance(filters, dict) else None),
        'file_count': export.file_count,
        'total_bytes': export.total_bytes,
        'part_count': export.part_count,
        'price_per_file': export.price_per_file,
        'charged_credits': export.charged_credits,
        'refunded_credits': export.refunded_credits,
        'skipped_count': export.skipped_count,
        'created_at': iso(export.created_at),
        'ready_at': iso(export.ready_at),
        'expires_at': iso(export.expires_at),
    }
