import uuid
from datetime import datetime
from typing import ClassVar, cast

from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.utils import timezone

from .user import User


class AccountDelegation(models.Model):
    """One account letting another use some of its apps (issue #422).

    The **grantor** invites an email address and picks the apps (product labels from
    `apps.core.products`); the invited person accepts from their own account page, which fills
    `delegate` and `accepted_at`. From then on the **delegate** can "act as" the grantor in the
    granted apps (`apps.accounts.middleware.ActingMiddleware`) until the grantor revokes, or the
    delegate leaves or declines (`revoked_at`, final: a new invitation is a new row).

    An invitation is for an address, not an account: the same email goes out whether or not the
    address has one, and only a signed-in account whose **confirmed** address matches (ignoring
    case) can accept it. At most one live grant (not revoked) exists per grantor and address.

    `invited_email` is **stored lower-cased, whole** (`save()` does it; `services.delegation.
    normalize_email` for a value to look up), so every lookup by address is a plain equality that
    an index serves, and the one-live-grant constraint needs no `Lower()`.
    """

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    id = cast(uuid.UUID, models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False))
    grantor = cast(
        User,
        models.ForeignKey(
            'accounts.User', on_delete=models.CASCADE, related_name='delegations_given'
        ),
    )
    grantor_id: uuid.UUID
    invited_email = cast(str, models.EmailField())
    delegate = cast(
        User | None,
        models.ForeignKey(
            'accounts.User',
            on_delete=models.CASCADE,
            null=True,
            blank=True,
            related_name='delegations_received',
        ),
    )
    delegate_id: uuid.UUID | None
    #: Product labels the delegate may use. `db_default` as well as `default`: the #102 lesson.
    apps = cast(list[str], models.JSONField(default=list, db_default=[], blank=True))
    created_at = cast(datetime, models.DateTimeField(auto_now_add=True))
    accepted_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    revoked_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    #: When the invitation email was last sent (claimed by a conditional update: the cooldown).
    last_sent_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))

    class Meta:
        verbose_name = 'Delegation'
        verbose_name_plural = 'Delegations'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                'grantor',
                'invited_email',
                condition=models.Q(revoked_at__isnull=True),
                name='accounts_delegation_one_live_per_address',
            ),
        ]
        indexes = [
            models.Index(fields=['delegate', 'revoked_at'], name='acc_deleg_delegate_idx'),
            # The lookup of the invitations addressed to an account (`pending_for`, `accept`).
            models.Index(fields=['invited_email', 'revoked_at'], name='acc_deleg_invited_idx'),
        ]

    def save(self, *args, **kwargs) -> None:
        self.invited_email = (self.invited_email or '').strip().lower()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f'{self.invited_email} ({self.state})'

    @property
    def is_live(self) -> bool:
        return self.revoked_at is None

    @property
    def is_accepted(self) -> bool:
        return self.accepted_at is not None and self.revoked_at is None

    @property
    def state(self) -> str:
        if self.revoked_at is not None:
            return 'revoked'
        return 'accepted' if self.accepted_at is not None else 'pending'


class DelegationSession(models.Model):
    """One time a delegate acted as the grantor: the log the grantor reads (issue #422).

    Written when the switch starts and closed when it ends (`ended_at`); `last_seen_at` is moved
    forward by the middleware at most once a minute (so no write per request), which is what the
    duration is read from when the person never stopped (closed the tab, signed out elsewhere).
    `apps` is a snapshot of what the grant allowed at the start. `channel` is where it happened:
    the website (a switch in the browser session) or the JWT API (an app sending the act-as
    header, rows opened and moved by the API's authentication itself: see
    `services.delegation.record_api_use`).
    """

    class Channel(models.TextChoices):
        WEB = 'web', 'Website'
        API = 'api', 'App'

    objects: ClassVar['models.Manager']
    DoesNotExist: ClassVar[type[ObjectDoesNotExist]]

    id = cast(int, models.BigAutoField(primary_key=True))
    delegation = models.ForeignKey(
        AccountDelegation, on_delete=models.CASCADE, related_name='sessions'
    )
    delegation_id: uuid.UUID
    apps = cast(list[str], models.JSONField(default=list, db_default=[], blank=True))
    started_at = cast(datetime, models.DateTimeField(default=timezone.now))
    last_seen_at = cast(datetime, models.DateTimeField(default=timezone.now))
    ended_at = cast(datetime | None, models.DateTimeField(null=True, blank=True))
    channel = cast(
        str,
        models.CharField(
            max_length=8, choices=Channel.choices, default=Channel.WEB, db_default=Channel.WEB
        ),
    )

    class Meta:
        verbose_name = 'Delegation session'
        verbose_name_plural = 'Delegation sessions'
        ordering = ['-started_at', '-id']
        indexes = [models.Index(fields=['delegation', '-started_at'], name='acc_delsess_idx')]

    def __str__(self) -> str:
        return f'{self.delegation_id} {self.started_at.isoformat()}'

    @property
    def duration_seconds(self) -> int:
        end = self.ended_at or self.last_seen_at
        return max(int((end - self.started_at).total_seconds()), 0)
