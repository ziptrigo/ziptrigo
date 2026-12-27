"""Schema of `GET /api/ft/settings`."""

from ninja import Schema
from pydantic import Field


class FileTransferSettingsSchema(Schema):
    """What this site offers for sending files."""

    albums_available: bool = Field(
        description='Whether a transfer can be sent as a photo album (`album: true` in '
        '`POST /transfers/{id}/send`). Albums already sent work either way.'
    )
