"""The paths the website owns, and the ones that must stay free of Django views (issues #430, #450).

The website and the apps share one host, `ziptrigo.com`. Until the move to `apps.web` is finished
(issue #450, steps 2 and 3), production nginx still sends the old static site's paths to its own
container and everything else to Django, so a Django route on one of those paths would be
unreachable there. `/` is the one shared path and is Django's own: it hands a signed-out visitor to
the website (see `apps/core/views/home.py`).

**The list of old paths must change together with the infra repository's nginx config** until step 2
removes the old site's locations: a path added to one and not the other is how a Django page
silently disappears.
"""

import pytest
from django.urls import Resolver404, resolve

pytestmark = pytest.mark.unit

#: The website's pages, now Django's own: each must resolve to a view of the `web` app.
WEB_PATHS = ['/faq', '/apps/notes', '/sitemap.xml', '/robots.txt', '/favicon.ico']

#: `(path, a sample sub-path under it or None)`: what only the old static site served. A trailing
#: slash on the path means "a directory". No Django view may take one of them.
OLD_SITE_PATHS = [
    ('/_nuxt/', '/_nuxt/entry.abc123.js'),
    ('/screenshots/', '/screenshots/todo.png'),
    ('/ziptrigo_logo.png', None),
    ('/ziptrigo_logo.webp', None),
    ('/icon-32.png', None),
    ('/not-found', None),
    ('/_website/', '/_website/index.html'),
]


def _candidates(path: str, sub: str | None) -> list[str]:
    bare = path.rstrip('/')
    found = {path, bare, bare + '/'}
    if sub:
        found |= {sub, sub.rstrip('/') + '/'}
    return sorted(found)


@pytest.mark.parametrize('path', WEB_PATHS)
def test_the_websites_pages_are_the_web_apps(path):
    assert resolve(path).app_name == 'web'


@pytest.mark.parametrize(('path', 'sub'), OLD_SITE_PATHS, ids=[p for p, _ in OLD_SITE_PATHS])
def test_no_django_view_takes_a_path_of_the_old_site(path, sub):
    for candidate in _candidates(path, sub):
        try:
            match = resolve(candidate)
        except Resolver404:
            continue
        pytest.fail(
            f'{candidate} resolves to {match.view_name or match.func}, a path of the old site'
        )


def test_the_root_is_djangos_and_decides_between_the_two():
    assert resolve('/').view_name == 'core:home'
