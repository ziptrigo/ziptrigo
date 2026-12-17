"""When the host move notice is on (issue #430), and the helpers that say which hosts are the site's."""

from datetime import UTC, date, datetime, timedelta

import pytest
from django.utils import timezone

from apps.core import hosts
from apps.core.services import host_move

pytestmark = [pytest.mark.unit]


@pytest.fixture
def moved(settings):
    today = timezone.localdate()
    settings.LEGACY_BASE_URLS = ['https://Old.Example.com']
    settings.HOST_MOVED_ON = today - timedelta(days=10)
    settings.LEGACY_HOST_UNTIL = today + timedelta(days=80)
    return settings


def test_the_notice_is_on_with_all_three_settings(moved):
    move = host_move.notice()

    assert move is not None
    assert move.host == 'old.example.com'
    assert (move.moved_on, move.until) == (moved.HOST_MOVED_ON, moved.LEGACY_HOST_UNTIL)


def test_it_is_off_by_default(settings):
    assert host_move.notice() is None


@pytest.mark.parametrize('missing', ['LEGACY_BASE_URLS', 'HOST_MOVED_ON', 'LEGACY_HOST_UNTIL'])
def test_it_is_off_when_any_setting_is_missing(moved, missing):
    setattr(moved, missing, [] if missing == 'LEGACY_BASE_URLS' else None)

    assert host_move.notice() is None


def test_it_is_on_through_the_last_day_and_off_after_it(moved):
    moved.LEGACY_HOST_UNTIL = timezone.localdate()
    assert host_move.notice() is not None

    moved.LEGACY_HOST_UNTIL = timezone.localdate() - timedelta(days=1)
    assert host_move.notice() is None


def test_created_before_is_the_end_of_the_day_it_moved_anywhere_on_earth(moved):
    moved.HOST_MOVED_ON = date(2026, 12, 20)

    move = host_move.notice()
    assert move is not None

    # Midnight starting 12/21 in UTC-12: 12:00 UTC on 12/21, whatever the viewer's zone.
    assert move.created_before == datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    assert move.created_before.utcoffset() == timedelta(hours=-12)
    with timezone.override('Asia/Tokyo'):
        assert move.created_before == datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def test_site_authorities_are_the_base_url_and_the_old_hosts(settings):
    settings.BASE_URL = 'https://ziptrigo.com'
    settings.LEGACY_BASE_URLS = ['https://app.ziptrigo.com', 'http://old.test:8080']

    assert hosts.site_authorities() == {'ziptrigo.com', 'app.ziptrigo.com', 'old.test:8080'}
    assert hosts.legacy_authorities() == {'app.ziptrigo.com', 'old.test:8080'}
    assert hosts.site_hostnames() == {'ziptrigo.com', 'app.ziptrigo.com', 'old.test'}
    assert hosts.legacy_hostnames() == {'app.ziptrigo.com', 'old.test'}


def test_the_hosts_follow_a_changed_setting(settings):
    settings.LEGACY_BASE_URLS = ['https://a.test']
    assert hosts.legacy_authorities() == {'a.test'}
    settings.LEGACY_BASE_URLS = []
    assert hosts.legacy_authorities() == frozenset()
