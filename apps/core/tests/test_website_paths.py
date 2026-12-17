"""The paths the website owns must never resolve to a Django view (issue #430).

The website (the static Nuxt site) and the apps share one host, `ziptrigo.com`. In production nginx
sends these paths to the website's container and everything else to Django, so a Django route on
one of them would be unreachable there (and, locally, would shadow the website's page). `/` is
the one shared path and is Django's own: it hands a signed-out visitor to the website (see
`apps/core/views/home.py`).

**This list must change together with the infra repository's nginx config** (the website's paths
there): a path added to one and not the other is how a Django page silently disappears.
"""

import pytest
from django.urls import Resolver404, resolve

pytestmark = pytest.mark.unit

#: `(path, a sample sub-path under it or None)`. A trailing slash on the path means "a directory".
WEBSITE_PATHS = [
    ('/faq', None),
    ('/apps/', '/apps/qr-code'),
    ('/_nuxt/', '/_nuxt/entry.abc123.js'),
    ('/screenshots/', '/screenshots/todo.png'),
    ('/sitemap.xml', None),
    ('/robots.txt', None),
    ('/favicon.ico', None),
    ('/icon-32.png', None),
    ('/ziptrigo_logo.png', None),
    ('/ziptrigo_logo.webp', None),
    ('/not-found', None),
    ('/_website/', '/_website/index.html'),
]


def _candidates(path: str, sub: str | None) -> list[str]:
    bare = path.rstrip('/')
    found = {path, bare, bare + '/'}
    if sub:
        found |= {sub, sub.rstrip('/') + '/'}
    return sorted(found)


@pytest.mark.parametrize(('path', 'sub'), WEBSITE_PATHS, ids=[p for p, _ in WEBSITE_PATHS])
def test_no_django_view_takes_a_website_path(path, sub):
    for candidate in _candidates(path, sub):
        try:
            match = resolve(candidate)
        except Resolver404:
            continue
        pytest.fail(f'{candidate} resolves to {match.view_name or match.func}, a website path')


def test_the_root_is_djangos_and_decides_between_the_two():
    assert resolve('/').view_name == 'core:home'
