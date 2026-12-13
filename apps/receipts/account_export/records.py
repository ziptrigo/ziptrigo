"""Receipts' records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator
from typing import Any

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import (
    FILE_EXPORT_PROPERTIES,
    file_export_record,
    iso,
    money,
    text,
)

from ..models import (
    ExportLayout,
    InboundEmail,
    InboundEmailStatus,
    InboxCode,
    Receipt,
    ReceiptCategory,
    ReceiptExport,
    ReceiptsAccount,
    ReceiptSource,
    ReceiptStatus,
)
from ..models.receipt import DocumentType, FailureReason, MergeKind
from ..services import image_edit
from ..services.accounts import inbox_address
from .files import current_ref, original_ref

#: The kinds of `shrink['state']` a page can report (anything else reads as never shrunk).
SHRINK_STATES = ('pending', 'shrunk', 'kept', 'failed', 'undone')
#: What a merge's snapshot of a folded receipt holds that is not for the user to read: the raw AI
#: answer and how sure it was.
HIDDEN_FROM_ORIGIN = ('ai_result', 'ai_confidence')


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _shrink(report: dict | None) -> dict | None:
    """What shrinking a page came to, as the API's `ReceiptPageShrinkSchema` says it (`null`:
    never shrunk)."""
    report = report or {}
    if report.get('state') not in SHRINK_STATES:
        return None
    return {
        'state': report['state'],
        'kind': str(report.get('kind') or '') or None,
        'from_bytes': report.get('from_bytes'),
        'to_bytes': report.get('to_bytes'),
        'at': report.get('at') or None,
    }


def _edit(value: Any) -> dict | None:
    """The crop and rotation of an image page (`{quarter, fine, crop, auto?}`), `null` for none."""
    return image_edit.stored(value) or None


def _origin(snapshot: Any) -> dict | None:
    """What the receipt a page was before a merge looked like, without the AI's raw answer."""
    if not snapshot or not isinstance(snapshot, dict):
        return None
    return {key: value for key, value in snapshot.items() if key not in HIDDEN_FROM_ORIGIN}


def _page(receipt: Receipt, row: Any, number: int, paths: Any, *, first: bool) -> dict[str, Any]:
    """One file of a receipt: page 1 is the receipt's own columns, the others are `ReceiptPage`
    rows (the two share the file columns)."""
    return {
        'number': number,
        'original_filename': row.original_filename,
        'content_type': row.content_type,
        'size_bytes': row.size_bytes,
        'sha256': row.sha256 or None,
        'shrink': _shrink(row.shrink),
        'image_edit': _edit(row.image_edit),
        'file': paths.get(current_ref(receipt.pk, number)),
        'original': (
            {
                'filename': row.kept_filename,
                'content_type': row.kept_content_type,
                'size_bytes': row.kept_size_bytes,
                'kept_until': iso(row.kept_until),
                'file': paths.get(original_ref(receipt.pk, number)),
            }
            if row.kept_file_key
            else None
        ),
        'merged_from': _origin(receipt.first_page_origin if first else row.origin),
    }


def _receipts(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Receipt.objects.filter(user=context.user, uploaded=True)
        .select_related('vendor_ref', 'category')
        .prefetch_related('pages')
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for receipt in queryset:
        pages = [_page(receipt, receipt, 1, context.paths, first=True)]
        pages += [
            _page(receipt, page, page.number, context.paths, first=False)
            for page in sorted(receipt.pages.all(), key=lambda page: page.number)
        ]
        vendor = receipt.vendor_ref
        category = receipt.category
        yield {
            'id': str(receipt.pk),
            'status': receipt.status,
            'failure_reason': receipt.failure_reason,
            'source': receipt.source,
            'original_filename': receipt.original_filename,
            'content_type': receipt.content_type,
            'size_bytes': receipt.size_bytes,
            'sha256': receipt.sha256 or None,
            'vendor': receipt.vendor,
            'vendor_id': receipt.vendor_ref_id,
            'vendor_vetted': vendor is not None and vendor.vetted,
            'vendor_extracted': receipt.vendor_extracted,
            'amount': money(receipt.amount),
            'currency': receipt.currency,
            'receipt_date': iso(receipt.receipt_date),
            'document_type': receipt.document_type,
            'document_number': receipt.document_number,
            'payment_method': receipt.payment_method,
            'category_id': receipt.category_id,
            'category': category.name if category is not None else None,
            'notes': receipt.notes,
            'user_edited_fields': list(receipt.user_edited_fields or []),
            'possible_duplicate_of': text(receipt.possible_duplicate_of_id),
            'duplicate_dismissed': receipt.duplicate_dismissed,
            'missing_fields': receipt.missing_required_fields,
            'page_count': receipt.page_count,
            'pages': pages,
            'merge_kind': receipt.merge_kind,
            'merged_at': iso(receipt.merged_at),
            'inbound_email_id': text(receipt.inbound_email_id),
            'created_at': iso(receipt.created_at),
            'updated_at': iso(receipt.updated_at),
            'processed_at': iso(receipt.processed_at),
            'deleted_at': iso(receipt.deleted_at),
        }


def _categories(context: registry.ExportContext) -> Iterator[registry.Record]:
    for category in ReceiptCategory.objects.filter(user=context.user).order_by(
        'sort_order', 'name'
    ):
        yield {'id': category.pk, 'name': category.name, 'position': category.sort_order}


def _inbox(context: registry.ExportContext) -> Iterator[registry.Record]:
    # Read, never created: exporting must not make a Receipts account.
    account = ReceiptsAccount.objects.filter(user=context.user).first()
    if account is None:
        return
    code = InboxCode.objects.filter(account=account, active=True).first()
    yield {
        'address': inbox_address(code.code) if code is not None else None,
        'sender_allowlist': list(account.sender_allowlist or []),
        'default_currency': account.default_currency,
        'auto_crop_on_upload': account.auto_crop_on_upload,
        'shrink_new_files': account.shrink_new_files,
        'storage_paused': account.is_frozen,
        'created_at': iso(account.created_at),
    }


def _inbound_emails(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        InboundEmail.objects.filter(user=context.user)
        .prefetch_related('receipts')
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for email in queryset:
        yield {
            'id': str(email.pk),
            'from_address': email.from_address,
            'envelope_sender': email.envelope_sender,
            'sender_authenticated': email.sender_authenticated,
            'subject': email.subject,
            'received_at': iso(email.received_at),
            'status': email.status,
            'note': email.note,
            'receipt_ids': sorted(str(receipt.pk) for receipt in email.receipts.all()),
            'created_at': iso(email.created_at),
        }


def _exports(context: registry.ExportContext) -> Iterator[registry.Record]:
    for export in ReceiptExport.objects.filter(user=context.user).order_by('created_at', 'pk'):
        yield {**file_export_record(export), 'layout': export.layout}


PAGE_SCHEMA = s.obj(
    {
        'number': s.integer(description='1 is the receipt itself; a merged receipt has more.'),
        'original_filename': s.string(),
        'content_type': s.string(),
        'size_bytes': s.integer(description='The stored file, which may have been shrunk.'),
        'sha256': s.string(
            nullable=True, description='Of the file as it was uploaded, before any shrinking.'
        ),
        'shrink': s.obj(
            {
                'state': s.string(enum=list(SHRINK_STATES)),
                'kind': s.string(nullable=True),
                'from_bytes': s.integer(nullable=True),
                'to_bytes': s.integer(nullable=True),
                'at': s.string(nullable=True),
            },
            nullable=True,
            description='What shrinking the file came to; null when it never was.',
        ),
        'image_edit': s.free_object(
            nullable=True,
            description='How the image is cropped and rotated for display and for the AI: '
            '{quarter, fine, crop: [x, y, w, h]}. The stored file is never changed.',
        ),
        'file': s.string(
            nullable=True,
            description='Where the file is in this export (relative to this folder); null when '
            'files were not downloaded or the current files were not ticked.',
        ),
        'original': s.obj(
            {
                'filename': s.string(),
                'content_type': s.string(),
                'size_bytes': s.integer(),
                'kept_until': s.datetime(nullable=True),
                'file': s.string(nullable=True),
            },
            nullable=True,
            description='The kept original of a shrunk file, while it is kept.',
        ),
        'merged_from': s.free_object(
            nullable=True,
            description='What the receipt this page came from looked like before it was merged.',
        ),
    }
)

RECEIPT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'status': s.string(enum=_choices(ReceiptStatus)),
        'failure_reason': s.string(enum=['', *_choices(FailureReason)]),
        'source': s.string(enum=_choices(ReceiptSource)),
        'original_filename': s.string(description='Page 1. See `pages` for every file.'),
        'content_type': s.string(),
        'size_bytes': s.integer(),
        'sha256': s.string(nullable=True),
        'vendor': s.string(),
        'vendor_id': s.integer(nullable=True, description='See vendors/vendors.json.'),
        'vendor_vetted': s.boolean(),
        'vendor_extracted': s.string(description='The vendor name as it was read on the receipt.'),
        'amount': s.string(nullable=True, description='Two decimals, as text: "42.10".'),
        'currency': s.string(),
        'receipt_date': s.date(nullable=True),
        'document_type': s.string(enum=['', *_choices(DocumentType)]),
        'document_number': s.string(),
        'payment_method': s.string(description='Never more than the last 4 digits.'),
        'category_id': s.integer(nullable=True),
        'category': s.string(nullable=True),
        'notes': s.string(),
        'user_edited_fields': s.array(
            s.string(), description='The fields you changed by hand; a re-read keeps them.'
        ),
        'possible_duplicate_of': s.uuid(nullable=True),
        'duplicate_dismissed': s.boolean(),
        'missing_fields': s.array(s.string()),
        'page_count': s.integer(),
        'pages': s.array(PAGE_SCHEMA),
        'merge_kind': s.string(enum=_choices(MergeKind)),
        'merged_at': s.datetime(nullable=True),
        'inbound_email_id': s.uuid(nullable=True),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
        'processed_at': s.datetime(nullable=True),
        'deleted_at': s.datetime(nullable=True, description='When it went to the Trash.'),
    }
)

CATEGORY_SCHEMA = s.obj({'id': s.integer(), 'name': s.string(), 'position': s.integer()})

INBOX_SCHEMA = s.obj(
    {
        'address': s.string(
            nullable=True,
            description='The address your receipts are emailed to. Anyone who has it can add '
            'receipts to your account: regenerate it if it leaked.',
        ),
        'sender_allowlist': s.array(
            s.string(), description='Accepted senders; empty accepts anyone.'
        ),
        'default_currency': s.string(),
        'auto_crop_on_upload': s.boolean(),
        'shrink_new_files': s.boolean(),
        'storage_paused': s.boolean(description='Your storage was unpaid when this was made.'),
        'created_at': s.datetime(nullable=True),
    }
)

INBOUND_EMAIL_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'from_address': s.string(),
        'envelope_sender': s.string(),
        'sender_authenticated': s.boolean(),
        'subject': s.string(),
        'received_at': s.datetime(nullable=True),
        'status': s.string(enum=_choices(InboundEmailStatus)),
        'note': s.string(),
        'receipt_ids': s.array(s.uuid(), description='The receipts it made.'),
        'created_at': s.datetime(nullable=True),
    }
)

EXPORT_SCHEMA = s.obj({**FILE_EXPORT_PROPERTIES, 'layout': s.string(enum=_choices(ExportLayout))})

RECORD_TYPES = (
    registry.RecordType(
        name='receipts',
        schema=RECEIPT_SCHEMA,
        records=_receipts,
        description='Every receipt and invoice, the Trash included (deleted_at), with its pages.',
    ),
    registry.RecordType(
        name='categories',
        schema=CATEGORY_SCHEMA,
        records=_categories,
        description='Your categories, in your order.',
    ),
    registry.RecordType(
        name='inbox',
        schema=INBOX_SCHEMA,
        records=_inbox,
        single=True,
        description='Where receipts are emailed to, and your Receipts settings.',
    ),
    registry.RecordType(
        name='inbound_emails',
        schema=INBOUND_EMAIL_SCHEMA,
        records=_inbound_emails,
        description='The emails sent to your receipts address, and what became of each.',
    ),
    registry.RecordType(
        name='exports',
        schema=EXPORT_SCHEMA,
        records=_exports,
        description='Your past "Download files" exports of Receipts (the zip files are not here).',
    ),
)
