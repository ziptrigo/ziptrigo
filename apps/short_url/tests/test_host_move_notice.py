"""The dashboard's notice for links shared before the site changed host (issue #430)."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services.display_formats import set_display_formats

from ..models import LinkStatus, ShortLink
from .factories import create_link, make_user

pytestmark = pytest.mark.django_db

MARKER = 'data-host-move-notice="zt-host-move-links"'


@pytest.fixture
def moved(settings):
    today = timezone.localdate()
    settings.LEGACY_BASE_URLS = ['https://old.example.test']
    settings.HOST_MOVED_ON = today - timedelta(days=5)
    settings.LEGACY_HOST_UNTIL = today + timedelta(days=85)
    return settings


def old_link(owner, **fields) -> ShortLink:
    link = create_link(owner, **fields)
    ShortLink.objects.filter(pk=link.pk).update(created_at=timezone.now() - timedelta(days=30))
    return link


def page(web) -> str:
    return web.get(reverse('short_url:dashboard')).content.decode()


def test_it_shows_for_a_link_made_before_the_move(web, funded_user, moved):
    old_link(funded_user)

    html = page(web)

    assert MARKER in html
    assert 'old.example.test/s/...' in html
    assert 'Share their new address instead.' in html


def test_a_link_made_on_the_day_of_the_move_counts(web, funded_user, moved):
    moved.HOST_MOVED_ON = timezone.localdate()
    create_link(funded_user)

    html = page(web)

    assert MARKER in html
    assert 'Short links made on or before' in html


def test_a_disabled_link_counts_too(web, funded_user, moved):
    old_link(funded_user, status=LinkStatus.DISABLED)

    assert MARKER in page(web)


def test_the_dates_are_in_the_users_format(web, funded_user, moved):
    old_link(funded_user)
    set_display_formats(funded_user, date_format='dmy')

    html = page(web)

    assert moved.HOST_MOVED_ON.strftime('%d/%m/%Y') in html
    assert moved.LEGACY_HOST_UNTIL.strftime('%d/%m/%Y') in html


def test_it_is_off_without_the_settings(web, funded_user, settings):
    old_link(funded_user)

    assert MARKER not in page(web)


def test_it_is_off_once_the_old_host_stopped_forwarding(web, funded_user, moved):
    old_link(funded_user)
    moved.LEGACY_HOST_UNTIL = timezone.localdate() - timedelta(days=1)

    assert MARKER not in page(web)


def test_deleted_new_and_foreign_links_dont_count(web, funded_user, moved):
    old_link(funded_user, status=LinkStatus.DELETED)
    create_link(funded_user)  # made after the move
    old_link(make_user())

    assert MARKER not in page(web)


def test_it_costs_one_query_and_none_when_off(web, funded_user, moved):
    old_link(funded_user)
    url = reverse('short_url:dashboard')
    web.get(url)

    with CaptureQueriesContext(connection) as on:
        web.get(url)
    moved.LEGACY_BASE_URLS = []
    with CaptureQueriesContext(connection) as off:
        web.get(url)

    assert len(on) == len(off) + 1
