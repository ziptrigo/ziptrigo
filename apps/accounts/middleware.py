"""Middleware that makes Django's current time zone, and the site's date and time formats, the
signed-in user's (issues #177 and #245), the one that asks a signed-in user to accept the current
terms (issue #96) and the one that lets a user act as another account (issue #422)."""

from collections.abc import Callable
from functools import cache
from typing import cast
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest, HttpResponse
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
#: Apps that use the shared vendors: either one granted lets the vendors pages open.
VENDOR_APPS = frozenset({'receipts', 'w9'})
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
TERMS_GATE_EXEMPT_PREFIXES = ('/admin/', '/__e2e__/')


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
    if app == 'feedback' or (app and app in apps):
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
    redirect to the home page and a message for a plain GET, `HX-Redirect` for htmx and a 403 for
    anything else (a POST, JSON). A request that names the grant its page was rendered under
    (`X-Acting-As`, or the `acting_as` field of a form) and does not match the session -- the person
    stopped acting, or switched, in another tab -- is refused the same way and changes nothing
    (htmx is told to reload the page).

    Public pages and the JWT API never see any of it: paths under
    `settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (and the test helpers' and media's) are left
    alone, so they are served for the signed-in user as before. A user who has yet to accept the
    current terms is not swapped (the terms gate then asks *them*, never the grantor): they accept
    on their own account and the switch resumes. Sits after `AuthenticationMiddleware` and
    `MessageMiddleware` and before `TimezoneMiddleware`.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]):
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        req = cast(ActingHttpRequest, request)
        # Lazy: nothing is read until a view or this middleware asks.
        req.real_user = req.user
        req.acting = None
        if self._left_alone(req.path):
            return self.get_response(req)

        grant_id = req.session.get(delegation.SESSION_KEY)
        claimed = self._claimed(req)
        if grant_id is None:
            if claimed and req.user.is_authenticated:
                return self._stale(req)
            return self.get_response(req)

        real = cast(User, req.real_user)
        if not real.is_authenticated:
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
        if claimed is not None and claimed != str(grant.pk):
            return self._stale(req)

        label = grant.grantor.name.strip() or grant.grantor.email
        apps = frozenset(grant.apps)
        match = self._match(req)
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
    def _claimed(request: ActingHttpRequest) -> str | None:
        """The grant the page said it was rendered under (`''` for none), or `None` when the request
        does not say (no JavaScript, or a request that is not from a page)."""
        header = request.headers.get(ACTING_HEADER)
        if header is not None:
            return header.strip()
        if request.method == 'POST':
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
    def _refuse(request: ActingHttpRequest) -> HttpResponse:
        """A page that may not open: the home page with the message (GET), a redirect for htmx, a
        403 for the rest."""
        home = reverse('core:home')
        if is_htmx(request):
            answer = HttpResponse(status=204)
            answer['HX-Redirect'] = home
            return answer
        if request.method in ('GET', 'HEAD'):
            return redirect(home)
        return HttpResponse('Not available.', status=403, content_type='text/plain')

    @staticmethod
    def _stale(request: ActingHttpRequest) -> HttpResponse:
        """The page was rendered under another switch than the session's now: nothing is done."""
        messages.error(request, STALE_MESSAGE)
        if is_htmx(request):
            answer = HttpResponse(status=204)
            answer['HX-Refresh'] = 'true'
            return answer
        referer = request.headers.get('Referer', '')
        if referer and url_has_allowed_host_and_scheme(
            referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()
        ):
            return redirect(referer)
        return redirect(reverse('core:home'))
