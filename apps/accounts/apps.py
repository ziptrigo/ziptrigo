import logging
from datetime import timedelta

from django.apps import AppConfig

logger = logging.getLogger(__name__)


class AccountsConfig(AppConfig):
    name = 'apps.accounts'
    label = 'accounts'

    def ready(self):
        # Registers the system checks (`@register()` runs at import).
        from django.contrib.auth import get_user_model
        from django.contrib.auth.signals import user_logged_in
        from django.db.models.signals import post_save

        from . import account_export, checks  # noqa: F401

        user_logged_in.connect(
            _remember_grants_on_login,
            dispatch_uid='accounts.remember_grants_on_login',
            weak=False,
        )
        post_save.connect(
            _announce_new_account,
            sender=get_user_model(),
            dispatch_uid='accounts.announce_new_account',
            weak=False,
        )
        # "Download your data" (issue #416): the profile, and how a correct emailed code confirms
        # an address (`core` can't import this app).
        account_export.register()
        self._register_jobs()

    def _register_jobs(self):
        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        register_job(
            JobSpec(
                name='accounts.purge_refresh_tokens',
                func=jobs.purge_refresh_tokens,
                description=(
                    'Deletes the records of API refresh tokens that have expired. An '
                    'expired token is refused anyway, so nobody is signed out by '
                    'this.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='accounts.purge_delegation_sessions',
                func=jobs.purge_delegation_sessions,
                description=(
                    'Deletes the log of the times someone acted as another account (the '
                    '"Recent use" lines on the account page) once it is more than a year old.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )


def _remember_grants_on_login(sender, request=None, user=None, **kwargs):
    """`user_logged_in` receiver: note in the new session whether the account has grants to act
    under (issue #422), so the account menu can offer "Act as" without a query on every page. Never
    raises: signing in must not fail over it."""
    if request is None or user is None or not hasattr(request, 'session'):
        return
    from .services import delegation

    try:
        delegation.remember_grants(request.session, user)
    except Exception:
        logger.exception("Could not look up the account's delegations at sign-in")


def _announce_new_account(sender, instance, created, raw=False, **kwargs):
    """A new `User` row: remember its address when it is already confirmed (an account created
    through "Sign in with Google/Microsoft" never gets an `email_confirmed` signal), then send
    `signals.account_created`. See `services.known_emails` and `signals.account_created`."""
    if not created or raw:
        return
    from .services import known_emails
    from .signals import account_created

    if instance.email_confirmed:
        known_emails.remember_quietly(instance)
    for _, result in account_created.send_robust(sender=sender, user=instance):
        if isinstance(result, Exception):
            logger.error(
                'account_created receiver failed for user %s', instance.pk, exc_info=result
            )
