"""Which product apps a user sees, and in what order (issue #246).

Stored on the user as `app_order` and `hidden_apps` (lists of product labels). `core` reads them
back in `apps.core.products.products_for`; this module is the one place they are written (the web
form through `set_app_preferences`, the JWT API through `update_app_preferences`, issue #425) and
the one place the JWT API reads them back (`stored_app_preferences`).
"""

from collections.abc import Iterable

from django.db import transaction

from apps.core.products import get_products

from ..models import User


def _registered() -> list[str]:
    """The labels of the registered products, in registry order."""
    return [product.label for product in get_products()]


def set_app_preferences(user: User, order: Iterable[str], enabled: Iterable[str]) -> None:
    """Save `order` (the user's order of the product labels) and switch off what `enabled` omits.

    `enabled` is the labels switched on. A product the caller's `order` doesn't list (added since
    its page was rendered) is never hidden by being missing from `enabled`: only labels in `order`
    can be switched off, and with an empty `order` every product not in `enabled` is. The caller
    has validated the labels (`apps.accounts.forms.AppsForm`); an unknown one is a bug and raises
    `ValueError` rather than being stored. Repeats count once, and a registered product missing
    from `order` goes last in registry order, so the stored order always lists every product.
    Switched-off apps keep their place, so switching one back on puts it where it was.
    """
    registered = _registered()
    known = set(registered)
    ordered = list(dict.fromkeys(order))
    enabled_set = set(enabled)
    unknown = (set(ordered) | enabled_set) - known
    if unknown:
        raise ValueError(f'Unknown apps: {sorted(unknown)!r}')
    hidden_set = known - enabled_set
    if ordered:
        hidden_set &= set(ordered)
    _store(user, ordered, hidden_set, registered)


def _complete(order: list[str], registered: list[str]) -> list[str]:
    """`order` followed by every registered product it lacks, in registry order."""
    listed = set(order)
    return order + [label for label in registered if label not in listed]


def _store(user: User, ordered: list[str], hidden_set: set[str], registered: list[str]) -> None:
    """Write `ordered` (completed with the products it lacks) and, in that order, the labels of
    `hidden_set` that it holds to `user`."""
    ordered = _complete(ordered, registered)
    user.app_order = ordered
    user.hidden_apps = [label for label in ordered if label in hidden_set]
    user.save(update_fields=['app_order', 'hidden_apps', 'updated_at'])


def _registered_labels(value: object, registered: list[str] | None = None) -> list[str]:
    """`value` as a list of registered product labels, each once, in the order given.

    Anything else is left out: a value that is no list, an item that is no string, a label that
    is no longer a registered product. `registered` is the registry's labels when the caller
    already has them.
    """
    if not isinstance(value, (list, tuple)):
        return []
    known = set(_registered() if registered is None else registered)
    return [
        label
        for label in dict.fromkeys(item for item in value if isinstance(item, str))
        if label in known
    ]


def stored_app_preferences(user: User) -> tuple[list[str], list[str]]:
    """The user's `(app_order, hidden_apps)` as `GET /api/account` shows them (issue #425).

    Read the way `apps.core.products.products_for` reads them: only registered labels, each
    once. Nothing is added: a user who never chose has two empty lists (registry order, every app
    on), and a product registered since they saved is simply not listed (it counts as last and
    on, as everywhere else).
    """
    registered = _registered()
    return (
        _registered_labels(user.app_order, registered),
        _registered_labels(user.hidden_apps, registered),
    )


def update_app_preferences(
    user: User, *, order: Iterable[str] | None = None, hidden: Iterable[str] | None = None
) -> bool:
    """Apply the `app_order` and/or `hidden_apps` of a `PUT /api/account` (issue #425).

    `None` leaves that list as it is. A label that is not a registered product is **ignored**
    (a phone may hold one for a retired product, or lack one for a new product), never an error,
    and a repeat counts once. The listed `order` is the order, and a registered product it leaves
    out goes last in registry order, as on the web (so `[]` means registry order, and the stored
    order always lists every product). `hidden` is exactly what is switched off, **whether or not
    the label is in the order**; a product in neither list is shown. With only `order`, the apps
    already switched off stay off; with only `hidden`, the current order is kept.

    The list that isn't sent is read **under a row lock** (`select_for_update` in a short
    transaction, no other lock held), not from the `user` the request loaded at its start, so a
    change made meanwhile (the account page, another client) is merged with, never reverted. The
    `user` instance is brought in step with what is stored.

    Returns whether anything was written: the same lists are not saved again.
    """
    if order is None and hidden is None:
        return False
    registered = _registered()
    with transaction.atomic():
        stored = User.objects.select_for_update().only('app_order', 'hidden_apps').get(pk=user.pk)
        user.app_order = stored.app_order
        user.hidden_apps = stored.hidden_apps
        current_order = _registered_labels(stored.app_order, registered)
        current_hidden = _registered_labels(stored.hidden_apps, registered)
        new_order = current_order if order is None else _registered_labels(list(order), registered)
        new_hidden = set(
            current_hidden if hidden is None else _registered_labels(list(hidden), registered)
        )
        completed = _complete(new_order, registered)
        unchanged = (
            completed == current_order
            and [label for label in completed if label in new_hidden] == current_hidden
        )
        if unchanged:
            return False
        _store(user, new_order, new_hidden, registered)
    return True
