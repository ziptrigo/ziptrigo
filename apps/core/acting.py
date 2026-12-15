"""Acting on behalf of another account (issue #422), as `core` sees it.

A user can let another use some of their apps; the other then "acts as" them. The mechanism lives
in `apps.accounts` (the model and the middleware that swaps `request.user`); `core` can't import
it, so what the rest of the site needs to know is carried here, the way `request_channel` carries
the entry point of a request: a context variable the middleware sets for the duration of a
request and resets afterwards.

`current_apps()` is the set of product labels the acting user may use (`None` when nobody is
acting). `apps.core.products.products_for` reads it, so the header menu, the home page, the
document targets, the vendors' columns, cards and tabs and the Costs page all show only the
granted apps, with no change to any of them.

`Acting` is also set on the request (`request.acting`) for the templates (the banner, the account
menu) by `apps.core.context_processors.acting`.

The JWT API sets it too (`enter`), from `apps.accounts.auth`, when a client sends the act-as header.
"""

from collections.abc import Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Acting:
    """Who a request is being made for, while the signed-in user acts as someone else."""

    grant_id: str
    """The id of the grant (what a page remembers in `<html data-acting-as>`)."""

    label: str
    """The grantor's name, else their address: how the banner and messages call them."""

    apps: frozenset[str]
    """The product labels the grant allows."""


_current: ContextVar[Acting | None] = ContextVar('acting', default=None)


@contextmanager
def acting_as(acting: Acting | None) -> Generator[None]:
    """Run the block as a request made while acting as `acting` (`None`: not acting)."""
    token = _current.set(acting)
    try:
        yield
    finally:
        _current.reset(token)


def enter(acting: Acting | None) -> None:
    """Make the rest of the current context a request made while acting as `acting` (`None`: not
    acting), with no reset. For the JWT API's authentication (`apps.accounts.auth`), which decides
    inside Django Ninja's pipeline, before the endpoint runs, and has no block to wrap it in: the
    acting middleware runs every `/api/` request in a copy of the context
    (`contextvars.copy_context`), so the value never outlives the request, and the auth sets it
    (to `None` too) on every authenticated request. That copy ends when the response is returned:
    the body of a `StreamingHttpResponse` is read after it, so a streamed endpoint must not rely
    on this value while it yields."""
    _current.set(acting)


def current() -> Acting | None:
    return _current.get()


def is_acting() -> bool:
    return _current.get() is not None


def current_apps() -> frozenset[str] | None:
    """The product labels the request may use, `None` when nobody is acting (everything)."""
    acting = _current.get()
    return acting.apps if acting is not None else None


def allows(label: str) -> bool:
    """Whether the request may use the product `label`: always when nobody is acting."""
    apps = current_apps()
    return apps is None or label in apps


def keep_allowed(labels: Iterable[str]) -> list[str]:
    """`labels` without the ones the acting user may not use (unchanged when nobody acts)."""
    apps = current_apps()
    return [label for label in labels if apps is None or label in apps]


def for_request(request: object) -> Acting | None:
    """Who the page being rendered is shown for: `request.acting` while the middleware swapped the
    user, else, on a page it leaves alone (a public page, a shared link), what the session says
    (`request.acting_probe`, read lazily and once) so the page still draws the banner and hides what
    would act on the wrong account. `None` when nobody acts."""
    acting = getattr(request, 'acting', None)
    if acting is None:
        probe = getattr(request, 'acting_probe', None)
        if probe is not None:
            acting = probe()
    return acting
