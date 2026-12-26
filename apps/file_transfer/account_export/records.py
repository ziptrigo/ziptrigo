"""File transfer's records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator

from django.db.models import Count, F, Prefetch, Q

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso

from ..models import (
    AlbumQuality,
    AlbumSort,
    DownloadEvent,
    FileTransferSettings,
    RequestInvite,
    Transfer,
    TransferFile,
    TransferKind,
    TransferRecipient,
    TransferStatus,
    UploadAudience,
)

#: A draft or an unconfirmed transfer is not a "sent" transfer: the dashboard never lists it.
_UNLISTED = (TransferStatus.DRAFT, TransferStatus.PENDING_CONFIRMATION)

#: A draft that `cleanup_drafts` abandoned: `abort_draft` moves it to `deleted`, but it was never
#: sent (`completed_at` is only set when a send is finalised). The dashboard still lists it in
#: its Ended tab; the export leaves it out, since "what you sent" would not be true of it. A
#: request is made `active` with `completed_at` set, so this never matches one.
_ABANDONED = Q(status=TransferStatus.DELETED, completed_at__isnull=True)

#: `DownloadEvent.kind`: a download with a file, or one with none (see `DOWNLOAD_SCHEMA`).
DOWNLOAD_FILE = 'file'
DOWNLOAD_ZIP_OR_REMOVED = 'zip_or_removed_file'
#: A zip of some of a photo album's photos (`DownloadEvent.photo_count`).
DOWNLOAD_PHOTOS = 'photos_zip'


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _owned(user, kind: str):
    """The user's transfers of this kind that the dashboard lists, with the number of downloads
    (one `COUNT` in the query, never one per row)."""
    return (
        Transfer.objects.filter(owner=user, kind=kind)
        .exclude(status__in=_UNLISTED)
        .exclude(_ABANDONED)
        .annotate(download_events_count=Count('download_events', distinct=True))
        .order_by('created_at', 'pk')
    )


def _flags(transfer: Transfer) -> dict:
    taken_down = transfer.status == TransferStatus.TAKEN_DOWN
    return {
        'held_for_review': transfer.held_for_review_at is not None,
        'taken_down': taken_down,
        'takedown_reason': (transfer.takedown_reason or None) if taken_down else None,
    }


def _name_of(transfer: Transfer, files: list[TransferFile]) -> str:
    """What the dashboard calls it: the title, else the first file's name."""
    if transfer.title:
        return transfer.title
    if transfer.kind == TransferKind.REQUEST:
        return 'Untitled request'
    return files[0].name if files else 'Untitled transfer'


def _album(transfer: Transfer) -> dict | None:
    if not transfer.is_album:
        return None
    return {
        'quality': transfer.album_quality,
        'sort': transfer.album_sort,
        'cover_file_id': str(transfer.cover_file_id) if transfer.cover_file_id else None,
        'copies_bytes': transfer.derived_bytes,
    }


def _photo(file: TransferFile) -> dict | None:
    """What was read from a photo of an album; `None` for any other file."""
    photo = getattr(file, 'album_photo', None)
    if photo is None:
        return None
    return {
        'width': photo.width,
        'height': photo.height,
        'taken_at': photo.taken_at or None,
        'has_location': photo.has_location,
        **{name: photo.info.get(name) for name in _PHOTO_INFO},
    }


def _transfers(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = _owned(context.user, TransferKind.SEND).prefetch_related(
        Prefetch(
            'files',
            queryset=TransferFile.objects.filter(uploaded=True)
            .select_related('album_photo')
            .only(
                *('id', 'transfer', 'name', 'size', 'created_at', 'uploaded_at'),
                *(f'album_photo__{name}' for name in ('width', 'height', 'taken_at', 'info')),
                'album_photo__has_location',
            ),
        ),
        Prefetch(
            'recipients',
            queryset=TransferRecipient.objects.only('id', 'transfer', 'email', 'last_sent_at'),
        ),
    )
    for transfer in queryset.iterator(chunk_size=200):
        files = list(transfer.files.all())
        downloads = transfer.download_events_count
        yield {
            'id': str(transfer.pk),
            'status': transfer.status,
            'title': transfer.title,
            'display_name': _name_of(transfer, files),
            'message': transfer.message,
            'recipients': [
                {
                    'id': str(recipient.pk),
                    'email': recipient.email,
                    'last_sent_at': iso(recipient.last_sent_at),
                }
                for recipient in transfer.recipients.all()
            ],
            'files': [
                {
                    'id': str(file.pk),
                    'name': file.name,
                    'size': file.size,
                    'uploaded_at': iso(file.uploaded_at),
                    'photo': _photo(file),
                }
                for file in files
            ],
            'album': _album(transfer),
            'expires_at': iso(transfer.expires_at),
            'max_downloads': transfer.max_downloads,
            'downloads_remaining': (
                None
                if transfer.max_downloads is None
                else max(transfer.max_downloads - downloads, 0)
            ),
            'download_count': downloads,
            'has_password': bool(transfer.password_hash),
            'notify_on_download': transfer.notify_on_download,
            'size_bytes': transfer.size_bytes,
            'credits_charged': transfer.credits_charged,
            'download_url': transfer.absolute_download_url,
            'slug': transfer.slug,
            **_flags(transfer),
            'created_at': iso(transfer.created_at),
            'sent_at': iso(transfer.completed_at),
            'ended_at': iso(transfer.ended_at),
            'deleted_at': iso(transfer.deleted_at),
        }


def _done_by(transfer: Transfer) -> str:
    if transfer.done_at is None:
        return ''
    return (
        getattr(transfer, 'done_by_user_name', None)
        or getattr(transfer, 'done_by_user_email', None)
        or transfer.done_by_name
    )


def _requests(context: registry.ExportContext) -> Iterator[registry.Record]:
    site = FileTransferSettings.load()
    queryset = (
        _owned(context.user, TransferKind.REQUEST)
        # The name and email of whoever marked it done, without loading the whole account.
        .annotate(
            done_by_user_name=F('done_by_user__name'), done_by_user_email=F('done_by_user__email')
        )
        .prefetch_related(
            Prefetch(
                'files',
                queryset=TransferFile.objects.filter(uploaded=True).only(
                    # Never `uploader_ip`. `uploader_token_hash` is loaded only because
                    # `uploader_key` counts distinct uploaders from it; it is never written to
                    # the record.
                    'id',
                    'transfer',
                    'name',
                    'size',
                    'created_at',
                    'uploaded_at',
                    'uploader_user',
                    'uploader_name',
                    'uploader_email',
                    'uploader_token_hash',
                ),
            ),
            Prefetch(
                'invites',
                queryset=RequestInvite.objects.only('id', 'transfer', 'email', 'last_sent_at'),
            ),
        )
    )
    for transfer in queryset.iterator(chunk_size=200):
        files = list(transfer.files.all())
        uploaders = {file.uploader_key for file in files} - {''}
        yield {
            'id': str(transfer.pk),
            'status': transfer.status,
            'title': transfer.title,
            'display_name': _name_of(transfer, files),
            'message': transfer.message,
            'upload_audience': transfer.upload_audience,
            'max_files': transfer.max_files,
            'max_total_size_bytes': transfer.max_total_size_bytes,
            'effective_max_files': (
                site.logged_in_max_files if transfer.max_files is None else transfer.max_files
            ),
            'effective_max_total_size_bytes': (
                site.logged_in_max_total_size_bytes
                if transfer.max_total_size_bytes is None
                else transfer.max_total_size_bytes
            ),
            'is_open': transfer.done_at is None,
            'done_at': iso(transfer.done_at),
            'done_by': _done_by(transfer),
            'expires_at': iso(transfer.expires_at),
            'has_password': bool(transfer.password_hash),
            'size_bytes': transfer.size_bytes,
            'file_count': len(files),
            'uploader_count': len(uploaders),
            'download_count': transfer.download_events_count,
            'credits_charged': transfer.credits_charged,
            'url': transfer.absolute_download_url,
            'slug': transfer.slug,
            'invites': [
                {
                    'id': str(invite.pk),
                    'email': invite.email,
                    'last_sent_at': iso(invite.last_sent_at),
                }
                for invite in transfer.invites.all()
            ],
            'files': [
                {
                    'id': str(file.pk),
                    'name': file.name,
                    'size': file.size,
                    'uploader_name': file.uploader_name,
                    'uploader_email': file.uploader_email,
                    'uploaded_at': iso(file.uploaded_at),
                }
                for file in files
            ],
            **_flags(transfer),
            'created_at': iso(transfer.created_at),
            'ended_at': iso(transfer.ended_at),
            'deleted_at': iso(transfer.deleted_at),
        }


def _downloads(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        DownloadEvent.objects.filter(transfer__owner=context.user)
        .exclude(transfer__status__in=_UNLISTED)
        .exclude(Q(transfer__status=TransferStatus.DELETED, transfer__completed_at__isnull=True))
        .select_related('file')
        # Never the `ip` column: nothing here reads it.
        .only('transfer', 'created_at', 'photo_count', 'file_name', 'file', 'file__name')
        .order_by('created_at', 'pk')
    )
    for event in queryset.iterator(chunk_size=1000):
        yield {
            'transfer_id': str(event.transfer_id),
            'file_id': str(event.file_id) if event.file_id else None,
            'file_name': event.file.name
            if event.file_id and event.file
            else event.file_name or None,
            # A file removed since leaves its name; before that was kept (2026-12-26) it left nothing,
            # like "Download all", and such a row can't tell which it was.
            'kind': DOWNLOAD_FILE
            if event.file_id or event.file_name
            else DOWNLOAD_PHOTOS
            if event.photo_count
            else DOWNLOAD_ZIP_OR_REMOVED,
            'photo_count': event.photo_count,
            'created_at': iso(event.created_at),
        }


_FLAGS = {
    'held_for_review': s.boolean(description='On hold pending review: temporarily unavailable.'),
    'taken_down': s.boolean(),
    'takedown_reason': s.string(
        nullable=True, description='Why staff took it down, as shown to you.'
    ),
}

_RECIPIENT = s.obj({'id': s.uuid(), 'email': s.string(), 'last_sent_at': s.datetime(nullable=True)})

#: What is kept of a photo's camera details (`AlbumPhoto.info`), all optional.
_PHOTO_INFO = {
    'camera': s.string(nullable=True),
    'lens': s.string(nullable=True),
    'exposure_time': s.string(nullable=True, description='In seconds, such as 1/500.'),
    'f_number': s.number(nullable=True),
    'iso': s.integer(nullable=True),
    'focal_length': s.number(nullable=True, description='In millimetres.'),
    'focal_length_35mm': s.integer(nullable=True),
}

_PHOTO = s.obj(
    {
        'width': s.integer(description='In pixels; 0 when the photo could not be read.'),
        'height': s.integer(),
        'taken_at': s.string(
            nullable=True, description="By the camera's own clock, which has no time zone."
        ),
        'has_location': s.boolean(
            description='Whether the file says where it was taken. The place is not kept.'
        ),
        **_PHOTO_INFO,
    },
    nullable=True,
    description='What was read from a photo of an album; null for any other file.',
)

_ALBUM = s.obj(
    {
        'quality': s.string(
            enum=_choices(AlbumQuality), description='What recipients can download.'
        ),
        'sort': s.string(enum=_choices(AlbumSort)),
        'cover_file_id': s.uuid(nullable=True, description='Null: the first photo.'),
        'copies_bytes': s.integer(
            description="The size of the photos' thumbnails and low-res copies, billed with "
            'size_bytes; 0 once the transfer ended.'
        ),
    },
    nullable=True,
    description='Null unless it was sent as a photo album.',
)

TRANSFER_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'status': s.string(enum=_choices(TransferStatus)),
        'title': s.string(),
        'display_name': s.string(description='The title, else the first file.'),
        'message': s.string(description='Markdown, as you typed it.'),
        'recipients': s.array(_RECIPIENT, description='The people it was emailed to.'),
        'files': s.array(
            s.obj(
                {
                    'id': s.uuid(),
                    'name': s.string(),
                    'size': s.integer(),
                    'uploaded_at': s.datetime(nullable=True),
                    'photo': _PHOTO,
                }
            ),
            description='The files it holds. Only their details: the files are not exported.',
        ),
        'album': _ALBUM,
        'expires_at': s.datetime(nullable=True),
        'max_downloads': s.integer(nullable=True),
        'downloads_remaining': s.integer(nullable=True),
        'download_count': s.integer(),
        'has_password': s.boolean(description='Whether the link asks for a password.'),
        'notify_on_download': s.boolean(),
        'size_bytes': s.integer(),
        'credits_charged': s.integer(),
        'download_url': s.string(
            description='The address you handed out, in full. While the transfer is available '
            'anyone who has it can download: disable or delete the transfers you no longer need.'
        ),
        'slug': s.string(),
        **_FLAGS,
        'created_at': s.datetime(),
        'sent_at': s.datetime(nullable=True),
        'ended_at': s.datetime(nullable=True, description='When it stopped being available.'),
        'deleted_at': s.datetime(nullable=True, description='When you deleted it.'),
    }
)

REQUEST_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'status': s.string(enum=_choices(TransferStatus)),
        'title': s.string(),
        'display_name': s.string(),
        'message': s.string(description='Markdown, as you typed it.'),
        'upload_audience': s.string(enum=_choices(UploadAudience)),
        'max_files': s.integer(nullable=True, description="Null is the site's maximum."),
        'max_total_size_bytes': s.integer(nullable=True),
        'effective_max_files': s.integer(),
        'effective_max_total_size_bytes': s.integer(),
        'is_open': s.boolean(description='Still accepting files.'),
        'done_at': s.datetime(nullable=True),
        'done_by': s.string(description='Who marked it done: a name or an email; empty if open.'),
        'expires_at': s.datetime(nullable=True),
        'has_password': s.boolean(),
        'size_bytes': s.integer(),
        'file_count': s.integer(),
        'uploader_count': s.integer(),
        'download_count': s.integer(),
        'credits_charged': s.integer(),
        'url': s.string(
            description='The address you handed out, in full. Anyone the audience allows who has '
            'it can upload: disable or delete the requests you no longer need.'
        ),
        'slug': s.string(),
        'invites': s.array(_RECIPIENT, description='The people it is for (audience: selected).'),
        'files': s.array(
            s.obj(
                {
                    'id': s.uuid(),
                    'name': s.string(),
                    'size': s.integer(),
                    'uploader_name': s.string(),
                    'uploader_email': s.string(),
                    'uploaded_at': s.datetime(nullable=True),
                }
            ),
            description='The files people uploaded and who they said they were. Only their '
            'details: the files are not exported.',
        ),
        **_FLAGS,
        'created_at': s.datetime(),
        'ended_at': s.datetime(nullable=True),
        'deleted_at': s.datetime(nullable=True),
    }
)

DOWNLOAD_SCHEMA = s.obj(
    {
        'transfer_id': s.uuid(
            description='A transfer or a request (transfers.json, requests.json).'
        ),
        'file_id': s.uuid(
            nullable=True, description='Null unless kind is file, and for a file removed since.'
        ),
        'file_name': s.string(
            nullable=True,
            description='The name of the file; null unless kind is file.',
        ),
        'kind': s.string(
            enum=[DOWNLOAD_FILE, DOWNLOAD_PHOTOS, DOWNLOAD_ZIP_OR_REMOVED],
            description='"file": one file was downloaded. "photos_zip": a zip of photos chosen from '
            'an album. "zip_or_removed_file": the log has no '
            'file for it, which is "Download all" (every file as one zip) or, in entries from '
            'before December 2026, a file removed afterwards.',
        ),
        'photo_count': s.integer(
            nullable=True, description='How many photos, when kind is photos_zip.'
        ),
        'created_at': s.datetime(),
    }
)

RECORD_TYPES = (
    registry.RecordType(
        name='transfers',
        schema=TRANSFER_SCHEMA,
        records=_transfers,
        description='What you sent, the ended and deleted ones included.',
    ),
    registry.RecordType(
        name='requests',
        schema=REQUEST_SCHEMA,
        records=_requests,
        description='The file requests you made, with the files people uploaded and who they are.',
    ),
    registry.RecordType(
        name='downloads',
        schema=DOWNLOAD_SCHEMA,
        records=_downloads,
        description="The download log of your transfers and requests, without the visitors' IP "
        'addresses.',
    ),
)
