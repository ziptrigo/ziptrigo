"""Letting another account use some of yours (issue #422).

**The grant.** The *grantor* invites an email address and picks the apps (product labels of
`apps.core.products`); the invited person accepts from their own account page; from then on the
*delegate* can "act as" the grantor in those apps (`apps.accounts.middleware.ActingMiddleware`)
until the grantor revokes, or the delegate leaves. Full access to every feature of a granted app,
no per-action levels; the grantor pays for everything done as them (it is their account while
acting). One level only: the delegate acting as the grantor never reaches anyone the grantor
could act as.

**Rules.**
- Any account may delegate to any address. Both accounts must be active (`is_active` and
  `status == ACTIVE`) with a *confirmed* email, checked again on every request while acting.
- Invitations are for an **address**. The same email goes out whether or not the address has an
  account, and the page answers the same, so an invitation never reveals whether it does. There is
  no token in the email: an invitation is accepted only by a signed-in account whose confirmed
  address matches the invited one, ignoring case.
- At most `LIVE_LIMIT` live (not revoked) grants per grantor, pending ones included; at most one
  live grant per grantor and address (a conditional unique constraint, the backstop).
- Revoking (grantor), declining (invitee) and leaving (delegate) all set `revoked_at`: final, a
  new invitation is a new row. Revoking also closes the grant's open switch-log rows.

**The switch** lives in the session (`SESSION_KEY`, the log row's id, when it was last seen), never
in the database of the account: ending it is clearing those keys. `start_acting` / `stop_acting` /
`end_switch` are the only writers; the middleware calls `resolve` on every request.

**The log** (`DelegationSession`): a row when a switch starts, closed when it ends, `last_seen_at`
moved at most once a minute (`SEEN_INTERVAL`) so no request writes. The grantor reads the latest
`LOG_LIMIT` per grant.

**The JWT API** (`apps.accounts.auth`): an app signed in as the delegate sends the act-as header
(`ACT_AS_HEADER`, the grant's id) and is answered as the grantor. The grant is `resolve`d on every
request, exactly as the middleware does; only the paths under the granted products' API prefixes
open (`api_allows`); the log rows are the auth's own (`record_api_use`, channel `api`), opened on
the first request, moved at most once a minute and closed after `API_IDLE` without a request, or by
`stop_api`.

**The email** (`send_delegation_invite_email`) is queued after commit, re-reads the row and sends
nothing for a grant that is revoked or accepted, whose grantor can't sign in or has an unconfirmed
address, or when `claimed_at` is no longer the row's `last_sent_at` (tasks run at least once). Fixed
subject, autoescaped HTML, absolute links, the grantor's account name and never their address.
"""

import logging
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import F, Q, QuerySet
from django.tasks import task
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.core import ratelimit
from apps.core.products import get_products
from apps.core.services.email import send_email
from apps.core.services.queue import enqueue_after_commit

from ..models import AccountDelegation, DelegationSession, User

logger = logging.getLogger(__name__)

#: Live (not revoked) grants per grantor, invitations not yet accepted included.
LIVE_LIMIT = 20
#: How soon an invitation can be emailed again.
RESEND_COOLDOWN = timedelta(minutes=10)
#: The switch log rows shown per grant.
LOG_LIMIT = 20
#: The middleware moves `last_seen_at` forward at most this often, in seconds.
SEEN_INTERVAL = 60

#: Session keys of an active switch.
SESSION_KEY = 'acting_delegation_id'
LOG_KEY = 'acting_log_id'
SEEN_KEY = 'acting_seen_at'
#: The header an API client sends to act as another account: the grant's id.
ACT_AS_HEADER = 'X-Act-As'
#: An API client's log row is closed once no request came for this long; the next one opens a new row.
API_IDLE = timedelta(minutes=30)
#: The vendors' API (not a product): open while Receipts or W-9 Tracker is granted, as its pages are.
VENDORS_API_PREFIX = '/api/vendors'
VENDOR_APPS = frozenset({'receipts', 'w9'})

#: Whether the signed-in account has accepted grants (so the account menu offers "Act as" without a
#: query on every page): set at sign-in and refreshed when the account page is shown.
HAS_GRANTS_KEY = 'has_delegations'

INVITE_SUBJECT = "You've been invited to use someone's apps on ZipTrigo"

UNCONFIRMED_MESSAGE = 'Confirm your email address to invite someone.'
NO_LONGER_MESSAGE = 'This invitation is no longer available.'
RESEND_TOO_SOON_MESSAGE = 'The invitation was emailed recently; you can send it again in {minutes}.'


def can_take_part(user: User) -> bool:
    """Whether the account may grant, or act: active, with a confirmed email."""
    return bool(user.is_active and user.status == User.STATUS_ACTIVE and user.email_confirmed)


def product_choices() -> list[tuple[str, str]]:
    """`(label, name)` of every product an owner can grant, in registry order."""
    return [(product.label, product.name) for product in get_products()]


def app_names(labels: Iterable[str]) -> list[str]:
    """The display names of `labels` (a label no longer registered is shown as it is)."""
    names = dict(product_choices())
    return [names.get(label, label) for label in labels]


def normalize_email(email: str) -> str:
    """An address as stored (`AccountDelegation.invited_email`): surrounding space dropped and the
    whole address lower-cased, so a lookup by address is a plain equality an index serves."""
    return (email or '').strip().lower()


def clean_apps(labels: Iterable[str]) -> list[str]:
    """`labels` as a list in registry order, each once; at least one, all registered products."""
    wanted = set(labels)
    known = [label for label, _name in product_choices()]
    if not wanted:
        raise ValidationError({'apps': 'Choose at least one app.'})
    if not wanted <= set(known):
        raise ValidationError({'apps': 'Choose from the apps in the list.'})
    return [label for label in known if label in wanted]


# -- Budget ------------------------------------------------------------------------------------


def charge_invite_emails(user: User, count: int) -> None:
    """Spend `count` hits (one per email about to be queued) of the per-user
    `DELEGATION_INVITE_USER` budget. The remaining budget is read first: a request that does not
    fit raises `ratelimit.RateLimitExceeded` before any hit, so it spends nothing. Bind it to the
    user (`functools.partial`) and pass it as `charge`: `invite` and `resend` call it only once
    nothing else can refuse the request."""
    peeked = ratelimit.peek_user(user, 'DELEGATION_INVITE_USER')
    # `remaining` is -1 when nothing is counted (limiting off, storage failure): always allowed.
    if not peeked.allowed or 0 <= peeked.remaining < count:
        raise ratelimit.RateLimitExceeded(
            retry_after=peeked.retry_after, message=ratelimit.retry_message(peeked.retry_after)
        )
    for _ in range(count):
        result = ratelimit.hit_user(user, 'DELEGATION_INVITE_USER')
        if not result.allowed:
            raise ratelimit.RateLimitExceeded(
                retry_after=result.retry_after,
                message=ratelimit.retry_message(result.retry_after),
            )


# -- Queries -----------------------------------------------------------------------------------


def given_by(user: User) -> QuerySet:
    """The live grants `user` made (pending and accepted), newest first, with their delegate."""
    return (
        AccountDelegation.objects.filter(grantor=user, revoked_at__isnull=True)
        .select_related('delegate')
        .order_by('-created_at', 'pk')
    )


def pending_for(user: User) -> QuerySet:
    """The invitations addressed to `user`'s **confirmed** address that wait for an answer."""
    if not can_take_part(user):
        return AccountDelegation.objects.none()
    return (
        AccountDelegation.objects.filter(
            invited_email=normalize_email(user.email),
            delegate__isnull=True,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
            grantor__is_active=True,
            grantor__status=User.STATUS_ACTIVE,
            grantor__email_confirmed=True,
        )
        .select_related('grantor')
        .order_by('-created_at', 'pk')
    )


def accepted_for(user: User) -> QuerySet:
    """The accepted, live grants `user` may act under, whose grantor can still take part."""
    return (
        AccountDelegation.objects.filter(
            delegate=user,
            accepted_at__isnull=False,
            revoked_at__isnull=True,
            grantor__is_active=True,
            grantor__status=User.STATUS_ACTIVE,
            grantor__email_confirmed=True,
        )
        .select_related('grantor')
        .order_by('grantor__name', 'grantor__email', 'pk')
    )


def has_grants(user: User) -> bool:
    return can_take_part(user) and accepted_for(user).exists()


def remember_grants(session, user: User, *, known: bool | None = None) -> None:
    """Keep in the session whether `user` has grants to act under (see `HAS_GRANTS_KEY`).
    `known` is whether the caller already read some accepted grants (no query then)."""
    flag = has_grants(user) if known is None else (known and can_take_part(user))
    if session.get(HAS_GRANTS_KEY) != flag:
        session[HAS_GRANTS_KEY] = flag


def recent_sessions(delegations: Iterable[AccountDelegation]) -> dict:
    """`{grant id: [DelegationSession, ...]}` with the latest `LOG_LIMIT` of each, in one query
    over the grants' log (the cap applied in Python: a grant has few rows)."""
    ids = [delegation.pk for delegation in delegations]
    found: dict = {pk: [] for pk in ids}
    if not ids:
        return found
    for row in DelegationSession.objects.filter(delegation_id__in=ids).order_by(
        '-started_at', '-id'
    ):
        bucket = found[row.delegation_id]
        if len(bucket) < LOG_LIMIT:
            bucket.append(row)
    return found


# -- The grantor's side ------------------------------------------------------------------------


def _error(field: str, message: str) -> ValidationError:
    return ValidationError({field: message})


def check_invite(grantor: User, email: str, apps: Iterable[str]) -> tuple[str, list[str]]:
    """Every refusal of an invitation that needs no write, in order. Returns the address as it
    will be stored and the apps in registry order."""
    if not can_take_part(grantor):
        raise ValidationError(UNCONFIRMED_MESSAGE)
    cleaned = normalize_email(email)
    if not cleaned:
        raise _error('email', 'Enter an email address.')
    try:
        validate_email(cleaned)
    except ValidationError:
        raise _error('email', 'Enter a valid email address.') from None
    if cleaned == grantor.email.lower():
        raise _error('email', "You can't invite your own address.")
    labels = clean_apps(apps)
    live = AccountDelegation.objects.filter(grantor=grantor, revoked_at__isnull=True)
    if live.filter(invited_email=cleaned).exists():
        raise _error('email', 'You already invited this address.')
    if live.count() >= LIVE_LIMIT:
        raise ValidationError(
            f'You can share your apps with at most {LIVE_LIMIT} people. Remove someone first.'
        )
    return cleaned, labels


def invite(
    grantor: User,
    email: str,
    apps: Iterable[str],
    *,
    charge: Callable[[int], None] | None = None,
) -> AccountDelegation:
    """Invite `email` to use `apps` of `grantor`, and queue the email.

    Every refusal comes first (`check_invite`), then `charge(1)` (one hit of the per-user budget; it
    raises `ratelimit.RateLimitExceeded` and nothing is created), then one transaction creates the
    row (the cap and the one live grant per address are decided again there) and queues the email
    on commit. The answer never depends on whether the address has an account."""
    cleaned, labels = check_invite(grantor, email, apps)
    if charge is not None:
        charge(1)
    now = timezone.now()
    try:
        with transaction.atomic():
            User.objects.select_for_update(of=('self',)).get(pk=grantor.pk)
            live = AccountDelegation.objects.filter(grantor=grantor, revoked_at__isnull=True)
            if live.count() >= LIVE_LIMIT:
                raise ValidationError(
                    f'You can share your apps with at most {LIVE_LIMIT} people. '
                    'Remove someone first.'
                )
            delegation = AccountDelegation.objects.create(
                grantor=grantor, invited_email=cleaned, apps=labels, last_sent_at=now
            )
            enqueue_after_commit(send_delegation_invite_email, str(delegation.pk), now.isoformat())
    except IntegrityError:
        raise _error('email', 'You already invited this address.') from None
    return delegation


def edit_apps(delegation: AccountDelegation, apps: Iterable[str]) -> AccountDelegation:
    """Change which apps a live grant allows (at least one). Takes effect on the delegate's next
    request."""
    labels = clean_apps(apps)
    changed = AccountDelegation.objects.filter(pk=delegation.pk, revoked_at__isnull=True).update(
        apps=labels
    )
    if not changed:
        raise ValidationError(NO_LONGER_MESSAGE)
    delegation.apps = labels
    return delegation


def _close_logs(delegation_id, now: datetime) -> None:
    DelegationSession.objects.filter(delegation_id=delegation_id, ended_at__isnull=True).update(
        ended_at=now
    )


def revoke(delegation: AccountDelegation) -> bool:
    """End a grant (the grantor's revoke, the invitee's decline, the delegate's leave). Final and
    idempotent; returns whether this call ended it. Its open log rows are closed. The delegate's
    switch, if any, ends at their next request (the middleware checks the grant every time)."""
    now = timezone.now()
    with transaction.atomic():
        changed = AccountDelegation.objects.filter(
            pk=delegation.pk, revoked_at__isnull=True
        ).update(revoked_at=now)
        if changed:
            _close_logs(delegation.pk, now)
    if changed:
        delegation.revoked_at = now
    return bool(changed)


def resend(
    delegation: AccountDelegation, *, charge: Callable[[int], None] | None = None
) -> AccountDelegation:
    """Email a pending invitation again, after `RESEND_COOLDOWN` (claimed by a conditional update,
    so two clicks send one email)."""
    if delegation.revoked_at is not None or delegation.accepted_at is not None:
        raise ValidationError(NO_LONGER_MESSAGE)
    grantor = delegation.grantor
    if not can_take_part(grantor):
        raise ValidationError(UNCONFIRMED_MESSAGE)
    now = timezone.now()
    cutoff = now - RESEND_COOLDOWN
    if delegation.last_sent_at is not None and delegation.last_sent_at > cutoff:
        wait = delegation.last_sent_at + RESEND_COOLDOWN - now
        minutes = max(int(wait.total_seconds() // 60) + 1, 1)
        raise ValidationError(
            RESEND_TOO_SOON_MESSAGE.format(minutes=f'{minutes} minute{"s" if minutes != 1 else ""}')
        )
    if charge is not None:
        charge(1)
    with transaction.atomic():
        claimed = (
            AccountDelegation.objects.filter(
                pk=delegation.pk, revoked_at__isnull=True, accepted_at__isnull=True
            )
            .filter(Q(last_sent_at__isnull=True) | Q(last_sent_at__lte=cutoff))
            .update(last_sent_at=now)
        )
        if not claimed:
            raise ValidationError(RESEND_TOO_SOON_MESSAGE.format(minutes='a few minutes'))
        enqueue_after_commit(send_delegation_invite_email, str(delegation.pk), now.isoformat())
    delegation.last_sent_at = now
    return delegation


# -- The invitee's side ------------------------------------------------------------------------


def accept(delegation: AccountDelegation, user: User) -> AccountDelegation:
    """The invited account accepts: only one whose **confirmed** address matches the invited one
    (ignoring case), and only while the grantor can still take part. One conditional update, so
    two clicks (or two accounts) accept once."""
    if not can_take_part(user):
        raise ValidationError('Confirm your email address to accept an invitation.')
    if user.pk == delegation.grantor_id:
        raise ValidationError(NO_LONGER_MESSAGE)
    now = timezone.now()
    changed = AccountDelegation.objects.filter(
        pk=delegation.pk,
        invited_email=normalize_email(user.email),
        delegate__isnull=True,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        grantor__is_active=True,
        grantor__status=User.STATUS_ACTIVE,
        grantor__email_confirmed=True,
    ).update(delegate=user, accepted_at=now)
    if not changed:
        raise ValidationError(NO_LONGER_MESSAGE)
    delegation.refresh_from_db()
    return delegation


# -- The switch --------------------------------------------------------------------------------


def resolve(real_user: User, grant_id: str) -> AccountDelegation | None:
    """The grant the session says `real_user` acts under, if it is still valid: accepted, not
    revoked, `real_user` its delegate, and both accounts able to take part. Anything else is
    `None` (the middleware then ends the switch). One query."""
    try:
        grant = AccountDelegation.objects.select_related('grantor').get(
            pk=grant_id,
            delegate=real_user,
            accepted_at__isnull=False,
            revoked_at__isnull=True,
        )
    except AccountDelegation.DoesNotExist, ValueError, ValidationError:
        return None
    if not can_take_part(real_user) or not can_take_part(grant.grantor):
        return None
    return grant


def start_acting(session, real_user: User, delegation: AccountDelegation) -> DelegationSession:
    """Begin acting under `delegation` (one of `real_user`'s accepted grants): ends any switch in
    progress (never nests), writes a log row and sets the session keys."""
    end_switch(session)
    now = timezone.now()
    log = DelegationSession.objects.create(
        delegation=delegation, apps=list(delegation.apps), started_at=now, last_seen_at=now
    )
    session[SESSION_KEY] = str(delegation.pk)
    session[LOG_KEY] = log.pk
    session[SEEN_KEY] = now.timestamp()
    return log


def end_switch(session) -> bool:
    """Stop acting: close the log row and clear the session keys. Returns whether a switch was in
    progress. Safe to call when none is."""
    was = SESSION_KEY in session
    log_id = session.get(LOG_KEY)
    if log_id is not None:
        DelegationSession.objects.filter(pk=log_id, ended_at__isnull=True).update(
            ended_at=timezone.now()
        )
    for key in (SESSION_KEY, LOG_KEY, SEEN_KEY):
        session.pop(key, None)
    return was


def touch(session, *, now: datetime | None = None) -> None:
    """Move the log row's `last_seen_at` forward, at most once every `SEEN_INTERVAL` seconds (the
    last write is remembered in the session, so a request in between writes nothing)."""
    log_id = session.get(LOG_KEY)
    if log_id is None:
        return
    now = now or timezone.now()
    seen = session.get(SEEN_KEY) or 0
    if now.timestamp() - seen < SEEN_INTERVAL:
        return
    DelegationSession.objects.filter(pk=log_id, ended_at__isnull=True).update(last_seen_at=now)
    session[SEEN_KEY] = now.timestamp()


# -- The JWT API -----------------------------------------------------------------------------


def _under(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip('/')
    return bool(prefix) and (path == prefix or path.startswith(prefix + '/'))


def api_prefixes(apps: Iterable[str]) -> list[str]:
    """The API paths a grant of `apps` opens, in registry order: the granted products' API
    prefixes (`ProductApp.api_prefix`), then the vendors' API while a product that uses vendors is
    granted. What `GET /api/delegations/received` tells a client, and what `api_allows` holds it to."""
    wanted = set(apps)
    found = [
        product.api_prefix
        for product in get_products()
        if product.label in wanted and product.api_prefix
    ]
    if wanted & VENDOR_APPS:
        found.append(VENDORS_API_PREFIX)
    return found


def api_allows(path: str, apps: frozenset[str]) -> bool:
    """Whether an API client acting under a grant of `apps` may call `path` (a `path_info`):
    only the paths under `api_prefixes(apps)`. Everything else -- the account, credits, staff and
    delegation endpoints, the apps that were not granted -- is refused."""
    return any(_under(path, prefix) for prefix in api_prefixes(apps))


def record_api_use(grant: AccountDelegation, *, now: datetime | None = None) -> DelegationSession:
    """Keep the grantor's log of an API client acting under `grant`: the open `api` row is moved
    forward (at most once every `SEEN_INTERVAL` seconds, so most requests write nothing); when there
    is none, or the last request was more than `API_IDLE` ago, the old rows are closed at their
    last request and a new one is opened. Called by the API's authentication on every acting
    request, so the record never depends on the client. Two requests racing on the first use can
    open two rows (harmless: both are closed by the next idle gap)."""
    now = now or timezone.now()
    channel = DelegationSession.Channel.API
    open_rows = DelegationSession.objects.filter(
        delegation=grant, channel=channel, ended_at__isnull=True
    )
    row = open_rows.order_by('-last_seen_at', '-id').first()
    if row is not None and row.last_seen_at >= now - API_IDLE:
        if (now - row.last_seen_at).total_seconds() >= SEEN_INTERVAL:
            DelegationSession.objects.filter(pk=row.pk, ended_at__isnull=True).update(
                last_seen_at=now
            )
            row.last_seen_at = now
        return row
    if row is not None:
        open_rows.update(ended_at=F('last_seen_at'))
    return DelegationSession.objects.create(
        delegation=grant, channel=channel, apps=list(grant.apps), started_at=now, last_seen_at=now
    )


def stop_api(grant: AccountDelegation) -> int:
    """Close the grant's open `api` log rows (the app's "Stop acting"). Idempotent; returns how many
    it closed. The next request with the act-as header opens a new row."""
    return DelegationSession.objects.filter(
        delegation=grant, channel=DelegationSession.Channel.API, ended_at__isnull=True
    ).update(ended_at=timezone.now())


# -- The email ---------------------------------------------------------------------------------


@task
def send_delegation_invite_email(delegation_id: str, claimed_at: str) -> None:
    """The invitation, to the invited address, whether or not it has an account. Re-reads the row
    and sends nothing for a grant that is revoked or accepted, whose grantor can't sign in or has
    an unconfirmed address, or that was emailed again since (`claimed_at` is no longer
    `last_sent_at`: tasks run at least once)."""
    try:
        delegation = AccountDelegation.objects.select_related('grantor').get(pk=delegation_id)
    except AccountDelegation.DoesNotExist, ValueError, ValidationError:
        return
    if delegation.revoked_at is not None or delegation.accepted_at is not None:
        return
    if not can_take_part(delegation.grantor):
        return
    if delegation.last_sent_at is None or delegation.last_sent_at != datetime.fromisoformat(
        claimed_at
    ):
        return
    subject, text_body, html_body = render_invite_email(delegation)
    send_email(
        to=delegation.invited_email,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        sender_name=delegation.grantor.name,
    )


def render_invite_email(delegation: AccountDelegation) -> tuple[str, str, str]:
    """Subject, text and HTML of the invitation. The grantor is named by their account name
    (`Someone` with none), never by address; nothing from the grantor's free text is in the
    subject."""
    who = delegation.grantor.name.strip() or 'Someone'
    apps = ', '.join(app_names(delegation.apps))
    link = settings.BASE_URL.rstrip('/') + reverse('accounts:account') + '#acting'
    text_body = (
        f'Hi there,\n\n'
        f'{who} invited you to use some of their apps on ZipTrigo: {apps}.\n\n'
        'If you accept, you can switch to their account from yours and use those apps as '
        'them. They pay for what you do there, and they can end this whenever they like.\n\n'
        'To accept, sign in (or create an account with this email address), confirm the '
        'address if you are asked to, and open your account settings:\n\n'
        f'{link}\n\n'
        "If you don't know them, ignore this email: nothing happens unless you accept.\n\n"
        '--\n'
        'The ZipTrigo Team\n'
    )
    html_body = render_to_string(
        'accounts/emails/delegation_invite.html', {'who': who, 'apps': apps, 'link': link}
    )
    return INVITE_SUBJECT, text_body, html_body
