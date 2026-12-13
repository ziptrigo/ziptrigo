"""W-9 Tracker's records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator

from django.conf import settings
from django.db.models import F, Prefetch
from django.urls import reverse

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import (
    FILE_EXPORT_PROPERTIES,
    file_export_record,
    iso,
    text,
)

from ..models import (
    W9Account,
    W9Contact,
    W9Decision,
    W9Export,
    W9Form,
    W9InboundEmail,
    W9InboundEmailStatus,
    W9InboxCode,
    W9NotNeeded,
    W9Request,
    W9Share,
    W9ShareDownload,
    W9ShareRecipient,
    W9VendorEmail,
)
from ..models.decision import Decision
from ..models.form import (
    FailureReason,
    FormSource,
    LlcTaxClass,
    TaxClassification,
    TinType,
    W9Status,
)
from ..services.export_csv import last4_of
from ..services.inbox import inbox_address
from ..services.tin import redact_filename, redact_full_tin
from .files import ref


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _t(value: str) -> str:
    """Free text as the site shows it: anything shaped like a whole taxpayer ID masked."""
    return redact_full_tin(value or '')


def _share_url(share: W9Share) -> str:
    return f'{settings.BASE_URL.rstrip("/")}{reverse("w9s:page", args=[share.code])}'


def _request_url(request: W9Request) -> str:
    return f'{settings.BASE_URL.rstrip("/")}{reverse("w9r:page", args=[request.code])}'


def _forms(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9Form.objects.filter(user=context.user, uploaded=True)
        .select_related('vendor')
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for form in queryset:
        vendor = form.vendor
        yield {
            'id': str(form.pk),
            'status': form.status,
            'failure_reason': form.failure_reason,
            'source': form.source,
            'original_filename': redact_filename(form.original_filename),
            'content_type': form.content_type,
            'size_bytes': form.size_bytes,
            'file': context.paths.get(ref(form.pk)),
            'vendor_id': form.vendor_id,
            'vendor': _t(vendor.name) if vendor is not None else None,
            'vendor_vetted': vendor is not None and vendor.vetted,
            'legal_name': _t(form.legal_name),
            'business_name': _t(form.business_name),
            'tax_classification': form.tax_classification,
            'llc_tax_class': form.llc_tax_class,
            'other_classification': _t(form.other_classification),
            'exempt_payee_code': _t(form.exempt_payee_code),
            'fatca_code': _t(form.fatca_code),
            'address': _t(form.address),
            'tin_type': form.tin_type,
            'tin_last4': last4_of(form.tin_last4),
            'signed_on': iso(form.signed_on),
            'form_revision': _t(form.form_revision),
            'notes': _t(form.notes),
            'user_edited_fields': list(form.user_edited_fields or []),
            'missing_fields': form.missing_required_fields,
            'email_from': form.email_from,
            'email_from_authenticated': form.email_from_authenticated,
            'inbound_email_id': text(form.inbound_email_id),
            'sent_at': iso(form.sent_at),
            'sent_note': _t(form.sent_note),
            'reading': {
                'credits_charged': form.credits_charged,
                'refunded': form.refunded_at is not None,
                'never_read': form.never_read,
            },
            'created_at': iso(form.created_at),
            'updated_at': iso(form.updated_at),
            'deleted_at': iso(form.deleted_at),
        }


def _decisions(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9Decision.objects.filter(user=context.user)
        .select_related('vendor')
        .order_by('tax_year', 'vendor__name', 'pk')
        .iterator(chunk_size=500)
    )
    for decision in queryset:
        yield {
            'vendor_id': decision.vendor_id,
            'vendor': _t(decision.vendor.name),
            'tax_year': decision.tax_year,
            'decision': decision.decision,
            'note': _t(decision.note),
            'decided_at': iso(decision.decided_at),
            'updated_at': iso(decision.updated_at),
        }


def _not_needed(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9NotNeeded.objects.filter(user=context.user)
        .select_related('vendor')
        .order_by('vendor__name', 'pk')
        .iterator(chunk_size=500)
    )
    for mark in queryset:
        yield {
            'vendor_id': mark.vendor_id,
            'vendor': _t(mark.vendor.name),
            'created_at': iso(mark.created_at),
        }


def _contacts(context: registry.ExportContext) -> Iterator[registry.Record]:
    for contact in W9Contact.objects.filter(user=context.user):
        yield {
            'id': str(contact.pk),
            'name': contact.name,
            'email': contact.email,
            'position': contact.position,
            'created_at': iso(contact.created_at),
        }


def _shares(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9Share.objects.filter(user=context.user)
        .prefetch_related(
            # Only the exported columns: a download's IP is never even read.
            Prefetch(
                'recipients',
                queryset=W9ShareRecipient.objects.only(
                    'id', 'share', 'email', 'last_sent_at', 'created_at'
                ),
            ),
            Prefetch(
                'downloads',
                queryset=W9ShareDownload.objects.only(
                    'id', 'share', 'form', 'is_zip', 'label', 'email', 'created_at'
                ),
            ),
            Prefetch('forms', queryset=W9Form.objects.only('id').order_by('created_at', 'pk')),
        )
        .order_by('created_at', 'pk')
        .iterator(chunk_size=200)
    )
    for share in queryset:
        yield {
            'id': str(share.pk),
            'url': _share_url(share),
            'code': share.code,
            'state': share.state,
            'message': _t(share.message),
            'expires_at': iso(share.expires_at),
            'revoked_at': iso(share.revoked_at),
            'created_at': iso(share.created_at),
            'form_ids': [str(form.pk) for form in share.forms.all()],
            'recipients': [
                {
                    'email': recipient.email,
                    'last_sent_at': iso(recipient.last_sent_at),
                    'created_at': iso(recipient.created_at),
                }
                for recipient in sorted(
                    share.recipients.all(), key=lambda r: (r.created_at, str(r.pk))
                )
            ],
            'downloads': [
                {
                    'form_id': text(download.form_id),
                    'is_zip': download.is_zip,
                    'label': _t(download.label),
                    'email': download.email,
                    'created_at': iso(download.created_at),
                }
                for download in sorted(
                    share.downloads.all(), key=lambda d: (d.created_at, str(d.pk))
                )
            ],
        }


def _requests(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9Request.objects.filter(user=context.user)
        # Whether the W-9 it names is in `forms.json` (an upload still in flight is not).
        .annotate(form_uploaded=F('form__uploaded'))
        .order_by('created_at', 'pk')
    )
    for request in queryset:
        yield {
            'id': str(request.pk),
            'url': _request_url(request),
            'code': request.code,
            'state': request.state,
            'vendor_id': request.vendor_id,
            'vendor_name': _t(request.vendor_name),
            'email': request.email or None,
            'message': _t(request.message),
            'expires_at': iso(request.expires_at),
            'revoked_at': iso(request.revoked_at),
            'fulfilled_at': iso(request.fulfilled_at),
            'form_id': text(request.form_id) if request.form_uploaded else None,
            'last_sent_at': iso(request.last_sent_at),
            'created_at': iso(request.created_at),
        }


def _vendor_emails(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9VendorEmail.objects.filter(user=context.user)
        .select_related('vendor')
        .order_by('vendor__name', 'pk')
        .iterator(chunk_size=500)
    )
    for row in queryset:
        yield {
            'vendor_id': row.vendor_id,
            'vendor': _t(row.vendor.name),
            'email': row.email,
            'updated_at': iso(row.updated_at),
        }


def _inbox(context: registry.ExportContext) -> Iterator[registry.Record]:
    # Read, never created: exporting must not make a W-9 Tracker account.
    account = W9Account.objects.filter(user=context.user).first()
    if account is None:
        return
    code = W9InboxCode.objects.filter(account=account, active=True).first()
    yield {
        'address': inbox_address(code.code) if code is not None else None,
        'sender_allowlist': list(account.sender_allowlist or []),
        'storage_paused': account.is_frozen,
        'created_at': iso(account.created_at),
    }


def _inbound_emails(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        W9InboundEmail.objects.filter(user=context.user)
        .prefetch_related(Prefetch('forms', queryset=W9Form.objects.only('id')))
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for email in queryset:
        yield {
            'id': str(email.pk),
            'from_address': email.from_address,
            'envelope_sender': email.envelope_sender,
            'sender_authenticated': email.sender_authenticated,
            'subject': _t(email.subject),
            'received_at': iso(email.received_at),
            'status': email.status,
            'note': _t(email.note),
            'form_ids': sorted(str(form.pk) for form in email.forms.all()),
            'created_at': iso(email.created_at),
        }


def _exports(context: registry.ExportContext) -> Iterator[registry.Record]:
    for export in W9Export.objects.filter(user=context.user).order_by('created_at', 'pk'):
        yield file_export_record(export)


FORM_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'status': s.string(enum=_choices(W9Status)),
        'failure_reason': s.string(enum=['', *_choices(FailureReason)]),
        'source': s.string(enum=_choices(FormSource)),
        'original_filename': s.string(),
        'content_type': s.string(),
        'size_bytes': s.integer(),
        'file': s.string(
            nullable=True,
            description='Where the file is in this export (relative to this folder); null when '
            'files were not downloaded.',
        ),
        'vendor_id': s.integer(nullable=True, description='See vendors/vendors.json.'),
        'vendor': s.string(
            nullable=True,
            description='The vendor name as the site shows it in W-9 Tracker: text shaped like a '
            'taxpayer ID is masked, so it can read differently from vendors/vendors.json, which '
            'has the name as stored.',
        ),
        'vendor_vetted': s.boolean(),
        'legal_name': s.string(),
        'business_name': s.string(),
        'tax_classification': s.string(enum=['', *_choices(TaxClassification)]),
        'llc_tax_class': s.string(enum=['', *_choices(LlcTaxClass)]),
        'other_classification': s.string(),
        'exempt_payee_code': s.string(),
        'fatca_code': s.string(),
        'address': s.string(),
        'tin_type': s.string(enum=['', *_choices(TinType)]),
        'tin_last4': s.string(
            description='The last 4 digits of the taxpayer ID. The site never keeps the rest.'
        ),
        'signed_on': s.date(nullable=True),
        'form_revision': s.string(),
        'notes': s.string(),
        'user_edited_fields': s.array(s.string()),
        'missing_fields': s.array(s.string()),
        'email_from': s.string(description='For a W-9 that arrived by email: its From address.'),
        'email_from_authenticated': s.boolean(),
        'inbound_email_id': s.uuid(nullable=True),
        'sent_at': s.datetime(nullable=True, description='When accounting got it.'),
        'sent_note': s.string(),
        'reading': s.obj(
            {
                'credits_charged': s.integer(),
                'refunded': s.boolean(),
                'never_read': s.boolean(),
            }
        ),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
        'deleted_at': s.datetime(nullable=True, description='When it went to the Trash.'),
    }
)

DECISION_SCHEMA = s.obj(
    {
        'vendor_id': s.integer(),
        'vendor': s.string(),
        'tax_year': s.integer(),
        'decision': s.string(enum=_choices(Decision)),
        'note': s.string(),
        'decided_at': s.datetime(nullable=True),
        'updated_at': s.datetime(),
    }
)

NOT_NEEDED_SCHEMA = s.obj(
    {'vendor_id': s.integer(), 'vendor': s.string(), 'created_at': s.datetime()}
)

CONTACT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'email': s.string(format='email'),
        'position': s.integer(),
        'created_at': s.datetime(),
    }
)

SHARE_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'url': s.string(
            description='The address emailed to the recipients, in full. Anyone with it can ask '
            'for a code; revoke the shares you no longer need.'
        ),
        'code': s.string(),
        'state': s.string(enum=['active', 'expired', 'revoked']),
        'message': s.string(),
        'expires_at': s.datetime(),
        'revoked_at': s.datetime(nullable=True),
        'created_at': s.datetime(),
        'form_ids': s.array(s.uuid(), description='The W-9s it holds.'),
        'recipients': s.array(
            s.obj(
                {
                    'email': s.string(),
                    'last_sent_at': s.datetime(nullable=True),
                    'created_at': s.datetime(),
                }
            ),
            description='The people it was emailed to.',
        ),
        'downloads': s.array(
            s.obj(
                {
                    'form_id': s.uuid(nullable=True),
                    'is_zip': s.boolean(),
                    'label': s.string(),
                    'email': s.string(description='The address that was verified to download.'),
                    'created_at': s.datetime(),
                }
            ),
            description="Who downloaded what. The visitors' IP addresses are not included.",
        ),
    }
)

REQUEST_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'url': s.string(
            description='The address a vendor opens to upload a W-9, in full. Revoke the '
            'requests you no longer need.'
        ),
        'code': s.string(),
        'state': s.string(enum=['open', 'fulfilled', 'expired', 'revoked']),
        'vendor_id': s.integer(nullable=True),
        'vendor_name': s.string(),
        'email': s.string(nullable=True, description='Whom it was emailed to.'),
        'message': s.string(),
        'expires_at': s.datetime(),
        'revoked_at': s.datetime(nullable=True),
        'fulfilled_at': s.datetime(nullable=True),
        'form_id': s.uuid(
            nullable=True,
            description='The W-9 the vendor uploaded, when it is in forms.json (null for an '
            'upload that was never finished).',
        ),
        'last_sent_at': s.datetime(nullable=True),
        'created_at': s.datetime(),
    }
)

VENDOR_EMAIL_SCHEMA = s.obj(
    {
        'vendor_id': s.integer(),
        'vendor': s.string(),
        'email': s.string(),
        'updated_at': s.datetime(),
    }
)

INBOX_SCHEMA = s.obj(
    {
        'address': s.string(
            nullable=True,
            description='The address W-9s are emailed to. Anyone who has it can add W-9s to '
            'your account: regenerate it if it leaked.',
        ),
        'sender_allowlist': s.array(
            s.string(), description='Accepted senders; empty accepts anyone.'
        ),
        'storage_paused': s.boolean(),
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
        'status': s.string(enum=_choices(W9InboundEmailStatus)),
        'note': s.string(),
        'form_ids': s.array(s.uuid(), description='The W-9s it made.'),
        'created_at': s.datetime(nullable=True),
    }
)

EXPORT_SCHEMA = s.obj(dict(FILE_EXPORT_PROPERTIES))

RECORD_TYPES = (
    registry.RecordType(
        name='forms',
        schema=FORM_SCHEMA,
        records=_forms,
        description='Every W-9, the Trash included (deleted_at). Only the last 4 digits of the '
        'taxpayer ID.',
    ),
    registry.RecordType(
        name='decisions',
        schema=DECISION_SCHEMA,
        records=_decisions,
        description='Your 1099 decisions, per vendor and tax year.',
    ),
    registry.RecordType(
        name='not_needed',
        schema=NOT_NEEDED_SCHEMA,
        records=_not_needed,
        description='The vendors you marked "W-9 not needed".',
    ),
    registry.RecordType(
        name='contacts',
        schema=CONTACT_SCHEMA,
        records=_contacts,
        description='Your accounting contacts.',
    ),
    registry.RecordType(
        name='shares',
        schema=SHARE_SCHEMA,
        records=_shares,
        description='The W-9s you sent to accounting, who they went to and what was downloaded.',
    ),
    registry.RecordType(
        name='requests',
        schema=REQUEST_SCHEMA,
        records=_requests,
        description='The W-9s you asked vendors for.',
    ),
    registry.RecordType(
        name='vendor_emails',
        schema=VENDOR_EMAIL_SCHEMA,
        records=_vendor_emails,
        description='The address each vendor was last asked for a W-9 at.',
    ),
    registry.RecordType(
        name='inbox',
        schema=INBOX_SCHEMA,
        records=_inbox,
        single=True,
        description='Where W-9s are emailed to, and who may send them.',
    ),
    registry.RecordType(
        name='inbound_emails',
        schema=INBOUND_EMAIL_SCHEMA,
        records=_inbound_emails,
        description='The emails sent to your W-9 address, and what became of each.',
    ),
    registry.RecordType(
        name='exports',
        schema=EXPORT_SCHEMA,
        records=_exports,
        description='Your past "Download files" exports of W-9s (the zip files are not here).',
    ),
)
