import pytest


@pytest.fixture(autouse=True)
def _website_as_the_home_page(request):
    """The root `conftest.py` unregisters the website's renderer for every test; these are its own."""
    from apps.core import public_home
    from apps.web import views

    public_home.set_renderer(views.home_page)
    yield
