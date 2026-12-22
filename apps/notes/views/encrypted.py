"""Encrypted notes (issue #468): making one, opening, editing and changing its password, encrypting an
existing note, reading an earlier version and making a share link. (What a visitor of such a link
sees is `views.encrypted_public`.)

**Nothing here ever receives a password or a readable text of an encrypted note.** The browser
encrypts and decrypts (`notes/js/encrypted_note.js` over `note_crypto.js`); these views hand it what
is stored and store what it sends back, after `services.envelopes` checked the shape. A field of the
pages that holds a password or the text has no `name`, so even a form submitted without the script
would not send it.

The pages extend `core/secure.html` and every view is a `@secure_page`: no script from another site
runs on them. So there is no htmx here: the script talks JSON to the POST views. Answers:

- **200** `{url}` (go there) or `{version}`;
- **422** `{errors: [...], fields: {name: [...]}, top_up}`, a refusal; or `{cost: {...}}`, what
  creating the note costs, to be sent again with `confirm_cost`;
- **409** `{conflict: {version, title, encrypted}}`: saved elsewhere meanwhile, nothing was written;
- **429** `{error}`.
"""

import json
import re
from typing import Any
from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.billing.services import InsufficientCreditsError, get_balance
from apps.core import ratelimit
from apps.core.datetime_format import format_date
from apps.core.secure_page import secure_headers, secure_page

from ..models import Note, NotesSettings, NoteVersion, Tag
from ..services import (
    CostChangedError,
    Editor,
    NoteConflictError,
    check_can_create,
    clean_title,
    create_note,
    encrypted_links,
    encryption,
    envelopes,
    links,
    list_versions,
    quote_create,
    require_writable,
    save_note,
)
from .common import owned_note, render_page, validation_lines

LAYOUT = {'static_page': True}
UNREADABLE = 'The request could not be read. Reload the page and try again.'
_UNSTORABLE = re.compile('[\x00\ud800-\udfff]')


def _nav(note: Note) -> str:
    return 'trash' if note.is_trashed else 'archived' if note.is_archived else 'notes'


# -- JSON ------------------------------------------------------------------------------------------


def _body(request: AuthenticatedHttpRequest) -> dict[str, Any]:
    """The JSON object posted, or a `ValidationError`. What was sent is never repeated or logged."""
    try:
        data = json.loads(request.body)
    except ValueError, RecursionError:
        data = None
    if not isinstance(data, dict):
        raise ValidationError(UNREADABLE)
    return data


def _text(data: dict[str, Any], name: str) -> str:
    """A text of the body. JSON can carry what no form sends and the database refuses: a NUL, or
    half of a surrogate pair."""
    value = data.get(name, '')
    if not isinstance(value, str) or _UNSTORABLE.search(value):
        raise ValidationError(UNREADABLE)
    return value


def _number(data: dict[str, Any], name: str) -> int | None:
    value = data.get(name)
    if value is not None and type(value) is not int:
        raise ValidationError(UNREADABLE)
    return value


def _base_version(data: dict[str, Any]) -> int:
    version = _number(data, 'base_version')
    if version is None:
        raise ValidationError(UNREADABLE)
    return version


def _refused(exc: ValidationError | str, *, top_up: bool = False) -> JsonResponse:
    if isinstance(exc, str):
        exc = ValidationError(exc)
    fields = exc.message_dict if hasattr(exc, 'error_dict') else {}
    return JsonResponse(
        {
            'errors': list(validation_lines(exc)),
            'fields': {name: lines for name, lines in fields.items() if name != '__all__'},
            'top_up': top_up,
        },
        status=422,
    )


def _limited(request: AuthenticatedHttpRequest, rule: str) -> JsonResponse | None:
    result = ratelimit.hit_user(request.user, rule)
    return None if result.allowed else ratelimit.json_response(result)


def _conflict(exc: NoteConflictError) -> JsonResponse:
    return JsonResponse(
        {
            'conflict': {
                'version': exc.current_version,
                'title': exc.current_title,
                'encrypted': exc.current_encrypted,
            }
        },
        status=409,
    )


# -- A new encrypted note --------------------------------------------------------------------------


def _cost_answer(request: AuthenticatedHttpRequest, cost: int) -> JsonResponse:
    config = NotesSettings.load()
    return JsonResponse(
        {
            'cost': {
                'credits': cost,
                'balance': get_balance(request.user),
                'renewal_price': config.renewal_price,
                'renewal_days': config.renewal_days,
            }
        },
        status=422,
    )


@secure_page
@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def encrypted_new(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the form. POST: store what the browser encrypted (asking first when it costs
    credits)."""
    if request.method == 'GET':
        context = {**LAYOUT, 'tags': list(Tag.objects.filter(user=request.user))}
        return render_page(request, 'notes/encrypted/new.html', context, nav='notes')

    user = request.user
    try:
        data = _body(request)
        title = _text(data, 'title')
        tag_ids = data.get('tags') or []
        if not isinstance(tag_ids, list):
            raise ValidationError(UNREADABLE)
        confirmed = _number(data, 'confirm_cost')
        check_can_create(user, title=title, tags=tag_ids)
        encrypted = envelopes.clean_encryption(data.get('encrypted'), data.get('key'))
    except ValidationError as exc:
        return _refused(exc)
    cost = quote_create(user)
    if cost and confirmed != cost:
        return _cost_answer(request, cost)
    if (response := _limited(request, 'NOTES_CREATE_USER')) is not None:
        return response
    try:
        note = create_note(
            user, title=title, tags=tag_ids, expected_cost=cost, encryption=encrypted
        )
    except CostChangedError as exc:
        return _cost_answer(request, exc.quote)
    except InsufficientCreditsError:
        return _refused("You don't have enough credits for this note.", top_up=True)
    except ValidationError as exc:
        return _refused(exc)
    messages.success(request, 'Encrypted note created. Open it with its password to read it.')
    return JsonResponse({'url': reverse('notes:note', args=[note.pk])})


# -- The note --------------------------------------------------------------------------------------


def encrypted_note_page(
    request: AuthenticatedHttpRequest, note: Note, context: dict[str, Any]
) -> HttpResponse:
    """The page of an encrypted note (`notes:note` answers it for one)."""
    context = {
        **context,
        **LAYOUT,
        'encrypted_json': json.dumps(note.encrypted_content),
        'key_json': json.dumps(note.wrapped_key),
        'links': links.list_links(note),
        'max_links': NotesSettings.load().max_links_per_note,
    }
    return secure_headers(
        render_page(request, 'notes/encrypted/note.html', context, nav=_nav(note))
    )


@secure_page
@login_required
@require_POST
def encrypted_save(request: AuthenticatedHttpRequest, note_id: UUID) -> HttpResponse:
    """Save a new title and, unless only the title changed, a new encrypted text."""
    note = owned_note(request, note_id)
    try:
        data = _body(request)
        title = clean_title(_text(data, 'title'))
        base_version = _base_version(data)
        sent = data.get('encrypted')
        encrypted = envelopes.clean_text(sent) if sent is not None else None
        require_writable(note)
    except ValidationError as exc:
        return _refused(exc)
    if (response := _limited(request, 'NOTES_EDIT_USER')) is not None:
        return response
    try:
        note = save_note(
            note,
            editor=Editor.for_user(note, request.user),
            title=title,
            encrypted=encrypted,
            base_version=base_version,
            # "Save mine anyway" overwrites newer text: that text stays in the history.
            coalesce=data.get('overwrite') is not True,
        )
    except NoteConflictError as exc:
        return _conflict(exc)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse({'version': note.version, 'title': note.title})


@secure_page
@login_required
@require_POST
def encrypted_password(request: AuthenticatedHttpRequest, note_id: UUID) -> HttpResponse:
    """Store the note's key, encrypted by the browser with the new password."""
    note = owned_note(request, note_id)
    try:
        key = envelopes.clean_key(_body(request).get('key'))
        encryption.check_password_change(note)
    except ValidationError as exc:
        return _refused(exc)
    if (response := _limited(request, 'NOTES_EDIT_USER')) is not None:
        return response
    try:
        encryption.change_password(note, key)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse({'version': note.version})


# -- A share link ----------------------------------------------------------------------------------


@secure_page
@login_required
@require_POST
def encrypted_share(request: AuthenticatedHttpRequest, note_id: UUID) -> HttpResponse:
    """Make a share link: the browser sends the note's key encrypted with the link's password, and
    a token made from that password. The answer has the address; the password is shown by the
    page, which is the only place that has it."""
    note = owned_note(request, note_id)
    try:
        data = _body(request)
        new = encrypted_links.clean_new_link(
            label=_text(data, 'label'),
            key=data.get('key'),
            access_token=data.get('access_token'),
            max_views=data.get('max_views'),
            deletes_note=data.get('deletes_note', False),
            expiry_days=data.get('expiry_days'),
        )
        encrypted_links.check_shareable(note)
    except ValidationError as exc:
        return _refused(exc)
    if (response := _limited(request, 'NOTES_EDIT_USER')) is not None:
        return response
    try:
        link = encrypted_links.create_link(note, new)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse(
        {
            'url': links.link_url(link),
            'revoke_url': reverse('notes:share-revoke', args=[note.pk, link.pk]),
            'expires': format_date(timezone.localtime(link.expires_at)) if link.expires_at else '',
        }
    )


# -- Encrypting an existing note -------------------------------------------------------------------


@secure_page
@login_required
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def note_encrypt(request: AuthenticatedHttpRequest, note_id: UUID) -> HttpResponse:
    """GET: what encrypting this note does, and the form. POST: replace its readable text with what
    the browser encrypted."""
    note = owned_note(request, note_id)
    note_url = reverse('notes:note', args=[note.pk])
    if request.method == 'GET':
        try:
            require_writable(note)
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
            return redirect(note_url)
        if note.is_encrypted:
            return redirect(note_url)
        effects = encryption.consequences(note)
        context = {
            **LAYOUT,
            'note': note,
            'effects': effects,
            'images_message': encryption.images_message(effects.images) if effects.images else '',
        }
        return render_page(request, 'notes/encrypted/convert.html', context, nav=_nav(note))

    try:
        data = _body(request)
        base_version = _base_version(data)
        encrypted = envelopes.clean_encryption(data.get('encrypted'), data.get('key'))
        encryption.check_encryptable(note)
    except ValidationError as exc:
        return _refused(exc)
    if (response := _limited(request, 'NOTES_EDIT_USER')) is not None:
        return response
    try:
        encryption.encrypt_note(note, encrypted, base_version=base_version)
    except NoteConflictError:
        return _refused(
            'This note was changed after you opened this page, so nothing was encrypted. '
            'Reload the page and try again.'
        )
    except ValidationError as exc:
        return _refused(exc)
    messages.success(request, 'Note encrypted. From now on it opens only with its password.')
    return JsonResponse({'url': note_url})


# -- An earlier version ----------------------------------------------------------------------------


def encrypted_version_page(
    request: AuthenticatedHttpRequest, note: Note, version: NoteVersion
) -> HttpResponse:
    """An earlier version of an encrypted note: same key, so the same password opens it."""
    newest = list_versions(note).first()
    context = {
        **LAYOUT,
        'note': note,
        'version': version,
        'is_current': newest is not None and newest.pk == version.pk,
        'can_restore': not note.is_read_only,
        'encrypted_json': json.dumps(version.encrypted_content),
        'key_json': json.dumps(note.wrapped_key),
    }
    return secure_headers(
        render_page(request, 'notes/encrypted/version.html', context, nav=_nav(note))
    )
