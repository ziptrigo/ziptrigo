from datetime import timedelta

from django.apps import AppConfig


class FileTransferConfig(AppConfig):
    name = 'apps.file_transfer'
    label = 'file_transfer'
    verbose_name = 'File transfer'

    def ready(self):
        from apps.core.products import ProductApp, register

        from . import account_export
        from .services.costs import cost_section

        register(
            ProductApp(
                label=self.label,
                name='File Transfer',
                description='Send large files to anyone with a link that expires.',
                url_name='file_transfer:dashboard',
                icon='fas fa-paper-plane',
                costs=cost_section,
                api_prefix='/api/ft',
            )
        )

        self._register_jobs()
        self._connect_signals()
        self._register_account_export_storage()
        # "Download your data" (issue #416): metadata only, no files.
        account_export.register()

    def _register_account_export_storage(self):
        """The zips of "Download your data" (issue #416) live in this app's bucket, under
        `transfers/account-exports/<user>/<export>/` (`apps.core.services.account_export.storage`):
        the feature is off where the bucket is not set up."""
        from apps.core.services.account_export import storage as export_storage

        from .services import storage

        def factory():
            return storage.get_storage() if storage.is_configured() else None

        export_storage.set_storage(factory, prefix='transfers/account-exports')

    def _register_jobs(self):
        from apps.core.scheduler import JobSpec
        from apps.core.scheduler import register as register_job

        from . import jobs

        # `meter_transfers`'s spec default is a fixed daily time (03:00 UTC); the scheduler only
        # supports intervals, so it runs every 24h from whenever it first runs instead (documented
        # in CLAUDE.md). The other three intervals match the spec directly.
        register_job(
            JobSpec(
                name='file_transfer.meter_transfers',
                func=jobs.meter_transfers,
                description=(
                    'Charges one day of storage for each active transfer, suspends '
                    "transfers whose owner can't pay, re-enables suspended ones "
                    'whose owner has topped up, and deletes the files of transfers '
                    'past their suspension grace period.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.expire_transfers',
                func=jobs.expire_transfers,
                description=(
                    'Ends transfers that have expired or reached their download limit '
                    'and deletes their files, sends the "expires tomorrow" reminders, '
                    'and finishes file deletions that were deferred.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.cleanup_drafts',
                func=jobs.cleanup_drafts,
                description=(
                    'Deletes draft and unconfirmed transfers that have been idle for '
                    '24 hours, aborting their unfinished uploads, and deletes unfinished '
                    'uploads to file requests that are over a day old.'
                ),
                interval=timedelta(hours=1),
                lease=timedelta(minutes=30),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.purge_download_ips',
                func=jobs.purge_download_ips,
                description=(
                    'Removes the IP address from download log entries, and from the files uploaded to file requests, older than 90 days.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.purge_previews',
                func=jobs.purge_previews,
                description=(
                    'Deletes the downsized preview pages of images and PDFs that nobody has '
                    'previewed for 14 days; they are built again the next time someone '
                    'clicks Preview.'
                ),
                interval=timedelta(hours=24),
                lease=timedelta(hours=1),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.resume_album_photos',
                func=jobs.resume_album_photos,
                description=(
                    'Makes the thumbnails and low-res copies of photo albums that were left '
                    'behind: queues photos whose task was lost, got stuck or failed, and gives up '
                    'on a photo after 4 attempts.'
                ),
                interval=timedelta(minutes=5),
                lease=timedelta(minutes=10),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.purge_album_zips',
                func=jobs.purge_album_zips,
                description=(
                    "Removes the zips of a photo album's photos that nobody has used for 24 "
                    'hours; they are made again when someone asks for the same photos.'
                ),
                interval=timedelta(hours=1),
                lease=timedelta(minutes=30),
            )
        )
        register_job(
            JobSpec(
                name='file_transfer.send_request_notices',
                func=jobs.send_request_notices,
                description=(
                    'Tells the owner of a file request that new files arrived, once the last '
                    'upload of a batch is 15 minutes old (one notice per batch, in the app only).'
                ),
                interval=timedelta(minutes=1),
                lease=timedelta(minutes=5),
            )
        )

    def _connect_signals(self):
        import logging

        from django.contrib.auth.signals import user_logged_in
        from django.dispatch import receiver

        from apps.billing.signals import credits_added

        from .services.claim import claim_transfers_for_user
        from .services.metering import reenable_suspended_transfers_for_user

        logger = logging.getLogger(__name__)

        # `weak=False`: `Signal.connect()` defaults to a *weak* reference, and this receiver is a
        # local closure with nothing else keeping it alive once `_connect_signals` returns -- so
        # with the default, CPython's refcounting collects it immediately after `ready()`
        # finishes, silently turning it into a dead entry in `credits_added.receivers` that never
        # fires again. `dispatch_uid` alone doesn't prevent that; it only dedupes repeat
        # `connect()` calls. The daily `meter_transfers` job's fallback re-enable check meant this
        # was masked rather than fatal (topped-up transfers still got re-enabled, just up to a day
        # later instead of immediately), but the whole point of this signal is the fast path.
        @receiver(credits_added, dispatch_uid='file_transfer.reenable_on_credits_added', weak=False)
        def _reenable_on_credits_added(sender, user, amount, **kwargs):
            reenable_suspended_transfers_for_user(user)

        # Same `weak=False` reasoning as above. Claim-on-login (spec section 6): a confirmed
        # anonymous transfer with no owner becomes this user's the moment they log in with a
        # matching, confirmed email. Only the session login page (`apps.accounts.views.login`)
        # ever fires `user_logged_in` -- signup never starts a session (see CLAUDE.md's Auth
        # section) -- so this is the one place claiming can happen; an account
        # created with a matching but not-yet-confirmed email claims on whatever its first login
        # is *after* that email gets confirmed. Never let a bug here break someone's login.
        @receiver(user_logged_in, dispatch_uid='file_transfer.claim_on_login', weak=False)
        def _claim_on_login(sender, request, user, **kwargs):
            try:
                claim_transfers_for_user(user)
            except Exception:
                logger.exception('claim_transfers_for_user failed for user %s', user.pk)
