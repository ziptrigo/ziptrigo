"""Download your data (issue #416): the dialog opened from the account page's "Your data" section,
the emailed code that starts an export, the list of exports and one export's page with its
download buttons. The rules are `apps.core.services.account_export`; see its package docstring.

**Steps of the dialog** (fragments swapped into `#account-export-form`, the 422 convention):

1. *Options* -- the formats, "Also download files" with its choices and the apps (the quote
   follows every change: each is a `GET` of the same form) and the total. "Send me a code" posts
   them to `account-export-code`, which refuses anything it can refuse without writing (the
   feature off, one being built, the quota, a cost that changed, a balance that can't pay) *before*
   it sends the emailed code.
2. *Code* -- the options again as hidden fields, the code and "Start". `account-export-new`
   refuses what it can before it consumes the code, checks the code (confirming an unconfirmed
   address) and creates the export (which decides again, the quota included), and redirects to
   its page.

A refusal is a 422 that re-renders the step in place (field errors under the field, the message
in `#account-export-msg`); a changed cost shows the new total and charges nothing; over a rate
limit the usual 429 message. Without htmx a refusal is a flash message and a redirect to the
account page. Another user's export is a 404, a deleted one too.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.core import account_export as registry
from apps.core import ratelimit
from apps.core.field_errors import ErrorLines
from apps.core.forms.account_export import ExportCodeForm, ExportConfirmForm
from apps.core.htmx import hx_redirect, is_htmx
from apps.core.http import AuthenticatedHttpRequest
from apps.core.legal import CONTACT_EMAIL
from apps.core.models import AccountExport
from apps.core.models.exports import ExportStatus
from apps.core.services.account_export import code as export_code
from apps.core.services.account_export import limits
from apps.core.services.account_export import storage as export_storage
from apps.core.services.account_export.errors import (
    CodeCooldownError,
    CodeError,
    ExportQuotaError,
    ExportsOffError,
    NotEnoughCreditsError,
)
from apps.core.services.account_export.lifecycle import (
    delete_export,
    part_download_url,
    part_name,
)
from apps.core.services.account_export.options import (
    FILES_POSTED_FIELD,
    POSTED_FIELD,
    ExportOptions,
    ParsedOptions,
    parse_options,
)
from apps.core.services.account_export.planning import (
    Prepared,
    building,
    check_export,
    create_export,
    file_apps,
    prepare_export,
)
from apps.core.services.export_errors import ExportCostChangedError, ExportInProgressError
from apps.core.services.mask import mask_email

logger = logging.getLogger(__name__)

#: Automatic refreshes of the "preparing" panel (every 3 s, about two minutes), after which an idle
#: tab stops asking; the panel then says to reload.
_MAX_AUTO_POLLS = 40

PAGE_SIZE = 25

#: Where the dialog's refusals and 429s are shown.
DIALOG_SLOT = '#account-export-msg'
FORM_ID = 'account-export-form'
ACCOUNT_PAGE_SECTION = '#your-data'


def account_page_url() -> str:
    return f'{reverse("accounts:account")}{ACCOUNT_PAGE_SECTION}'


def owned_export(request: AuthenticatedHttpRequest, export_id: object) -> AccountExport:
    """The requester's export (not a deleted one), or a 404, never a 403."""
    return get_object_or_404(
        AccountExport.objects.exclude(status=ExportStatus.DELETED),
        pk=export_id,
        user=request.user,
    )


# -- The dialog ----------------------------------------------------------------------------------


@dataclass
class Dialog:
    """What a step of the dialog is rendered with."""

    parsed: ParsedOptions
    prepared: Prepared
    step: str = 'options'
    errors: ErrorLines = field(default_factory=ErrorLines)
    top_up: bool = False
    #: Why the form is not offered at all (the feature off, an export being built, the quota).
    blocked: str = ''


def _parse(data: Any) -> ParsedOptions:
    exporters = file_apps()
    labels = tuple(exporter.label for exporter in exporters)
    # Ticking "Also download files" for the first time offers every app except the ones with a
    # warning (W-9 files hold full taxpayer IDs): those are ticked by the user, who then sees the
    # warning, never by a default.
    defaults = tuple(exporter.label for exporter in exporters if not exporter.warning)
    return parse_options(data, file_apps=labels, default_apps=defaults)


def _option_fields(options: ExportOptions) -> list[tuple[str, str]]:
    """The options as hidden `(name, value)` fields, for the code step to carry them."""
    fields = [(POSTED_FIELD, '1')]
    for name, on in (
        ('json', options.json),
        ('xlsx', options.xlsx),
        ('files', options.files),
        ('file_current', options.files and options.current),
        ('file_originals', options.files and options.originals),
    ):
        if on:
            fields.append((name, '1'))
    if options.files:
        fields.append((FILES_POSTED_FIELD, '1'))
        fields += [('file_app', label) for label in options.apps]
    return fields


def _blocked_reason(user: Any) -> str:
    """Why the dialog offers no form, or `''`."""
    if not export_storage.is_available():
        return ExportsOffError.MESSAGE
    if building(user):
        return ExportInProgressError.MESSAGE
    try:
        limits.check_quota(user)
    except ExportQuotaError as exc:
        return exc.messages[0]
    return ''


def _context(request: AuthenticatedHttpRequest, dialog: Dialog) -> dict[str, Any]:
    quote = dialog.prepared.quote
    options = dialog.parsed.options
    return {
        'dialog': dialog,
        'options': options,
        'quote': quote,
        'errors': dialog.errors,
        'option_fields': _option_fields(options),
        'confirm_cost': quote.cost,
        'top_up': dialog.top_up or (quote.cost > quote.balance),
        'blocked': dialog.blocked,
        'has_file_apps': bool(file_apps()),
        'masked_email': mask_email(getattr(request.user, 'email', '')),
        'unconfirmed': not getattr(request.user, 'email_confirmed', True),
        'contact_email': CONTACT_EMAIL,
        'form_id': FORM_ID,
        'summary': options.summary({e.label: e.name for e in registry.get_exporters()}),
    }


def _render(
    request: AuthenticatedHttpRequest, dialog: Dialog, *, status: int = 200, whole: bool = False
) -> HttpResponse:
    template = {
        'options': 'core/account_export/options_form.html',
        'code': 'core/account_export/code_form.html',
    }[dialog.step]
    if whole:
        template = 'core/account_export/modal.html'
    return render(request, template, _context(request, dialog), status=status)


def _lines(*messages_: str, fields: dict[str, list[str]] | None = None) -> ErrorLines:
    return ErrorLines(list(messages_), fields or {})


def _refused(
    request: AuthenticatedHttpRequest,
    parsed: ParsedOptions,
    lines: ErrorLines,
    *,
    step: str,
    prepared: Prepared | None = None,
    top_up: bool = False,
    block: bool = False,
) -> HttpResponse:
    """The step again with what was wrong (htmx swaps it in place); without htmx, flash messages
    and back to the account page. `block`: the reason is one that no form can fix (the feature off,
    one being built, the quota), so the dialog offers none and just says it."""
    if not is_htmx(request):
        for line in lines:
            messages.error(request, line)
        return redirect(account_page_url())
    if block:
        dialog = Dialog(
            parsed, _empty(request.user), step='options', blocked=lines[0] if lines else ''
        )
        return _render(request, dialog, status=422)
    dialog = Dialog(
        parsed,
        prepared or prepare_export(request.user, parsed.options),
        step=step,
        errors=lines,
        top_up=top_up,
    )
    return _render(request, dialog, status=422)


@login_required
@require_http_methods(['GET', 'POST'])
def export_new(request: AuthenticatedHttpRequest) -> HttpResponse:
    """GET: the dialog, or its options form again with the quote of what was changed (opened
    directly it goes to the account page). POST: the code step's "Start"."""
    if request.method == 'POST':
        return _start(request)
    if not is_htmx(request):
        return redirect(account_page_url())
    # The dialog reads every app's files to quote them: bounded, loosely.
    limited = ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_DIALOG_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget=DIALOG_SLOT)
    parsed = _parse(request.GET)
    blocked = _blocked_reason(request.user)
    # Nothing is read for a dialog that offers no form.
    prepared = _empty(request.user) if blocked else prepare_export(request.user, parsed.options)
    dialog = Dialog(parsed, prepared, blocked=blocked)
    # A change of options asks for the form alone (`HX-Target` is it); the first opening for the
    # whole overlay.
    return _render(request, dialog, whole=request.headers.get('HX-Target') != FORM_ID)


def _empty(user: Any) -> Prepared:
    return prepare_export(user, ExportOptions())


def _confirmed(request: AuthenticatedHttpRequest) -> tuple[int | None, str]:
    form = ExportCodeForm(request.POST)
    form.is_valid()
    return form.cleaned_data.get('confirm_cost'), form.cleaned_data.get('code') or ''


def _preflight(
    request: AuthenticatedHttpRequest,
    parsed: ParsedOptions,
    confirmed: int | None,
    *,
    step: str,
) -> tuple[Prepared | None, HttpResponse | None]:
    """The refusals of both steps that need no write: the options, the cost confirmed, the
    feature, the export in progress, the balance and the quota. Returns the plan, or the response
    that says what is wrong."""
    if not parsed.valid:
        return None, _refused(
            request,
            parsed,
            _lines(*(m for ms in parsed.errors.values() for m in ms), fields=parsed.errors),
            step='options',
        )
    if confirmed is None:
        return None, _refused(request, parsed, _lines('Confirm the total to continue.'), step=step)
    # Reading every app's files is bounded like the dialog's quote: over its budget nothing is read.
    limited = ratelimit.peek_user(request.user, 'ACCOUNT_EXPORT_DIALOG_USER')
    if not limited.allowed:
        return None, ratelimit.web_response(request, limited, retarget=DIALOG_SLOT)
    try:
        prepared = check_export(request.user, parsed.options, expected_cost=confirmed)
    except ExportCostChangedError as exc:
        ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_DIALOG_USER')
        return None, _refused(
            request,
            parsed,
            _lines(
                f'The total changed to {exc.quote} credit{"" if exc.quote == 1 else "s"}. '
                'Check it, then continue.'
            ),
            step=step,
        )
    except NotEnoughCreditsError as exc:
        ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_DIALOG_USER')
        return None, _refused(request, parsed, _lines(exc.MESSAGE), step=step, top_up=True)
    except ExportQuotaError as exc:
        return None, _refused(request, parsed, _lines(exc.messages[0]), step='options', block=True)
    except ValidationError as exc:  # the feature off, an export being built
        return None, _refused(request, parsed, _lines(*exc.messages), step='options', block=True)
    return prepared, None


@login_required
@require_POST
def export_code_request(request: AuthenticatedHttpRequest) -> HttpResponse:
    """ "Send me a code": refuse what can be refused, then email the code and show the code step."""
    parsed = _parse(request.POST)
    form = ExportConfirmForm(request.POST)
    form.is_valid()
    confirmed = form.cleaned_data.get('confirm_cost')
    prepared, refusal = _preflight(request, parsed, confirmed, step='options')
    if refusal is not None:
        return refusal
    assert prepared is not None
    limited = ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_CODE_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget=DIALOG_SLOT)
    try:
        export_code.send_code(request.user)
    except CodeCooldownError as exc:
        # A code went out a moment ago: it is still the one to type.
        return _refused(request, parsed, _lines(exc.messages[0]), step='code', prepared=prepared)
    except CodeError as exc:
        return _refused(request, parsed, _lines(*exc.messages), step='options', prepared=prepared)
    if not is_htmx(request):
        messages.success(request, 'We emailed you a code.')
        return redirect(account_page_url())
    dialog = Dialog(parsed, prepared, step='code')
    return _render(request, dialog)


def _start(request: AuthenticatedHttpRequest) -> HttpResponse:
    """ "Start": check the code and create the export."""
    parsed = _parse(request.POST)
    confirmed, typed = _confirmed(request)
    prepared, refusal = _preflight(request, parsed, confirmed, step='code')
    if refusal is not None:
        return refusal
    assert prepared is not None
    if not typed.strip():
        return _refused(
            request,
            parsed,
            _lines('Enter the code we emailed you.', fields={'code': ['Enter the code.']}),
            step='code',
            prepared=prepared,
        )
    limited = ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_VERIFY_USER')
    if not limited.allowed:
        return ratelimit.web_response(request, limited, retarget=DIALOG_SLOT)
    if not export_code.check_code(request.user, typed):
        return _refused(
            request,
            parsed,
            _lines(
                export_code.INVALID_CODE_MESSAGE,
                fields={'code': [export_code.INVALID_CODE_MESSAGE]},
            ),
            step='code',
            prepared=prepared,
        )
    # The code is spent. The quota is a count of the exports written (`limits`), so no refusal here
    # (a race with another start or another spend of the balance) spends any of it.
    try:
        export = create_export(
            request.user, parsed.options, expected_cost=confirmed, prepared=prepared
        )
    except ExportQuotaError as exc:
        return _refused(request, parsed, _lines(exc.messages[0]), step='options', block=True)
    except ExportCostChangedError as exc:
        return _refused(
            request,
            parsed,
            _lines(
                f'The total changed to {exc.quote} credit{"" if exc.quote == 1 else "s"}. '
                'Ask for a new code to continue.'
            ),
            step='options',
        )
    except NotEnoughCreditsError as exc:
        return _refused(request, parsed, _lines(exc.MESSAGE), step='options', top_up=True)
    except ValidationError as exc:
        return _refused(request, parsed, _lines(*exc.messages), step='options', block=True)
    messages.success(
        request,
        "We're preparing your data. We'll tell you here and by email when it is ready.",
    )
    return hx_redirect(request, reverse('core:account-export-detail', args=[export.pk]))


# -- The pages -----------------------------------------------------------------------------------


@login_required
@require_GET
def exports_page(request: AuthenticatedHttpRequest) -> HttpResponse:
    queryset = (
        AccountExport.objects.filter(user=request.user)
        .exclude(status=ExportStatus.DELETED)
        .order_by('-created_at')
    )
    page_obj = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get('page'))
    names = {e.label: e.name for e in registry.get_exporters()}
    rows = [
        {'export': export, 'summary': ExportOptions.from_dict(export.options).summary(names)}
        for export in page_obj.object_list
    ]
    return render(
        request,
        'core/account_export/list.html',
        {
            'rows': rows,
            'page_obj': page_obj,
            'available': export_storage.is_available(),
            'account_url': account_page_url(),
        },
    )


def _panel_context(export: AccountExport, polls: int) -> dict[str, Any]:
    parts = list(export.parts.order_by('number'))
    built = sum(1 for part in parts if part.built_at is not None)
    ready = export.status == ExportStatus.READY
    names = {e.label: e.name for e in registry.get_exporters()}
    options = ExportOptions.from_dict(export.options)
    return {
        'export': export,
        'parts': [
            {
                'number': part.number,
                'name': part_name(export, part.number),
                'size_bytes': part.size_bytes,
                'built': part.built_at is not None,
            }
            for part in parts
        ]
        if ready
        else [],
        'built_count': built,
        'polls': polls,
        'poll_url': (
            f'{reverse("core:account-export-panel", args=[export.pk])}?polls={polls + 1}'
            if export.status == ExportStatus.BUILDING and polls < _MAX_AUTO_POLLS
            else ''
        ),
        'summary': options.summary(names),
        'stored_files': export.file_count - export.skipped_count,
        'account_url': account_page_url(),
    }


def _polls(request: AuthenticatedHttpRequest) -> int:
    try:
        return max(int(request.GET.get('polls', '0')), 0)
    except ValueError:
        return 0


@login_required
@require_GET
def export_detail(request: AuthenticatedHttpRequest, export_id: str) -> HttpResponse:
    export = owned_export(request, export_id)
    return render(
        request,
        'core/account_export/detail.html',
        _panel_context(export, _polls(request)),
    )


@login_required
@require_GET
def export_panel(request: AuthenticatedHttpRequest, export_id: str) -> HttpResponse:
    """The export's status panel (polled while it is being prepared). Opened directly it goes to
    the page."""
    export = owned_export(request, export_id)
    if not is_htmx(request):
        return redirect('core:account-export-detail', export_id=export.pk)
    return render(
        request,
        'core/account_export/panel.html',
        _panel_context(export, _polls(request)),
    )


@login_required
@require_GET
def export_part_download(
    request: AuthenticatedHttpRequest, export_id: str, number: int
) -> HttpResponse:
    """Redirect to a short-lived "Save As" URL of one zip."""
    export = owned_export(request, export_id)
    limited = ratelimit.hit_user(request.user, 'ACCOUNT_EXPORT_DOWNLOAD_USER')
    if not limited.allowed:
        return ratelimit.page_response(request, limited)
    try:
        url = part_download_url(export, number)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('core:account-export-detail', export_id=export.pk)
    except RuntimeError:
        # No storage registered any more: the feature is off.
        messages.error(request, ExportsOffError.MESSAGE)
        return redirect('core:account-export-detail', export_id=export.pk)
    response = redirect(url)
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
@require_POST
def export_delete(request: AuthenticatedHttpRequest, export_id: str) -> HttpResponse:
    export = owned_export(request, export_id)
    try:
        delete_export(export)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('core:account-export-detail', export_id=export.pk)
    messages.success(request, 'The export was deleted.')
    return redirect('core:account-exports')
