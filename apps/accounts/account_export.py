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

**Delegations** (issue #422): the apps you let others use (`delegations_given`: the address you
invited, who accepted, the apps, the dates, revoked ones too) and the apps others let you use
(`delegations_received`), and the log of the times someone acted as you (`delegation_log`, what
the account page shows you). Never an id of the other account: their name and address only where the
page shows them.
"""

from collections.abc import Iterator

from django.db.models import Q

from apps.core import account_export as registry
from apps.core import account_export_schema as s

from .models import AccountDelegation, DelegationSession, User
from .services import delegation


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


def _display(user: User | None) -> str | None:
    return (user.name.strip() or user.email) if user is not None else None


def _delegations_given(context: registry.ExportContext) -> Iterator[registry.Record]:
    grants = AccountDelegation.objects.filter(grantor_id=context.user.pk).select_related('delegate')
    for grant in grants.order_by('created_at', 'pk').iterator(chunk_size=200):
        yield {
            'id': str(grant.pk),
            'invited_email': grant.invited_email,
            'delegate': _display(grant.delegate),
            'apps': list(grant.apps),
            'state': grant.state,
            'created_at': _iso(grant.created_at),
            'accepted_at': _iso(grant.accepted_at),
            'revoked_at': _iso(grant.revoked_at),
        }


def _delegations_received(context: registry.ExportContext) -> Iterator[registry.Record]:
    # What the account page shows: the grants this account is the delegate of (any state), and the
    # invitations waiting for its confirmed address from a grantor who can still take part
    # (`pending_for`). An address that merely matches while unconfirmed is not this person's yet.
    waiting = delegation.pending_for(context.user).order_by().values('pk')
    grants = AccountDelegation.objects.filter(
        Q(delegate_id=context.user.pk) | Q(pk__in=waiting)
    ).select_related('grantor')
    for grant in grants.order_by('created_at', 'pk').iterator(chunk_size=200):
        yield {
            'id': str(grant.pk),
            'from': _display(grant.grantor),
            'apps': list(grant.apps),
            'state': grant.state,
            'created_at': _iso(grant.created_at),
            'accepted_at': _iso(grant.accepted_at),
            'revoked_at': _iso(grant.revoked_at),
        }


def _delegation_log(context: registry.ExportContext) -> Iterator[registry.Record]:
    rows = DelegationSession.objects.filter(delegation__grantor_id=context.user.pk)
    rows = rows.select_related('delegation', 'delegation__delegate')
    for row in rows.order_by('started_at', 'pk').iterator(chunk_size=500):
        yield {
            'delegation_id': str(row.delegation_id),
            'who': _display(row.delegation.delegate),
            'apps': list(row.apps),
            'started_at': _iso(row.started_at),
            'last_seen_at': _iso(row.last_seen_at),
            'ended_at': _iso(row.ended_at),
            'channel': row.channel,
        }


_GRANT_STATE = s.string(enum=['pending', 'accepted', 'revoked'])

DELEGATIONS_GIVEN_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'invited_email': s.string(description='The address you invited.'),
        'delegate': s.string(
            nullable=True, description='Who accepted (their name, else their address).'
        ),
        'apps': s.array(s.string(), description='App labels they may use.'),
        'state': _GRANT_STATE,
        'created_at': s.datetime(),
        'accepted_at': s.datetime(nullable=True),
        'revoked_at': s.datetime(nullable=True),
    }
)

DELEGATIONS_RECEIVED_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'from': s.string(description='Who let you use their apps (their name, else address).'),
        'apps': s.array(s.string(), description='App labels you may use.'),
        'state': _GRANT_STATE,
        'created_at': s.datetime(),
        'accepted_at': s.datetime(nullable=True),
        'revoked_at': s.datetime(nullable=True),
    }
)

DELEGATION_LOG_SCHEMA = s.obj(
    {
        'delegation_id': s.uuid(),
        'who': s.string(nullable=True, description='Who acted as you.'),
        'apps': s.array(s.string(), description='The apps the grant allowed then.'),
        'started_at': s.datetime(),
        'last_seen_at': s.datetime(),
        'ended_at': s.datetime(nullable=True, description='Empty when they never stopped.'),
        'channel': s.string(
            enum=['web', 'api'], description='Where they acted: the website, or an app (the API).'
        ),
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
                registry.RecordType(
                    name='delegations_given',
                    schema=DELEGATIONS_GIVEN_SCHEMA,
                    records=_delegations_given,
                    description='The people you let use some of your apps.',
                ),
                registry.RecordType(
                    name='delegations_received',
                    schema=DELEGATIONS_RECEIVED_SCHEMA,
                    records=_delegations_received,
                    description='The people who let you use some of their apps.',
                ),
                registry.RecordType(
                    name='delegation_log',
                    schema=DELEGATION_LOG_SCHEMA,
                    records=_delegation_log,
                    description='The times someone acted as you.',
                ),
            ),
            held_back=(
                'your password hash, sign-in sessions, API tokens, the Google and Microsoft '
                'account ids, and the browsers registered for push notifications.',
            ),
        )
    )
    registry.set_email_confirmer(_confirm_email)
