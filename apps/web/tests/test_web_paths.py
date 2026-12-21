"""The website's paths are the `web` app's (issues #430 and #450).

The website and the apps share one host, `ziptrigo.com`, and nginx sends every path to Django, so
the pages, `sitemap.xml`, `robots.txt` and `favicon.ico` must keep resolving to views of the `web`
app. `/` is the one shared path and is `core`'s own (it picks the apps' home or the website).
"""

import pytest
from django.urls import resolve

pytestmark = pytest.mark.unit

WEB_PATHS = ['/faq', '/apps/notes', '/sitemap.xml', '/robots.txt', '/favicon.ico']


@pytest.mark.parametrize('path', WEB_PATHS)
def test_the_websites_pages_are_the_web_apps(path):
    assert resolve(path).app_name == 'web'


def test_the_root_is_cores_and_decides_between_the_two():
    assert resolve('/').view_name == 'core:home'
