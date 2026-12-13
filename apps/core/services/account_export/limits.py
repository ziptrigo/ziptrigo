"""The abuse limits of the account export (issue #416): one being built at a time (the partial
unique constraint, `planning`) and at most `ACCOUNT_EXPORT_USER` started in a window of 30 days
(three), a rate-limit rule like the others, so a refused request spends none of it: it is
*peeked* while the dialog is being answered and *hit* only right before the export is created.

The limiter's windows are fixed and aligned to the wall clock (`apps.core.ratelimit.limiter`),
so the window is one block of 30 days, not a rolling one: three just before a boundary and three
just after are possible. The message says the date the window ends, which is when the next one is
allowed. A started export that then fails still counts (the user got their try; the failure is
refunded money, not quota)."""

from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.core import ratelimit
from apps.core.datetime_format import format_date

from .errors import ExportQuotaError

RULE = 'ACCOUNT_EXPORT_USER'


def per_window() -> tuple[int, int]:
    """`(exports, days)` of the rule."""
    limit, seconds = settings.RATELIMIT_RULES[RULE]
    return limit, max(seconds // 86400, 1)


def quota_message(retry_after: int) -> str:
    limit, days = per_window()
    allowed_on = timezone.localdate(timezone.now() + timedelta(seconds=retry_after))
    return (
        f'You can download your data {limit} times every {days} days, and those are used. '
        f'The next one is allowed on {format_date(allowed_on, "full")}.'
    )


def check_quota(user: object) -> None:
    """Raise `ExportQuotaError` when the window is used up. Counts nothing."""
    result = ratelimit.peek_user(user, RULE)  # ty: ignore[invalid-argument-type]
    if not result.allowed:
        raise ExportQuotaError(quota_message(result.retry_after), result.retry_after)


def take_quota(user: object) -> None:
    """Count one started export; raise `ExportQuotaError` when that was one too many (a race with
    another request). Called right before the export is created, after everything else passed."""
    result = ratelimit.hit_user(user, RULE)  # ty: ignore[invalid-argument-type]
    if not result.allowed:
        raise ExportQuotaError(quota_message(result.retry_after), result.retry_after)
