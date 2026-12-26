"""The six sender/recipient emails (spec section 8), all through `apps.core.services.email`, from
and reply-to `no-reply@ziptrigo.com` (that's `AWS_SES_SENDER`'s default, and SES replies default
to the From address when no Reply-To is set, so nothing extra is needed for that). The ones to other
people name the account in the From (`John Doe via ZipTrigo`, issue #489); an anonymous sender has
no name, so theirs don't.

Each function is a `django.tasks` task -- call `<name>.enqueue(...)` from a view, service or job,
never `<name>.call(...)` directly, so a slow send never blocks a request or a job run. Arguments
are plain strings/ids (never model instances): task backends serialize them, and the database
backend persists them between enqueue and execution.
"""

from django.conf import settings
from django.db.models import Sum
from django.tasks import task
from django.template.defaultfilters import filesizeformat
from django.template.loader import render_to_string
from django.urls import reverse

from apps.core.datetime_format import format_utc
from apps.core.services.email import send_email

from ..models import FileTransferSettings, Transfer, TransferFile, TransferStatus
from . import album_choices, album_cover
from .naming import transfer_display_name, transfer_file_label


def dashboard_url() -> str:
    return f'{settings.BASE_URL}{reverse("file_transfer:dashboard")}'


@task
def send_transfer_notification(transfer_id: str, recipient_email: str) -> None:
    """ "Transfer sent" -- to each recipient, on send."""
    try:
        transfer = Transfer.objects.get(id=transfer_id)
    except Transfer.DoesNotExist:
        return

    names = [f.name for f in transfer.files.filter(uploaded=True)]
    summary = album_choices.summary(transfer)
    if summary:
        # Neither the photos' names nor, as on its page, that there are other files.
        template = 'album_sent'
        subject = transfer.title or f'Photo album with {_photos(summary.photos)}'
        context = {
            'title': transfer.title,
            'photos': summary.photos,
            'cover_url': _cover_url(transfer) if album_cover.is_expected(transfer) else '',
        }
    else:
        template = 'transfer_sent'
        subject = _recipient_subject(transfer, names)
        # Every file, however many: this is the one email that doesn't cut the list.
        context = {'files': names, 'fallback_name': transfer_display_name(transfer)}
    context |= {
        'message': transfer.message,
        'link': transfer.absolute_download_url,
        'expires_at': format_utc(transfer.expires_at) + ' UTC' if transfer.expires_at else '',
    }
    send_email(
        to=recipient_email,
        subject=subject,
        text_body=render_to_string(f'file_transfer/emails/{template}.txt', context),
        html_body=render_to_string(f'file_transfer/emails/{template}.html', context),
        sender_name=transfer.owner.name if transfer.owner else '',
    )


def _photos(count: int) -> str:
    return f'{count} photo{"" if count == 1 else "s"}'


def _cover_url(transfer: Transfer) -> str:
    return f'{settings.BASE_URL}{reverse("t:album-cover", args=[transfer.slug])}'


def _recipient_subject(transfer: Transfer, names: list[str]) -> str:
    """The sender's title, else the file's name (and how many more there are).

    A title is free text the sender typed, so both bodies start by saying that a person sent the
    email: the subject alone must not read as a notice from ZipTrigo."""
    if transfer.title:
        return transfer.title
    # `names` holds the uploaded files; `file_label` could name one that is still uploading.
    if not names:
        return transfer_file_label(transfer)
    others = len(names) - 1
    if not others:
        return names[0]
    return f'{names[0]} and {others} more file{"s" if others != 1 else ""}'


@task
def send_sender_copy(transfer_id: str) -> None:
    """Copy/confirmation -- to the sender, on send."""
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if not transfer.owner or not transfer.owner.email:
        return

    name = transfer_display_name(transfer)
    # The subject names the first file, never the title (free text; issue #318).
    subject_name = transfer_file_label(transfer)
    recipients = ', '.join(r.email for r in transfer.recipients.all())
    if recipients:
        first_line = f'Your transfer "{name}" was sent to: {recipients}.'
        subject = f'Your transfer "{subject_name}" is on its way'
    else:
        # A transfer with no recipients (issue #310): nobody was emailed, the sender shares it.
        first_line = f'Your transfer "{name}" is ready. Nobody was emailed: share the link below.'
        subject = f'Your transfer "{subject_name}" is ready to share'
    body = (
        f'{first_line}\n\n'
        f'Download link: {transfer.absolute_download_url}\n'
        f'Manage this transfer: {dashboard_url()}'
    )
    send_email(to=transfer.owner.email, subject=subject, text_body=body)


@task
def send_download_notification(
    transfer_id: str, file_id: str | None, photo_count: int | None = None
) -> None:
    """ "File downloaded" -- to the sender, on each download, if `notify_on_download`.

    `file_id=None` means the zip ("download all", spec section 5), or with `photo_count` a zip of
    that many photos of an album (issue #491)."""
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if not transfer.notify_on_download or not transfer.owner or not transfer.owner.email:
        return

    if photo_count is not None:
        what = _photos(photo_count)
    elif file_id is None:
        what = '"all files"'
    else:
        try:
            file = TransferFile.objects.get(id=file_id)
            what = f'"{file.name}"'
        except TransferFile.DoesNotExist:
            what = '"a file"'

    name = transfer_display_name(transfer)
    send_email(
        to=transfer.owner.email,
        subject=f'{what} {"were" if (photo_count or 0) > 1 else "was"} downloaded',
        text_body=(
            f'Someone just downloaded {what} from your transfer "{name}".\n\n'
            f'Manage this transfer: {dashboard_url()}'
        ),
    )


#: How many file names the expiry reminder lists before it says how many more there are.
MAX_LISTED_FILES = 20


def _file_lines(names: list[str]) -> list[str]:
    """One "- name" line per file, then how many were left out past `MAX_LISTED_FILES`."""
    lines = [f'- {n}' for n in names[:MAX_LISTED_FILES]]
    if len(names) > MAX_LISTED_FILES:
        lines.append(f'- and {len(names) - MAX_LISTED_FILES} more')
    return lines


@task
def send_expires_soon_notification(transfer_id: str) -> None:
    """ "Expires tomorrow" -- to the sender, one day before a time-based expiry.

    The one later email whose subject carries the title (the reminder only goes to the sender,
    who typed it). Without a title neither the subject nor the text names the transfer; the file
    list says what it holds."""
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if not transfer.owner or not transfer.owner.email:
        return

    named = f'Your transfer "{transfer.title}"' if transfer.title else 'Your transfer'
    when = f' ({format_utc(transfer.expires_at)} UTC)' if transfer.expires_at else ''
    body_lines = [f'{named} expires tomorrow{when}.', '']
    names = [f.name for f in transfer.files.filter(uploaded=True)]
    # A file request nobody has uploaded to yet has nothing to list.
    if names:
        body_lines += ['Files:', *_file_lines(names), '']
    body_lines.append(f'Manage this transfer: {dashboard_url()}')

    send_email(
        to=transfer.owner.email,
        subject=f'{named} expires tomorrow'
        if transfer.title
        else 'Your transfer is about to expire',
        text_body='\n'.join(body_lines),
    )


@task
def send_suspended_notification(transfer_id: str) -> None:
    """ "Suspended, out of credits" -- to the sender, on suspension."""
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if not transfer.owner or not transfer.owner.email:
        return

    # Imported here: `metering` imports this module (it queues this task on suspension).
    from .metering import daily_cost

    name = transfer_display_name(transfer)
    grace_days = FileTransferSettings.load().suspension_grace_days
    needed = daily_cost(transfer)
    send_email(
        to=transfer.owner.email,
        subject=f'Your transfer "{transfer_file_label(transfer)}" was suspended (out of credits)',
        text_body=(
            f'Your transfer "{name}" ran out of credits and has been suspended: the download '
            'link is no longer working.\n\n'
            f'Top up your credits within {grace_days} day(s) to automatically resume it, or its '
            f'files will be deleted. You need a balance of at least {needed} '
            f'{"credit" if needed == 1 else "credits"} (one day of storage for this transfer); '
            'a smaller top-up will not resume it.\n\n'
            f'Manage this transfer: {dashboard_url()}'
        ),
    )


@task
def send_files_deleted_notification(transfer_id: str) -> None:
    """ "Files deleted" -- to the sender, after suspension's grace period, natural expiry, or an
    admin takedown (`services.takedown.take_down_transfer`, `notify=True`).

    Sent to `sender_email` when there's no `owner` (issue #59 code review: this used to bail out
    entirely for an anonymous transfer, silently doing nothing even though a "notify sender"
    toggle exists that a caller might expect to work regardless).

    A takedown gets distinct wording from an ordinary expiry/deletion -- "deleted and no longer
    available" reads like the link simply ran its course, not like content was actually removed --
    and, since the reason is already shown on the sender's dashboard either way (`takedown_reason`
    is never secret from the sender, only from anyone else), includes it here too rather than
    making the sender go find it.
    """
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    to_email = transfer.owner.email if transfer.owner else transfer.sender_email
    if not to_email:
        return

    name = transfer_display_name(transfer)
    if transfer.status == TransferStatus.TAKEN_DOWN:
        subject = f'Your transfer "{transfer_file_label(transfer)}" was removed'
        body_lines = [f'Your transfer "{name}" was removed and its files are no longer available.']
        if transfer.takedown_reason:
            body_lines += ['', f'Reason: {transfer.takedown_reason}']
    else:
        subject = f'Files for "{transfer_file_label(transfer)}" have been deleted'
        body_lines = [
            f'The files for your transfer "{name}" have been deleted and are no longer available.'
        ]

    send_email(to=to_email, subject=subject, text_body='\n'.join(body_lines))


def _owner_name(transfer: Transfer) -> str:
    """The owner as an invitee reads it: the account name, never the email (it would show an
    address the owner never chose to share)."""
    owner = transfer.owner
    return (owner.name if owner else '') or 'Someone'


@task
def send_request_invite(transfer_id: str, email: str) -> None:
    """ "<owner> is asking you for files" -- to one person a file request is for (issue #306), at
    creation, when the address is added later and on a resend. The subject is fixed (no title and
    nothing the owner typed in it); the title and message are in the body, autoescaped."""
    try:
        transfer = Transfer.objects.select_related('owner').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    if not transfer.is_request or not transfer.invites.filter(email__iexact=email).exists():
        # Gone from the invitee list (or the request) since this was queued.
        return
    if transfer.is_ended:
        return

    context = {
        'owner_name': _owner_name(transfer),
        'title': transfer.title,
        'message': transfer.message,
        'link': transfer.absolute_download_url,
        'expires_at': format_utc(transfer.expires_at) + ' UTC' if transfer.expires_at else '',
    }
    send_email(
        to=email,
        subject="You've been asked to upload files",
        text_body=render_to_string('file_transfer/emails/request_invite.txt', context),
        html_body=render_to_string('file_transfer/emails/request_invite.html', context),
        sender_name=transfer.owner.name if transfer.owner else '',
    )


@task
def send_request_done_email(transfer_id: str) -> None:
    """ "Your file request is done" -- to the owner, when someone *other than the owner* marked
    their request done (issue #306). Only to a confirmed address, autoescaped, no title in the
    subject."""
    try:
        transfer = Transfer.objects.select_related('owner', 'done_by_user').get(id=transfer_id)
    except Transfer.DoesNotExist:
        return
    owner = transfer.owner
    if owner is None or not owner.email or not owner.email_confirmed:
        return
    if transfer.done_at is None:
        return

    files = transfer.files.filter(uploaded=True)
    count = files.count()
    size = files.aggregate(total=Sum('size'))['total'] or 0
    by = transfer.done_by_user
    who = (by.name or by.email) if by is not None else (transfer.done_by_name or 'someone')
    context = {
        'title': transfer.title,
        'file_count': count,
        'files_noun': 'file' if count == 1 else 'files',
        'size_text': str(filesizeformat(size)).replace('\xa0', ' '),
        'who': who,
        'dashboard_link': f'{dashboard_url()}?kind=request',
    }
    send_email(
        to=owner.email,
        subject='Your file request is done',
        text_body=render_to_string('file_transfer/emails/request_done.txt', context),
        html_body=render_to_string('file_transfer/emails/request_done.html', context),
    )
