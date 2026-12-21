from django.apps import AppConfig


class WebConfig(AppConfig):
    """The website (issue #450): the home page for visitors, the FAQ, one page per app, the
    sitemap, robots.txt and the 404 and 500 pages. **Not a product**: it registers no `ProductApp`,
    so it is not in the menu or in Settings > Apps. It reads the products from the registry
    (`apps.core.products`) for each app's name, icon and address."""

    name = 'apps.web'
    label = 'web'

    def ready(self):
        from apps.core import public_home

        from . import views

        # `/` shows the website to a signed-out visitor (`apps.core.views.home`).
        public_home.set_renderer(views.home_page)
