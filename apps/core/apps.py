import os

from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = 'apps.core'
    label = 'core'

    def ready(self):
        # Only run in the reloader process, not the main watcher
        if os.environ.get('RUN_MAIN') == 'true':
            # Imports and register checks
            from . import checks  # noqa: F401

            environment = os.getenv('ENVIRONMENT')
            if environment:
                print(f'Environment: {environment}')

        # Web Push (issue #239): its system check, and signing out forgets this device's
        # subscription. Registered in every process, unlike `checks` above.
        from django.contrib.auth.signals import user_logged_out

        from . import host_checks, image_shrink_checks, push_checks  # noqa: F401

        user_logged_out.connect(
            _forget_push_subscription, weak=False, dispatch_uid='core.push.logout'
        )

        # What `core` adds to the account-wide data export (issue #416).
        from . import account_export, account_export_exporter

        account_export.register(account_export_exporter.EXPORTER)

        # Deleting a user deletes their `AccountExport` rows by cascade, so the daily purge could
        # never find their zips again: they are deleted by a queued task, once the deletion has
        # committed. The sender is the lazy `AUTH_USER_MODEL` string (`core` can't import
        # `accounts`), and `weak=False` as for the other products' receivers.
        from django.conf import settings
        from django.db.models.signals import pre_delete

        pre_delete.connect(
            _delete_account_export_zips,
            sender=settings.AUTH_USER_MODEL,
            weak=False,
            dispatch_uid='core.account_export.delete_zips_on_user_delete',
        )

        self._register_jobs()

    def _register_jobs(self):
        from datetime import timedelta

        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        register_job(
            JobSpec(
                name='core.purge_old_email_verifications',
                func=jobs.purge_old_email_verifications,
                description='Deletes email verification codes and links older than 30 days.',
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='core.purge_expired_rate_limit_counters',
                func=jobs.purge_expired_rate_limit_counters,
                description=(
                    'Deletes rate-limit counters whose time window has ended (only '
                    'needed when the counters are stored in the database, not Redis).'
                ),
                interval=timedelta(hours=1),
                lease=timedelta(minutes=30),
            )
        )
        register_job(
            JobSpec(
                name='core.purge_old_task_results',
                func=jobs.purge_old_task_results,
                description=(
                    'Deletes the results of finished background tasks older than 14 '
                    'days. Tasks that are waiting or running are never touched.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='core.purge_old_notifications',
                func=jobs.purge_old_notifications,
                description=(
                    'Deletes in-app notifications (the header bell) older than 90 '
                    'days, read or not.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='core.purge_account_exports',
                func=jobs.purge_account_exports,
                description=(
                    'Marks the "Download your data" exports that are past their retention '
                    'expired and deletes their zip files, and finishes deleting the files of '
                    'exports that ended earlier.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='core.retry_account_exports',
                func=jobs.retry_account_exports,
                description=(
                    'Resumes the "Download your data" builds nobody is working on (a worker '
                    'that died, a part whose retry is due), and fails and refunds one whose '
                    'attempts are spent or whose storage is gone.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )
        register_job(
            JobSpec(
                name='core.clear_expired_sessions',
                func=jobs.clear_expired_sessions,
                description=(
                    "Deletes expired login sessions from the database (what Django's "
                    'clearsessions command does).'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )


def _delete_account_export_zips(sender, instance, **kwargs):
    """`pre_delete(User)` receiver: queue the deletion of the user's data export zips on commit
    (`services.account_export.lifecycle.delete_user_exports`, retried with a backoff). Never
    raises: deleting a user must not fail over it."""
    import logging

    from .services.account_export import lifecycle
    from .services.queue import enqueue_after_commit

    try:
        enqueue_after_commit(lifecycle.delete_user_exports, str(instance.pk))
    except Exception:
        logging.getLogger(__name__).exception(
            'Could not queue deletion of the data export zips of user %s', instance.pk
        )


def _forget_push_subscription(sender, request=None, user=None, **kwargs):
    """`user_logged_out` receiver: delete the push subscription this session saved, so a shared
    device stops getting the signed-out user's notifications. Never raises: a sign-out must not
    fail over it."""
    import logging

    from .services import push

    try:
        push.forget_session_subscription(getattr(request, 'session', None), user)
    except Exception:
        logging.getLogger(__name__).exception('Could not delete the push subscription on sign-out')
