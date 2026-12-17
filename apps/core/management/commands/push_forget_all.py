"""Delete the Web Push subscriptions made before the move and tell their users to turn them on again.

    ./manage.py push_forget_all --before 2027-01-05T14:00:00+00:00 --dry-run   # counts only
    ./manage.py push_forget_all --before 2027-01-05T14:00:00+00:00             # asks first
    ./manage.py push_forget_all --before 2027-01-05T14:00:00+00:00 --yes

Issue #430: a push subscription belongs to the browser's origin, so every subscription made on
`app.ziptrigo.com` is dead once the site is `ziptrigo.com` (the old service worker can't answer a
notification's buttons and goes away with the old host). Run it once per environment right after
the move, passing the instant of the cutover as `--before`: only subscriptions **created before it**
are deleted, so one made on the new host (a user who already turned notifications back on) is never
touched, and running it again later is harmless. `--before` is required; it is an ISO 8601 datetime
with an offset (`2027-01-05T14:00:00+00:00`) or a date (the start of that day in UTC); a datetime
without an offset is refused, since "before the move" must not depend on the server's zone.

Each active user who lost a subscription **and has none left** gets one in-app notification
(`core_push_moved`); the deletes and the notices are one transaction.
"""

import re
from datetime import UTC, date, datetime

from django.contrib.auth import get_user_model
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

_DATE_ONLY = re.compile(r'\d{4}-\d{2}-\d{2}')


def parse_before(value: str | None) -> datetime:
    """The cutoff instant `--before` names, or a `CommandError`."""
    if not value or not value.strip():
        raise CommandError(
            '--before is required: pass the instant of the cutover, e.g. '
            '--before 2027-01-05T14:00:00+00:00 (or a date, the start of that day in UTC). '
            'Only subscriptions created before it are deleted, so ones made on the new host '
            'survive.'
        )
    value = value.strip()
    try:
        if _DATE_ONLY.fullmatch(value):
            return datetime.combine(date.fromisoformat(value), datetime.min.time(), tzinfo=UTC)
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise CommandError(
            f'--before {value!r} is not an ISO 8601 date or datetime '
            '(e.g. 2027-01-05 or 2027-01-05T14:00:00+00:00).'
        ) from None
    if parsed.tzinfo is None:
        raise CommandError(
            f'--before {value!r} has no UTC offset. Add one, e.g. 2027-01-05T14:00:00+00:00.'
        )
    return parsed


class Command(BaseCommand):
    """Forget the push subscriptions made before the move and notify the users who lost them."""

    help = (
        'Deletes the push subscriptions created before --before and asks each affected user '
        'who has none left to turn notifications on again.'
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            '--before',
            help='Required. The instant of the cutover (ISO 8601 with an offset, or a date: the '
            'start of that day in UTC). Only subscriptions created before it are deleted.',
        )
        parser.add_argument(
            '--dry-run', action='store_true', help='Report the counts and change nothing.'
        )
        parser.add_argument('--yes', action='store_true', help='Do not ask for confirmation.')

    def handle(self, *args: object, **options: object) -> None:
        raw = options.get('before')
        before = parse_before(raw if isinstance(raw, str) else None)
        old = PushSubscription.objects.filter(created_at__lt=before)
        count = old.count()
        kept = PushSubscription.objects.filter(created_at__gte=before).count()
        losers = set(old.values_list('user_id', flat=True))
        keepers = set(
            PushSubscription.objects.filter(created_at__gte=before).values_list(
                'user_id', flat=True
            )
        )
        active = [
            user
            for user in get_user_model().objects.filter(pk__in=losers - keepers)
            if push.is_deliverable(user)
        ]
        summary = (
            f'{count} subscription(s) made before {before.isoformat()} of {len(losers)} user(s) '
            f'would be deleted; {kept} newer one(s) are kept; {len(active)} active user(s) '
            'with none left would be notified.'
        )
        if options['dry_run']:
            self.stdout.write(f'Dry run: {summary} Nothing changed.')
            return
        if not count:
            self.stdout.write(
                f'There are no push subscriptions made before {before.isoformat()} '
                f'({kept} newer one(s) kept).'
            )
            return
        if not options['yes']:
            self.stdout.write(summary)
            try:
                answer = input('Delete them and notify those users? [y/N] ')
            except EOFError:
                raise CommandError('Not interactive: pass --yes to confirm.') from None
            if answer.strip().lower() not in ('y', 'yes'):
                self.stdout.write('Nothing changed.')
                return
        url = f'{reverse("accounts:account")}#push-settings'
        with transaction.atomic():
            deleted, _ = PushSubscription.objects.filter(created_at__lt=before).delete()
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
