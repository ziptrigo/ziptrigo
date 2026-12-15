"""`accounts`' periodic jobs: purging expired `RefreshToken` rows (issue #252) and the old rows of
the delegation switch log (issue #422). They let their
exceptions propagate: the scheduler's runner records them in `ScheduledJob.last_error`, which a
swallowed one would hide. Registered from `AccountsConfig.ready()`."""

import logging
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .models import DelegationSession, RefreshToken

logger = logging.getLogger(__name__)

#: Rows deleted per statement: short transactions on a table that grows with every refresh.
PURGE_BATCH = 1000


def purge_refresh_tokens() -> None:
    """Daily: delete `RefreshToken` rows whose token has expired, in batches. A token past its
    `exp` is refused by its signature check anyway, so the row (rotated or revoked or not) is no
    longer needed. Idempotent and safe to run twice at once."""
    cutoff = timezone.now()
    total = 0
    while True:
        ids = list(
            RefreshToken.objects.filter(expires_at__lt=cutoff).values_list('pk', flat=True)[
                :PURGE_BATCH
            ]
        )
        if not ids:
            break
        total += RefreshToken.objects.filter(pk__in=ids).delete()[0]
    if total:
        logger.info('purge_refresh_tokens deleted %d row(s)', total)


#: How long the log of the times someone acted as another account is kept (issue #422).
DELEGATION_LOG_RETENTION = timedelta(days=365)


def purge_delegation_sessions() -> None:
    """Daily: delete `DelegationSession` rows (the log the grantor reads) older than
    `DELEGATION_LOG_RETENTION`, counted from when the switch ended, or from when it was last seen
    for one that was never stopped. Idempotent, in batches."""
    cutoff = timezone.now() - DELEGATION_LOG_RETENTION
    old = Q(ended_at__lt=cutoff) | Q(ended_at__isnull=True, last_seen_at__lt=cutoff)
    total = 0
    while True:
        ids = list(DelegationSession.objects.filter(old).values_list('pk', flat=True)[:PURGE_BATCH])
        if not ids:
            break
        total += DelegationSession.objects.filter(pk__in=ids).delete()[0]
    if total:
        logger.info('purge_delegation_sessions deleted %d row(s)', total)
