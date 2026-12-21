"""robots.txt against the URLconf: a new app's prefix must be listed or deliberately left out."""

import re

import pytest
from django.urls import get_resolver

from apps.web.content.apps import APPS
from apps.web.content.robots import (
    CAPABILITY_LINK_PREFIXES,
    DISALLOWED_PATHS,
    OTHER_PREFIXES,
)

pytestmark = pytest.mark.unit

WEB_PAGES = ['/faq', '/apps/', '/sitemap.xml', '/robots.txt', '/favicon.ico']


def _top_level_prefixes() -> set[str]:
    """The first path segment of every route of the root URLconf, as `/segment/` or `/file`; the
    `path('', include(...))` groups (short links, shared pages) are looked into."""
    found: set[str] = set()

    def walk(patterns) -> None:
        for pattern in patterns:
            route = str(pattern.pattern).removeprefix('^')
            if not route and hasattr(pattern, 'url_patterns'):
                walk(pattern.url_patterns)
                continue
            segment = re.split(r'[/(<$]', route)[0]
            if not segment:
                continue
            found.add(f'/{segment}/' if '/' in route else f'/{segment}')

    walk(get_resolver().url_patterns)
    return found


def _is_covered(prefix: str) -> bool:
    """Equal to a listed entry, or inside a listed directory (`/apps/x/` inside `/apps/`)."""
    lists = (*DISALLOWED_PATHS, *CAPABILITY_LINK_PREFIXES, *OTHER_PREFIXES, *WEB_PAGES)
    return any(
        prefix == listed or (listed.endswith('/') and prefix.startswith(listed)) for listed in lists
    )


def test_every_top_level_prefix_of_the_urlconf_is_accounted_for():
    uncovered = sorted(prefix for prefix in _top_level_prefixes() if not _is_covered(prefix))
    assert not uncovered, (
        f'{uncovered} are in no list of apps/web/content/robots.py: disallow them, mark them as '
        'public capability links, or list them as other prefixes'
    )


def test_no_capability_link_is_disallowed():
    for prefix in CAPABILITY_LINK_PREFIXES:
        assert not any(f'{prefix}abc123'.startswith(rule) for rule in DISALLOWED_PATHS), prefix


def test_none_of_the_websites_pages_is_disallowed():
    paths = ['/', '/faq', *(f'/apps/{app.slug}' for app in APPS), '/sitemap.xml', '/static/x.css']
    for path in paths:
        assert not any(path.startswith(rule) for rule in DISALLOWED_PATHS), path


def test_every_rule_is_a_directory_prefix():
    for rule in DISALLOWED_PATHS:
        assert re.fullmatch(r'/[a-z0-9]+/', rule)
