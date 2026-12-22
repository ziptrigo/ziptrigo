"""A page of the secure layout (`core/secure.html`, issue #468) for `test_secure_pages.py`: the layout has
no page of its own, and the tests should not depend on the products that use it."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.template import engines

from apps.core.secure_page import secure_page

TEMPLATE = """{% extends 'core/secure.html' %}{% load static core_ui %}
{% block title %}Secure demo - ZipTrigo{% endblock %}
{% block content %}
<div class="container mx-auto px-4 py-8">
    <h1 id="heading">Secure demo</h1>
    {% pill 'gray' 'Encrypted' icon='fas fa-key' %}
    <form method="post" action="">{% csrf_token %}<button id="post">Post</button></form>
    <p id="off" hidden class="flex">not shown</p>
    <pre id="output"></pre>
</div>
{% endblock %}
{% block extra_js %}<script defer src="{% static 'notes/js/note_crypto.js' %}"></script>{% endblock %}"""


@secure_page
def page(request: HttpRequest) -> HttpResponse:
    if request.method == 'POST':
        messages.success(request, 'Posted.')
    return HttpResponse(engines['django'].from_string(TEMPLATE).render({}, request))
