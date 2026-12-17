"""`X-Robots-Tag: noindex, nofollow` on every public `/t/` answer (issue #430).

The website's robots.txt leaves the public capability-link pages crawlable on purpose: a `Disallow`
would hide this header and let a bare URL be indexed. `download_urls.py` wraps every route it
mounts with `noindex`, so a new route is covered without anyone remembering; the wrapper sits
outside the view's own decorators, so a 405 from `require_GET` carries the header too.
"""

from collections.abc import Callable
from functools import wraps

from django.http import HttpResponseBase

ROBOTS_VALUE = 'noindex, nofollow'
MARKER = 'noindex_applied'


def noindex(view: Callable[..., HttpResponseBase]) -> Callable[..., HttpResponseBase]:
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response['X-Robots-Tag'] = ROBOTS_VALUE
        return response

    setattr(wrapper, MARKER, True)
    return wrapper
