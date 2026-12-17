from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.views.decorators.http import require_safe

from apps.core.http import MaybeAuthenticatedHttpRequest


@require_safe
def home(request: MaybeAuthenticatedHttpRequest) -> HttpResponse:
    """The root page (issue #430): the apps' home for a signed-in user, the website for anyone else.

    The website is static and served by nginx (the `ziptrigo` Nuxt container). When
    `settings.WEBSITE_ROOT_ACCEL_PATH` is set (deployed: `/_website/`), a signed-out visitor gets an
    empty response whose `X-Accel-Redirect` names that internal nginx location, which serves the
    website's home page. With it empty (local runs, tests) everyone gets the apps' home page, as
    before, and no header is added.

    Only `GET` and `HEAD` are answered (`require_safe`: anything else is a 405): nothing posts to `/`,
    and nginx must only ever be handed a safe request by the accel branch.

    With it set, both answers say `Cache-Control: private, no-store` and `Vary: Cookie`: the same
    URL shows two different pages, and a shared cache (Cloudflare) must never hand one visitor's
    `/` to another.
    """
    accel_path = getattr(settings, 'WEBSITE_ROOT_ACCEL_PATH', '')
    if accel_path and not request.user.is_authenticated:
        response = HttpResponse()
        response['X-Accel-Redirect'] = accel_path
    else:
        response = render(request, 'core/home.html')
    if accel_path:
        patch_cache_control(response, private=True, no_store=True)
        patch_vary_headers(response, ('Cookie',))
    return response
