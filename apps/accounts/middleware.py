"""Middleware that makes Django's current time zone, and the site's date and time formats, the
signed-in user's (issues #177 and #245), the one that asks a signed-in user to accept the current
terms (issue #96) and the one that lets a user act as another account (issue #422)."""

import contextvars
from collections.abc import Callable
from functools import cache
from typing import cast
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, ResolverMatch, resolve, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from apps.core import acting as core_acting
from apps.core import datetime_format
from apps.core.htmx import is_htmx

from .http import ActingHttpRequest
from .models import User
from .services import delegation, terms
from .services.timezones import user_tz

#: What the acting middleware leaves alone besides `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`:
#: the end-to-end test helpers.
ACTING_EXEMPT_PREFIXES = ('/__e2e__/',)

#: The header every htmx request carries (and the hidden field every POST form, `acting_as`): the
#: grant the page was rendered under, `''` when it was not acting. A mismatch with the session
#: means the page is out of date (see `ActingMiddleware`). A request without it is allowed.
ACTING_HEADER = 'X-Acting-As'
ACTING_FIELD = 'acting_as'

#: Views a user acting as another may open whatever the grant (everything else is the granted
#: apps' own namespaces, `feedback`, and `vendors` while Receipts or W-9 Tracker is granted).
ACTING_ALLOWED_VIEWS = frozenset(
    {
        'core:home',
        'core:privacy',
        'core:terms',
        'billing:costs',
        'accounts:acting-start',
        'accounts:acting-stop',
        'accounts:logout',
    }
)
#: Views that are never refused, stale or not, and never swapped: the way out. Signing out and
#: stopping always work, whatever state the switch is in (a revoked grant, a page left open in
#: another tab): the views end the switch themselves and run as the signed-in person.
ACTING_NEVER_REFUSED = frozenset({'accounts:logout', 'accounts:acting-stop'})
#: Pages reached from an emailed link, a token or a sign-in provider. They work from the token or the
#: real session, never as the account being acted as, so they end the switch and run as the real
#: user instead of being refused. (`accounts:terms-accept` does too, but see `ActingMiddleware`:
#: while the real user still has to accept, it is left alone and the switch resumes after.)
ACTING_ENDS_ON_VIEWS = frozenset(
    {
        'accounts:login',
        'accounts:login-code',
        'accounts:login-code-verify',
        'accounts:login-link',
        'accounts:register',
        'accounts:created',
        'accounts:forgot-password',
        'accounts:reset-password',
        'accounts:confirm-email',
        'accounts:resend-confirmation',
        'accounts:email-confirmation-expired',
        'accounts:email-confirmed',
        'accounts:terms-accept',
    }
)
ACTING_ENDS_ON_NAMESPACES = frozenset({'google_auth', 'microsoft_auth'})
#: Only these change anything, so only these are checked for a stale page (a GET with an old
#: header would otherwise make htmx's background fetches, such as the bell's, refresh in a loop).
UNSAFE_METHODS = frozenset({'POST', 'PUT', 'PATCH', 'DELETE'})
FORM_CONTENT_TYPES = frozenset({'application/x-www-form-urlencoded', 'multipart/form-data'})
#: Apps that use the shared vendors: either one granted lets the vendors pages open.
VENDOR_APPS = delegation.VENDOR_APPS
#: Where the JWT API is mounted: acting there is the API's own (`apps.accounts.auth`, the act-as
#: header), never the session's switch.
API_PREFIX = '/api/'
STALE_MESSAGE = 'This page was out of date, so nothing was changed.'


class TimezoneMiddleware:
    """Activate the signed-in user's time zone and display formats for the request, UTC
    (`TIME_ZONE`) and the fixed public wording (`datetime_format.PUBLIC`) for anyone else.

    While the zone is active, `{{ value|date }}`, `localtime()`, `localdate()`, `make_aware()` and
    `{% now %}` use the user's zone, so every product's timestamps render in local time; while the
    formats are active, `{{ value|fdate }}` and friends write the user's date order and clock. Both
    deactivate again once the response is built, so a worker thread never carries one user's zone
    or formats into the next request. (A streamed response is read after that and sees UTC and the
    public wording.)

    The JWT API has no session, so it stays on `TIME_ZONE` and `PUBLIC`; its values are explicit
    ISO 8601 anyway. Must sit after `AuthenticationMiddleware`, which sets `request.user`.

    Reading `request.user` loads the session and the user, so a path under one of
    `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (the public redirects, downloads, static files and
    the API) never touches it and stays on `TIME_ZONE` and `PUBLIC`: that is how a public page
    shows `Nov 5, 2026` to everyone, a signed-in owner included.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        prefixes = tuple(getattr(settings, 'TIMEZONE_MIDDLEWARE_SKIP_PREFIXES', ()))
        if prefixes and request.path.startswith(prefixes):
            timezone.deactivate()
            datetime_format.deactivate()
            return self.get_response(request)
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            timezone.activate(user_tz(user))
            datetime_format.activate(datetime_format.formats_for(user))
        else:
            timezone.deactivate()
            datetime_format.deactivate()
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()
            datetime_format.deactivate()


#: Paths the terms gate never touches, besides `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (the
#: public links, static files, the JWT API, the service worker): the admin (staff must never be
#: locked out of it) and the end-to-end test helpers.
#: The website's pages (issue #450) are public, like the two documents: `/` is not here, as it is the
#: apps' home for a signed-in user.
TERMS_GATE_EXEMPT_PREFIXES = (
    '/admin/',
    '/__e2e__/',
    '/faq',
    '/apps/',
    '/sitemap.xml',
    '/robots.txt',
    '/favicon.ico',
)


@cache
def _terms_gate_open_paths() -> frozenset[str]:
    """Pages a user with acceptance pending can still open: the accept page itself, sign-out, the
    two documents, and the browser's time zone detection (a background POST on every first page of
    a session, which a redirect would break for no benefit)."""
    return frozenset(
        reverse(name)
        for name in (
            'accounts:terms-accept',
            'accounts:logout',
            'accounts:acting-stop',
            'accounts:timezone',
            'core:privacy',
            'core:terms',
        )
    )


class TermsAcceptanceMiddleware:
    """Send a signed-in user who has not accepted the current Terms of Use and Privacy Policy to
    the accept page (issue #96), whatever they open, until they accept.

    That covers an account made by "Sign up with Google/Microsoft" (which never sees the sign-up
    form's checkbox), accounts older than the feature and every account after
    `apps.core.legal.TERMS_VERSION` is bumped. Web sessions only: `/api/` (JWT) is skipped, and so
    are the public pages a visitor reaches (`/go/`, `/s/`, `/t/`, the two documents).

    A page request is redirected with `next` set to where it was going (a GET only). An htmx
    request gets an empty 204 with `HX-Redirect`, so the accept page is never swapped into a list;
    when it comes *from* the accept page (the header's notification bell polling) the 204 carries
    no redirect, which would reload the page under the user. Must sit after
    `AuthenticationMiddleware`.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        path = request.path
        skip = tuple(getattr(settings, 'TIMEZONE_MIDDLEWARE_SKIP_PREFIXES', ()))
        if path.startswith(skip + TERMS_GATE_EXEMPT_PREFIXES) or path in _terms_gate_open_paths():
            return self.get_response(request)
        # The real user, never the account a delegate is acting as: A accepts nothing for B, and B's
        # acceptance is not A's (issue #422).
        user = getattr(request, 'real_user', None) or getattr(request, 'user', None)
        if user is None or not user.is_authenticated or not terms.needs_acceptance(user):
            return self.get_response(request)

        accept_url = reverse('accounts:terms-accept')
        if is_htmx(request):
            answer = HttpResponse(status=204)
            if urlsplit(request.headers.get('HX-Current-URL', '')).path != accept_url:
                answer['HX-Redirect'] = accept_url
            return answer
        if request.method == 'GET':
            return redirect(f'{accept_url}?{urlencode({"next": request.get_full_path()})}')
        return redirect(accept_url)


def acting_allows(match: ResolverMatch, apps: frozenset[str]) -> bool:
    """Whether a user acting under a grant of `apps` may open the view `match`: the home page, the
    legal pages, the Costs page, switching and signing out, the feedback page, the granted
    products' own pages and the shared vendors' pages while a product that uses them is granted.
    Everything else -- the account pages, notifications, push, the data export, the credits pages,
    the admin, the apps that were not granted -- is refused."""
    if match.view_name in ACTING_ALLOWED_VIEWS:
        return True
    app = match.app_name
    if app in ('feedback', 'web') or (app and app in apps):
        return True
    return app == 'vendors' and bool(apps & VENDOR_APPS)


class ActingMiddleware:
    """Make `request.user` the account the signed-in user is acting as (issue #422).

    The switch is in the session (`services.delegation.SESSION_KEY`). While it is on, the request
    is checked **every time**: the grant must still be accepted and not revoked, belong to the
    signed-in user, and both accounts must be active with a confirmed email; otherwise the switch
    ends (a message says so) and the request is answered like a refused page (below), never carried
    out. Then `request.user` (and `request.auser`) become the grantor for the rest of the stack, so
    views, queries, rate limits, credits, time zone and formats are the grantor's with no change to
    any app; `request.real_user` is who is signed in (also set, to the same user, when nobody
    acts), and `apps.core.acting` carries the granted apps so core code can filter without
    importing this app.

    Only the granted apps' pages open (`acting_allows`). A refused page is answered with a
    redirect to the home page and a message for a plain GET, `HX-Redirect` for htmx, a 303 to the
    home page for a form post and a 403 (JSON) for a script's request. A **write** (POST, PUT,
    PATCH, DELETE) that names the grant its page was rendered under (`X-Acting-As`, added by
    `core/js/acting.js` to every same-origin htmx, `fetch` and XHR request, or the `acting_as` field
    of a form) and does not match the session -- the person stopped acting, or switched, in another
    tab -- is refused the same way and changes nothing (htmx is told to reload the page). A read
    changes nothing, so it is never checked.

    **Never refused: the way out** (`ACTING_NEVER_REFUSED`: signing out and stopping) and the pages
    reached from a token or a provider (`ACTING_ENDS_ON_VIEWS`: sign-in, email confirmation,
    password reset, the terms page): the first run as the real user whatever the switch's state (their
    views end it), the second end the switch and run as the real user.

    The JWT API (`/api/`) is never swapped by the session: an API client acts with the act-as
    header, which `apps.accounts.auth` checks; its requests run in a copy of the context so what
    that auth sets in `apps.core.acting` ends with the request. Public pages are not swapped
    either: paths under
    `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (and the test helpers' and media's) are left
    alone, so they are served for the signed-in user as before. They still **show** the switch
    (`request.acting_probe`, which the context processors read lazily), so a page rendered there
    draws the banner and no bell. A user who has yet to accept the current terms is not swapped
    (the terms gate then asks *them*, never the grantor): they accept on their own account and the
    switch resumes. Sits after `AuthenticationMiddleware` and `MessageMiddleware` and before
    `TimezoneMiddleware`.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        req = cast(ActingHttpRequest, request)
        # Lazy: nothing is read until a view or this middleware asks.
        req.real_user = req.user
        req.acting = None
        req.acting_probe = None
        if req.path_info.startswith(API_PREFIX):
            # The JWT API decides acting in its own authentication (`apps.accounts.auth`), which
            # sets `apps.core.acting` with no block to reset it in: a copy of the context keeps the
            # value to this request.
            return contextvars.copy_context().run(self.get_response, req)
        if self._left_alone(req.path):
            req.acting_probe = self._probe_for(req)
            return self.get_response(req)

        grant_id = req.session.get(delegation.SESSION_KEY)
        unsafe = req.method in UNSAFE_METHODS
        if grant_id is None and not unsafe:
            return self.get_response(req)

        match = self._match(req)
        name = match.view_name if match is not None else ''
        if name in ACTING_NEVER_REFUSED:
            return self.get_response(req)
        real = cast(User, req.real_user)
        if grant_id is None:
            # Nobody acts: a write from a page rendered while acting is stale.
            if real.is_authenticated and self._claimed(req):
                return self._stale(req)
            return self.get_response(req)

        if not real.is_authenticated:
            delegation.end_switch(req.session)
            return self.get_response(req)
        if self._ends_switch(match, real):
            delegation.end_switch(req.session)
            return self.get_response(req)
        grant = delegation.resolve(real, grant_id)
        if grant is None:
            delegation.end_switch(req.session)
            messages.info(req, 'The apps you were using are no longer shared with you.')
            return self._refuse(req)
        if terms.needs_acceptance(real):
            # The terms gate (after this middleware) asks the real user, as themselves.
            return self.get_response(req)
        if unsafe:
            claimed = self._claimed(req)
            if claimed is not None and claimed != str(grant.pk):
                return self._stale(req)

        label = grant.grantor.name.strip() or grant.grantor.email
        apps = frozenset(grant.apps)
        if match is not None and not acting_allows(match, apps):
            if match.app_name == 'billing':
                messages.info(req, f'Only {label} can add credits.')
            else:
                messages.info(req, f"That page isn't available while you use {label}'s apps.")
            return self._refuse(req)

        delegation.touch(req.session)
        grantor = grant.grantor
        req.user = grantor

        async def auser():
            return grantor

        req.auser = auser
        req.acting = core_acting.Acting(grant_id=str(grant.pk), label=label, apps=apps)
        with core_acting.acting_as(req.acting):
            return self.get_response(req)

    @staticmethod
    def _left_alone(path: str) -> bool:
        prefixes = tuple(getattr(settings, 'TIMEZONE_MIDDLEWARE_SKIP_PREFIXES', ()))
        prefixes += ACTING_EXEMPT_PREFIXES + (settings.MEDIA_URL,)
        return path.startswith(prefixes)

    @staticmethod
    def _ends_switch(match: ResolverMatch | None, real: User) -> bool:
        """Whether this page ends the switch and runs as the real user (a landing page of a link,
        a token or a provider). The terms page does too, except while the real user still has to
        accept: they accept as themselves and the switch resumes."""
        if match is None:
            return False
        if match.view_name == 'accounts:terms-accept':
            return not terms.needs_acceptance(real)
        return (
            match.view_name in ACTING_ENDS_ON_VIEWS or match.app_name in ACTING_ENDS_ON_NAMESPACES
        )

    @staticmethod
    def _probe_for(request: ActingHttpRequest) -> Callable[[], core_acting.Acting | None]:
        """What a left-alone page (public, API) shows of the switch without swapping anything: the
        session's grant, resolved once and only when a template asks (`apps.core.acting.
        for_request`). `None` when nobody acts or the grant is no longer valid (the next page that
        is not left alone ends the switch and says so)."""
        cache: list[core_acting.Acting | None] = []

        def probe() -> core_acting.Acting | None:
            if cache:
                return cache[0]
            found: core_acting.Acting | None = None
            grant_id = request.session.get(delegation.SESSION_KEY)
            real = request.real_user
            if grant_id is not None and real.is_authenticated:
                grant = delegation.resolve(cast(User, real), grant_id)
                if grant is not None:
                    found = core_acting.Acting(
                        grant_id=str(grant.pk),
                        label=grant.grantor.name.strip() or grant.grantor.email,
                        apps=frozenset(grant.apps),
                    )
            cache.append(found)
            return found

        return probe

    @staticmethod
    def _claimed(request: ActingHttpRequest) -> str | None:
        """The grant the page said it was rendered under (`''` for none), or `None` when the request
        does not say (no JavaScript, or a request that is not from a page). Only a write is asked,
        and a body is read only for a form post of a signed-in user."""
        header = request.headers.get(ACTING_HEADER)
        if header is not None:
            return header.strip()
        if request.method == 'POST' and request.content_type in FORM_CONTENT_TYPES:
            field = request.POST.get(ACTING_FIELD)
            if field is not None:
                return field.strip()
        return None

    @staticmethod
    def _match(request: ActingHttpRequest) -> ResolverMatch | None:
        try:
            return resolve(request.path_info, urlconf=getattr(request, 'urlconf', None))
        except Resolver404:
            return None

    @staticmethod
    def _is_navigation(request: ActingHttpRequest) -> bool:
        """Whether the request is the browser itself loading a page or submitting a form (so a
        redirect is the right answer), not a script's `fetch` (which wants a status and JSON)."""
        mode = request.headers.get('Sec-Fetch-Mode')
        if mode:
            return mode == 'navigate'
        if request.headers.get('X-Requested-With'):
            return False
        return request.content_type in FORM_CONTENT_TYPES and 'json' not in request.headers.get(
            'Accept', ''
        )

    @staticmethod
    def _see_other(url: str) -> HttpResponse:
        answer = HttpResponseRedirect(url)
        answer.status_code = 303
        return answer

    @classmethod
    def _refuse(cls, request: ActingHttpRequest) -> HttpResponse:
        """A page that may not open: the home page with the message (GET), a redirect for htmx, a
        303 to the home page for a form post, a 403 for a script's request."""
        home = reverse('core:home')
        if is_htmx(request):
            answer = HttpResponse(status=204)
            answer['HX-Redirect'] = home
            return answer
        if request.method in ('GET', 'HEAD'):
            return redirect(home)
        if cls._is_navigation(request):
            return cls._see_other(home)
        return JsonResponse({'error': 'Not available.'}, status=403)

    @classmethod
    def _stale(cls, request: ActingHttpRequest) -> HttpResponse:
        """The page was rendered under another switch than the session's now: nothing is done."""
        messages.error(request, STALE_MESSAGE)
        if is_htmx(request):
            answer = HttpResponse(status=204)
            answer['HX-Refresh'] = 'true'
            return answer
        if not cls._is_navigation(request):
            return JsonResponse({'error': STALE_MESSAGE}, status=403)
        referer = request.headers.get('Referer', '')
        if referer and url_has_allowed_host_and_scheme(
            referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return cls._see_other(referer)
        return cls._see_other(reverse('core:home'))
