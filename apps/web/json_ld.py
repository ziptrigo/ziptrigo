"""schema.org structured data (JSON-LD) built from the website's own content, for search engines.

Every URL is absolute (`site_url`, from `BASE_URL`). The FAQ's `FAQPage` is built here too, from the
same text the page shows.
"""

from typing import Any

from .content.apps import WebApp
from .content.faq import FAQS


def organization_id(site_url: str) -> str:
    return f'{site_url}/#organization'


def website_id(site_url: str) -> str:
    return f'{site_url}/#website'


def organization(site_url: str, logo_url: str) -> dict[str, Any]:
    """The organization behind the site. The home page and every app page include this same node
    (validators read one page at a time), and parsers merge them by `@id`."""
    return {
        '@type': 'Organization',
        '@id': organization_id(site_url),
        'name': 'ZipTrigo',
        'url': f'{site_url}/',
        'logo': logo_url,
    }


def home_json_ld(site_url: str, logo_url: str) -> dict[str, Any]:
    """The home page: the organization behind the site, and the site, published by it."""
    return {
        '@context': 'https://schema.org',
        '@graph': [
            organization(site_url, logo_url),
            {
                '@type': 'WebSite',
                '@id': website_id(site_url),
                'name': 'ZipTrigo',
                'url': f'{site_url}/',
                'publisher': {'@id': organization_id(site_url)},
            },
        ],
    }


def app_json_ld(
    app: WebApp,
    name: str,
    site_url: str,
    description: str,
    logo_url: str,
    static_url,
) -> dict[str, Any]:
    """One app's page as a `SoftwareApplication`. The apps run in the browser, and creating an
    account and using the free parts costs nothing (credits are only for some things), so the offer
    is 0. `static_url` turns a path under `static/` into an absolute URL."""
    shots = [static_url(shot.src) for shot in app.screenshots]
    first = app.screenshots[0] if app.screenshots else None
    data: dict[str, Any] = {
        '@context': 'https://schema.org',
        '@type': 'SoftwareApplication',
        'name': name,
        'description': description,
        'url': f'{site_url}/apps/{app.slug}',
        'applicationCategory': app.category,
        'operatingSystem': 'Web',
        'offers': {'@type': 'Offer', 'price': '0', 'priceCurrency': 'USD'},
    }
    if first:
        # `image` is a picture, so an animated first screenshot gives its still frame.
        data['image'] = static_url(first.still_src or first.src)
        data['screenshot'] = shots
    data['isPartOf'] = {'@id': website_id(site_url)}
    data['publisher'] = organization(site_url, logo_url)
    return data


def faq_json_ld() -> dict[str, Any]:
    """The FAQ as `FAQPage` structured data, with the same text the page shows."""
    return {
        '@context': 'https://schema.org',
        '@type': 'FAQPage',
        'mainEntity': [
            {
                '@type': 'Question',
                'name': item.question,
                'acceptedAnswer': {'@type': 'Answer', 'text': item.answer},
            }
            for item in FAQS
        ],
    }
