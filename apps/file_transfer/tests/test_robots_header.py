"""Every public `/t/` answer says `X-Robots-Tag: noindex, nofollow` (issue #430): the website's
robots.txt leaves these pages crawlable so crawlers see it."""

import uuid

import pytest
from django.urls import reverse

from .. import download_urls
from ..models import Transfer, TransferStatus
from ..views.robots import MARKER

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

VALUE = 'noindex, nofollow'
CONVERTERS = {'slug': 'nope', 'file_id': uuid.UUID(int=1), 'token': 'x', 'page': 1}


def _routes():
    return [pattern.name for pattern in download_urls.urlpatterns]


def test_every_route_is_wrapped():
    """A new route in `download_urls.py` is covered without anyone remembering."""
    for pattern in download_urls.urlpatterns:
        assert getattr(pattern.callback, MARKER, False), pattern.name


@pytest.mark.parametrize('name', _routes())
@pytest.mark.parametrize('method', ['get', 'post'])
def test_route_answers_with_the_header(client, name, method):
    pattern = next(p for p in download_urls.urlpatterns if p.name == name)
    names = list(pattern.pattern.converters)
    url = reverse(f't:{name}', args=[CONVERTERS[arg] for arg in names])
    response = getattr(client, method)(url)
    assert response['X-Robots-Tag'] == VALUE


def test_available_page_and_manage_page_carry_header_and_meta(client):
    transfer = Transfer.objects.create(
        owner=None, sender_email='s@example.com', status=TransferStatus.ACTIVE
    )
    for url in (
        reverse('t:download', args=[transfer.slug]),
        reverse('t:manage', args=[transfer.slug, transfer.manage_token]),
        reverse('t:download', args=['nope']),
    ):
        response = client.get(url)
        assert response['X-Robots-Tag'] == VALUE
        assert '<meta name="robots" content="noindex">' in response.content.decode()
