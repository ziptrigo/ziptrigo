"""The edit page of a sent transfer (`/transfer/<id>/edit/`): its owner adds and removes files, changes
the title and message and, for a photo album, arranges it (`views.album`, with `sent`). Each change
is saved when it is made; the rules are `services.editing`'s.

Signed in and owned, like the dashboard, rather than a part of the public page: another transfer, a
draft or a file request is a 404, and one that can't be changed now goes back to the dashboard with
the reason. The uploads are JSON for the script the send page uses (`resumable_upload.js`).
"""

from functools import partial

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.http import AuthenticatedHttpRequest
from apps.core import ratelimit
from apps.core.field_errors import form_lines, validation_lines
from apps.core.json_numbers import whole_number
from apps.core.services.client_ip import client_ip

from .. import services
from ..forms import TransferDetailsForm
from ..models import Transfer, TransferFile, TransferKind, TransferStatus
from ..services import album_page, editing
from .album import state_json
from .send import files_for_hydration
from .uploads import _json_body, parse_parts, resume_json


def _sent(request: AuthenticatedHttpRequest, transfer_id: str) -> Transfer:
    """The caller's sent transfer, whatever became of it since."""
    return get_object_or_404(
        Transfer.objects.exclude(
            status__in=[TransferStatus.DRAFT, TransferStatus.PENDING_CONFIRMATION]
        ),
        id=transfer_id,
        owner=request.user,
        kind=TransferKind.SEND,
    )


def _details_context(transfer: Transfer) -> dict:
    return {
        'transfer': transfer,
        'heading': album_page.title(transfer) if transfer.is_album else transfer.display_name,
    }


@login_required
@never_cache
@require_GET
def edit_page(request: AuthenticatedHttpRequest, transfer_id: str) -> HttpResponse:
    transfer = _sent(request, transfer_id)
    try:
        editing.require_editable(transfer)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('file_transfer:dashboard')
    context = {
        **_details_context(transfer),
        'existing_files': files_for_hydration(transfer),
        'album_state': state_json(transfer) if transfer.is_album else None,
        'low_only': not services.album_choices.allows_originals(transfer),
    }
    return render(request, 'file_transfer/edit.html', context)


@login_required
@require_POST
def edit_details(request: AuthenticatedHttpRequest, transfer_id: str) -> HttpResponse:
    """The title and message, saved without leaving the page: uploads may be on their way."""
    transfer = _sent(request, transfer_id)
    form = TransferDetailsForm(request.POST)
    errors = None
    if form.is_valid():
        try:
            services.set_details(
                transfer,
                title=form.cleaned_data['title'],
                message=form.cleaned_data['message'],
                ip=client_ip(request),
            )
        except ValidationError as exc:
            errors = validation_lines(exc)
    else:
        errors = form_lines(form)
    if errors is None:
        return render(
            request,
            'file_transfer/partials/edit_details.html',
            {**_details_context(transfer), 'saved': True},
        )
    response = render(
        request, 'file_transfer/partials/details_errors.html', {'errors': errors}, status=422
    )
    response['HX-Retarget'] = '#edit-details-msg'
    response['HX-Reswap'] = 'innerHTML'
    return response


@login_required
@require_POST
def email_again(request: AuthenticatedHttpRequest, transfer_id: str) -> HttpResponse:
    """Email the recipients who don't know of the files added since; back to the page they see."""
    transfer = _sent(request, transfer_id)
    try:
        count = services.email_recipients_again(
            transfer,
            ip=client_ip(request),
            charge=partial(services.charge_recipient_emails, request.user),
        )
    except ratelimit.RateLimitExceeded as exc:
        messages.error(request, exc.message)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(
            request, f'Emailed {services.limits.count_text(count, "recipient")} again.'
        )
    return redirect(reverse('t:download', args=[transfer.slug]))


# -- Files (JSON) ------------------------------------------------------------------------------------


def _refused(exc: ValidationError) -> JsonResponse:
    return JsonResponse({'error': exc.messages[0]}, status=422)


def _limited(request: AuthenticatedHttpRequest) -> HttpResponse | None:
    limited = ratelimit.hit_user(request.user, 'FT_UPLOAD_USER')
    return None if limited.allowed else ratelimit.json_response(limited)


def _file(
    request: AuthenticatedHttpRequest, transfer_id: str, file_id: str
) -> tuple[Transfer, TransferFile]:
    transfer = _sent(request, transfer_id)
    return transfer, get_object_or_404(TransferFile, id=file_id, transfer=transfer)


@login_required
@require_POST
def edit_add_file(request: AuthenticatedHttpRequest, transfer_id: str) -> HttpResponse:
    if (limited := _limited(request)) is not None:
        return limited
    transfer = _sent(request, transfer_id)
    body = _json_body(request)
    name = str(body.get('name', ''))[:255].strip()
    size = whole_number(body.get('size', 0))
    if size is None:
        return JsonResponse({'error': 'size must be an integer.'}, status=422)
    if not name:
        return JsonResponse({'error': 'name is required.'}, status=422)
    try:
        file = editing.add_file(
            transfer,
            name,
            size,
            ip=client_ip(request),
            client_last_modified=whole_number(body.get('client_last_modified')),
        )
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse(
        {
            'file_id': str(file.id),
            'part_size_bytes': file.part_size_bytes,
            'part_count': services.part_count_for(file),
        },
        status=201,
    )


@login_required
@require_POST
def edit_part_urls(
    request: AuthenticatedHttpRequest, transfer_id: str, file_id: str
) -> HttpResponse:
    if (limited := _limited(request)) is not None:
        return limited
    transfer, file = _file(request, transfer_id, file_id)
    parts = parse_parts(_json_body(request).get('parts', []))
    if not parts:
        return JsonResponse(
            {'error': 'parts must be a non-empty list of {part_number, checksum_sha256}.'},
            status=422,
        )
    try:
        urls = editing.presign_parts(transfer, file, parts)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse({'urls': {str(number): url for number, url in urls.items()}})


@login_required
@require_POST
def edit_resume_file(
    request: AuthenticatedHttpRequest, transfer_id: str, file_id: str
) -> HttpResponse:
    if (limited := _limited(request)) is not None:
        return limited
    transfer, file = _file(request, transfer_id, file_id)
    try:
        file, parts, restarted = editing.resume_file(transfer, file)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse(resume_json(file, parts, restarted))


@login_required
@require_POST
def edit_complete_file(
    request: AuthenticatedHttpRequest, transfer_id: str, file_id: str
) -> HttpResponse:
    transfer, file = _file(request, transfer_id, file_id)
    parts = _json_body(request).get('parts')
    if not isinstance(parts, list) or not parts:
        return JsonResponse({'error': 'parts must be a non-empty list.'}, status=422)
    try:
        file = editing.complete_file(transfer, file, parts, ip=client_ip(request))
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse({'ok': True, 'is_photo': services.album.is_photo(file)})


@login_required
@require_POST
def edit_remove_file(
    request: AuthenticatedHttpRequest, transfer_id: str, file_id: str
) -> HttpResponse:
    transfer, file = _file(request, transfer_id, file_id)
    try:
        editing.remove_file(transfer, file)
    except ValidationError as exc:
        return _refused(exc)
    return JsonResponse({'ok': True})
