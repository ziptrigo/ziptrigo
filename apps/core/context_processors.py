from django.http import HttpRequest

from .products import ProductApp, visible_products


def products(request: HttpRequest) -> dict[str, list[ProductApp]]:
    """Expose the product apps the visitor sees to every template, for the nav and landing page.

    A signed-in user's own order and switched-off apps apply (issue #246); anyone else gets every
    product in registry order.
    """
    return {'products': visible_products(getattr(request, 'user', None))}


def acting(request: HttpRequest) -> dict[str, object]:
    """`acting`: who the request is made for while the signed-in user acts as another account
    (`apps.core.acting.Acting`, set on the request by `apps.accounts.middleware.ActingMiddleware`),
    else `None`. The banner and the account menu of `core/base.html` read it."""
    return {'acting': getattr(request, 'acting', None)}
