"""What the two modules of shared note pages use (`views.public`, `views.encrypted_public`)."""

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.base import SessionBase
from django.http import HttpRequest, HttpResponse

from apps.accounts.models import User


class PublicHttpRequest(HttpRequest):
    """`HttpRequest` typed with the attributes the middleware add at runtime: a visitor has a
    `user` (anonymous, or signed in) and maybe a session."""

    session: SessionBase
    user: User | AnonymousUser


def private(response: HttpResponse) -> HttpResponse:
    """Mark an answer about one shared note as not cacheable, not to be sent as a referrer and not
    for search engines: the code in the address is the capability.

    The policy is `strict-origin`, not `no-referrer`: nothing but the site's origin is ever sent as a
    `Referer` (never the path, which holds the code: not to another site, and not on a same-site
    request either, such as a link in the note to `/s/...` or another `/n/...`, whose address nginx
    would write into its access log), but with `no-referrer` a browser sends `Origin: null` on a
    same-origin form POST (the Fetch spec), which Django's CSRF check refuses, so the page's own
    plain forms (Duplicate, the report form without JavaScript) would all fail with a 403. With
    `strict-origin` the `Origin` header is still the page's own origin, so CSRF keeps working
    (verified by the Playwright test)."""
    response['Cache-Control'] = 'no-store, private'
    response['Referrer-Policy'] = 'strict-origin'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    return response
