"""Which hosts are "this site" (issue #430).

The site moved from `app.ziptrigo.com` to `ziptrigo.com`. Links already stored in user text (a
task description, a note, a short link's destination) and codes already printed still name the old
host, which keeps forwarding for a while. `settings.BASE_URL` is the host the site builds links
with; `settings.LEGACY_BASE_URLS` (a list of `scheme://host`, empty by default) are the old ones.
Anything that *recognises* a link as this site's treats both as the site; anything that *builds* a
link uses `BASE_URL` only.

Read at call time (never at import), so a test overriding the settings is seen at once.
"""

from functools import lru_cache
from urllib.parse import urlsplit

from django.conf import settings


@lru_cache(maxsize=16)
def _authorities(urls: tuple[str, ...]) -> frozenset[str]:
    found = set()
    for url in urls:
        try:
            netloc = urlsplit(url).netloc.lower()
        except ValueError:
            continue
        if netloc:
            found.add(netloc)
    return frozenset(found)


def legacy_authorities() -> frozenset[str]:
    """Lower-cased `host[:port]` of every old host (`LEGACY_BASE_URLS`)."""
    return _authorities(tuple(getattr(settings, 'LEGACY_BASE_URLS', None) or ()))


def site_authorities() -> frozenset[str]:
    """`legacy_authorities()` plus `BASE_URL`'s own."""
    return _authorities((getattr(settings, 'BASE_URL', ''),)) | legacy_authorities()


def legacy_hostnames() -> frozenset[str]:
    """The old hosts without a port, lower-cased."""
    names = set()
    for netloc in legacy_authorities():
        try:
            host = urlsplit(f'//{netloc}').hostname
        except ValueError:
            continue
        if host:
            names.add(host)
    return frozenset(names)


def site_hostnames() -> frozenset[str]:
    """The hosts of `BASE_URL` and the old ones, without ports, lower-cased."""
    names = set(legacy_hostnames())
    try:
        host = urlsplit(getattr(settings, 'BASE_URL', '')).hostname
    except ValueError:
        host = None
    if host:
        names.add(host.lower())
    return frozenset(names)
