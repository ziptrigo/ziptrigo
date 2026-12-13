"""The abuse limits of the account export (issue #416): one being built at a time (the partial
unique constraint, `planning`) and at most `EXPORTS_PER_WINDOW` (three) started in any **rolling**
`WINDOW_DAYS` (30) days.

**The quota is a count of the user's `AccountExport` rows**, not a rate-limit rule: a row is made
when an export is started, whatever happens to it afterwards (a failed or deleted export still
counts, so a retry loop or a delete-and-ask-again can't dodge it), and it counts for exactly 30
days from its `created_at`. So the window truly rolls (no wall-clock-aligned block that allows six
in a few days), it can't fail open (the limiter is switched off by `RATELIMIT_ENABLE` and fails
open on a storage error, by design; this is a plain query) and the date of the next allowed one is
exact: when the oldest row that still counts falls out of the window. A refused or failed *request*
spends nothing of it: no row is made until `create_export` writes the export.

`check_quota` is the read (the dialog and the refusals that need no write call it);
`create_export` calls it again inside the transaction that writes the export, **after taking the
user's row lock** (`planning._lock_user`), so two concurrent starts can't both count two and both
pass: the second waits for the first's commit and counts it. (The one-building-at-a-time partial
unique constraint already stops two starts being in flight together; the lock also covers an
export that was built and finished in between, which the constraint no longer sees.)
"""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.core.datetime_format import format_date
from apps.core.models import AccountExport

from .errors import ExportQuotaError

EXPORTS_PER_WINDOW = 3
WINDOW_DAYS = 30
WINDOW = timedelta(days=WINDOW_DAYS)


def next_allowed(user: object, now: datetime | None = None) -> datetime | None:
    """The instant the next export may be started, or `None` when one may be now: the moment the
    oldest of the rows that must fall out (so fewer than `EXPORTS_PER_WINDOW` count) leaves the
    window."""
    now = now or timezone.now()
    started = list(
        AccountExport.objects.filter(user=user, created_at__gt=now - WINDOW)
        .order_by('created_at')
        .values_list('created_at', flat=True)
    )
    if len(started) < EXPORTS_PER_WINDOW:
        return None
    return started[len(started) - EXPORTS_PER_WINDOW] + WINDOW


def quota_message(allowed_at: datetime) -> str:
    """The refusal's text: the date (in the viewer's zone and date format) of the next one."""
    return (
        f'You can download your data {EXPORTS_PER_WINDOW} times every {WINDOW_DAYS} days, '
        f'and those are used. The next one is allowed on '
        f'{format_date(timezone.localdate(allowed_at), "full")}.'
    )


def check_quota(user: object, now: datetime | None = None) -> None:
    """Raise `ExportQuotaError` when `EXPORTS_PER_WINDOW` exports were started in the last
    `WINDOW_DAYS` days. Counts and writes nothing."""
    now = now or timezone.now()
    allowed_at = next_allowed(user, now)
    if allowed_at is not None:
        raise ExportQuotaError(
            quota_message(allowed_at), max(int((allowed_at - now).total_seconds()), 1)
        )
