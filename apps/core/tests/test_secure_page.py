"""The secure layout (`core/secure.html`, `apps.core.secure_page`, issue #468): pages where a password that
decrypts something is typed. The policy, and that the layout has nothing the policy would refuse or
that comes from another site. How a browser takes it is `tests_e2e/test_secure_pages.py`."""

import re
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.template import engines
from django.test import RequestFactory

from apps.accounts.models import User

from ..secure_page import CONTENT_SECURITY_POLICY, POLICY, secure_page

APPS = Path(__file__).parents[2]
STYLESHEET = APPS / 'core' / 'css' / 'secure.css'
PAGE = "{% extends 'core/secure.html' %}{% block content %}<p>body</p>{% endblock %}"


class TestThePolicy:
    def test_nothing_is_allowed_from_another_site(self):
        for name, value in POLICY.items():
            sources = set(value.split())
            allowed = {"'none'", "'self'", 'data:', "'script'"}
            assert sources <= allowed, name
        assert POLICY['default-src'] == "'none'"

    def test_scripts_and_styles_are_files_of_this_site_only(self):
        assert POLICY['script-src'] == POLICY['style-src'] == "'self'"
        assert 'unsafe' not in CONTENT_SECURITY_POLICY

    def test_nothing_can_be_sent_elsewhere_and_no_page_can_frame_it(self):
        assert POLICY['connect-src'] == POLICY['form-action'] == "'self'"
        assert POLICY['frame-ancestors'] == POLICY['base-uri'] == "'none'"

    def test_the_decorator_sets_it_and_keeps_what_the_view_set(self):
        @secure_page
        def view(request, name):
            response = HttpResponse(name)
            response['Cache-Control'] = 'no-store'
            response['Content-Security-Policy'] = "default-src *; script-src 'unsafe-inline'"
            return response

        response = view(RequestFactory().get('/'), 'hello')
        assert response.content == b'hello' and view.__name__ == 'view'
        assert response['Content-Security-Policy'] == CONTENT_SECURITY_POLICY
        assert response['X-Frame-Options'] == 'DENY' and response['Cache-Control'] == 'no-store'

    def test_a_page_is_not_cached_by_default(self):
        response = secure_page(lambda request: HttpResponse())(RequestFactory().get('/'))
        assert response['Cache-Control'] == 'no-store, private'


class _Markup(HTMLParser):
    """Collects what a policy cares about: addresses, inline scripts and styles, handlers."""

    def __init__(self, html: str):
        super().__init__()
        self.loaded: list[str] = []
        self.inline: list[str] = []
        self.tags: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        values = dict(attrs)
        if tag in ('script', 'img', 'iframe', 'source') or tag == 'link':
            self.loaded.append(values.get('src') or values.get('href') or '')
        if tag == 'style' or (tag == 'script' and not values.get('src')):
            self.inline.append(tag)
        for name in values:
            # `@click` and `x-data` are Alpine's, which this layout doesn't have.
            if name == 'style' or name.startswith(('on', '@', ':', 'x-', 'hx-')):
                self.inline.append(f'{tag}[{name}]')


def render(who: str) -> str:
    user = (
        AnonymousUser()
        if who == 'visitor'
        else User.objects.create_user(email='ann@example.com', name='Ann')
    )
    request = RequestFactory().get('/feedback/')
    request.user = request.real_user = user
    request.acting = (
        SimpleNamespace(grant_id='grant-1', label='Bob', apps=()) if who == 'acting' else None
    )
    request._messages = [SimpleNamespace(tags='error', message='Oh no')]
    context = {'acting': request.acting, 'messages': request._messages}
    return engines['django'].from_string(PAGE).render(context, request)


@pytest.mark.django_db
@pytest.mark.parametrize('who', ['visitor', 'user', 'acting'])
class TestTheLayout:
    def test_everything_it_loads_is_a_file_of_this_site(self, who):
        loaded = _Markup(render(who)).loaded
        assert len(loaded) > 6
        for address in loaded:
            assert address.startswith('/static/'), address
            path = address.removeprefix('/static/')
            # The compiled stylesheet is generated (`inv web css`), not committed.
            assert finders.find(path) or path == 'core/css/secure.css', address

    def test_it_has_nothing_the_policy_would_refuse(self, who):
        assert _Markup(render(who)).inline == []

    def test_it_has_the_menu_but_not_the_bell(self, who):
        html = render(who)
        assert 'notification' not in html and 'timezone.js' not in html and 'push.js' not in html
        assert ('<details' in html) == ('Logout' in html) == (who != 'visitor')
        assert ('id="acting-banner"' in html) == (who == 'acting')
        assert ('data-acting-as="grant-1"' in html) == (who == 'acting')
        assert 'Oh no' in html and 'needs JavaScript' in html


class TestItsStyles:
    def test_every_template_of_the_layout_is_scanned(self):
        # Tailwind only makes the classes of the files secure.css lists: one left out has no styles.
        listed = [
            (STYLESHEET.parent / source).resolve()
            for source in re.findall(r'@source "([^"]+)"', STYLESHEET.read_text())
        ]
        pages = [
            path
            for path in APPS.glob('*/templates/**/*.html')
            if re.search(r"{%\s*extends\s+'core/secure\.html'", path.read_text())
        ]
        for path in [APPS / 'core/templates/core/secure.html', *pages]:
            assert any(path == source or source in path.parents for source in listed), path

    def test_the_partials_it_includes_are_scanned_too(self):
        css = STYLESHEET.read_text()
        secure = (APPS / 'core/templates/core/secure.html').read_text()
        for name in re.findall(r"{% include '(core/partials/[^']+)'", secure):
            assert f'templates/{name}"' in css, name

    def test_its_fonts_and_icons_are_there(self):
        assert finders.find('vendor/fontawesome-free/webfonts/fa-solid-900.woff2')
        assert finders.find('vendor/fontawesome-free/webfonts/fa-regular-400.woff2')
