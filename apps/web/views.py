"""The website's views (issue #450). Every page is `GET` and `HEAD` only.

A page depends on whether the visitor is signed in (the header offers "Open your apps" instead of
sign up and sign in), so its answers are `private` with `Vary: Cookie`; the sitemap and robots.txt
are the same for everyone and can be cached.
"""

from dataclasses import dataclass

from django.conf import settings
from django.contrib.staticfiles import finders
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.views.decorators.http import require_safe

from apps.core.http import MaybeAuthenticatedHttpRequest
from apps.core.products import get_products

from .content import home as home_content
from .content.apps import APPS, WebApp
from .content.faq import FAQS
from .content.robots import DISALLOWED_PATHS
from .json_ld import app_json_ld, faq_json_ld, home_json_ld

HOME_TITLE = 'ZipTrigo — Everyday online tools, one account'
HOME_DESCRIPTION = (
    'File transfer, notes, to-dos, receipts, W-9s, short links, QR codes and world time in one '
    'account. Free to start, no subscriptions.'
)
FAQ_DESCRIPTION = (
    'Answers to what people ask before they sign up for ZipTrigo: costs and credits, your data, '
    'privacy and how the apps work together.'
)
#: How long the sitemap and robots.txt may be cached.
TEXT_FILE_MAX_AGE = 3600
FAVICON_MAX_AGE = 86400


@dataclass(frozen=True, slots=True)
class SiteApp:
    """One app as the pages show it: the website's text and the product's own name, icon and
    address (`open_url`)."""

    content: WebApp
    name: str
    icon: str
    open_url: str

    @property
    def slug(self) -> str:
        return self.content.slug

    @property
    def tagline(self) -> str:
        return self.content.tagline

    @property
    def intro(self) -> str:
        return self.content.intro

    @property
    def features(self):
        return self.content.features

    @property
    def use_cases(self):
        return self.content.use_cases

    @property
    def free(self):
        return self.content.free

    @property
    def paid(self):
        return self.content.paid

    @property
    def screenshots(self):
        return self.content.screenshots


def site_url() -> str:
    """The site's own origin, without a trailing slash, from `BASE_URL`."""
    return str(settings.BASE_URL).rstrip('/')


def site_apps() -> list[SiteApp]:
    """The apps in the website's order; one with no registered product is left out."""
    products = {product.label: product for product in get_products()}
    return [
        SiteApp(
            content=app,
            name=products[app.label].name,
            icon=products[app.label].icon,
            open_url=reverse(products[app.label].url_name),
        )
        for app in APPS
        if app.label in products
    ]


def absolute_static(path: str) -> str:
    return f'{site_url()}{static(path)}'


def _page_context(
    request: MaybeAuthenticatedHttpRequest, signed_in: bool | None = None, **extra
) -> dict:
    """What every page of the site needs: who is looking, the links, the apps, the SEO tags."""
    if signed_in is None:
        signed_in = bool(request.user.is_authenticated)
    return {
        'signed_in': signed_in,
        'apps': site_apps(),
        'site_url': site_url(),
        'og_image': absolute_static('web/images/ziptrigo_logo.png'),
        'home_url': reverse('core:home'),
        'register_url': reverse('accounts:register'),
        'login_url': reverse('accounts:login'),
        'privacy_url': reverse('core:privacy'),
        'terms_url': reverse('core:terms'),
        'build_year': timezone.now().year,
        **extra,
    }


def _private(response: HttpResponse) -> HttpResponse:
    patch_cache_control(response, private=True)
    patch_vary_headers(response, ('Cookie',))
    return response


def home_page(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    """The home page of a signed-out visitor, rendered by `apps.core.views.home` (which adds its
    own cache headers)."""
    return render(
        request,
        'web/home.html',
        _page_context(
            request,
            seo={
                'title': HOME_TITLE,
                'description': HOME_DESCRIPTION,
                'path': '/',
                'json_ld': home_json_ld(
                    site_url(), absolute_static('web/images/ziptrigo_logo.png')
                ),
            },
            steps=home_content.STEPS,
            free_items=home_content.FREE_ITEMS,
            paid_items=home_content.PAID_ITEMS,
            reasons=home_content.REASONS,
        ),
    )


@require_safe
def faq(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    return _private(
        render(
            request,
            'web/faq.html',
            _page_context(
                request,
                seo={
                    'title': 'FAQ · ZipTrigo',
                    'description': FAQ_DESCRIPTION,
                    'path': '/faq',
                    'json_ld': faq_json_ld(),
                },
                faqs=FAQS,
            ),
        )
    )


@require_safe
def app_page(request: MaybeAuthenticatedHttpRequest, slug: str) -> HttpResponse:
    apps = site_apps()
    index = next((i for i, candidate in enumerate(apps) if candidate.slug == slug), None)
    if index is None:
        raise Http404('No such app')
    app = apps[index]
    # The four apps that follow this one, wrapping round, so every page suggests different ones.
    others = [apps[(index + 1 + i) % len(apps)] for i in range(min(4, len(apps) - 1))]
    description = f'{app.tagline} {app.intro.split(". ")[0]}.'
    return _private(
        render(
            request,
            'web/app.html',
            _page_context(
                request,
                app=app,
                other_apps=others,
                seo={
                    'title': f'{app.name} · ZipTrigo',
                    'description': description,
                    'path': f'/apps/{app.slug}',
                    'json_ld': app_json_ld(
                        app.content,
                        app.name,
                        site_url(),
                        description,
                        absolute_static('web/images/ziptrigo_logo.png'),
                        absolute_static,
                    ),
                },
            ),
        )
    )


def _text_response(body: str, content_type: str) -> HttpResponse:
    response = HttpResponse(body, content_type=content_type)
    patch_cache_control(response, public=True, max_age=TEXT_FILE_MAX_AGE)
    return response


@require_safe
def sitemap(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    base = site_url()
    paths = ['/', '/faq', *(f'/apps/{app.slug}' for app in site_apps())]
    urls = '\n'.join(f'  <url><loc>{base}{path}</loc></url>' for path in paths)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f'{urls}\n</urlset>\n'
    )
    return _text_response(body, 'application/xml; charset=utf-8')


@require_safe
def robots(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    rules = '\n'.join(f'Disallow: {path}' for path in DISALLOWED_PATHS)
    body = f'User-Agent: *\n{rules}\n\nSitemap: {site_url()}/sitemap.xml\n'
    return _text_response(body, 'text/plain; charset=utf-8')


_favicon: bytes | None = None


@require_safe
def favicon(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    """`/favicon.ico` at the root, where browsers and crawlers look for it without being told."""
    global _favicon
    if _favicon is None:
        path = finders.find('web/images/favicon.ico')
        if not path:
            raise Http404('No favicon')
        with open(path, 'rb') as handle:
            _favicon = handle.read()
    response = HttpResponse(_favicon, content_type='image/x-icon')
    patch_cache_control(response, public=True, max_age=FAVICON_MAX_AGE)
    return response


def not_found(
    request: MaybeAuthenticatedHttpRequest, exception: Exception | None = None
) -> HttpResponse:
    """`handler404`: the website's look for a signed-out visitor, the apps' layout for a signed-in
    one (`web/not_found.html` picks). Never raises: a request with no usable user is signed out."""
    try:
        signed_in = request.user.is_authenticated
    except Exception:  # a broken session must not turn a 404 into a 500
        signed_in = False
    return render(request, 'web/not_found.html', _page_context(request, signed_in), status=404)
