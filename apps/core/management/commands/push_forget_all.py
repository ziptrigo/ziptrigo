"""Delete every Web Push subscription and tell the affected users to turn notifications on again.

    ./manage.py push_forget_all --dry-run     # counts only
    ./manage.py push_forget_all               # asks first
    ./manage.py push_forget_all --yes

Issue #430: a push subscription belongs to the browser's origin, so every subscription made on
`app.ziptrigo.com` is dead once the site is `ziptrigo.com` (the old service worker can't answer a
notification's buttons and goes away with the old host). Run it once per environment right after
the move. Each active user who had a subscription gets one in-app notification
(`core_push_moved`); the deletes are one transaction.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django.urls import reverse

from apps.core.models import PushSubscription
from apps.core.services import notifications, push

NOTICE_KEY = 'core_push_moved'
NOTICE_TITLE = 'Turn notifications on again'
NOTICE_BODY = (
    'ZipTrigo moved to ziptrigo.com. Turn notifications on again on each device; if you added '
    'ZipTrigo to your Home Screen, add it again from ziptrigo.com.'
)


class Command(BaseCommand):
    """Forget all push subscriptions and notify the users who had one."""

    help = 'Deletes every push subscription and asks each affected user to turn notifications on again.'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            '--dry-run', action='store_true', help='Report the counts and change nothing.'
        )
        parser.add_argument('--yes', action='store_true', help='Do not ask for confirmation.')

    def handle(self, *args: object, **options: object) -> None:
        subscriptions = PushSubscription.objects.select_related('user').order_by('pk')
        users: dict[Any, Any] = {}
        count = 0
        for subscription in subscriptions.iterator(chunk_size=500):
            count += 1
            users.setdefault(subscription.user_id, subscription.user)
        active = [user for user in users.values() if push.is_deliverable(user)]
        summary = (
            f'{count} subscription(s) of {len(users)} user(s); {len(active)} active user(s) '
            'would be notified.'
        )
        if options['dry_run']:
            self.stdout.write(f'Dry run: {summary} Nothing changed.')
            return
        if not count:
            self.stdout.write('There are no push subscriptions.')
            return
        if not options['yes']:
            self.stdout.write(summary)
            try:
                answer = input('Delete them all and notify those users? [y/N] ')
            except EOFError:
                raise CommandError('Not interactive: pass --yes to confirm.') from None
            if answer.strip().lower() not in ('y', 'yes'):
                self.stdout.write('Nothing changed.')
                return
        url = f'{reverse("accounts:account")}#push-settings'
        with transaction.atomic():
            deleted, _ = PushSubscription.objects.all().delete()
            for user in active:
                notifications.delete_for_key(user, NOTICE_KEY, source='core')
                notifications.notify(
                    user,
                    source='core',
                    title=NOTICE_TITLE,
                    body=NOTICE_BODY,
                    url=url,
                    key=NOTICE_KEY,
                )
        self.stdout.write(
            self.style.SUCCESS(
                f'Deleted {deleted} subscription(s); notified {len(active)} user(s).'
            )
        )
