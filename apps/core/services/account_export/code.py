"""The emailed code that starts an account export (issue #416), built on the shared
`core.services.email_verification`, like the sign-in code (`apps.accounts.services.login_otp`).

The export holds everything about an account, so every account (a password, Google or Microsoft
sign-in alike) proves it controls the address once the options are chosen: a code is emailed to the
account's address, **one code starts exactly one export**, it is valid for ten minutes and nothing
is remembered in the session. The purpose is `core.account_export:<user id>`, so a code minted
for any other flow (an email confirmation, a sign-in) can never start an export and the reverse,
and one user's code is never looked up for another account.

- **The address.** Always the account's own email (`user.email`), never one typed in. The code is
  sent inline (the request is the user's own, signed in: there is nothing to enumerate), through
  `email_verification.start`: the shared resend cooldown (60 s), the daily cap per address
  (`EMAIL_VERIFICATION_START_EMAIL`, in its own group so it can't starve the others') and a failed
  send are told to the user as messages (`CodeError`).
- **Entering it.** `check_code` verifies against the newest row (`confirm_latest_by_code`):
  strictly single use, a wrong code costs one of `CoreSettings.email_verification_max_attempts`
  and burns the row after them. The views charge `ACCOUNT_EXPORT_VERIFY_USER` for every attempt.
- **It confirms an unconfirmed address**, as a password reset does: the code went to that address.
  `core` can't import `accounts`, so the confirmation is the hook accounts registers
  (`apps.core.account_export.set_email_confirmer`, which calls the function the emailed
  confirmation link uses), so the ready email can go there. **An unconfirmed account can have a
  session** (a web session survives an email change made through `PUT /api/account`, and an
  account linked to Google or Microsoft signs in by its identity whatever `email_confirmed`
  says), so the code is the proof: it is sent to `user.email` (never to an address typed into the
  dialog) and entering it shows the person controls that address, exactly what the confirmation
  link does. Someone using a session but not the mailbox gets nothing.
- **Pending codes die with a security change** the same way the sign-in codes do
  (`invalidate_pending`).
"""

import logging
import re
from datetime import timedelta
from typing import Any

from django.template.loader import render_to_string

from apps.core import account_export as registry
from apps.core.services.email_verification import (
    EmailVerificationContext,
    EmailVerificationError,
    EmailVerificationRateLimited,
    EmailVerificationSendFailed,
    ResendTooSoon,
    confirm_latest_by_code,
    invalidate,
    start,
)

from .errors import CodeCooldownError, CodeError

logger = logging.getLogger(__name__)

PURPOSE_PREFIX = 'core.account_export'

#: How long a code works, minutes.
CODE_VALIDITY = timedelta(minutes=10)

#: What the views say for every way a typed code can fail (wrong, expired, burned, replaced, used,
#: none asked for), so it says nothing about which.
INVALID_CODE_MESSAGE = (
    'That code is not valid or has expired. Check it and try again, or ask for a new code.'
)

#: Longest code the form accepts: `CoreSettings.email_verification_code_length` is at most 10.
CODE_MAX_LENGTH = 12

_CODE_SEPARATORS = re.compile(r'[\s-]+')


def purpose_for(user: Any) -> str:
    return f'{PURPOSE_PREFIX}:{user.pk}'


def clean_code(raw: str) -> str:
    """The code as typed, without the spaces and hyphens people add when copying `123 456`."""
    return _CODE_SEPARATORS.sub('', raw or '')


def render_code_email(user: Any, code: str, validity_minutes: int) -> tuple[str, str, str]:
    """Subject, text and HTML bodies. The subject is fixed and has no code in it (it shows on lock
    screens); the HTML is autoescaped, `user.name` being free text."""
    context = {
        'greeting_name': user.name or user.email,
        'code': code,
        'expiry_text': f'{validity_minutes} minute{"" if validity_minutes == 1 else "s"}',
    }
    return (
        'Your ZipTrigo data export code',
        render_to_string('core/emails/account_export_code.txt', context),
        render_to_string('core/emails/account_export_code.html', context),
    )


def send_code(user: Any) -> None:
    """Email a new code to the user's address. Raises `CodeCooldownError` (one was sent a moment
    ago) or `CodeError` (the daily cap, or no backend could deliver it)."""

    def build_email(context: EmailVerificationContext) -> tuple[str, str, str]:
        return render_code_email(user, context.code, context.validity_minutes)

    try:
        start(
            user.email,
            purpose_for(user),
            build_email=build_email,
            validity=CODE_VALIDITY,
            rate_limit_group=PURPOSE_PREFIX,
        )
    except ResendTooSoon as exc:
        raise CodeCooldownError(exc.retry_after_seconds) from None
    except EmailVerificationRateLimited:
        raise CodeError(
            'Too many codes were sent to your address today. Try again tomorrow.'
        ) from None
    except EmailVerificationSendFailed:
        logger.warning('The data export code could not be delivered to user %s', user.pk)
        raise CodeError("We couldn't send the email. Try again in a moment.") from None


def check_code(user: Any, code: str) -> bool:
    """Whether `code` is the user's newest, unused, unexpired export code. A correct code is
    consumed, and **confirms the account's email** if it was not. A wrong one costs an attempt."""
    try:
        verified = confirm_latest_by_code(user.email, clean_code(code), purpose_for(user))
    except EmailVerificationError:
        return False
    if verified.lower() != user.email.lower():  # pragma: no cover - the row is keyed by the address
        return False
    registry.confirm_email(user)
    return True


def invalidate_pending(user: Any, email: str | None = None) -> int:
    """Retire every pending code for the user (and `email`, an address being left): called when a
    password changes, is reset or the address changes, so a code emailed before the owner secured
    the account can't start an export after it."""
    return invalidate(email or user.email, purpose_for(user))
