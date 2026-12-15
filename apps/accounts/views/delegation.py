"""Letting other people use some of your apps, and acting as someone who let you (issue #422).

The account page has two sections: "People who can use my apps" (the grantor's: invite, change the
apps, resend, revoke; `delegation_*` views) and "Apps you can use for others" (the invitee's and
delegate's: accept, decline, leave, act as; the same views, the other section). Each action answers
the re-rendered section for htmx (a refusal is a 422 with `Label: message` lines in the section's
slot, the usual convention, so the typed values stay) and a flash message and a redirect to the
account page without it. Declining, leaving and revoking go through the shared confirmation modal,
which posts a plain form, so they are the redirecting kind.

Nothing here is reachable while acting (`ActingMiddleware` refuses the account pages), except
`acting_start` and `acting_stop`, which always use the **real** user's grants: switching from one
account straight to another never nests.
"""

from functools import partial
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.core import ratelimit
from apps.core.field_errors import ErrorLines, form_lines, validation_lines
from apps.core.htmx import hx_redirect, is_htmx

from ..forms import DelegationAppsForm, DelegationInviteForm
from ..http import AuthenticatedHttpRequest
from ..models import AccountDelegation, DelegationSession
from ..services import delegation as service

GIVEN_SECTION = 'accounts/partials/delegation_given.html'
RECEIVED_SECTION = 'accounts/partials/delegation_received.html'
GIVEN_MSG = '#delegation-msg'
RECEIVED_MSG = '#acting-msg'
LABELS = {'email': 'Email address', 'apps': 'Apps'}


def _duration_text(seconds: int) -> str:
    if seconds < 60:
        return 'less than a minute'
    minutes = round(seconds / 60)
    if minutes < 60:
        return f'about {minutes} min'
    hours, rest = divmod(minutes, 60)
    return f'about {hours} h {rest} min' if rest else f'about {hours} h'


def given_context(user, **overrides: Any) -> dict[str, Any]:
    """The grantor's section: their live grants with the latest switch log of each."""
    grants = list(service.given_by(user))
    logs = service.recent_sessions(grants)
    rows = []
    for grant in grants:
        rows.append(
            {
                'grant': grant,
                'apps_text': ', '.join(service.app_names(grant.apps)),
                'delegate_name': (
                    (grant.delegate.name.strip() or grant.delegate.email) if grant.delegate else ''
                ),
                'log': [
                    {
                        'started_at': entry.started_at,
                        'apps_text': ', '.join(service.app_names(entry.apps)),
                        'duration': _duration_text(entry.duration_seconds),
                        'ongoing': entry.ended_at is None,
                        'from_app': entry.channel == DelegationSession.Channel.API,
                    }
                    for entry in logs[grant.pk]
                ],
            }
        )
    context: dict[str, Any] = {
        'delegation_rows': rows,
        'delegation_can_invite': service.can_take_part(user),
        'delegation_limit': service.LIVE_LIMIT,
        'delegation_choices_all': service.product_choices(),
        'delegation_choices_all_labels': [label for label, _name in service.product_choices()],
        'delegation_form': DelegationInviteForm(),
    }
    context.update(overrides)
    return context


def received_context(request: AuthenticatedHttpRequest, **overrides: Any) -> dict[str, Any]:
    """The invitee's and delegate's section: invitations waiting and grants to act under."""
    user = request.user
    accepted = list(service.accepted_for(user))
    # The menu's hint, from the list just read: no second query.
    service.remember_grants(request.session, user, known=bool(accepted))
    context: dict[str, Any] = {
        'received_can_take_part': service.can_take_part(user),
        'received_pending': [
            {
                'grant': grant,
                'who': grant.grantor.name.strip() or grant.grantor.email,
                'apps_text': ', '.join(service.app_names(grant.apps)),
            }
            for grant in service.pending_for(user)
        ],
        'received_accepted': [
            {
                'grant': grant,
                'who': grant.grantor.name.strip() or grant.grantor.email,
                'apps_text': ', '.join(service.app_names(grant.apps)),
            }
            for grant in accepted
        ],
    }
    context.update(overrides)
    return context


def page_extras(request: AuthenticatedHttpRequest) -> dict[str, Any]:
    """What `account_page_context` adds for the two sections."""
    return {**given_context(request.user), **received_context(request)}


def _respond(
    request: AuthenticatedHttpRequest,
    section: str,
    *,
    notice: str = '',
    errors: ErrorLines | None = None,
    status: int = 200,
    extra: dict[str, Any] | None = None,
) -> HttpResponse:
    """The section again for htmx (with `notice`, or the refusal `errors`, in its slot); without
    htmx a flash message and the account page (a redirect, or the whole page for a refusal)."""
    extra = extra or {}
    if is_htmx(request):
        # Only the section being answered is built (each is a few queries).
        build = (
            (lambda: given_context(request.user))
            if section == GIVEN_SECTION
            else (lambda: received_context(request))
        )
        context = {**build(), **extra, 'notice': notice, 'messages_list': errors or []}
        return render(request, section, context, status=status)
    if section == RECEIVED_SECTION:
        # The menu's "Act as" hint follows an accepted, declined or left grant.
        service.remember_grants(request.session, request.user)
    if errors:
        for line in errors:
            messages.error(request, line)
        return redirect(reverse('accounts:account') + _anchor(section))
    if notice:
        messages.success(request, notice)
    return redirect(reverse('accounts:account') + _anchor(section))


def _anchor(section: str) -> str:
    return '#delegation' if section == GIVEN_SECTION else '#acting'


def _limited(request: AuthenticatedHttpRequest, exc: ratelimit.RateLimitExceeded) -> HttpResponse:
    result = ratelimit.RateLimitResult(allowed=False, remaining=0, retry_after=exc.retry_after)
    return ratelimit.web_response(request, result, exc.message, retarget=GIVEN_MSG)


def _owned(request: AuthenticatedHttpRequest, grant_id: UUID) -> AccountDelegation:
    """One of the signed-in user's own live grants, as grantor (another's is a 404)."""
    return get_object_or_404(
        AccountDelegation.objects.select_related('grantor', 'delegate'),
        pk=grant_id,
        grantor=request.user,
        revoked_at__isnull=True,
    )


@login_required
@require_POST
def delegation_invite(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Invite an address to use some of the user's apps (`service.invite`): the same answer
    whether or not the address has an account. `DELEGATION_INVITE_USER` is spent per email queued,
    after every other refusal."""
    form = DelegationInviteForm(request.POST)
    if not form.is_valid():
        return _respond(
            request,
            GIVEN_SECTION,
            errors=form_lines(form),
            status=422,
            extra={'delegation_form': form},
        )
    try:
        service.invite(
            request.user,
            form.cleaned_data['email'],
            form.cleaned_data['apps'],
            charge=partial(service.charge_invite_emails, request.user),
        )
    except ratelimit.RateLimitExceeded as exc:
        return _limited(request, exc)
    except ValidationError as exc:
        return _respond(
            request,
            GIVEN_SECTION,
            errors=validation_lines(exc, LABELS),
            status=422,
            extra={'delegation_form': form},
        )
    return _respond(
        request,
        GIVEN_SECTION,
        notice=(
            "Invitation sent. They'll need to sign in, or create an account with that address, "
            'and accept it.'
        ),
    )


@login_required
@require_POST
def delegation_edit(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Change which apps a grant allows (at least one)."""
    grant = _owned(request, grant_id)
    form = DelegationAppsForm(request.POST)
    try:
        if not form.is_valid():
            raise ValidationError({'apps': [str(e) for e in form.errors.get('apps', [])]})
        service.edit_apps(grant, form.cleaned_data['apps'])
    except ValidationError as exc:
        return _respond(request, GIVEN_SECTION, errors=validation_lines(exc, LABELS), status=422)
    return _respond(request, GIVEN_SECTION, notice='The apps were updated.')


@login_required
@require_POST
def delegation_resend(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Email a pending invitation again (10 minute cooldown, one hit of the invite budget)."""
    grant = _owned(request, grant_id)
    try:
        service.resend(grant, charge=partial(service.charge_invite_emails, request.user))
    except ratelimit.RateLimitExceeded as exc:
        return _limited(request, exc)
    except ValidationError as exc:
        return _respond(request, GIVEN_SECTION, errors=validation_lines(exc), status=422)
    return _respond(request, GIVEN_SECTION, notice='The invitation was emailed again.')


@login_required
@require_POST
def delegation_revoke(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Take a grant back (or cancel an invitation). Final, idempotent, never rate limited."""
    grant = _owned(request, grant_id)
    service.revoke(grant)
    return _respond(request, GIVEN_SECTION, notice='Access removed.')


def _received(
    request: AuthenticatedHttpRequest, grant_id: UUID, *, pending: bool
) -> AccountDelegation:
    """A grant `request.user` is invited to (`pending`) or accepted, found by who they are: an
    address that isn't theirs, or an account that isn't the delegate, is a 404."""
    user = request.user
    if pending:
        grant = service.pending_for(user).filter(pk=grant_id).first()
    else:
        grant = (
            AccountDelegation.objects.select_related('grantor')
            .filter(pk=grant_id, delegate=user, accepted_at__isnull=False, revoked_at__isnull=True)
            .first()
        )
    if grant is None:
        raise Http404
    return grant


@login_required
@require_POST
def delegation_accept(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Accept an invitation addressed to the user's confirmed address."""
    grant = _received(request, grant_id, pending=True)
    try:
        service.accept(grant, request.user)
    except ValidationError as exc:
        return _respond(request, RECEIVED_SECTION, errors=validation_lines(exc), status=422)
    who = grant.grantor.name.strip() or grant.grantor.email
    return _respond(request, RECEIVED_SECTION, notice=f"You can now use {who}'s apps.")


@login_required
@require_POST
def delegation_decline(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Decline an invitation: it ends (the grantor can invite again)."""
    grant = _received(request, grant_id, pending=True)
    service.revoke(grant)
    return _respond(request, RECEIVED_SECTION, notice='Invitation declined.')


@login_required
@require_POST
def delegation_leave(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Give up access the user was granted: it ends (the grantor can invite again)."""
    grant = _received(request, grant_id, pending=False)
    service.revoke(grant)
    return _respond(request, RECEIVED_SECTION, notice='You no longer have access.')


@login_required
@require_POST
def acting_start(request: AuthenticatedHttpRequest, grant_id: UUID) -> HttpResponse:
    """Start acting under one of the **real** user's accepted grants (a switch in progress is
    replaced, never nested), and go to the home page. Another's grant is a 404; one whose parties
    can no longer take part is refused with a message."""
    real = request.real_user
    grant = (
        AccountDelegation.objects.select_related('grantor')
        .filter(pk=grant_id, delegate=real, accepted_at__isnull=False, revoked_at__isnull=True)
        .first()
    )
    if grant is None:
        raise Http404
    if service.resolve(real, str(grant.pk)) is None:
        service.end_switch(request.session)
        messages.error(request, "You can't use those apps right now.")
        return hx_redirect(request, reverse('core:home'))
    limited = ratelimit.hit_user(real, 'DELEGATION_SWITCH_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited)
    service.start_acting(request.session, real, grant)
    return hx_redirect(request, reverse('core:home'))


@login_required
@require_POST
def acting_stop(request: AuthenticatedHttpRequest) -> HttpResponse:
    """Stop acting and go back to the user's own home page."""
    service.end_switch(request.session)
    return hx_redirect(request, reverse('core:home'))
