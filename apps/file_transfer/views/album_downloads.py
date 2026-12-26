"""Downloading from a photo album (issue #491), under `/t/<slug>/album/`: one photo's low-res copy,
and zips of a selection. One original is the ordinary `t:download-file`, all of them `t:download-zip`.

The page's own calls have its gates (`album_page.gate`). The two downloads are addresses a browser
goes to, so they answer as `t:download-file` does: with a page, or back to the album. **Only originals count** (`record_download`):
low res is free and silent. A zip is counted when it is downloaded, not when it is asked for.
"""

import json
from uuid import UUID

from django.core.exceptions import ValidationError
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import redirect
from django.template.defaultfilters import filesizeformat
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.core import ratelimit
from apps.core.services.client_ip import client_ip

from .. import services
from ..models import AlbumZip, AlbumZipQuality, Transfer, TransferFile, ZipStatus
from ..services import album_choices, album_zip
from ..services.zip import ensure_zip_build_started
from .album_page import gate
from .download import (
    _password_gated_transfer,
    _preview_headers,
    _unavailable,
    owner_viewing,
)
from .types import PublicHttpRequest

#: The most photos a request may name: well over what an album holds.
_MAX_IDS = 10_000


def _download_gate(request: PublicHttpRequest, slug: str) -> Transfer | HttpResponse:
    limited = ratelimit.hit_ip(request, 'FT_DOWNLOAD_IP')
    if not limited.allowed:
        return ratelimit.page_response(request, limited)
    transfer = _password_gated_transfer(request, slug)
    if isinstance(transfer, Transfer) and not transfer.is_album:
        return _unavailable(request)
    return transfer


def _refused(message: str) -> HttpResponse:
    return _preview_headers(JsonResponse({'error': message}, status=422))


def _zip_json(
    transfer: Transfer, found: AlbumZip, left_out: int = 0, preparing: int = 0
) -> HttpResponse:
    args = [transfer.slug, found.pk]
    return _preview_headers(
        JsonResponse(
            {
                'status': found.status,
                'photos': len(found.file_ids),
                'left_out': left_out,
                'preparing': preparing,
                'size': filesizeformat(found.size_bytes) if found.size_bytes else '',
                'check': reverse('t:album-zip', args=args),
                'download': reverse('t:album-zip-download', args=args),
            }
        )
    )


def _everything_json(transfer: Transfer) -> HttpResponse:
    """The transfer's own zip, with every original and the files that aren't photos."""
    transfer.refresh_from_db(fields=['zip_status'])
    return _preview_headers(
        JsonResponse(
            {
                'status': transfer.zip_status,
                'photos': None,
                'left_out': 0,
                'preparing': 0,
                'size': filesizeformat(transfer.size_bytes),
                'check': reverse('t:album-zip-all', args=[transfer.slug]),
                'download': reverse('t:download-zip', args=[transfer.slug]),
            }
        )
    )


@require_GET
def low_download(request: PublicHttpRequest, slug: str, file_id: str) -> HttpResponse:
    """A photo's low-res copy, as a file to keep."""
    transfer = _download_gate(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    file = TransferFile.objects.filter(pk=file_id, transfer=transfer).first()
    url = file and album_choices.copy_url(
        transfer, file_id, 'low', save_as=album_zip.low_name(file.name)
    )
    return HttpResponseRedirect(url) if url else _unavailable(request)


@require_POST
def zip_request(request: PublicHttpRequest, slug: str) -> HttpResponse:
    """Ask for a zip: `{"quality": "low"|"high", "file_ids": [...]}`, or `"file_ids": null` for
    everything in high res. Answers its state and addresses; a refusal is a 422 `{"error"}`."""
    transfer = gate(request, slug, 'FT_ALBUM_ZIP_IP')
    if isinstance(transfer, HttpResponse):
        return transfer
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        body = None
    if not isinstance(body, dict) or body.get('quality') not in AlbumZipQuality.values:
        return _refused('quality must be low or high.')
    raw = body.get('file_ids')
    if raw is None and body['quality'] == AlbumZipQuality.HIGH:
        if not album_choices.allows_originals(transfer):
            return _refused(album_zip.NO_ORIGINALS_MESSAGE)
        ensure_zip_build_started(transfer)
        return _everything_json(transfer)
    if not isinstance(raw, list) or len(raw) > _MAX_IDS:
        return _refused('file_ids must be a list of file ids.')
    try:
        ids = [UUID(file_id) for file_id in raw]
        asked = album_zip.request_zip(transfer, body['quality'], ids)
    except TypeError, ValueError, AttributeError:
        return _refused(album_zip.UNKNOWN_PHOTOS_MESSAGE)
    except ValidationError as exc:
        return _refused(exc.messages[0])
    return _zip_json(transfer, asked.zip, asked.left_out, asked.preparing)


@require_GET
def zip_everything_state(request: PublicHttpRequest, slug: str) -> HttpResponse:
    transfer = gate(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    if not album_choices.allows_originals(transfer):
        return _preview_headers(HttpResponse(status=404))
    return _everything_json(transfer)


def _zip(transfer: Transfer, zip_id: str) -> AlbumZip | None:
    found = AlbumZip.objects.filter(pk=zip_id, transfer=transfer).select_related('transfer').first()
    if found and found.quality == AlbumZipQuality.HIGH:
        return found if album_choices.allows_originals(transfer) else None
    return found


@require_GET
def zip_state(request: PublicHttpRequest, slug: str, zip_id: str) -> HttpResponse:
    transfer = gate(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    found = _zip(transfer, zip_id)
    return _zip_json(transfer, found) if found else _preview_headers(HttpResponse(status=404))


@require_GET
def zip_download(request: PublicHttpRequest, slug: str, zip_id: str) -> HttpResponse:
    transfer = _download_gate(request, slug)
    if isinstance(transfer, HttpResponse):
        return transfer
    found = _zip(transfer, zip_id)
    if found is None or found.status != ZipStatus.READY:
        # Removed since: the page offers it again.
        return redirect(reverse('t:download', args=[slug]))
    if found.quality == AlbumZipQuality.LOW:
        if not album_zip.touch(found):
            return redirect(reverse('t:download', args=[slug]))
        return HttpResponseRedirect(album_zip.download_url(found))
    try:
        url = services.record_download(
            transfer,
            None,
            client_ip(request),
            count=not owner_viewing(request, transfer),
            photos_zip=found,
        )
    except ValidationError:
        return _unavailable(request)
    return HttpResponseRedirect(url)
