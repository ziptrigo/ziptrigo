"""World Time's records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator

from django.db.models import Count
from django.utils import timezone

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso

from ..models import Event, Location, Tab
from ..services import events as event_service


def _tabs(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Tab.objects.filter(user=context.user)
        .annotate(location_count=Count('locations'))
        .order_by('position', 'created_at', 'pk')
    )
    for tab in queryset.iterator(chunk_size=500):
        yield {
            'id': str(tab.pk),
            'name': tab.name,
            'position': tab.position,
            'location_count': tab.location_count,
            'created_at': iso(tab.created_at),
        }


def _locations(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Location.objects.filter(tab__user=context.user)
        .select_related('tab')
        .order_by('tab__position', 'tab__created_at', 'tab_id', 'position', 'created_at', 'pk')
    )
    for location in queryset.iterator(chunk_size=500):
        yield {
            'id': str(location.pk),
            'tab_id': str(location.tab_id),
            'tab': location.tab.name,
            'title': location.title,
            'name': location.name,
            'label': location.label,
            'region': location.region,
            'country': location.country,
            'country_code': location.country_code,
            'timezone': location.timezone,
            'geoname_id': location.geoname_id,
            'home': location.is_home,
            'position': location.position,
            'created_at': iso(location.created_at),
        }


def _events(context: registry.ExportContext) -> Iterator[registry.Record]:
    now = timezone.now()
    queryset = Event.objects.filter(user=context.user).order_by('starts_at', 'created_at', 'pk')
    for event in queryset.iterator(chunk_size=500):
        yield {
            'id': str(event.pk),
            'title': event.title,
            'starts_at': iso(event.starts_at),
            'ends_at': iso(event.ends_at),
            'url': event_service.event_url(event),
            'code': event.code,
            'ended': event.ends_at <= now,
            # What the public page shows, normalised: a damaged row is tolerated, as there.
            'locations': [
                {
                    'name': str(row.get('name') or ''),
                    'detail': str(row.get('detail') or ''),
                    'timezone': str(row['timezone']),
                    'home': bool(row.get('home')),
                }
                for row in event_service.snapshot_rows(event)
            ],
            'created_at': iso(event.created_at),
            'updated_at': iso(event.updated_at),
        }


TAB_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'position': s.integer(),
        'location_count': s.integer(),
        'created_at': s.datetime(),
    }
)

LOCATION_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'tab_id': s.uuid(description='The tab it is in (tabs.json).'),
        'tab': s.string(description="The tab's name."),
        'title': s.string(description='What the row is called: your label, else the name.'),
        'name': s.string(description='The place as it was when you added it.'),
        'label': s.string(description='Your own name for the row; empty if none.'),
        'region': s.string(),
        'country': s.string(),
        'country_code': s.string(),
        'timezone': s.string(description='An IANA time zone name.'),
        'geoname_id': s.integer(
            nullable=True, description='The GeoNames id of the city; null for a bare time zone.'
        ),
        'home': s.boolean(description='The row the others are offset from.'),
        'position': s.integer(),
        'created_at': s.datetime(),
    }
)

EVENT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'title': s.string(),
        'starts_at': s.datetime(),
        'ends_at': s.datetime(),
        'url': s.string(
            description='The address you shared, in full: anyone who has it sees the title, the '
            'time and the places below until the event is deleted (some days after it ends).'
        ),
        'code': s.string(),
        'ended': s.boolean(),
        'locations': s.array(
            s.obj(
                {
                    'name': s.string(description='The name shown (your label when you gave one).'),
                    'detail': s.string(),
                    'timezone': s.string(),
                    'home': s.boolean(),
                }
            ),
            description='The places the event was shared with: a copy made when you created it.',
        ),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
    }
)

RECORD_TYPES = (
    registry.RecordType(
        name='tabs', schema=TAB_SCHEMA, records=_tabs, description='Your tabs of locations.'
    ),
    registry.RecordType(
        name='locations',
        schema=LOCATION_SCHEMA,
        records=_locations,
        description='The locations of every tab.',
    ),
    registry.RecordType(
        name='events',
        schema=EVENT_SCHEMA,
        records=_events,
        description='The time ranges you shared with a link.',
    ),
)
