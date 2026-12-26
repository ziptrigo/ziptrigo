"""Dashboard actions on a transfer that hasn't ended (spec section 6): copy link (a pure template
concern, no service function needed), disable, re-enable, extend/shorten expiry, change max
downloads, change/remove password, resend a recipient's email, add recipients, delete now.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.db.models import Max, Min, Q
from django.utils import timezone

from apps.billing.services import InsufficientCreditsError, get_balance
from apps.core import ratelimit

from ..models import (
    ACTIONABLE_STATUSES,
    FileTransferSettings,
    Transfer,
    TransferFile,
    TransferRecipient,
    TransferStatus,
)
from . import album, album_choices, limits
from .blocklist import check_not_blocked
from .downloads import is_available
from .emails import send_transfer_notification
from .expiry_choices import resolve_expiry
from .lifecycle import end_transfer
from .metering import daily_cost, reenable_transfer
from .password import hash_password

#: How long after a recipient was last emailed (the initial send, an add or a resend) before
#: "Resend" will email them again. The per-user `FT_RECIPIENT_EMAIL_USER` budget bounds how much
#: one account can send in total, but not at whom; this keeps one account from mail-bombing a
#: single address with it (at most 6 an hour, rather than the whole budget).
RESEND_COOLDOWN = timedelta(minutes=10)

#: Called by `add_recipients` / `resend_recipient_email` with the number of emails about to be
#: queued, after every check that can refuse the call and before anything is written or queued;
#: it raises to stop them (see `charge_recipient_emails`).
ChargeEmails = Callable[[int], None]


def charge_recipient_emails(user, count: int) -> None:
    """Spend `count` hits (one per email about to go out) of the per-user
    `FT_RECIPIENT_EMAIL_USER` budget, shared by the dashboard and `/api/ft/`. What is left is read
    first: emails that don't all fit raise `ratelimit.RateLimitExceeded` (with how long to wait) and
    spend nothing. Only a race with another request can still run out part way. Pass it to the
    service functions as `charge`, which call it only once nothing else can refuse the request, so a
    refused one costs no budget."""
    left = ratelimit.peek_user(user, 'FT_RECIPIENT_EMAIL_USER')
    # `remaining` is -1 when nothing is counted (limiting off, storage failure): always allowed.
    if not left.allowed or 0 <= left.remaining < count:
        raise ratelimit.RateLimitExceeded(
            retry_after=left.retry_after, message=ratelimit.retry_message(left.retry_after)
        )
    for _ in range(count):
        result = ratelimit.hit_user(user, 'FT_RECIPIENT_EMAIL_USER')
        if not result.allowed:
            raise ratelimit.RateLimitExceeded(
                retry_after=result.retry_after, message=ratelimit.retry_message(result.retry_after)
            )


class TransferHeldError(ValidationError):
    """Raised instead of a plain `ValidationError` when an action is refused because `transfer`
    is on hold pending abuse review (issue #59 code review) -- a `ValidationError` subclass, so
    every existing `except ValidationError` call site (web dashboard views) already handles it
    correctly (422 + the row's error message), while the JWT API can catch this more specific
    type first and map it to 409 instead of the generic 400, same pattern as
    `blocklist.BlockedSenderError`/403."""


def _require_actionable(transfer: Transfer) -> None:
    if not transfer.is_actionable:
        raise ValidationError('This transfer has already ended.')


def _require_not_held(transfer: Transfer) -> None:
    """Refuse most dashboard/API actions while `transfer` is on hold pending abuse review (issue
    #59 code review's "hold freezes the transfer" decision): a hold means someone with the link is
    being asked not to touch it while staff look into it, so the owner shouldn't be able to keep
    emailing new recipients, change its settings, or delete the evidence out from under a pending
    review. Disabling it is deliberately *not* gated by this -- taking the link down entirely is
    always allowed, hold or not."""
    if transfer.held_for_review_at:
        raise TransferHeldError(
            'This transfer is on hold pending review and cannot be changed right now.'
        )


def disable_transfer(transfer: Transfer) -> Transfer:
    """Pause an active transfer: the link stops working, and it stops being metered. Reversible
    with `reenable_transfer_action`."""
    if transfer.status != TransferStatus.ACTIVE:
        raise ValidationError('Only an active transfer can be disabled.')
    # Conditional on the status read: a transfer that has since expired, been deleted or taken
    # down must not be written back to DISABLED.
    updated = Transfer.objects.filter(pk=transfer.pk, status=TransferStatus.ACTIVE).update(
        status=TransferStatus.DISABLED
    )
    if not updated:
        # Lost the race: show the state that won, not the one this instance was read in.
        transfer.refresh_from_db()
        raise ValidationError('Only an active transfer can be disabled.')
    transfer.status = TransferStatus.DISABLED
    return transfer


def reenable_transfer_action(transfer: Transfer, *, ip: str | None = None) -> Transfer:
    """Resume a disabled or suspended transfer. Either way needs a balance that covers one day of
    this transfer's storage (`metering.daily_cost`, at least spec section 7's 1-credit minimum) --
    a disabled transfer resumes being metered the moment it's re-enabled, so an owner who can't
    pay for it shouldn't be able to un-pause one just to have it suspended again on the next
    metering tick, and (suspended) have the day it couldn't pay forgiven every time. A suspended
    transfer's billing clock restarts at now; a disabled one keeps its own (see
    `metering.reenable_transfer`), so disabling and re-enabling never skips a charge.

    Blocked (issue #59 code review) the same as re-adding recipients or resending: re-enabling is
    itself a send path (the link starts working, and delivering to it again, again), and refused
    entirely while the transfer is on hold pending abuse review (`_require_not_held`)."""
    if transfer.status not in (TransferStatus.DISABLED, TransferStatus.SUSPENDED):
        raise ValidationError('Only a disabled or suspended transfer can be re-enabled.')
    _require_not_held(transfer)
    if transfer.owner is not None:
        check_not_blocked(email=transfer.owner.email, ip=ip)
    if transfer.owner is not None:
        needed = daily_cost(transfer)
        if get_balance(transfer.owner) < needed:
            raise InsufficientCreditsError(
                f'You need at least {needed} {"credit" if needed == 1 else "credits"} '
                'to re-enable this transfer (one day of storage).'
            )
    if not reenable_transfer(transfer):
        # The row changed under us (ended by the grace-period job or delete-now, or re-enabled in
        # another tab): the conditional write matched nothing, so nothing was resurrected.
        raise ValidationError('This transfer can no longer be re-enabled.')
    return transfer


def delete_transfer_now(transfer: Transfer) -> Transfer:
    """Dashboard "delete now": soft delete, files removed immediately, no grace period."""
    _require_actionable(transfer)
    _require_not_held(transfer)
    if not end_transfer(
        transfer,
        TransferStatus.DELETED,
        delete_files=True,
        notify=False,
        from_statuses=ACTIONABLE_STATUSES,
        # A hold applied after the check above must still freeze the transfer.
        only_if=Q(held_for_review_at__isnull=True),
    ):
        # Lost the claim: show the state that won, and say why from it (ended, or now on hold).
        transfer.refresh_from_db()
        _require_actionable(transfer)
        _require_not_held(transfer)
        raise ValidationError('This transfer changed while it was being deleted. Try again.')
    return transfer


def set_expiry(
    transfer: Transfer, expiry_choice: str, expiry_date: datetime | None = None
) -> Transfer:
    """Extend or shorten a transfer's expiry (spec section 6)."""
    _require_actionable(transfer)
    _require_not_held(transfer)
    expires_at = resolve_expiry(expiry_choice, expiry_date)
    Transfer.objects.filter(pk=transfer.pk).update(expires_at=expires_at)
    transfer.expires_at = expires_at
    return transfer


def set_max_downloads(transfer: Transfer, max_downloads: int | None) -> Transfer:
    _require_actionable(transfer)
    _require_not_held(transfer)
    if max_downloads is not None and max_downloads < 1:
        raise ValidationError('Max downloads must be at least 1.')
    if max_downloads is not None and not album_choices.allows_originals(transfer):
        raise ValidationError(album_choices.NOTHING_TO_LIMIT_MESSAGE)
    Transfer.objects.filter(pk=transfer.pk).update(max_downloads=max_downloads)
    transfer.max_downloads = max_downloads
    return transfer


def set_password(transfer: Transfer, raw_password: str) -> Transfer:
    """Set (or, with an empty string, remove) the transfer's download password."""
    _require_actionable(transfer)
    _require_not_held(transfer)
    password_hash = hash_password(raw_password) if raw_password else ''
    Transfer.objects.filter(pk=transfer.pk).update(password_hash=password_hash)
    transfer.password_hash = password_hash
    return transfer


def remove_password(transfer: Transfer) -> Transfer:
    return set_password(transfer, '')


def set_notify_on_download(transfer: Transfer, notify_on_download: bool) -> Transfer:
    """Toggle the per-transfer "email me when a file is downloaded" setting (spec section 8) --
    set once at send time (`SendOptionsForm`), and changeable afterwards through the JWT API's
    update endpoint (spec section 14); not currently exposed as its own dashboard control."""
    _require_actionable(transfer)
    Transfer.objects.filter(pk=transfer.pk).update(notify_on_download=notify_on_download)
    transfer.notify_on_download = notify_on_download
    return transfer


def set_details(transfer: Transfer, *, title: str, message: str, ip: str | None = None) -> Transfer:
    """Change a sent transfer's title and message, under the rules they were sent with. Both are
    shown on the download page, so this is publishing, not a setting: a blocked sender can't do it
    (like adding a recipient), nor can anyone while the transfer is on hold. Nobody is emailed.
    A report keeps its own copy of what was there (`services.reports.create_report`)."""
    _require_actionable(transfer)
    _require_not_held(transfer)
    if transfer.owner is not None:
        check_not_blocked(email=transfer.owner.email, ip=ip)
    title = limits.clean_title(title)
    message = limits.clean_message(message.strip())
    # Conditional: a hold or a takedown applied after the checks above must still win.
    updated = Transfer.objects.filter(
        pk=transfer.pk, status__in=ACTIONABLE_STATUSES, held_for_review_at__isnull=True
    ).update(title=title, message=message)
    if not updated:
        transfer.refresh_from_db()
        _require_actionable(transfer)
        _require_not_held(transfer)
        raise ValidationError('This transfer changed while it was being saved. Try again.')
    transfer.title = title
    transfer.message = message
    return transfer


def add_recipients(
    transfer: Transfer,
    emails: list[str],
    *,
    ip: str | None = None,
    charge: ChargeEmails | None = None,
) -> list[TransferRecipient]:
    """Add recipients to an existing transfer, subject to the same per-transfer cap as sending
    (spec section 6). Emails already on the transfer are left alone (not re-added, not re-sent
    here -- use `resend_recipient_email` for that).

    Adding recipients is itself a send path (issue #59 code review): a blocked sender could
    otherwise keep emailing new addresses from any transfer they already had running, so this is
    checked against the block list (the owner's email, plus `ip` when the caller has it) exactly
    like starting a new one -- and refused outright while the transfer is on hold pending abuse
    review.

    `charge` (the dashboard and the API pass one) is called with the number of new addresses, one
    email each, once every other check has passed and before anything is created or queued: an
    invalid or capped list, a hold or a block costs no budget, and a call over the budget emails
    nobody. The budget therefore bounds emails sent, not calls made.
    """
    _require_actionable(transfer)
    _require_not_held(transfer)
    if transfer.owner is not None:
        check_not_blocked(email=transfer.owner.email, ip=ip)
    settings_row = FileTransferSettings.load()
    existing = {r.email.lower() for r in transfer.recipients.all()}
    new_emails = [
        e for e in limits.validate_recipients(emails, settings_row) if e.lower() not in existing
    ]

    combined_count = len(existing) + len(new_emails)
    if combined_count > settings_row.logged_in_max_recipients:
        raise ValidationError(
            f'A transfer can have at most {settings_row.logged_in_max_recipients} recipients.'
        )

    if charge is not None and new_emails:
        charge(len(new_emails))

    now = timezone.now()
    created = [
        TransferRecipient.objects.create(transfer=transfer, email=email, last_sent_at=now)
        for email in new_emails
    ]
    for recipient in created:
        send_transfer_notification.enqueue(str(transfer.id), recipient.email)
    return created


def _check_cooldown(
    recipient: TransferRecipient,
    message: str = 'This recipient was emailed recently; you can resend',
) -> None:
    if recipient.last_sent_at is None:
        return
    wait = recipient.last_sent_at + RESEND_COOLDOWN - timezone.now()
    if wait > timedelta(0):
        minutes = max(1, math.ceil(wait.total_seconds() / 60))
        unit = 'minute' if minutes == 1 else 'minutes'
        raise ValidationError(f'{message} in {minutes} {unit}.')


def resend_recipient_email(
    recipient: TransferRecipient, *, ip: str | None = None, charge: ChargeEmails | None = None
) -> TransferRecipient:
    """Resend a transfer notification to one existing recipient. Same send-path block/hold checks
    as `add_recipients` (issue #59 code review): resending is another way a blocked sender could
    otherwise keep delivering mail through a transfer they already had running.

    Refused while the recipient was emailed less than `RESEND_COOLDOWN` ago (`last_sent_at`: set
    by the initial send, by adding them and by every resend). That check and the others come
    before `charge`, so a refused resend spends no budget."""
    transfer = recipient.transfer
    _require_actionable(transfer)
    _require_not_held(transfer)
    if transfer.owner is not None:
        check_not_blocked(email=transfer.owner.email, ip=ip)
    _check_cooldown(recipient)
    if charge is not None:
        charge(1)
    recipient.last_sent_at = timezone.now()
    recipient.save(update_fields=['last_sent_at'])
    send_transfer_notification.enqueue(str(recipient.transfer_id), recipient.email)
    return recipient


@dataclass(frozen=True, slots=True)
class Unannounced:
    """Files added since some recipients were last emailed. `latest` changes with every addition."""

    count: int
    #: `photo` when all of them are photos of an album, else `file`.
    noun: str
    recipients: int
    latest: datetime


def _not_told(transfer: Transfer, newest: datetime):
    return transfer.recipients.filter(last_sent_at__lt=newest)


def _newest_file(transfer: Transfer) -> datetime | None:
    return transfer.files.filter(uploaded=True).aggregate(at=Max('uploaded_at'))['at']


def unannounced(transfer: Transfer) -> Unannounced | None:
    """What was added after sending and not every recipient has been emailed about, or `None`."""
    newest = _newest_file(transfer)
    if newest is None:
        return None
    told = _not_told(transfer, newest).aggregate(first=Min('last_sent_at'))['first']
    if told is None:
        return None
    added = list(
        TransferFile.objects.filter(transfer=transfer, uploaded=True, uploaded_at__gt=told)
    )
    photos = transfer.is_album and all(album.is_photo(file) for file in added)
    return Unannounced(
        count=len(added),
        noun='photo' if photos else 'file',
        recipients=_not_told(transfer, newest).count(),
        latest=newest,
    )


def email_recipients_again(
    transfer: Transfer, *, ip: str | None = None, charge: ChargeEmails | None = None
) -> int:
    """Email the transfer again to every recipient not emailed since the newest file was added; how
    many. The refusals of `resend_recipient_email`, and the link has to work: it is what they are
    sent. While one of them was emailed less than `RESEND_COOLDOWN` ago nobody is, so nobody gets it
    twice from pressing again later."""
    _require_not_held(transfer)
    if not is_available(transfer):
        raise ValidationError("The link doesn't work right now, so nobody was emailed.")
    if transfer.owner is not None:
        check_not_blocked(email=transfer.owner.email, ip=ip)
    newest = _newest_file(transfer)
    recipients = list(_not_told(transfer, newest)) if newest else []
    if not recipients:
        raise ValidationError('Everyone has already been emailed about these files.')
    _check_cooldown(
        max(recipients, key=lambda recipient: recipient.last_sent_at),
        'They were emailed recently; you can email them again',
    )
    if charge is not None:
        charge(len(recipients))
    sent = 0
    now = timezone.now()
    for recipient in recipients:
        # Claimed on the time that was read, so pressing twice emails once.
        claimed = TransferRecipient.objects.filter(
            pk=recipient.pk, last_sent_at=recipient.last_sent_at
        ).update(last_sent_at=now)
        if claimed:
            send_transfer_notification.enqueue(str(transfer.id), recipient.email)
            sent += 1
    return sent
