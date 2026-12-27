"""Schemas for the JWT API's transfer endpoints (`/api/ft/transfers/`, spec section 14): creating
a draft, finalizing (sending) it, listing, reading and updating one.
"""

import re
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from ninja import Schema
from pydantic import BeforeValidator, Field

from ..services import album_choices
from ..services.expiry_choices import NO_EXPIRATION_CHOICE, end_of_day
from ..services.limits import MAX_MESSAGE_LENGTH

_DATE_ONLY = re.compile(r'\d{4}-\d{2}-\d{2}')

#: What the OpenAPI document says of every message field (issue #356).
MESSAGE_DOC = (
    f'Markdown (tables, code blocks, lists, links; raw HTML is shown as text), up to '
    f'{MAX_MESSAGE_LENGTH:,} characters. The page the link opens shows it formatted; plain-text '
    f'emails carry it as typed.'
)


def _date_only_to_end_of_day(value: Any) -> Any:
    """Read a bare date ("2027-12-31") as the end of that day, as the web date picker does.
    pydantic would otherwise parse it as midnight at the *start* of the day, so the link would
    stop working a day earlier than the sender meant. Anything with a time part passes through."""
    if isinstance(value, str) and _DATE_ONLY.fullmatch(value.strip()):
        return end_of_day(date.fromisoformat(value.strip()))
    if isinstance(value, date) and not isinstance(value, datetime):
        return end_of_day(value)
    return value


ExpiryDate = Annotated[
    datetime | None,
    BeforeValidator(_date_only_to_end_of_day),
    Field(
        description=(
            'The expiry for `expiry_choice: "custom"`. An ISO 8601 date-time; one without a '
            'UTC offset ("2027-12-31T18:00:00") is read in the server\'s time zone '
            '(settings.TIME_ZONE, UTC by default). A date alone ("2027-12-31") means the end '
            'of that day in that time zone, like the web date picker.'
        ),
    ),
]


class RecipientSchema(Schema):
    """One recipient on a sent transfer -- enough for a client (the CLI's `resend`) to resend that
    recipient's email without needing a separate lookup endpoint just to learn their id."""

    id: UUID
    email: str
    last_sent_at: datetime | None


class TransferFileSchema(Schema):
    """One file on a transfer -- enough for a client (the CLI's `send --draft-id` resume, or
    `filetransfer show`) to tell which of its local files are already uploaded, and by how much,
    without a separate endpoint."""

    id: UUID
    name: str
    size: int
    uploaded: bool
    client_last_modified: int | None = None


class TransferAlbumSchema(Schema):
    """A transfer sent as a photo album (issue #491): recipients browse its photos instead of a list
    of files."""

    quality: Literal['both', 'low'] = Field(
        description='What recipients can download: `both` (low res and the originals) or `low`. '
        "In a `low` one nothing counts as a download, and files that are not photos can't be had."
    )
    sort: Literal['taken', 'name', 'manual'] = Field(
        description='The order of the photos: date taken, file name, or one the sender arranged '
        'on the website.'
    )
    cover_file_id: UUID | None = Field(
        description='The photo chosen as the cover; null: the first.'
    )
    photos: int
    other_files: int = Field(
        description='Files that are not photos. The album does not show them: recipients get them '
        'only in the zip of all the originals, so not at all when `quality` is `low`.'
    )
    copies_bytes: int = Field(
        description="The size of the photos' thumbnails and low-res copies so far, billed with "
        '`size_bytes`.'
    )


class TransferSchema(Schema):
    """One transfer, as returned by every read/write endpoint below. Mirrors the fields the
    dashboard shows (spec section 6), never the password itself."""

    id: UUID
    status: str
    title: str
    display_name: str
    message: str = Field(description=MESSAGE_DOC)
    recipients: list[RecipientSchema]
    files: list[TransferFileSchema]
    expires_at: datetime | None
    max_downloads: int | None
    downloads_remaining: int | None
    download_count: int
    has_password: bool
    notify_on_download: bool
    size_bytes: int
    credits_charged: int
    download_url: str
    created_at: datetime | None
    album: TransferAlbumSchema | None = Field(description='Null unless it is a photo album.')

    @staticmethod
    def resolve_album(obj) -> dict | None:
        summary = album_choices.summary(obj)
        if summary is None:
            return None
        return {
            'quality': obj.album_quality,
            'sort': obj.album_sort,
            'cover_file_id': obj.cover_file_id,
            'photos': summary.photos,
            'other_files': summary.others,
            'copies_bytes': summary.copies_bytes,
        }

    @staticmethod
    def resolve_recipients(obj) -> list:
        return list(obj.recipients.all())

    @staticmethod
    def resolve_files(obj) -> list:
        return list(obj.files.all())

    @staticmethod
    def resolve_has_password(obj) -> bool:
        return bool(obj.password_hash)

    @staticmethod
    def resolve_download_url(obj) -> str:
        return obj.absolute_download_url


class TransferListSchema(Schema):
    """A page of `TransferSchema` (spec section 14: "list transfers ... pagination")."""

    count: int
    limit: int
    offset: int
    results: list[TransferSchema]


class FinalizeTransferSchema(Schema):
    """Body for `POST /transfers/{id}/send`: the same options `SendOptionsForm` collects on the
    web send page, applied and validated by the same service (`services.finalize_send`).

    `recipients` is optional (issue #310): with none, nobody is emailed -- the sender gets the
    link in the response (`download_url`) and in their own copy of the email, and shares it.

    `title` is optional (issue #318): up to 100 characters, shown on the download page and in the
    dashboard (`display_name` is the title, else the first file's name). It is the subject of the
    recipients' email.

    `album: true` sends it as a photo album, which needs at least one photo (JPEG, PNG, WebP, GIF
    or HEIC); the other `album_*` fields and `cover_file_id` go with it. The photos are prepared
    after sending, so the album may show some a little later. In an album with
    `album_quality: "low"` nothing counts as a download, so `max_downloads` is not kept, and
    recipients can't get the files that are not photos.

    An album field left out or null keeps what the draft has: what was chosen on the website, else
    the default."""

    recipients: list[str] = []
    title: str = ''
    message: str = Field('', description=MESSAGE_DOC)
    expiry_choice: str = NO_EXPIRATION_CHOICE
    expiry_date: ExpiryDate = None
    max_downloads: int | None = None
    password: str = ''
    notify_on_download: bool = True
    album: bool | None = Field(
        None,
        description='Whether to send it as a photo album. Left out: as the draft is, which is not '
        'an album unless that was chosen on the website.',
    )
    album_quality: Literal['both', 'low'] | None = Field(
        None,
        description='What recipients can download: `both` (low res and the originals; the '
        'default) or `low`.',
    )
    album_sort: Literal['taken', 'name'] | None = Field(
        None, description='The order of the photos: date taken (the default) or file name.'
    )
    cover_file_id: UUID | None = Field(
        None, description='The photo to use as the cover. The default is the first one.'
    )


class TransferSendErrorSchema(Schema):
    """A 400 of `POST /transfers/{id}/send`: `detail` says what was refused. When it is the photo
    album, there is a `code` too."""

    detail: str
    code: str | None = Field(
        None,
        description='Only there when the photo album is refused: `album_unavailable` (albums are '
        'switched off on this site), `album_not_possible` (this transfer cannot be an album), '
        '`album_no_photos` (none of its files is a photo) or `album_invalid_cover` '
        '(`cover_file_id` is not a photo of this transfer). Others may be added, all starting '
        'with `album_`. Send again without the album fields, and with `album: false`, to send the '
        'same files as an ordinary transfer.',
    )


class TransferUpdateSchema(Schema):
    """Body for `PATCH /transfers/{id}` (spec section 14: "update (disable, re-enable, expiry, max
    downloads, password, notify toggle)"). Every field is optional -- only the ones present in the
    request body are applied (`payload.dict(exclude_unset=True)` in the router), so omitting a
    field always means "leave it as it is", never "clear it". A blank `password` with
    `remove_password` unset is likewise a no-op; set `remove_password: true` to actually clear it,
    same as the dashboard's own settings form (see `forms.dashboard_actions.PasswordActionForm`).
    """

    disabled: bool | None = None
    expiry_choice: str | None = None
    expiry_date: ExpiryDate = None
    max_downloads: int | None = None
    password: str | None = None
    remove_password: bool = False
    notify_on_download: bool | None = None


class AddRecipientsSchema(Schema):
    recipients: list[str]
