"""Typed `HttpRequest`s for views, shared by every app that serves logged-in pages."""

from collections.abc import Callable
from typing import Any

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.base import SessionBase
from django.http import HttpRequest

from apps.core.acting import Acting

from .models import User


class AuthenticatedHttpRequest(HttpRequest):
    """`HttpRequest` typed with the `.user` attribute `AuthenticationMiddleware` adds at runtime.

    `HttpRequest` itself doesn't declare `.user` -- `ty` has no equivalent of django-stubs' plugin
    to know middleware adds it. Narrowed to the concrete `User` (not unioned with `AnonymousUser`)
    because `@login_required` redirects anonymous requests before the view body runs. `session`
    (from `SessionMiddleware`) is declared for the same reason.
    """

    user: User
    session: SessionBase
    #: Who is signed in: the same as `user`, except while acting as another account (issue #422),
    #: when `user` is that account. Settings, billing and the apps use `user`; what belongs to the
    #: signed-in person themselves (feedback, signing out) uses this.
    real_user: User
    acting: Acting | None


class ActingHttpRequest(HttpRequest):
    """The request as `ActingMiddleware` sees it, before it knows who is signed in."""

    user: User | AnonymousUser
    real_user: User | AnonymousUser
    session: SessionBase
    acting: Acting | None
    acting_probe: Callable[[], Acting | None] | None
    auser: Callable[[], Any]


class MaybeAuthenticatedHttpRequest(HttpRequest):
    """Same as `AuthenticatedHttpRequest`, but for views that check `.is_authenticated` themselves
    instead of relying on `@login_required`, so `.user` may still be `AnonymousUser`.
    """

    user: User | AnonymousUser
    real_user: User | AnonymousUser
    session: SessionBase
