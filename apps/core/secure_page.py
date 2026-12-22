"""Pages where a password that decrypts something is typed, or what it decrypts is shown (issue #468).

Any script running on such a page can read both, so the page may only run this site's own files:
`@secure_page` sends a Content-Security-Policy that has the browser refuse everything else, and the
template extends `core/secure.html`, which loads nothing from a CDN (unlike `core/base.html`).

The policy, and why:

- `default-src 'none'`: what isn't listed is refused, frames, media and workers included.
- `script-src 'self'`: only files of this site, no inline script and no `eval`. `style-src 'self'`: the
  same for styles, so a `style="..."` attribute is refused too (use a class, or `hidden`).
- `img-src 'self' data:`: the icons drawn in `core/css/site.css` are `data:` images.
- `connect-src 'self'`, `form-action 'self'`: no request and no form goes to another site. That is a
  second line only: a script that did run could still leave for an address with a secret in it, which
  no policy stops. What counts is that no foreign script runs. `base-uri 'none'` keeps an injected `<base>` from redirecting the relative addresses.
- `frame-ancestors 'none'`: no other page can put this one in a frame and listen or draw over it.
- Trusted Types with no policy allowed: `innerHTML` and the like throw, so decrypted text can only be
  shown as text (`textContent`). Browsers without it ignore the line.

`no-store` keeps the page out of caches. This doesn't protect from the server itself: whoever can
change the site can change these files.
"""

from collections.abc import Callable
from functools import wraps

from django.http import HttpRequest, HttpResponse

POLICY: dict[str, str] = {
    'default-src': "'none'",
    'script-src': "'self'",
    'style-src': "'self'",
    'font-src': "'self'",
    'img-src': "'self' data:",
    'connect-src': "'self'",
    'form-action': "'self'",
    'base-uri': "'none'",
    'frame-ancestors': "'none'",
    'require-trusted-types-for': "'script'",
    'trusted-types': "'none'",
}
CONTENT_SECURITY_POLICY = '; '.join(f'{name} {value}' for name, value in POLICY.items())


def secure_headers(response: HttpResponse) -> HttpResponse:
    """Put the policy (and `no-store`) on a response. A page's own `Cache-Control` and
    `Referrer-Policy` are left alone."""
    response['Content-Security-Policy'] = CONTENT_SECURITY_POLICY
    response['X-Frame-Options'] = 'DENY'
    response.setdefault('Cache-Control', 'no-store, private')
    return response


def secure_page(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Decorate every view that renders a template of the `core/secure.html` layout."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args, **kwargs) -> HttpResponse:
        return secure_headers(view(request, *args, **kwargs))

    return wrapper
