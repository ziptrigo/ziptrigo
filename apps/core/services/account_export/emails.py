"""The emails of the account export (issue #416): "your data is ready" and the code that starts one
(`code.render_code_email`). A `django.tasks` task on the `default` queue (call `.enqueue(...)`),
taking a plain id and re-reading the rows, the way every product's export email does. The body is
rendered from `core/emails/` templates; the HTML one is autoescaped. Nothing user-controlled is in
a subject, and the link is to the export's page (behind sign-in), never to a file. Only to a
*confirmed* address of an active account."""

import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.tasks import task
from django.template.loader import render_to_string
from django.urls import reverse

from apps.core.datetime_format import format_utc
from apps.core.models import AccountExport
from apps.core.models.exports import ExportStatus
from apps.core.services.email import send_email

logger = logging.getLogger(__name__)

READY_SUBJECT = 'Your ZipTrigo data export is ready'


@task(queue_name='default')
def send_export_ready_email(export_id: str) -> None:
    try:
        export = AccountExport.objects.select_related('user').get(pk=export_id)
    except AccountExport.DoesNotExist, ValidationError:
        return
    user = export.user
    if export.status != ExportStatus.READY or not user.email or not user.email_confirmed:
        return
    active = getattr(type(user), 'STATUS_ACTIVE', 'ACTIVE')
    if not user.is_active or getattr(user, 'status', active) != active:
        return
    context = {
        'greeting_name': user.name or user.email,
        'part_count': export.part_count,
        'file_count': export.file_count - export.skipped_count,
        'expires': format_utc(export.expires_at) if export.expires_at else '',
        'export_url': settings.BASE_URL.rstrip('/')
        + reverse('core:account-export-detail', args=[export.pk]),
    }
    send_email(
        to=user.email,
        subject=READY_SUBJECT,
        text_body=render_to_string('core/emails/account_export_ready.txt', context),
        html_body=render_to_string('core/emails/account_export_ready.html', context),
    )
