"""Short URLs' records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow.

The statistics streams (`daily_stats`, `daily_breakdown`, `clicks`) read plain tuples with
`.values_list(...).iterator()`: a link can have millions of click events, so nothing builds a model
per row and the number of queries is one per stream whatever the number of rows."""

from collections.abc import Iterator

from django.db.models import QuerySet

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso

from ..models import (
    ClickEvent,
    DailyLinkDimension,
    DailyLinkStat,
    Device,
    DimensionKind,
    LinkStatus,
    ShortLink,
)
from ..services import billing
from ..services import short_url as build_short_url
from ..services.links import display_state

#: Rows fetched at a time by the statistics streams (a link can have millions of click events).
CHUNK = 2000


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _analytics_free() -> bool:
    """A price of 0 opens the detailed statistics of every link."""
    return billing.price(billing.Extra.ANALYTICS) == 0


def _of_user(queryset: QuerySet, user) -> QuerySet:
    """`queryset` of a statistics model (it has a `link`), narrowed to the user's links. **Every**
    link: the statistics are the user's own data whether or not the paid "detailed analytics"
    extra was opened (owner's decision on issue #416)."""
    return queryset.filter(link__owner=user)


def _links(context: registry.ExportContext) -> Iterator[registry.Record]:
    free = _analytics_free()
    queryset = (
        ShortLink.objects.filter(owner=context.user)
        # Staff only: not even loaded.
        .defer('takedown_internal_note', 'reputation_cleared_destination')
        .order_by('created_at', 'pk')
    )
    for link in queryset.iterator(chunk_size=500):
        taken_down = link.status == LinkStatus.TAKEN_DOWN
        yield {
            'id': str(link.pk),
            'code': link.code,
            'short_url': build_short_url(link.code),
            'is_alias': link.is_alias,
            'destination': link.destination,
            'title': link.title,
            'tags': list(link.tags or []),
            'status': link.status,
            'state': display_state(link),
            'expires_at': iso(link.expires_at),
            'max_clicks': link.max_clicks,
            'password_protected': bool(link.password_hash),
            'filter_bots': link.filter_bots,
            'click_count': link.click_count,
            'bot_click_count': link.bot_click_count,
            'last_clicked_at': iso(link.last_clicked_at),
            'analytics_enabled': free or link.analytics_paid_at is not None,
            'alias_paid_at': iso(link.alias_paid_at),
            'password_paid_at': iso(link.password_paid_at),
            'analytics_paid_at': iso(link.analytics_paid_at),
            'extra_link_paid_at': iso(link.extra_link_paid_at),
            'held_for_review': link.held_for_review_at is not None,
            'takedown_reason': (link.takedown_reason or None) if taken_down else None,
            'created_at': iso(link.created_at),
            'updated_at': iso(link.updated_at),
            'deleted_at': iso(link.deleted_at),
        }


def _daily_stats(context: registry.ExportContext) -> Iterator[registry.Record]:
    rows = (
        _of_user(DailyLinkStat.objects.all(), context.user)
        .order_by('link_id', 'date')
        .values_list(
            'link_id',
            'link__code',
            'date',
            'clicks',
            'uniques',
            'bot_clicks',
            'uniques_with_bots',
        )
    )
    for link_id, code, day, clicks, uniques, bot_clicks, uniques_with_bots in rows.iterator(
        chunk_size=CHUNK
    ):
        yield {
            'link_id': str(link_id),
            'code': code,
            'date': day.isoformat(),
            'clicks': clicks,
            'uniques': uniques,
            'bot_clicks': bot_clicks,
            'uniques_with_bots': uniques_with_bots,
        }


def _daily_breakdown(context: registry.ExportContext) -> Iterator[registry.Record]:
    rows = (
        _of_user(DailyLinkDimension.objects.all(), context.user)
        # Follows the index (link, kind, date).
        .order_by('link_id', 'kind', 'date', 'value')
        .values_list('link_id', 'link__code', 'date', 'kind', 'value', 'count', 'bot_count')
    )
    for link_id, code, day, kind, value, count, bot_count in rows.iterator(chunk_size=CHUNK):
        yield {
            'link_id': str(link_id),
            'code': code,
            'date': day.isoformat(),
            'kind': kind,
            'value': value,
            'count': count,
            'bot_count': bot_count,
        }


def _clicks(context: registry.ExportContext) -> Iterator[registry.Record]:
    # Never `ip_hash`: the daily visitor hash is not read.
    rows = (
        _of_user(ClickEvent.objects.all(), context.user)
        .order_by('link_id', 'at', 'pk')
        .values_list(
            'link_id',
            'link__code',
            'at',
            'referrer_host',
            'country',
            'device',
            'browser',
            'os',
            'is_bot',
        )
    )
    for link_id, code, at, referrer, country, device, browser, os_name, is_bot in rows.iterator(
        chunk_size=CHUNK
    ):
        yield {
            'link_id': str(link_id),
            'code': code,
            'at': iso(at),
            'referrer_host': referrer,
            'country': country,
            'device': device,
            'browser': browser,
            'os': os_name,
            'is_bot': is_bot,
        }


LINK_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'code': s.string(description='The code as shown in the link (random, or your alias).'),
        'short_url': s.string(
            description='The address you share, in full: anyone who has it is sent to the '
            'destination while the link works. Disable the links you no longer need.'
        ),
        'is_alias': s.boolean(),
        'destination': s.string(),
        'title': s.string(),
        'tags': s.array(s.string()),
        'status': s.string(enum=_choices(LinkStatus)),
        'state': s.string(
            description='What the link is doing now: active, disabled, held, expired, capped, '
            'taken_down or deleted. (A destination on the block list is not worked out here.)'
        ),
        'expires_at': s.datetime(nullable=True),
        'max_clicks': s.integer(nullable=True),
        'password_protected': s.boolean(description='Never the password or its hash.'),
        'filter_bots': s.boolean(),
        'click_count': s.integer(),
        'bot_click_count': s.integer(),
        'last_clicked_at': s.datetime(nullable=True),
        'analytics_enabled': s.boolean(
            description='Whether the detailed statistics page is open for this link (paid for, '
            'or free). Information only: daily_stats, daily_breakdown and clicks are exported '
            'for every link either way.'
        ),
        'alias_paid_at': s.datetime(nullable=True),
        'password_paid_at': s.datetime(nullable=True),
        'analytics_paid_at': s.datetime(nullable=True),
        'extra_link_paid_at': s.datetime(nullable=True),
        'held_for_review': s.boolean(description='On hold pending review: it does not work.'),
        'takedown_reason': s.string(
            nullable=True,
            description='Why staff took it down, as shown to you; null when it was not taken down.',
        ),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
        'deleted_at': s.datetime(
            nullable=True, description='When you deleted it (it no longer shows in the site).'
        ),
    }
)

DAILY_STAT_SCHEMA = s.obj(
    {
        'link_id': s.uuid(),
        'code': s.string(),
        'date': s.date(description='A UTC day.'),
        'clicks': s.integer(description='People.'),
        'uniques': s.integer(description='Distinct visitors that day (people).'),
        'bot_clicks': s.integer(),
        'uniques_with_bots': s.integer(),
    }
)

DAILY_BREAKDOWN_SCHEMA = s.obj(
    {
        'link_id': s.uuid(),
        'code': s.string(),
        'date': s.date(description='A UTC day.'),
        'kind': s.string(enum=_choices(DimensionKind)),
        'value': s.string(description='Empty is unknown (a direct visit for a referrer).'),
        'count': s.integer(description='People.'),
        'bot_count': s.integer(),
    }
)

CLICK_SCHEMA = s.obj(
    {
        'link_id': s.uuid(),
        'code': s.string(),
        'at': s.datetime(),
        'referrer_host': s.string(description='The host only; empty for a direct visit.'),
        'country': s.string(description='ISO 3166-1 alpha-2; empty when unknown.'),
        'device': s.string(enum=_choices(Device)),
        'browser': s.string(),
        'os': s.string(),
        'is_bot': s.boolean(),
    }
)

RECORD_TYPES = (
    registry.RecordType(
        name='links',
        schema=LINK_SCHEMA,
        records=_links,
        description='Your short links, the deleted ones included (deleted_at).',
    ),
    registry.RecordType(
        name='daily_stats',
        schema=DAILY_STAT_SCHEMA,
        records=_daily_stats,
        description='Clicks per link per UTC day, kept forever. Every link, whether or not its '
        'detailed analytics are open.',
    ),
    registry.RecordType(
        name='daily_breakdown',
        schema=DAILY_BREAKDOWN_SCHEMA,
        records=_daily_breakdown,
        description='Clicks per link per day by referrer, country, device and browser. Every '
        'link, whether or not its detailed analytics are open.',
    ),
    registry.RecordType(
        name='clicks',
        schema=CLICK_SCHEMA,
        records=_clicks,
        description='The click events the site still holds (90 days by default), one per '
        'counted click, without any visitor hash. Every link, whether or not its detailed '
        'analytics are open.',
    ),
)
