"""`core`'s own part of the account export (issue #416): the in-app notifications, as the bell
and the notifications page list them. Registered from `CoreConfig.ready()`.

Only what the user can see: a notification they dismissed is hidden everywhere (the row stays
until the 90-day retention job deletes it), so it is not exported. `opened_at` is bookkeeping and
left out; `read_at` is what "new" means on the page.
"""

from collections.abc import Iterator

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.models import Notification


def _notifications(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Notification.objects.filter(user=context.user, dismissed_at__isnull=True)
        .order_by('-created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for notification in queryset:
        yield {
            'id': str(notification.pk),
            'source': notification.source,
            'title': notification.title,
            'body': notification.body,
            'url': notification.url or None,
            'created_at': notification.created_at.isoformat(),
            'read_at': notification.read_at.isoformat() if notification.read_at else None,
        }


NOTIFICATION_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'source': s.string(description='The app that created it.'),
        'title': s.string(),
        'body': s.string(),
        'url': s.string(nullable=True, description='A path on the site it links to.'),
        'created_at': s.datetime(),
        'read_at': s.datetime(nullable=True, description='When you saw it; null while new.'),
    }
)

EXPORTER = registry.AccountExporter(
    label='notifications',
    name='Notifications',
    record_types=(
        registry.RecordType(
            name='notifications',
            schema=NOTIFICATION_SCHEMA,
            records=_notifications,
            description='The in-app notifications of the last 90 days that you have not dismissed.',
        ),
    ),
    held_back=(
        'notifications you dismissed (hidden in the site too), and notifications older than 90 '
        'days, which are deleted.',
    ),
)
