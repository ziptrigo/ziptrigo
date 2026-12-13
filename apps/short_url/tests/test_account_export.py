"""Short URLs' part of "Download your data" (issue #416): the links and the click statistics of
**every** link (whether or not the paid detailed analytics were opened), built through the real
engine against the fake bucket. Nothing here may carry a password, a hash, a visitor hash or what staff wrote."""

from datetime import timedelta

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core import account_export as registry
from apps.core.tests.account_export.app_support import (  # noqa: F401
    all_text,
    assert_matches_schemas,
    bucket,
    build_export,
    built,
    export_bucket,
)

from ..account_export import records
from ..models import (
    ClickEvent,
    DailyLinkDimension,
    DailyLinkStat,
    LinkReport,
    LinkStatus,
    RetiredCode,
)
from ..services import rollup
from .events import NOW, add_event, at_day, days_ago
from .factories import create_link, make_user

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def stocked(user, prices):
    """A link with open analytics and clicks (two days rolled up, one raw), a link without them, a
    deleted one and a taken-down one, with the staff-side rows that must stay out."""
    paid = timezone.now()
    main = create_link(
        user,
        code='sale',
        is_alias=True,
        destination='https://example.com/sale',
        title='Spring sale',
        tags=['promo', 'spring'],
        expires_at=timezone.now() + timedelta(days=9),
        max_clicks=100,
        password_hash=make_password('SECRET-PASSWORD'),
        click_count=12,
        bot_click_count=3,
        last_clicked_at=timezone.now(),
        alias_paid_at=paid,
        password_paid_at=paid,
        analytics_paid_at=paid,
        extra_link_paid_at=paid,
    )
    for day, visitor in ((days_ago(3), 'HASH-A'), (days_ago(2), 'HASH-B')):
        add_event(main, at_day(day, 9), visitor=visitor, referrer='news.example', country='PT')
        add_event(main, at_day(day, 10), visitor=visitor, bot=True, country='')
        rollup.rollup_day(day)
    add_event(
        main,
        at_day(days_ago(0), 8),
        visitor='HASH-C',
        referrer='',
        country='US',
        browser='Safari',
        os='iOS',
    )
    closed = create_link(user, code='quiet', title='No analytics')
    add_event(closed, at_day(days_ago(1), 9), visitor='HASH-D')
    rollup.rollup_day(days_ago(1))
    deleted = create_link(user, code='gone', status=LinkStatus.DELETED, deleted_at=timezone.now())
    removed = create_link(
        user,
        code='bad',
        status=LinkStatus.TAKEN_DOWN,
        taken_down_at=timezone.now(),
        takedown_reason='It broke the rules',
        takedown_internal_note='STAFF ONLY NOTE',
        held_for_review_at=timezone.now(),
    )
    LinkReport.objects.create(
        link=removed,
        reason='phishing',
        details='REPORTER SECRET',
        reporter_email='rep@example.com',
        reporter_ip='203.0.113.9',
    )
    RetiredCode.objects.create(code_key='retired-code')
    return {'main': main, 'closed': closed, 'deleted': deleted, 'removed': removed}


def rows_of(zipped, name):
    return zipped.json(f'short_url/{name}.json')


class TestLinks:
    def test_a_link_holds_what_the_dashboard_shows(self, user, bucket, stocked):
        rows = {r['code']: r for r in rows_of(built(user, bucket, 'short_url'), 'links')}
        assert set(rows) == {'sale', 'quiet', 'gone', 'bad'}
        row = rows['sale']
        assert row['id'] == str(stocked['main'].pk) and row['is_alias'] is True
        assert row['short_url'].endswith('/s/sale')
        assert row['destination'] == 'https://example.com/sale'
        assert row['title'] == 'Spring sale' and row['tags'] == ['promo', 'spring']
        assert (row['status'], row['state']) == ('active', 'active')
        assert row['max_clicks'] == 100 and row['expires_at']
        assert row['password_protected'] is True and row['filter_bots'] is True
        assert (row['click_count'], row['bot_click_count']) == (12, 3)
        assert row['analytics_enabled'] is True
        for paid in ('alias', 'password', 'analytics', 'extra_link'):
            assert row[f'{paid}_paid_at']
        assert row['held_for_review'] is False and row['takedown_reason'] is None
        assert row['deleted_at'] is None
        assert rows['quiet']['password_protected'] is False
        assert rows['quiet']['analytics_enabled'] is False

    def test_a_deleted_link_is_flagged_and_a_taken_down_one_has_its_reason(
        self, user, bucket, stocked
    ):
        rows = {r['code']: r for r in rows_of(built(user, bucket, 'short_url'), 'links')}
        assert rows['gone']['status'] == 'deleted' and rows['gone']['deleted_at']
        assert rows['gone']['state'] == 'deleted'
        removed = rows['bad']
        assert removed['status'] == 'taken_down' and removed['state'] == 'taken_down'
        assert removed['takedown_reason'] == 'It broke the rules'
        assert removed['held_for_review'] is True

    def test_nothing_secret_or_staff_is_in_the_export(self, user, bucket, stocked):
        zipped = built(user, bucket, 'short_url', json=True, xlsx=True)
        text = all_text(zipped, 'short_url')
        for secret in (
            'SECRET',
            'STAFF ONLY NOTE',
            'REPORTER',
            'rep@example.com',
            '203.0.113.9',
            'HASH-',
            'ip_hash',
            'password_hash',
            'md5$',
            'pbkdf2',
            'internal_note',
            'retired-code',
            'code_key',
            'reputation',
        ):
            assert secret not in text, secret
        assert LinkReport.objects.count() == 1 and RetiredCode.objects.count() == 1
        readme = zipped.text('README.txt')
        assert 'reports other people made about a link' in readme
        assert 'daily visitor hash' in readme

    def test_other_users_links_are_not_in_it(self, user, bucket, stocked, prices):
        other = make_user()
        theirs = create_link(other, code='theirs', title='THEIR LINK', analytics_paid_at=NOW)
        add_event(theirs, NOW, referrer='THEIR.example')
        rollup.rollup_day(NOW.date())
        zipped = built(user, bucket, 'short_url')
        text = all_text(zipped, 'short_url')
        assert 'THEIR' not in text and 'theirs' not in text

    def test_a_user_with_no_links_gets_empty_files(self, user, bucket, prices):
        zipped = built(user, bucket, 'short_url')
        for name in ('links', 'daily_stats', 'daily_breakdown', 'clicks'):
            assert rows_of(zipped, name) == []

    def test_every_file_matches_its_schema(self, user, bucket, stocked):
        zipped = built(user, bucket, 'short_url', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'short_url') == 4
        assert 'short_url/short_url.xlsx' in zipped.names

    def test_it_has_no_files_and_no_price(self):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'short_url']
        assert exporter.has_files is False and exporter.extra_files is None


class TestStatistics:
    def test_the_daily_totals_are_exported(self, user, bucket, stocked):
        rows = rows_of(built(user, bucket, 'short_url'), 'daily_stats')
        # Every link, `quiet` (analytics not open) included.
        assert {r['code'] for r in rows} == {'sale', 'quiet'}
        by_day = {r['date']: r for r in rows if r['code'] == 'sale'}
        day = by_day[days_ago(3).isoformat()]
        assert day['link_id'] == str(stocked['main'].pk)
        stat = DailyLinkStat.objects.get(link=stocked['main'], date=days_ago(3))
        assert (day['clicks'], day['uniques'], day['bot_clicks'], day['uniques_with_bots']) == (
            stat.clicks,
            stat.uniques,
            stat.bot_clicks,
            stat.uniques_with_bots,
        )
        assert day['clicks'] == 1 and day['bot_clicks'] == 1
        assert len(by_day) == 2 and len(rows) == 3

    def test_the_daily_breakdown_is_exported(self, user, bucket, stocked):
        rows = rows_of(built(user, bucket, 'short_url'), 'daily_breakdown')
        assert {r['code'] for r in rows} == {'sale', 'quiet'}
        referrers = {(r['date'], r['value']): r for r in rows if r['kind'] == 'referrer'}
        row = referrers[(days_ago(3).isoformat(), 'news.example')]
        assert (row['count'], row['bot_count']) == (1, 0)
        assert DailyLinkDimension.objects.filter(link=stocked['closed']).exists()
        assert any(r['link_id'] == str(stocked['closed'].pk) for r in rows)

    def test_the_breakdown_follows_the_index_order(self, user, bucket, stocked):
        rows = rows_of(built(user, bucket, 'short_url'), 'daily_breakdown')
        keys = [(r['link_id'], r['kind'], r['date'], r['value']) for r in rows]
        assert keys == sorted(keys)

    def test_raw_clicks_have_no_visitor_hash(self, user, bucket, stocked):
        rows = rows_of(built(user, bucket, 'short_url'), 'clicks')
        assert {r['code'] for r in rows} == {'sale', 'quiet'} and len(rows) == 6
        for row in rows:
            assert set(row) == {
                'link_id',
                'code',
                'at',
                'referrer_host',
                'country',
                'device',
                'browser',
                'os',
                'is_bot',
            }
        today = next(r for r in rows if r['browser'] == 'Safari')
        assert (today['os'], today['country'], today['referrer_host']) == ('iOS', 'US', '')
        assert today['device'] == 'desktop' and today['is_bot'] is False
        assert sum(r['is_bot'] for r in rows) == 2
        assert ClickEvent.objects.filter(link=stocked['closed']).exists()

    def test_a_link_whose_analytics_are_not_open_still_exports_its_statistics(
        self, user, bucket, stocked
    ):
        zipped = built(user, bucket, 'short_url')
        quiet = str(stocked['closed'].pk)
        assert stocked['closed'].analytics_paid_at is None
        for name in ('daily_stats', 'daily_breakdown', 'clicks'):
            assert any(r['link_id'] == quiet for r in rows_of(zipped, name)), name
        links = {r['code']: r for r in rows_of(zipped, 'links')}
        assert links['quiet']['analytics_enabled'] is False  # information only
        readme = zipped.text('README.txt')
        assert 'have not opened' not in readme and 'export again' not in readme

    def test_a_free_price_only_changes_analytics_enabled(self, user, bucket, stocked, prices):
        prices.analytics_price = 0
        prices.save()
        zipped = built(user, bucket, 'short_url')
        assert {r['code'] for r in rows_of(zipped, 'clicks')} == {'sale', 'quiet'}
        links = {r['code']: r for r in rows_of(zipped, 'links')}
        assert links['quiet']['analytics_enabled'] is True

    def test_the_streams_are_constant_in_queries_past_a_chunk(self, user, stocked, monkeypatch):
        monkeypatch.setattr(records, 'CHUNK', 2)
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'short_url']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())

        def count() -> tuple[int, dict[str, int]]:
            total, sizes = 0, {}
            for record_type in exporter.record_types:
                with CaptureQueriesContext(connection) as captured:
                    sizes[record_type.name] = len(list(record_type.records(context)))
                total += len(captured)
            return total, sizes

        count()  # the settings singleton is made on the first read
        few, before = count()
        link = stocked['main']
        for number in range(25):
            day = days_ago(10 + number)
            add_event(link, at_day(day, 9), referrer=f'r{number}.example')
            rollup.rollup_day(day)
        many, after = count()
        assert after['clicks'] > before['clicks'] + 20 and after['clicks'] > records.CHUNK
        assert after['daily_stats'] > records.CHUNK
        assert many == few

    def test_the_links_stream_costs_the_same_for_more_links(self, user, stocked, prices):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'short_url']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())
        record_type = exporter.record_types[0]

        def queries() -> int:
            with CaptureQueriesContext(connection) as captured:
                list(record_type.records(context))
            return len(captured)

        queries()
        few = queries()
        for number in range(30):
            create_link(user, code=f'extra{number:03d}')
        assert queries() == few


def test_the_export_finishes_ready(user, bucket, stocked):
    export, _zipped = build_export(user, bucket, 'short_url')
    assert export.status == 'ready'
