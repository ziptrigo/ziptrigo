"""The dashboard's notice for codes printed before the site changed host (issue #430)."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services.display_formats import set_display_formats
from apps.qr_code.models import QRCode

from .share_support import make_qrcode, make_user

pytestmark = pytest.mark.django_db

MARKER = 'data-host-move-notice="zt-host-move-qr"'


@pytest.fixture
def moved(settings):
    today = timezone.localdate()
    settings.LEGACY_BASE_URLS = ['https://app.example.test']
    settings.HOST_MOVED_ON = today - timedelta(days=5)
    settings.LEGACY_HOST_UNTIL = today + timedelta(days=85)
    return settings


def old_code(user, **fields) -> QRCode:
    fields.setdefault('use_url_shortening', True)
    code = make_qrcode(user, **fields)
    QRCode.objects.filter(pk=code.pk).update(created_at=timezone.now() - timedelta(days=30))
    return code


def page(client, user) -> str:
    client.force_login(user)
    return client.get(reverse('qr_code:dashboard')).content.decode()


def test_it_shows_for_a_tracked_code_made_before_the_move(client, user, moved):
    old_code(user)

    html = page(client, user)

    assert MARKER in html
    assert 'point at app.example.test' in html
    assert 'Download them again and reprint them.' in html


def test_the_dates_are_in_the_users_format(client, user, moved):
    old_code(user)
    set_display_formats(user, date_format='dmy')

    html = page(client, user)

    assert moved.HOST_MOVED_ON.strftime('%d/%m/%Y') in html
    assert moved.LEGACY_HOST_UNTIL.strftime('%d/%m/%Y') in html


def test_it_is_off_without_the_settings(client, user, settings):
    old_code(user)

    assert MARKER not in page(client, user)


def test_it_is_off_once_the_old_host_stopped_forwarding(client, user, moved):
    old_code(user)
    moved.LEGACY_HOST_UNTIL = timezone.localdate() - timedelta(days=1)

    assert MARKER not in page(client, user)


@pytest.mark.parametrize(
    'fields',
    [
        {'use_url_shortening': False},
        {'deleted_at': timezone.now()},
    ],
    ids=['not tracked', 'deleted'],
)
def test_codes_that_dont_point_at_the_old_host_dont_count(client, user, moved, fields):
    old_code(user, **fields)

    assert MARKER not in page(client, user)


def test_a_code_made_on_the_day_of_the_move_counts(client, user, moved):
    moved.HOST_MOVED_ON = timezone.localdate()
    make_qrcode(user, use_url_shortening=True)

    html = page(client, user)

    assert MARKER in html
    assert 'QR codes made on or before' in html


def test_a_code_made_after_the_move_doesnt_count(client, user, moved):
    make_qrcode(user, use_url_shortening=True)

    assert MARKER not in page(client, user)


def test_another_users_old_code_doesnt_count(client, user, moved):
    old_code(make_user())

    assert MARKER not in page(client, user)


def test_it_costs_one_query_and_none_when_off(client, user, moved):
    old_code(user)
    client.force_login(user)
    url = reverse('qr_code:dashboard')
    client.get(url)  # warm up

    with CaptureQueriesContext(connection) as on:
        client.get(url)
    moved.LEGACY_BASE_URLS = []
    with CaptureQueriesContext(connection) as off:
        client.get(url)

    assert len(on) == len(off) + 1
