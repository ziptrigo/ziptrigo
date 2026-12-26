from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID, uuid4

from django.core.exceptions import ObjectDoesNotExist
from django.db import models

from .transfer import Transfer, ZipStatus

if TYPE_CHECKING:
    from django.db.models import Manager


class AlbumZipQuality(models.TextChoices):
    LOW = 'low', 'Low res'
    HIGH = 'high', 'High res'


class AlbumZip(models.Model):
    """A zip of some of a photo album's photos (issue #491), in low or high res, at
    `transfers/<transfer id>/album-zips/`. The zip of every original is the transfer's own
    (`services.zip`). Written only by `services.album_zip`, which reuses the row when the same
    photos are asked for again and deletes it once nobody has used it for a while."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    transfer = models.ForeignKey(Transfer, on_delete=models.CASCADE, related_name='album_zips')
    transfer_id: UUID
    quality = cast(str, models.CharField(max_length=8, choices=AlbumZipQuality.choices))
    selection_hash = cast(
        str, models.CharField(max_length=64, help_text='SHA-256 of the file ids, sorted.')
    )
    file_ids = cast(list, models.JSONField(help_text='The photos in it, as file ids.'))
    status = cast(
        str,
        models.CharField(max_length=16, choices=ZipStatus.choices, default=ZipStatus.NONE),
    )
    key = cast(
        str,
        models.CharField(
            max_length=255, blank=True, default='', help_text="The current build's own object."
        ),
    )
    size_bytes = cast(int, models.PositiveBigIntegerField(default=0))
    build_started_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    last_used_at = cast(
        datetime,
        models.DateTimeField(db_index=True, help_text='Last asked for, finished or downloaded.'),
    )
    created_at = cast(datetime | None, models.DateTimeField(auto_now_add=True))

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['transfer', 'quality', 'selection_hash'], name='ft_album_zip_selection'
            )
        ]

    def __str__(self) -> str:
        return f'{len(self.file_ids)} photos of {self.transfer_id} ({self.quality}, {self.status})'
