import uuid
from datetime import datetime
from typing import ClassVar, cast

from django.core.exceptions import ObjectDoesNotExist
from django.db import models
from django.db.models.functions import Lower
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
                Lower('invited_email'),
                condition=models.Q(revoked_at__isnull=True),
                name='accounts_delegation_one_live_per_address',
            ),
        ]
        indexes = [models.Index(fields=['delegate', 'revoked_at'], name='acc_deleg_delegate_idx')]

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
    `apps` is a snapshot of what the grant allowed at the start.
    """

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
