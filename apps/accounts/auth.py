"""Authentication classes for the `/api/` endpoints of every app.

**Acting as another account** (issue #422, the API side). A client signed in as the delegate sends
`X-Act-As: <grant id>` (`services.delegation.ACT_AS_HEADER`) and every endpoint answers as the
grantor: `JWTAuth` / `AsyncJWTAuth` check the grant on every request with the website's rule
(`delegation.resolve`: accepted, not revoked, the token's user its delegate, both accounts active
with a confirmed email), refuse a path outside the granted apps' API prefixes
(`delegation.api_allows`), log the use (`delegation.record_api_use`) and return the **grantor**, so
`request.auth` -- what every endpoint reads -- is the grantor and credits, rate limits, settings and
data are theirs with no change to any app. `request.real_user` is the token's user, and
`apps.core.acting` carries the granted apps for core code (the vendors' usage columns).

Every refusal is a **403** `{"detail": ...}` (raised as `HttpError`, which Django Ninja's auth
runner answers through the API's exception handlers): `NO_GRANT_MESSAGE` for any grant that doesn't
work (unknown, malformed, not the caller's, revoked, either account no longer able to take part:
one message, so a grant id can't be probed), `refused_message` for a path the grant doesn't open.
`AdminAuth` refuses any request that carries the header. An empty header means "not acting".
"""

from typing import Any, cast

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from ninja.errors import HttpError
from ninja_jwt.authentication import AsyncJWTAuth as BaseAsyncJWTAuth
from ninja_jwt.authentication import JWTAuth as BaseJWTAuth
from ninja_jwt.exceptions import AuthenticationFailed

from apps.core import acting as core_acting

from .models import User
from .services import delegation
from .tokens import matches_password

NO_GRANT_MESSAGE = 'You can no longer act as this account.'
ADMIN_MESSAGE = "Staff endpoints can't be used while acting as another account."


def refused_message(label: str) -> str:
    return f"That isn't available while you act as {label}."


def act_as_header(request: HttpRequest) -> str:
    """The grant id the client asked to act under, `''` for none."""
    return (request.headers.get(delegation.ACT_AS_HEADER) or '').strip()


def resolve_acting(request: HttpRequest, user: User) -> tuple[User, core_acting.Acting | None]:
    """Who the request is answered as, and the switch it is made under (`None`: not acting), for a
    token of `user`. Raises `HttpError(403)` for a grant that doesn't work or a path it doesn't
    open. Sets `request.real_user` and `request.acting`; never touches the context variable (the
    caller does, in the context the endpoint will run in)."""
    req = cast(Any, request)
    req.real_user = user
    req.acting = None
    grant_id = act_as_header(request)
    if not grant_id:
        return user, None
    grant = delegation.resolve(user, grant_id)
    if grant is None:
        raise HttpError(403, NO_GRANT_MESSAGE)
    label = grant.grantor.name.strip() or grant.grantor.email
    apps = frozenset(grant.apps)
    if not delegation.api_allows(request.path_info, apps):
        raise HttpError(403, refused_message(label))
    delegation.record_api_use(grant)
    acting = core_acting.Acting(grant_id=str(grant.pk), label=label, apps=apps)
    req.acting = acting
    return grant.grantor, acting


class _PasswordBoundUserMixin:
    """Rejects a token issued before the user's password last changed (`tokens.PASSWORD_CLAIM`),
    so changing or resetting a password also revokes every API token issued under the old one."""

    def get_user(self, validated_token) -> User:
        user: User = super().get_user(validated_token)  # ty: ignore[missing-attribute]
        if not matches_password(validated_token, user):
            raise AuthenticationFailed('Token was issued before a password change')
        return user


class JWTAuth(_PasswordBoundUserMixin, BaseJWTAuth):
    """JWT-based authentication for users with status check.

    `ninja_jwt`'s `authenticate` raises `InvalidToken`/`AuthenticationFailed` (e.g. a malformed,
    expired or unrecognised token) rather than returning `None`. Django Ninja's auth contract is
    the reverse: an auth callable signals "not authenticated" by returning `None`, which
    `Operation._run_authentication` turns into a 401; any exception it doesn't otherwise recognise
    falls through to the generic handler, which is a 500 in production. Catching it here restores
    the documented "bad token -> 401" contract instead of a 500 on every malformed Authorization
    header.
    """

    def authenticate(self, request: HttpRequest, token: str) -> User | None:
        try:
            user: User | None = super().authenticate(request, token)
        except AuthenticationFailed:
            return None

        if user is None:
            return None

        if user.status != User.STATUS_ACTIVE:
            return None

        answered_as, acting = resolve_acting(request, user)
        core_acting.enter(acting)
        return answered_as


class AsyncJWTAuth(_PasswordBoundUserMixin, BaseAsyncJWTAuth):
    """`JWTAuth` for async endpoints."""

    async def authenticate(self, request: HttpRequest, token: str) -> User | None:
        try:
            user: User | None = await super().authenticate(request, token)
        except AuthenticationFailed:
            return None

        if user is None:
            return None

        if user.status != User.STATUS_ACTIVE:
            return None

        # The grant is read in a thread; the context variable is set here, in the context the
        # endpoint runs in.
        answered_as, acting = await sync_to_async(resolve_acting)(request, user)
        core_acting.enter(acting)
        return answered_as


class AdminAuth(JWTAuth):
    """JWT authentication that also requires admin (staff) privileges. Never while acting as
    another account: a request that carries the act-as header is refused (403) before the token is
    even read."""

    def authenticate(self, request: HttpRequest, token: str) -> User | None:
        if act_as_header(request):
            raise HttpError(403, ADMIN_MESSAGE)
        user: User | None = super().authenticate(request, token)

        if user is None:
            return None

        if not user.is_staff:
            return None

        return user
