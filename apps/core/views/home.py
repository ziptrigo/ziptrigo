from django.http import HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.views.decorators.http import require_safe

from apps.core import public_home
from apps.core.http import MaybeAuthenticatedHttpRequest


@require_safe
def home(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    """The root page (issues #430 and #450): the apps' home for a signed-in user, the website for
    anyone else.

    The website is the `web` app (`apps.web`, which registers its renderer with
    `apps.core.public_home`; `core` can't import it). A signed-out visitor gets the renderer's page,
    or, with no website installed (the unit tests), the apps' home page.

    Only `GET` and `HEAD` are answered (`require_safe`: anything else is a 405): nothing posts to `/`.

    Every answer says `Cache-Control: private, no-store` and `Vary: Cookie`: the same URL shows two
    different pages, and a shared cache (Cloudflare) must never hand one visitor's `/` to another.
    """
    if request.user.is_authenticated:
        response = render(request, 'core/home.html')
    elif (renderer := public_home.get_renderer()) is not None:
        response = renderer(request)
    else:
        response = render(request, 'core/home.html')
    patch_cache_control(response, private=True, no_store=True)
    patch_vary_headers(response, ('Cookie',))
    return response
