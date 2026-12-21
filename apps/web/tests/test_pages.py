import json
import re
from datetime import UTC, datetime

import pytest
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountDelegation, User
from apps.core import legal
from apps.core.products import get_products
from apps.web.content.apps import APPS
from apps.web.content.faq import FAQS

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

APP_PATHS = [f'/apps/{app.slug}' for app in APPS]
PAGES = ['/', '/faq', *APP_PATHS]


@pytest.fixture(autouse=True)
def _base_url(settings):
    settings.BASE_URL = 'https://site.example'


def _html(response) -> str:
    return response.content.decode()


def _json_ld(html: str) -> list[dict]:
    return [
        json.loads(block)
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    ]


def _strings(value):
    """Every string inside a parsed JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _directives(response) -> set[str]:
    return {part.strip() for part in response.get('Cache-Control', '').split(',') if part.strip()}


class TestEveryPage:
    @pytest.mark.parametrize('path', PAGES)
    def test_a_visitor_gets_the_page(self, client, path):
        response = client.get(path)

        assert response.status_code == 200
        html = _html(response)
        assert '<html lang="en">' in html
        assert 'web/css/web.css' in html
        # None of the apps' chrome: no Play CDN, no htmx, no notification bell.
        assert 'cdn.tailwindcss.com' not in html and 'htmx' not in html
        assert 'Skip to content' in html and '<main id="main"' in html

    @pytest.mark.parametrize('path', PAGES)
    def test_a_head_request_works_and_a_post_does_not(self, client, path):
        assert client.head(path).status_code == 200
        assert client.post(path).status_code == 405

    @pytest.mark.parametrize('path', PAGES[1:])
    def test_the_pages_depend_on_the_cookie_so_they_are_private(self, client, path):
        response = client.get(path)

        assert 'private' in _directives(response)
        assert 'Cookie' in response['Vary']

    @pytest.mark.parametrize('path', PAGES)
    def test_the_seo_tags_use_the_sites_own_address(self, client, path):
        html = _html(client.get(path))

        canonical = f'https://site.example{path}'
        assert f'<link rel="canonical" href="{canonical}">' in html
        assert f'<meta property="og:url" content="{canonical}">' in html
        assert 'content="https://site.example/static/web/images/ziptrigo_logo.png"' in html
        assert '<meta name="description" content="' in html

    def test_titles(self, client):
        assert '<title>ZipTrigo — Everyday online tools, one account</title>' in _html(
            client.get('/')
        )
        assert '<title>FAQ · ZipTrigo</title>' in _html(client.get('/faq'))
        assert '<title>To-do · ZipTrigo</title>' in _html(client.get('/apps/todo'))

    @pytest.mark.parametrize('path', PAGES)
    def test_the_structured_data_parses_and_names_the_site(self, client, path):
        html = _html(client.get(path))
        blocks = _json_ld(html)

        assert len(blocks) == 1
        # Nothing inside the data can end its script early: one closing tag per script element.
        assert html.count('</script>') == html.count('<script')
        if blocks[0].get('@type') != 'FAQPage':
            assert any(url.startswith('https://site.example/') for url in _strings(blocks[0]))

    def test_the_home_page_has_the_organization_and_the_site(self, client):
        graph = _json_ld(_html(client.get('/')))[0]['@graph']

        assert {node['@type'] for node in graph} == {'Organization', 'WebSite'}
        assert graph[0]['@id'] == 'https://site.example/#organization'
        assert graph[1]['publisher'] == {'@id': 'https://site.example/#organization'}

    def test_an_app_page_is_a_software_application(self, client):
        data = _json_ld(_html(client.get('/apps/world-time')))[0]

        assert data['@type'] == 'SoftwareApplication'
        assert data['name'] == 'World Time'
        assert data['url'] == 'https://site.example/apps/world-time'
        assert data['offers'] == {'@type': 'Offer', 'price': '0', 'priceCurrency': 'USD'}
        assert data['operatingSystem'] == 'Web'
        # An animated first screenshot gives its still as the `image`.
        assert data['image'].endswith('/static/web/screenshots/world-time/grid.webp')
        assert data['screenshot'][0].endswith('/world-time/grid-select.webp')
        assert data['publisher']['@id'] == 'https://site.example/#organization'

    def test_an_app_without_a_category_is_a_utility_and_the_others_have_theirs(self, client):
        assert _json_ld(_html(client.get('/apps/qr-codes')))[0]['applicationCategory'] == (
            'UtilitiesApplication'
        )
        assert _json_ld(_html(client.get('/apps/receipts')))[0]['applicationCategory'] == (
            'FinanceApplication'
        )

    def test_the_faq_page_publishes_the_text_it_shows(self, client):
        html = _html(client.get('/faq'))
        data = _json_ld(html)[0]

        assert data['@type'] == 'FAQPage'
        assert [entity['name'] for entity in data['mainEntity']] == [f.question for f in FAQS]
        assert html.count('<details') == len(FAQS)
        for item in FAQS:
            assert f'id="{item.id}"' in html


class TestTheHomePage:
    def test_it_lists_every_app_with_its_page(self, client):
        html = _html(client.get('/'))

        assert f'{len(APPS)} apps, one account' in html
        for product in get_products():
            assert product.name in html
        for path in APP_PATHS:
            assert f'href="{path}"' in html

    def test_it_has_the_sections_the_header_links_to(self, client):
        html = _html(client.get('/'))

        for anchor in ('apps', 'how', 'why'):
            assert f'id="{anchor}"' in html
            assert f'href="/#{anchor}"' in html

    def test_the_account_links_go_to_the_apps(self, client):
        html = _html(client.get('/'))

        assert f'href="{reverse("accounts:register")}"' in html
        assert f'href="{reverse("accounts:login")}"' in html
        assert f'href="{reverse("core:privacy")}"' in html
        assert f'href="{reverse("core:terms")}"' in html

    def test_it_says_what_is_free_and_what_uses_credits_in_words(self, client):
        html = _html(client.get('/'))

        assert 'Free, for everyone' in html and 'What uses credits' in html
        assert not re.search(r'\b\d+ credits\b', html)


class TestAnAppPage:
    def test_it_shows_the_app_and_its_costs(self, client):
        html = _html(client.get('/apps/qr-codes'))

        assert '<h1 class="text-4xl font-semibold tracking-tight sm:text-5xl">QR Codes</h1>' in html
        assert 'What it does' in html and 'What it costs' in html
        # QR Codes has nothing that uses credits: one column.
        assert 'Uses credits' not in html
        assert 'More in the same account' in html

    def test_it_suggests_the_next_four_apps_wrapping_round(self, client):
        html = _html(client.get('/apps/w9-tracker'))
        section = html.split('More in the same account')[1].split('Get started')[0]

        shown = re.findall(r'href="/apps/([a-z0-9-]+)"', section)
        assert shown == ['file-transfer', 'notes', 'todo', 'receipts']

    def test_each_screenshot_is_a_lightbox_with_a_link_to_the_file(self, client):
        html = _html(client.get('/apps/notes'))

        assert html.count('x-data="webLightbox"') == 2
        assert 'href="/static/web/screenshots/notes/editor.webp"' in html
        assert 'target="_blank"' in html and 'loading="lazy"' in html
        assert '<dialog' in html and 'aria-label="The note editor' in html

    def test_an_animation_has_its_still_for_reduced_motion(self, client):
        html = _html(client.get('/apps/world-time'))

        assert 'media="(prefers-reduced-motion: reduce)"' in html
        assert 'srcset="/static/web/screenshots/world-time/grid.webp"' in html

    def test_open_goes_to_the_app(self, client):
        html = _html(client.get('/apps/todo'))

        assert f'href="{reverse("todo:home")}"' in html
        assert 'Open To-do' in html and 'Create a free account' in html

    def test_an_unknown_app_is_the_websites_404(self, client):
        response = client.get('/apps/nope')

        assert response.status_code == 404
        assert 'This page doesn’t exist' in _html(response)

    def test_the_trailing_slash_is_sent_to_the_page(self, client):
        response = client.get('/apps/notes/?utm=x')

        assert response.status_code == 301
        assert response['Location'] == '/apps/notes?utm=x'


class TestTheFaq:
    def test_the_trailing_slash_is_sent_to_the_page(self, client):
        response = client.get('/faq/')

        assert response.status_code == 301 and response['Location'] == '/faq'

    def test_it_links_to_the_documents_and_makes_addresses_links(self, client):
        html = _html(client.get('/faq'))

        assert f'href="{reverse("core:privacy")}"' in html
        assert '<a href="https://github.com/ziptrigo/ziptrigo-apps"' in html

    def test_answers_are_escaped(self):
        from apps.web.templatetags.web_ui import faq_links

        out = faq_links('A <b>bold</b> move: see https://x.example/a?b=1 now')

        assert '&lt;b&gt;bold&lt;/b&gt;' in out
        assert '<a href="https://x.example/a" ' in out and '?b=1' in out


class TestJsonLdTag:
    def test_nothing_can_end_the_script_early(self):
        from apps.web.templatetags.web_ui import json_ld

        out = json_ld({'text': '</script><script>alert(1)</script> & <!--'})

        assert out.count('</script>') == 1
        assert '<script>alert' not in out and '<!--' not in out
        body = out.removeprefix('<script type="application/ld+json">').removesuffix('</script>')
        assert json.loads(body)['text'] == '</script><script>alert(1)</script> & <!--'


class TestSitemapAndRobots:
    def test_the_sitemap_lists_every_page(self, client):
        response = client.get('/sitemap.xml')
        body = _html(response)

        assert response['Content-Type'].startswith('application/xml')
        assert response['Cache-Control'] == 'public, max-age=3600'
        expected = ['/', '/faq', *APP_PATHS]
        assert re.findall(r'<loc>(.*?)</loc>', body) == [
            f'https://site.example{p}' for p in expected
        ]

    def test_robots_disallows_the_signed_in_areas_and_names_the_sitemap(self, client):
        response = client.get('/robots.txt')
        body = _html(response)

        assert response['Content-Type'].startswith('text/plain')
        assert response['Cache-Control'] == 'public, max-age=3600'
        assert body.startswith('User-Agent: *\n')
        assert 'Disallow: /todo/\n' in body and 'Disallow: /account/\n' in body
        assert 'Disallow: /t/' not in body and 'Disallow: /s/' not in body
        assert body.endswith('Sitemap: https://site.example/sitemap.xml\n')

    def test_the_favicon_is_an_icon_file(self, client):
        response = client.get('/favicon.ico')

        assert response.status_code == 200
        assert response['Content-Type'] == 'image/x-icon'
        assert response.content[:4] == b'\x00\x00\x01\x00'
        assert 'max-age=86400' in response['Cache-Control']


class TestSignedIn:
    def test_the_header_offers_the_apps_instead_of_signing_up(self, client, user):
        client.force_login(user)

        html = _html(client.get('/faq'))

        assert 'Open your apps' in html
        assert '>Get started' not in html and '>Sign in<' not in html
        assert 'href="/#apps"' not in html and 'Why ZipTrigo</a>' not in html
        assert f'href="{reverse("accounts:register")}"' not in html
        assert 'href="/faq"' in html

    def test_an_app_page_opens_the_app_and_the_breadcrumb_goes_to_the_dashboard(self, client, user):
        client.force_login(user)

        html = _html(client.get('/apps/notes'))

        assert 'Open Notes' in html and 'Create a free account' not in html
        assert 'Your apps' in html and 'All apps' not in html
        assert f'href="{reverse("notes:list")}"' in html

    def test_the_call_to_action_opens_the_apps(self, client, user):
        client.force_login(user)

        html = _html(client.get('/faq'))

        assert 'Every app is in your account.' in html
        assert 'Create a free account' not in html

    def test_a_signed_out_page_is_unchanged(self, client):
        html = _html(client.get('/faq'))

        assert '>Get started' in html and '>Sign in<' in html and 'Open your apps' not in html

    def test_the_apps_chrome_is_not_added(self, client, user):
        client.force_login(user)

        html = _html(client.get('/apps/notes'))

        assert 'notification-bell' not in html and 'data-theme' not in html

    @pytest.mark.terms_gate
    def test_the_terms_gate_leaves_the_pages_alone(self, client):
        pending = User.objects.create_user(
            email='pending@example.com', password='pw-12345', email_confirmed=True
        )
        client.force_login(pending)

        for path in ('/faq', '/apps/notes', '/sitemap.xml', '/robots.txt', '/favicon.ico'):
            assert client.get(path).status_code == 200, path
        assert client.get('/todo/').status_code == 302

    def test_the_pages_open_while_acting_as_another_account(self, client):
        grantor = _confirmed('bea@example.com')
        delegate = _confirmed('al@example.com')
        grant = AccountDelegation.objects.create(
            grantor=grantor,
            invited_email=delegate.email,
            delegate=delegate,
            accepted_at=timezone.now(),
            apps=['todo'],
            last_sent_at=timezone.now(),
        )
        client.force_login(delegate)
        client.post(reverse('accounts:acting-start', args=[grant.pk]))

        for path in ('/faq', '/apps/notes'):
            response = client.get(path)
            assert response.status_code == 200, path
            assert 'Open your apps' in _html(response)


def _confirmed(email: str) -> User:
    user = User.objects.create_user(email=email, password='pw-12345', name='Pat')
    user.email_confirmed = True
    user.email_confirmed_at = datetime.now(UTC)
    user.terms_version = legal.TERMS_VERSION
    user.save()
    return user


class TestNotFoundAndServerError:
    def test_a_visitor_gets_the_websites_404(self, client):
        response = client.get('/no-such-page')
        html = _html(response)

        assert response.status_code == 404
        assert 'web/css/web.css' in html and 'This page doesn’t exist' in html
        assert '<meta name="robots" content="noindex">' in html
        assert 'Go to the home page' in html

    def test_a_signed_in_user_gets_the_apps_layout(self, client, user):
        client.force_login(user)

        response = client.get('/no-such-page')
        html = _html(response)

        assert response.status_code == 404
        assert 'web/css/web.css' not in html
        assert 'This page doesn’t exist' in html and 'Go to your apps' in html
        assert 'notification' in html  # the bell of core/base.html

    def test_an_http404_raised_inside_an_app_gets_it_too(self, client, user):
        client.force_login(user)

        response = client.get(reverse('todo:task', args=[987654]))

        assert response.status_code == 404
        assert 'This page doesn’t exist' in _html(response)

    def test_a_stale_session_cookie_is_a_visitor(self, client, user):
        client.force_login(user)
        key = client.session.session_key
        client.session.flush()
        client.cookies['sessionid'] = key

        response = client.get('/no-such-page')

        assert response.status_code == 404
        assert 'web/css/web.css' in _html(response)

    def test_the_500_page_needs_no_context(self):
        html = render_to_string('500.html')

        assert 'Something went wrong' in html and 'web/css/web.css' in html
        assert '<script' not in html


class TestStaticCaching:
    def test_screenshots_are_cached_for_a_week_and_fonts_for_a_year(self):
        from wsgiref.headers import Headers

        from config.static_headers import add_static_headers

        shot, font, other = Headers([]), Headers([]), Headers([])
        add_static_headers(shot, 'x', '/static/web/screenshots/todo/tasks.webp')
        add_static_headers(font, 'x', '/static/core/fonts/figtree-latin.woff2')
        add_static_headers(other, 'x', '/static/web/js/web.js')

        assert shot['Cache-Control'] == 'public, max-age=604800'
        assert 'immutable' in (font['Cache-Control'] or '')
        assert other['Cache-Control'] is None
