from datetime import datetime
from typing import TYPE_CHECKING, ClassVar, cast
from uuid import UUID

from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models import Q

from .transfer_file import TransferFile

if TYPE_CHECKING:
    from django.db.models import Manager


class AlbumPhotoStatus(models.TextChoices):
    """The state of one photo's album copies (`services.album`): waiting for the worker, being
    made, ready, failed (a transient problem: retried a limited number of times) or unavailable
    (this file can't be processed -- damaged or over the limits: a verdict, kept)."""

    PENDING = 'pending', 'Pending'
    BUILDING = 'building', 'Building'
    READY = 'ready', 'Ready'
    FAILED = 'failed', 'Failed'
    UNAVAILABLE = 'unavailable', 'Unavailable'


class AlbumPhoto(models.Model):
    """What a photo album (issue #491) knows about one of its files: the state of its thumbnail and
    low-res copy (objects at `transfers/<transfer id>/album/<file id>/`) and what was read from the
    photo. Written only by `services.album`, under the transfer's row lock."""

    objects: ClassVar['Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    # `ty` types `pk` as the primary key field object itself, not the value it holds.
    pk: int

    file = models.OneToOneField(TransferFile, on_delete=models.CASCADE, related_name='album_photo')
    file_id: UUID

    status = cast(
        str,
        models.CharField(
            max_length=16,
            choices=AlbumPhotoStatus.choices,
            default=AlbumPhotoStatus.PENDING,
            db_default=AlbumPhotoStatus.PENDING,
        ),
    )
    queued_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When a build was last queued and not yet taken up; null when none is '
            'waiting. Keeps the recovery job from queueing a photo that is only waiting its turn.',
        ),
    )
    started_at = cast(
        datetime | None,
        models.DateTimeField(
            null=True,
            blank=True,
            help_text='When the current (or latest) build claimed the photo: one older than the '
            'lease can be claimed again.',
        ),
    )
    attempts = cast(int, models.PositiveSmallIntegerField(default=0, db_default=0))

    width = cast(
        int,
        models.PositiveIntegerField(
            default=0, db_default=0, help_text='Of the original, after its orientation.'
        ),
    )
    height = cast(int, models.PositiveIntegerField(default=0, db_default=0))
    thumb_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    low_bytes = cast(int, models.PositiveBigIntegerField(default=0, db_default=0))
    position = cast(
        int,
        models.PositiveIntegerField(
            default=0, db_default=0, help_text='Where the photo is in the manual order.'
        ),
    )
    taken_at = cast(
        str,
        models.CharField(
            max_length=19,
            blank=True,
            default='',
            db_default='',
            help_text="When the photo was taken, by the camera's own clock, as "
            '`YYYY-MM-DDTHH:MM:SS`. Text on purpose: photos rarely record a time zone, and text '
            "can't be converted by accident.",
        ),
    )
    info = cast(
        dict,
        models.JSONField(
            default=dict,
            db_default={},
            blank=True,
            help_text='Camera, lens and exposure, as far as the photo says. Never a serial number '
            'or a place.',
        ),
    )
    has_location = cast(
        bool,
        models.BooleanField(
            default=False,
            db_default=False,
            help_text='Whether the original says where it was taken. The coordinates are never '
            'stored.',
        ),
    )

    class Meta:
        ordering = ['position', 'id']
        indexes = [
            # Read by `file_transfer.resume_album_photos` every 5 minutes: only the unfinished
            # rows, so it stays small however many albums there are.
            models.Index(
                fields=['status'],
                name='ft_album_photo_unfinished',
                condition=Q(status__in=['pending', 'building', 'failed']),
            ),
            # The same job asks whether any photo was claimed lately.
            models.Index(fields=['started_at'], name='ft_album_photo_started'),
        ]

    def __str__(self) -> str:
        return f'Album photo of file {self.file_id} ({self.status})'
