"""What someone with a share link of an encrypted note sees (issue #468): `/n/<code>` asks for the
link's password, `POST /n/<code>/open` hands over the encrypted text once, and only once, the
password is right, and the browser decrypts it (`notes/js/encrypted_shared.js`).

The password is never sent: the page gets its parameters (`encrypted_links.parameters`), and the
browser sends the token it derives from it. **Opening the page uses nothing up**, so a link preview
or a mail scanner can't burn a link that opens once; the POST does, when the token matches.

`views.public.shared_page` answers with this page when the note is encrypted. Every other route of
`/n/<code>` treats such a link as one that doesn't work (`links.is_available` is false for it).
"""

import json

from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from apps.core.secure_page import secure_headers, secure_page

from ..forms import ReportForm
from ..models import ShareLink
from ..services import LinkUnavailableError, encrypted_links, links, passwords
from .public_common import PublicHttpRequest, private

GONE = 'This link no longer works.'
WRONG_PASSWORD = 'That password does not open this note. This try did not count as opening it.'
TOO_MANY_ATTEMPTS = 'Too many attempts. Please wait a few minutes and try again.'
#: A request to open a note is a token of 43 characters.
MAX_BODY_BYTES = 1000


def encrypted_shared_page(request: PublicHttpRequest, link: ShareLink) -> HttpResponse:
    context = {
        'link': link,
        'parameters_json': json.dumps(encrypted_links.parameters(link)),
        'views_left': link.views_left,
        'is_owner': request.user.is_authenticated and request.user.pk == link.note.user_id,
        'report_form': ReportForm(),
    }
    page = render(request, 'notes/encrypted/shared.html', context)
    return secure_headers(private(page))


def encrypted_report_page(
    request: PublicHttpRequest, link: ShareLink, form: ReportForm | None, *, status: int
) -> HttpResponse:
    """The answer to a report, a page of its own: the form opens it in a new tab, because leaving
    a note that opens once would lose it."""
    context = {'link': link, 'report_form': form, 'reported': form is None}
    page = render(request, 'notes/encrypted/report.html', context, status=status)
    return secure_headers(private(page))


def _answer(data: dict, status: int = 200) -> HttpResponse:
    return private(JsonResponse(data, status=status))


@secure_page
@require_POST
def shared_open(request: PublicHttpRequest, code: str) -> HttpResponse:
    """Trade the token for the encrypted note. **404** `{error}` for every link that doesn't work,
    whatever the reason; **422** a wrong password, which uses no opening up; **429** too many
    attempts."""
    link = links.find(code)
    if link is None or not encrypted_links.is_openable(link):
        return _answer({'error': GONE}, 404)
    token = None
    if len(request.body) <= MAX_BODY_BYTES:
        try:
            data = json.loads(request.body)
            token = data.get('token') if isinstance(data, dict) else None
        except ValueError:
            pass
    right, limited = passwords.attempt(
        request, link, lambda: encrypted_links.check_token(link, token)
    )
    if limited is not None:
        response = _answer({'error': TOO_MANY_ATTEMPTS}, 429)
        response['Retry-After'] = str(limited.retry_after)
        return response
    if not right:
        return _answer({'error': WRONG_PASSWORD}, 422)
    try:
        opened = encrypted_links.open_link(link)
    except LinkUnavailableError:
        return _answer({'error': GONE}, 404)
    return _answer(
        {
            'title': opened.title,
            'encrypted': opened.text,
            'key': opened.key,
            'views_left': opened.views_left,
            'note_deleted': opened.note_deleted,
        }
    )
