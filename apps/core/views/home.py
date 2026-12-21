from django.conf import settings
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
    `apps.core.public_home`). During the move from the old static site (`ziptrigo`, Nuxt, served by
    nginx) `settings.WEBSITE_ROOT_ACCEL_PATH` may still be set (deployed: `/_website/`): a
    signed-out visitor then gets an empty response whose `X-Accel-Redirect` names the internal
    nginx location that serves the old home page. With it empty, a signed-out visitor gets the
    renderer's page (or, with no website installed, the apps' home page).

    Only `GET` and `HEAD` are answered (`require_safe`: anything else is a 405): nothing posts to `/`,
    and nginx must only ever be handed a safe request by the accel branch.

    Every answer says `Cache-Control: private, no-store` and `Vary: Cookie`: the same URL shows two
    different pages, and a shared cache (Cloudflare) must never hand one visitor's `/` to another.
    """
    accel_path = getattr(settings, 'WEBSITE_ROOT_ACCEL_PATH', '')
    if request.user.is_authenticated:
        response = render(request, 'core/home.html')
    elif accel_path:
        response = HttpResponse()
        response['X-Accel-Redirect'] = accel_path
    elif (renderer := public_home.get_renderer()) is not None:
        response = renderer(request)
    else:
        response = render(request, 'core/home.html')
    patch_cache_control(response, private=True, no_store=True)
    patch_vary_headers(response, ('Cookie',))
    return response
