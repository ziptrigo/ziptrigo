"""The page `/` shows a signed-out visitor (issue #450).

`core` can't import the website app, so, like `set_email_confirmer` and the other hooks, the website
registers a renderer from its `AppConfig.ready()` and `apps.core.views.home` calls it. Without one
(a project without the website) everyone gets the apps' own home page.
"""

from collections.abc import Callable

from django.http import HttpResponse

from apps.core.http import MaybeAuthenticatedHttpRequest

Renderer = Callable[[MaybeAuthenticatedHttpRequest], HttpResponse]

_renderer: Renderer | None = None


def set_renderer(renderer: Renderer | None) -> None:
    """Register the function that renders the public home page (`None` removes it)."""
    global _renderer
    _renderer = renderer


def get_renderer() -> Renderer | None:
    return _renderer
