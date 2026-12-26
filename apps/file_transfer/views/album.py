"""Arranging a photo album (issue #491), on the send page and, once it was sent, on the edit page
(`views.edit`): the sender's choices, saved as each is made, and the photos' copies. JSON like the
uploads (`views.uploads`), for the owner only (another transfer is a 404). A refusal is a 422
`{"error"}`, checked before the rate limit where no lock is needed; every change answers the album as
it now is (`state_json`), which is what the page draws.

The two pages have their own addresses for the same views: `sent` says which, so a draft is never
changed as a sent album or the other way round.
"""

import json
from collections.abc import Callable
from uuid import UUID

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit

from .. import services
from ..models import (
    AlbumQuality,
    AlbumSort,
    FileTransferSettings,
    Transfer,
    TransferKind,
    TransferStatus,
)
from ..services import album, album_choices, editing

#: The most ids an order may name: well over what a transfer holds.
_MAX_ORDER_IDS = 10_000
#: How long a browser may keep the redirect to a thumbnail; the address it leads to lasts longer.
_THUMBNAIL_CACHE_SECONDS = 600


def state_json(transfer: Transfer) -> dict:
    """The album for the page that arranges it: the choices and the photos in order."""
    state = album_choices.arranged_album(transfer)
    return {
        'album': state.album,
        'quality': state.quality,
        'sort': state.sort,
        'cover': str(state.cover) if state.cover else None,
        'cover_chosen': state.cover_chosen,
        'photos': [
            {
                'id': str(tile.file_id),
                'name': tile.name,
                'state': tile.state,
            }
            for tile in state.photos
        ],
        'location_count': state.location_count,
    }


def _body(request: HttpRequest) -> dict:
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _refused(message: str) -> JsonResponse:
    return JsonResponse({'error': message}, status=422)


def _owned(
    request: AuthenticatedHttpRequest, transfer_id: str, rule: str, sent: bool
) -> Transfer | HttpResponse:
    """The caller's draft (once albums are on) or, with `sent`, their sent album while it can be
    changed, when `rule` allows the call; else the response."""
    sends = Transfer.objects.filter(owner=request.user, kind=TransferKind.SEND)
    if sent:
        transfer = get_object_or_404(
            sends.exclude(status__in=[TransferStatus.DRAFT, TransferStatus.PENDING_CONFIRMATION]),
            id=transfer_id,
            is_album=True,
        )
        try:
            editing.require_editable(transfer)
        except ValidationError as exc:
            return _refused(exc.messages[0])
    else:
        transfer = get_object_or_404(sends, id=transfer_id, status=TransferStatus.DRAFT)
    # Albums already sent keep working while albums are switched off.
    if not sent and not FileTransferSettings.load().albums_enabled:
        return _refused(album.NOT_AVAILABLE_MESSAGE)
    limited = ratelimit.hit_user(request.user, rule)
    if not limited.allowed:
        return ratelimit.json_response(limited)
    return transfer


def _change(
    request: AuthenticatedHttpRequest,
    draft_id: str,
    apply: Callable[[Transfer], None],
    rule: str = 'FT_ALBUM_EDIT_USER',
    *,
    sent: bool = False,
) -> HttpResponse:
    transfer = _owned(request, draft_id, rule, sent)
    if isinstance(transfer, HttpResponse):
        return transfer
    try:
        apply(transfer)
    except ValidationError as exc:
        return _refused(exc.messages[0])
    transfer.refresh_from_db()
    return JsonResponse(state_json(transfer))


@login_required
@require_GET
def album_state(
    request: AuthenticatedHttpRequest, draft_id: str, sent: bool = False
) -> HttpResponse:
    """The album as it is now; the page polls this while photos are being prepared."""
    transfer = _owned(request, draft_id, 'FT_ALBUM_STATE_USER', sent)
    if isinstance(transfer, HttpResponse):
        return transfer
    return JsonResponse(state_json(transfer))


@login_required
@require_POST
def album_toggle(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    """Tick or untick Photo album: `{"on": true|false}`."""
    on = _body(request).get('on')
    if not isinstance(on, bool):
        return _refused('on must be true or false.')
    return _change(
        request, draft_id, lambda draft: services.set_album(draft, on), 'FT_ALBUM_TOGGLE_USER'
    )


@login_required
@require_POST
def album_sort(
    request: AuthenticatedHttpRequest, draft_id: str, sent: bool = False
) -> HttpResponse:
    sort = _body(request).get('sort')
    if sort not in AlbumSort.values:
        return _refused('Choose an order.')
    choices = editing if sent else album_choices
    return _change(request, draft_id, lambda t: choices.set_sort(t, str(sort)), sent=sent)


@login_required
@require_POST
def album_order(
    request: AuthenticatedHttpRequest, draft_id: str, sent: bool = False
) -> HttpResponse:
    """`{"file_ids": [...]}`, the photos in their new order."""
    raw = _body(request).get('file_ids')
    if not isinstance(raw, list) or len(raw) > _MAX_ORDER_IDS:
        return _refused('file_ids must be a list of file ids.')
    ids = [file_id for file_id in map(_uuid, raw) if file_id]
    choices = editing if sent else album_choices
    return _change(request, draft_id, lambda t: choices.set_order(t, ids), sent=sent)


@login_required
@require_POST
def album_cover(
    request: AuthenticatedHttpRequest, draft_id: str, sent: bool = False
) -> HttpResponse:
    """`{"file_id": id}`, or null for the first photo."""
    body = _body(request)
    file_id = _uuid(body.get('file_id'))
    if 'file_id' not in body or (file_id is None and body['file_id'] is not None):
        return _refused(album_choices.NOT_A_PHOTO_MESSAGE)
    choices = editing if sent else album_choices
    return _change(request, draft_id, lambda t: choices.set_cover(t, file_id), sent=sent)


@login_required
@require_POST
def album_quality(request: AuthenticatedHttpRequest, draft_id: str) -> HttpResponse:
    quality = _body(request).get('quality')
    if quality not in AlbumQuality.values:
        return _refused('Choose what recipients can download.')
    return _change(request, draft_id, lambda draft: album_choices.set_quality(draft, str(quality)))


@login_required
@require_GET
def album_copy(
    request: AuthenticatedHttpRequest, draft_id: str, file_id: str, size: str, sent: bool = False
) -> HttpResponse:
    """A redirect to a photo's thumbnail or low-res copy; a 404 while it has none."""
    transfer = _owned(request, draft_id, 'FT_ALBUM_THUMB_USER', sent)
    if isinstance(transfer, HttpResponse):
        return transfer
    url = album_choices.copy_url(transfer, file_id, size)
    if url is None:
        raise Http404
    response = HttpResponseRedirect(url)
    response['Cache-Control'] = f'private, max-age={_THUMBNAIL_CACHE_SECONDS}'
    return response
