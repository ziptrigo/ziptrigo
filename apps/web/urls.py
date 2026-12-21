from django.urls import path, re_path
from django.views.generic import RedirectView

from . import views

app_name = 'web'

urlpatterns = [
    path('faq', views.faq, name='faq'),
    path('apps/<slug:slug>', views.app_page, name='app'),
    path('sitemap.xml', views.sitemap, name='sitemap'),
    path('robots.txt', views.robots, name='robots'),
    path('favicon.ico', views.favicon, name='favicon'),
    # The pages are spelled without a trailing slash everywhere; one is sent on to the right address.
    re_path(
        r'^(?P<page>faq|apps/[-\w]+)/$',
        RedirectView.as_view(url='/%(page)s', permanent=True, query_string=True),
    ),
]
