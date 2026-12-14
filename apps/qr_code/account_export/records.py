"""QR Codes' records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator

from django.db.models import Prefetch
from django.utils import timezone

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso

from ..models import (
    QRCode,
    QRCodeErrorCorrection,
    QRCodeFormat,
    QRCodeType,
    QRShareLink,
    QRShareRecipient,
)
from ..services import share
from .images import PicturePaths


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _qr_codes(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = share.with_active_link_flag(QRCode.objects.filter(created_by=context.user))
    paths = PicturePaths()  # walks the codes in the order the picture stream does
    for qrcode in queryset.order_by('created_at', 'pk').iterator(chunk_size=500):
        taken_down = qrcode.is_taken_down
        yield {
            'id': str(qrcode.pk),
            'name': qrcode.name,
            'qr_type': qrcode.qr_type,
            'content': qrcode.content,
            'original_url': qrcode.original_url,
            'use_url_shortening': qrcode.use_url_shortening,
            'short_code': qrcode.short_code,
            'redirect_url': qrcode.get_redirect_url(),
            'qr_format': qrcode.qr_format,
            'size': qrcode.size,
            'error_correction': qrcode.error_correction,
            'border': qrcode.border,
            'background_color': qrcode.background_color,
            'foreground_color': qrcode.foreground_color,
            'image': paths.assign(qrcode),
            'scan_count': qrcode.scan_count,
            'last_scanned_at': iso(qrcode.last_scanned_at),
            'has_active_link': bool(getattr(qrcode, 'has_active_link', False)),
            'taken_down': taken_down,
            'takedown_reason': (qrcode.takedown_reason or None) if taken_down else None,
            'created_at': iso(qrcode.created_at),
            'updated_at': iso(qrcode.updated_at),
            'deleted_at': iso(qrcode.deleted_at),
        }


def _share_links(context: registry.ExportContext) -> Iterator[registry.Record]:
    now = timezone.now()
    queryset = (
        QRShareLink.objects.filter(qrcode__created_by=context.user)
        .prefetch_related(
            Prefetch(
                'recipients',
                queryset=QRShareRecipient.objects.only(
                    'id', 'link', 'email', 'last_sent_at'
                ).order_by('created_at', 'pk'),
            )
        )
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for link in queryset:
        yield {
            'id': str(link.pk),
            'qr_id': str(link.qrcode_id),
            'url': share.link_url(link),
            'code': link.code,
            'label': link.label,
            'expires_at': iso(link.expires_at),
            'revoked_at': iso(link.revoked_at),
            'active': link.is_active(now),
            'state': share.state(link, now),
            'recipients': [
                {
                    'id': str(recipient.pk),
                    'email': recipient.email,
                    'last_sent_at': iso(recipient.last_sent_at),
                }
                for recipient in link.recipients.all()
            ],
            'created_at': iso(link.created_at),
        }


QR_CODE_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'qr_type': s.string(enum=_choices(QRCodeType)),
        'content': s.string(description='What the code says when it is scanned.'),
        'original_url': s.string(
            nullable=True,
            description='For a tracked code: the address it leads to. The code itself says '
            'redirect_url.',
        ),
        'use_url_shortening': s.boolean(description='A tracked code: its scans are counted.'),
        'short_code': s.string(nullable=True),
        'redirect_url': s.string(
            nullable=True, description='A tracked code says this address: <site>/go/<short_code>.'
        ),
        'qr_format': s.string(enum=_choices(QRCodeFormat)),
        'size': s.integer(description='Pixels per module.'),
        'error_correction': s.string(enum=_choices(QRCodeErrorCorrection)),
        'border': s.integer(description='Modules of quiet zone.'),
        'background_color': s.string(),
        'foreground_color': s.string(),
        'image': s.string(
            nullable=True,
            description="Where the code's picture is in this export (relative to this folder): "
            'a PNG drawn from these settings. Null when the code can not be drawn at all (its '
            'content or colours are not accepted, or the picture would be too large): then '
            'there is no picture. If a picture fails while being drawn, the README says that '
            'some generated files could not be written.',
        ),
        'scan_count': s.integer(),
        'last_scanned_at': s.datetime(nullable=True),
        'has_active_link': s.boolean(description='A share link works now.'),
        'taken_down': s.boolean(),
        'takedown_reason': s.string(
            nullable=True, description='Why staff took it down, as shown to you.'
        ),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
        'deleted_at': s.datetime(
            nullable=True,
            description='When you deleted it (it no longer shows in the site; its picture is '
            'under _Trash).',
        ),
    }
)

SHARE_LINK_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'qr_id': s.uuid(description='The QR code it shows (qr_codes.json).'),
        'url': s.string(
            description='The address you hand out, in full. Anyone who has it sees the QR code '
            'and can download it: revoke the links you no longer need.'
        ),
        'code': s.string(),
        'label': s.string(description='Your own reminder of who it is for.'),
        'expires_at': s.datetime(nullable=True),
        'revoked_at': s.datetime(nullable=True),
        'active': s.boolean(description='Not revoked and not expired.'),
        'state': s.string(enum=['active', 'expired', 'revoked']),
        'recipients': s.array(
            s.obj(
                {
                    'id': s.uuid(),
                    'email': s.string(),
                    'last_sent_at': s.datetime(nullable=True),
                }
            ),
            description='The people it was emailed to. The message you wrote is not kept.',
        ),
        'created_at': s.datetime(),
    }
)

RECORD_TYPES = (
    registry.RecordType(
        name='qr_codes',
        schema=QR_CODE_SCHEMA,
        records=_qr_codes,
        description='Your QR codes, the deleted ones included (deleted_at).',
    ),
    registry.RecordType(
        name='share_links',
        schema=SHARE_LINK_SCHEMA,
        records=_share_links,
        description='The share links of your QR codes, with their addresses in full.',
    ),
)
