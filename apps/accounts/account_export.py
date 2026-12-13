"""The account's part of "Download your data" (issue #416): the profile, as the account page shows
it. Registered with `apps.core.account_export` from `AccountsConfig.ready()`, with the hook that
lets a correct emailed code confirm an unconfirmed address.

**What is in it:** name, email (and whether it is confirmed, and since when), time zone, theme,
colour scheme, high contrast, date and time formats, the apps' order and which are switched off,
the terms version accepted and when, whether Google and Microsoft sign-in are linked (**a yes or
no**: never the provider's subject id), whether the account has a password (a yes or no), and when
the account was made and last signed in. **What is not:** the password hash, sessions, API
refresh tokens, push subscriptions, the remembered-address fingerprints (`KnownEmail`): see the
README the export writes. Field names are the JWT API's (`GET /api/account`) where it has the field.
"""

from collections.abc import Iterator

from apps.core import account_export as registry
from apps.core import account_export_schema as s

from .models import User


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _profile(context: registry.ExportContext) -> Iterator[registry.Record]:
    user = User.objects.get(pk=context.user.pk)
    yield {
        'id': str(user.pk),
        'name': user.name,
        'email': user.email,
        'email_confirmed': user.email_confirmed,
        'email_confirmed_at': _iso(user.email_confirmed_at),
        'timezone': user.timezone or None,
        'date_format': user.date_format,
        'time_format': user.time_format,
        'theme': user.theme,
        'color_scheme': user.color_scheme,
        'high_contrast': user.high_contrast,
        'app_order': list(user.app_order),
        'hidden_apps': list(user.hidden_apps),
        'terms_version': user.terms_version or None,
        'terms_accepted_at': _iso(user.terms_accepted_at),
        'google_linked': bool(user.google_sub),
        'microsoft_linked': bool(user.microsoft_id),
        'has_password': user.has_usable_password(),
        'created_at': _iso(user.created_at),
        'last_login_at': _iso(user.last_login),
    }


PROFILE_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'email': s.string(format='email'),
        'email_confirmed': s.boolean(),
        'email_confirmed_at': s.datetime(nullable=True),
        'timezone': s.string(nullable=True, description='An IANA name; null = not set (UTC).'),
        'date_format': s.string(enum=[value for value, _ in User.DATE_FORMAT_CHOICES]),
        'time_format': s.string(enum=[value for value, _ in User.TIME_FORMAT_CHOICES]),
        'theme': s.string(enum=[value for value, _ in User.THEME_CHOICES]),
        'color_scheme': s.string(),
        'high_contrast': s.boolean(),
        'app_order': s.array(s.string(), description='App labels, in your order.'),
        'hidden_apps': s.array(s.string(), description='The apps you switched off.'),
        'terms_version': s.string(nullable=True),
        'terms_accepted_at': s.datetime(nullable=True),
        'google_linked': s.boolean(description='Whether Google sign-in is linked. Only yes or no.'),
        'microsoft_linked': s.boolean(
            description='Whether Microsoft sign-in is linked. Only yes or no.'
        ),
        'has_password': s.boolean(
            description='Whether the account has a password to sign in with.'
        ),
        'created_at': s.datetime(nullable=True),
        'last_login_at': s.datetime(nullable=True),
    }
)


def _confirm_email(user: User) -> bool:
    from .services.email_confirmation import confirm_user

    return confirm_user(user)


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='account',
            name='Account',
            record_types=(
                registry.RecordType(
                    name='profile',
                    schema=PROFILE_SCHEMA,
                    records=_profile,
                    single=True,
                    description='Your profile and preferences.',
                ),
            ),
            held_back=(
                'your password hash, sign-in sessions, API tokens, the Google and Microsoft '
                'account ids, and the browsers registered for push notifications.',
            ),
        )
    )
    registry.set_email_confirmer(_confirm_email)
