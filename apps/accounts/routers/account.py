from django.contrib.auth.hashers import check_password
from ninja import Router
from ninja.errors import HttpError

from apps.core import color_schemes, ratelimit
from apps.core.services.account_export import code as export_code

from ..auth import JWTAuth
from ..models import User
from ..schemas import AccountSchema, AccountUpdateRequest, AccountUpdateResponse
from ..services import login_otp
from ..services.apps import stored_app_preferences, update_app_preferences
from ..services.display_formats import set_display_formats
from ..services.email_change import notify_previous_address
from ..services.email_confirmation import get_email_confirmation_service
from ..services.theme import THEMES, set_color_scheme, set_high_contrast, set_theme
from ..services.timezones import set_timezone

router = Router()
jwt_auth = JWTAuth()


def _appearance(user: User) -> dict:
    """The appearance settings as the API shows them (issue #424).

    A stored value that is no longer valid reads as the default, the way the web renders it (Sage
    for a stale scheme, the system theme for a stale theme), so a stale row never makes the
    response fail its own schema.
    """
    return {
        'theme': user.theme if user.theme in THEMES else User.THEME_SYSTEM,
        'color_scheme': color_schemes.get_scheme(user.color_scheme).id,
        'high_contrast': bool(user.high_contrast),
    }


@router.get('/account', response=AccountSchema, auth=jwt_auth)
def get_account(request):
    """The current user's account: id, name, email, time zone (`""` while none is set, which is
    treated as UTC), date and time format, the appearance settings (`theme`, `color_scheme` and
    `high_contrast`, the ones the web's Appearance section saves), and the apps they chose to see and
    their order (`app_order` lists them in the user's order, `hidden_apps` the ones switched off)."""
    user: User = request.auth
    app_order, hidden_apps = stored_app_preferences(user)
    return AccountSchema(
        id=str(user.id),
        name=user.name,
        email=user.email,
        timezone=user.timezone,
        date_format=user.date_format,  # ty: ignore[invalid-argument-type]
        time_format=user.time_format,  # ty: ignore[invalid-argument-type]
        **_appearance(user),
        app_order=app_order,
        hidden_apps=hidden_apps,
    )


@router.put('/account', response=AccountUpdateResponse, auth=jwt_auth)
def update_account(request, payload: AccountUpdateRequest):
    """Update current user's account information (name, email, time zone, date and time format,
    theme, color scheme, high contrast and/or the apps they see and their order).

    Requires JWT authentication; changing the email also requires `current_password`.
    """
    # `request` is left unannotated (as elsewhere in this package, e.g. `routers/auth.py`)
    # rather than typed `HttpRequest`, which doesn't declare `.auth` -- `JWTAuth` (see `jwt_auth`
    # above) sets it to the authenticated `User` at runtime.
    user: User = request.auth

    # The columns this request writes. Never `timezone`: only `set_timezone` writes that, so a
    # change made since `user` was loaded (browser detection, another tab) isn't reverted by a
    # save of the whole row.
    update_fields = ['updated_at']

    # Update name if provided
    if payload.name is not None:
        user.name = payload.name
        update_fields.append('name')

    # Update email if provided and different. The new address must be confirmed again, so a user
    # can't claim an address they don't own.
    email_changed = bool(payload.email and payload.email != user.email)
    previous_email = user.email
    previous_email_confirmed = user.email_confirmed
    if email_changed:
        # Charged before the uniqueness check below, which says whether an address has an account
        # (issue #125): a logged-in caller can ask it only so many times. Kept as a 400 rather
        # than made indistinguishable -- see CLAUDE.md's Auth section for why that was accepted.
        # A 429 refuses the whole request on purpose: a name sent along with the email is not
        # saved either (nothing has been written yet), rather than half-applying an update.
        ratelimit.enforce(ratelimit.hit_user(user, 'ACCOUNT_EMAIL_CHANGE_USER'))
        # Moving the account to another address is the first step of taking it over (change the
        # address, then forgot-password), so a bearer token alone is not enough: the caller must
        # prove they know the password. A wrong guess has already been charged to the rule above.
        # An account without a usable password (Google-only) has nothing to prove with, and no
        # way to have obtained a token either, so it is refused rather than let through.
        if not user.has_usable_password():
            raise HttpError(
                400,
                'Set a password before changing your email address '
                "(use 'Forgot password' to create one).",
            )
        if not payload.current_password:
            raise HttpError(400, 'Your current password is required to change your email address.')
        # Not `user.check_password`: its rehash-on-success setter would re-save the password hash
        # after a hasher upgrade, which changes the `pwd` claim and so revokes the caller's own
        # tokens and sessions right after an email change.
        if not check_password(payload.current_password, user.password):
            raise HttpError(400, 'Your current password is incorrect.')
        # Check if email already exists, ignoring case (see `signup.create_account`).
        if User.objects.filter(email__iexact=payload.email).exclude(id=user.id).exists():
            raise HttpError(400, 'Email already in use')
        user.email = payload.email
        user.email_confirmed = False
        user.email_confirmed_at = None
        update_fields += ['email', 'email_confirmed', 'email_confirmed_at']

    user.save(update_fields=update_fields)

    # Through the service so `timezone_changed` is sent. The schema has validated the name. It is
    # not a security-relevant field, so it needs neither the password nor a rate limit.
    if payload.timezone is not None:
        set_timezone(user, payload.timezone)

    # Through the service too (issue #245): it writes only the columns that changed.
    set_display_formats(user, date_format=payload.date_format, time_format=payload.time_format)

    # The appearance settings (issue #424), through the services the account page's Appearance
    # form uses, so the two surfaces share their rules and their storage. Not security-relevant:
    # no password, no rate limit (one row write, like the web form). Each setter compares with
    # the row itself (a conditional UPDATE), so a value already stored writes nothing and the
    # copy of the user loaded at the start of the request never decides. The schema has
    # validated each value.
    if payload.theme is not None:
        set_theme(user, payload.theme)
    if payload.color_scheme is not None:
        set_color_scheme(user, payload.color_scheme)
    if payload.high_contrast is not None:
        set_high_contrast(user, payload.high_contrast)

    # The apps the user sees and their order (issue #425), through the service the account page's
    # form shares its storage rules with. Unknown labels are ignored there. Not security-relevant:
    # no password, no rate limit (one row write, like the web form).
    update_app_preferences(user, order=payload.app_order, hidden=payload.hidden_apps)

    if email_changed:
        service = get_email_confirmation_service()
        # Invalidate any still-pending confirmation for the address being left behind first
        # (issue #58 follow-up), so a link already sent to it can't later confirm whatever
        # account claims that address next.
        service.invalidate_pending_for_email(previous_email)
        # ... and any sign-in code or link emailed to it (issue #295).
        login_otp.invalidate_pending(previous_email)
        # ... and any emailed code to download the account's data (issue #416).
        export_code.invalidate_pending(user, previous_email)
        service.send_confirmation_email(user)
        # Tell the address being left behind, but only one the owner had proven: an unconfirmed
        # one may never have been theirs.
        if previous_email_confirmed:
            notify_previous_address(user, previous_email)

    app_order, hidden_apps = stored_app_preferences(user)
    return AccountUpdateResponse(
        message=(
            # Shown even if the cooldown silently skipped the send (`send_confirmation_email`
            # swallows `ResendTooSoon`) or every backend failed to deliver it
            # (`EmailVerificationSendFailed`) -- matches the old JWT-based flow, which never
            # surfaced a send failure here either (see `send_confirmation_email`'s docstring).
            'Profile updated. Check your inbox to confirm your new email address.'
            if email_changed
            else 'Profile updated successfully'
        ),
        user={
            'id': str(user.id),
            'name': user.name,
            'email': user.email,
            'timezone': user.timezone,
            'date_format': user.date_format,
            'time_format': user.time_format,
            **_appearance(user),
            'app_order': app_order,
            'hidden_apps': hidden_apps,
        },
    )
