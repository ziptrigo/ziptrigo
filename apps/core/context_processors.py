from django.http import HttpRequest

from . import acting as core_acting
from .products import ProductApp, visible_products


def products(request: HttpRequest) -> dict[str, list[ProductApp]]:
    """Expose the product apps the visitor sees to every template, for the nav and landing page.

    A signed-in user's own order and switched-off apps apply (issue #246); anyone else gets every
    product in registry order.
    """
    user = getattr(request, 'user', None)
    shown = core_acting.for_request(request)
    if shown is not None and getattr(request, 'acting', None) is None:
        # A page the acting middleware leaves alone (a public page) while the person acts as another
        # account: the header lists only the apps the grant allows, as everywhere else.
        with core_acting.acting_as(shown):
            return {'products': visible_products(user)}
    return {'products': visible_products(user)}


def acting(request: HttpRequest) -> dict[str, object]:
    """`acting`: who the request is made for while the signed-in user acts as another account
    (`apps.core.acting.Acting`, set on the request by `apps.accounts.middleware.ActingMiddleware`),
    else `None`. The banner and the account menu of `core/base.html` read it. A page the middleware
    leaves alone (public pages) still shows the switch (`apps.core.acting.for_request`)."""
    return {'acting': core_acting.for_request(request)}
