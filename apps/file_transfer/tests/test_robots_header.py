"""Every answer under `/t/` says `X-Robots-Tag: noindex, nofollow` (issue #430): the website's
robots.txt leaves these pages crawlable so crawlers see it. `NoindexPathsMiddleware` does it, so the
tests cover what a view never returns too: a raised 404, a CSRF refusal, the slash redirect, a 500."""

import uuid

import pytest
from django.test import Client
from django.urls import reverse

from .. import download_urls
from ..models import Transfer, TransferStatus

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

# Literal on purpose: this pins the wire value, so changing the constant in the middleware fails here.
VALUE = 'noindex, nofollow'
CONVERTERS = {
    'slug': 'nope',
    'file_id': uuid.UUID(int=1),
    'zip_id': uuid.UUID(int=2),
    'token': 'x',
    'page': 1,
}


def _route_args(pattern):
    args = []
    for arg in pattern.pattern.converters:
        try:
            args.append(CONVERTERS[arg])
        except KeyError:
            raise AssertionError(
                f'Add a sample value for `{arg}` to CONVERTERS (route {pattern.name}).'
            ) from None
    return args


def _routes():
    return [pattern.name for pattern in download_urls.urlpatterns]


@pytest.mark.parametrize('name', _routes())
@pytest.mark.parametrize('method', ['get', 'post'])
def test_every_route_answers_with_the_header(client, name, method):
    pattern = next(p for p in download_urls.urlpatterns if p.name == name)
    url = reverse(f't:{name}', args=_route_args(pattern))
    assert getattr(client, method)(url)['X-Robots-Tag'] == VALUE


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


def test_a_raised_404_has_the_header(client, draft_transfer, uploaded_file):
    draft_transfer.status = TransferStatus.ACTIVE
    draft_transfer.save()
    unknown = uuid.uuid4()
    for name in ('download-file', 'preview'):
        response = client.get(reverse(f't:{name}', args=[draft_transfer.slug, unknown]))
        assert response.status_code == 404
        assert response['X-Robots-Tag'] == VALUE


def test_success_paths_have_the_header(client, draft_transfer, uploaded_file, fake_storage):
    draft_transfer.status = TransferStatus.ACTIVE
    draft_transfer.save()
    download = client.get(reverse('t:download-file', args=[draft_transfer.slug, uploaded_file.id]))
    assert download.status_code == 302
    assert download['X-Robots-Tag'] == VALUE
    status = client.get(reverse('t:zip-status', args=[draft_transfer.slug]))
    assert status['X-Robots-Tag'] == VALUE


def test_a_csrf_refusal_has_the_header():
    strict = Client(enforce_csrf_checks=True)
    response = strict.post(reverse('t:report', args=['nope']))
    assert response.status_code == 403
    assert response['X-Robots-Tag'] == VALUE


def test_the_slash_redirect_has_the_header(client):
    response = client.get('/t/nope')
    assert response.status_code == 301
    assert response['X-Robots-Tag'] == VALUE


def test_a_500_has_the_header(monkeypatch):
    pattern = next(p for p in download_urls.urlpatterns if p.name == 'download')

    def boom(request, *args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(pattern, 'callback', boom)
    response = Client(raise_request_exception=False).get(reverse('t:download', args=['x']))
    assert response.status_code == 500
    assert response['X-Robots-Tag'] == VALUE


def test_a_header_a_view_set_is_kept(rf):
    from django.http import HttpResponse

    from apps.core.middleware import NoindexPathsMiddleware

    view = NoindexPathsMiddleware(lambda request: HttpResponse(headers={'X-Robots-Tag': 'none'}))
    assert view(rf.get('/t/x/'))['X-Robots-Tag'] == 'none'


@pytest.mark.parametrize('path', ['/', '/todo/', '/s/nope', '/accounts/login/'])
def test_other_paths_get_no_header(client, path):
    assert 'X-Robots-Tag' not in client.get(path)
