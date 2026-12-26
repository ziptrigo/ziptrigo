"""Findings of the E2E browser run (issue #152): emails, the dashboard row, the manage page."""

import re
from unittest import mock

import pytest
from django.urls import reverse
from django.utils import timezone

from .. import services
from ..models import Transfer, TransferFile, TransferRecipient, TransferStatus
from ..services import emails

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

SENDER_LINE = 'Sent to you by someone using ZipTrigo.'


def _file(transfer: Transfer, name: str, *, uploaded: bool = True) -> TransferFile:
    return TransferFile.objects.create(
        transfer=transfer, name=name, size=10, storage_key=f'k/{name}', uploaded=uploaded
    )


def _sent(transfer: Transfer) -> mock.MagicMock:
    with mock.patch('apps.file_transfer.services.emails.send_email') as send:
        emails.send_transfer_notification.call(str(transfer.id), 'to@example.com')
    send.assert_called_once()
    return send


class TestRecipientEmail:
    def test_names_every_uploaded_file(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        for name in ('a.txt', 'b.txt', 'c.txt'):
            _file(transfer, name)
        _file(transfer, 'paused.bin', uploaded=False)

        kwargs = _sent(transfer).call_args.kwargs

        assert kwargs['text_body'].startswith(
            f'{SENDER_LINE}\n\nYou have received 3 files:\n- a.txt\n- b.txt\n- c.txt\n'
        )
        assert 'paused.bin' not in kwargs['text_body']
        assert kwargs['subject'] == 'a.txt and 2 more files'

    def test_subject_skips_a_file_still_uploading(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        _file(transfer, 'paused.bin', uploaded=False)
        _file(transfer, 'a.txt')
        _file(transfer, 'b.txt')

        assert _sent(transfer).call_args.kwargs['subject'] == ('a.txt and 1 more file')

    def test_one_file(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        _file(transfer, 'only.pdf')

        kwargs = _sent(transfer).call_args.kwargs

        assert kwargs['text_body'].startswith(
            f'{SENDER_LINE}\n\nYou have received a file: only.pdf.\n'
        )
        assert kwargs['subject'] == 'only.pdf'

    def test_long_lists_are_not_cut(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        for i in range(emails.MAX_LISTED_FILES + 3):
            _file(transfer, f'f{i:02}.txt')

        kwargs = _sent(transfer).call_args.kwargs

        last = f'f{emails.MAX_LISTED_FILES + 2:02}.txt'
        assert f'- {last}\n' in kwargs['text_body']
        assert f'{last}</li>' in kwargs['html_body']
        assert 'more' not in kwargs['text_body']

    def test_the_title_is_the_subject(self, user):
        transfer = Transfer.objects.create(
            owner=user, status=TransferStatus.ACTIVE, title='Q3 report'
        )
        for name in ('a.txt', 'b.txt'):
            _file(transfer, name)

        kwargs = _sent(transfer).call_args.kwargs

        assert kwargs['subject'] == 'Q3 report'
        # The title is not repeated in the bodies.
        assert 'Q3 report' not in kwargs['text_body']
        assert 'Q3 report' not in kwargs['html_body']

    def test_html_lists_several_files_as_bullets_in_monospace(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        for name in ('a.txt', 'b.txt'):
            _file(transfer, name)

        html = _sent(transfer).call_args.kwargs['html_body']

        # The font is set once, on the list, not on every bullet.
        assert re.search(r'<ul style="[^"]*font-family: ui-monospace', html)
        assert html.count('<li>') == 2
        assert f'href="{transfer.absolute_download_url}"' in html

    def test_html_shows_a_single_file_name_in_monospace(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        _file(transfer, 'only.pdf')

        html = _sent(transfer).call_args.kwargs['html_body']

        span = r'<span style="font-family: ui-monospace[^"]*">only\.pdf</span>'
        assert re.search(f'You have received a file: {span}', html)
        assert '<ul' not in html

    def test_the_html_says_a_person_sent_it_before_anything_the_sender_typed(self, user):
        transfer = Transfer.objects.create(
            owner=user, status=TransferStatus.ACTIVE, message='Your account is locked'
        )
        _file(transfer, 'a.txt')

        html = _sent(transfer).call_args.kwargs['html_body']

        assert html.index(SENDER_LINE) < html.index('a.txt') < html.index('Your account is locked')

    def test_html_keeps_the_messages_line_breaks(self, user):
        transfer = Transfer.objects.create(
            owner=user, status=TransferStatus.ACTIVE, message='Hello\nsecond line\n\nBye'
        )
        _file(transfer, 'a.txt')

        kwargs = _sent(transfer).call_args.kwargs

        assert 'Hello<br>second line<br><br>Bye</p>' in kwargs['html_body']
        assert 'Hello\nsecond line\n\nBye\n\nDownload: ' in kwargs['text_body']

    def test_text_layout_with_no_message_and_no_expiry(self, user):
        transfer = Transfer.objects.create(owner=user, status=TransferStatus.ACTIVE)
        _file(transfer, 'a.txt')

        text = _sent(transfer).call_args.kwargs['text_body']

        assert text == (
            f'{SENDER_LINE}\n\n'
            'You have received a file: a.txt.\n\n'
            f'Download: {transfer.absolute_download_url}\n'
        )

    def test_the_expiry_line_is_set_apart_from_the_download_line(self, user):
        transfer = Transfer.objects.create(
            owner=user,
            status=TransferStatus.ACTIVE,
            expires_at=timezone.now() + timezone.timedelta(days=3),
        )
        _file(transfer, 'a.txt')

        text = _sent(transfer).call_args.kwargs['text_body']

        assert f'Download: {transfer.absolute_download_url}\n\nThis link expires on ' in text


class TestDashboardRow:
    def test_ended_row_shows_when_it_ended_and_no_copy_link(self, client, user):
        transfer = Transfer.objects.create(
            owner=user,
            status=TransferStatus.EXPIRED,
            completed_at=timezone.now(),
            ended_at=timezone.now(),
            expires_at=timezone.now() + timezone.timedelta(days=3),
        )
        _file(transfer, 'old.txt')
        client.force_login(user)

        html = client.get(reverse('file_transfer:dashboard'), {'filter': 'ended'}).content.decode()

        assert 'Ended:' in html
        assert 'Expires:' not in html
        assert 'data-copy-url' not in html

    def test_resend_says_it_sent_the_email(self, client, funded_user, monkeypatch):
        transfer = Transfer.objects.create(
            owner=funded_user, status=TransferStatus.ACTIVE, completed_at=timezone.now()
        )
        _file(transfer, 'r.txt')
        recipient = TransferRecipient.objects.create(transfer=transfer, email='r@example.com')
        monkeypatch.setattr(services, 'resend_recipient_email', lambda *a, **k: None)
        client.force_login(funded_user)

        response = client.post(
            reverse('file_transfer:resend-recipient', args=[transfer.id, recipient.id]),
            HTTP_HX_REQUEST='true',
        )

        assert response.status_code == 200
        assert 'Sent the email to r@example.com again.' in response.content.decode()


class TestManagePage:
    def test_disable_asks_first_and_count_has_no_stray_space(self, client):
        transfer = Transfer.objects.create(
            owner=None, sender_email='s@example.com', status=TransferStatus.ACTIVE
        )

        html = client.get(f'/t/{transfer.slug}/manage/{transfer.manage_token}/').content.decode()

        assert 'Downloaded 0 times.' in html
        assert 'x-data="confirmModal"' in html
        # Without JavaScript the button still submits a plain form.
        assert (
            f'<form method="post" action="/t/{transfer.slug}/manage/{transfer.manage_token}/disable/">'
            in html
        )
        assert 'data-title="Disable this transfer?"' in html


class TestEmailsEscapeWhatTheSenderTyped:
    """What the sender typed (the message, file names) must arrive as text in the HTML part, not as
    markup, and the title is not in it at all."""

    def test_recipient_email_html_part_escapes_the_message_and_file_name(self, user, settings):
        settings.EMAIL_BACKENDS = 'ses'
        transfer = Transfer.objects.create(
            owner=user,
            status=TransferStatus.ACTIVE,
            title='<b>Urgent</b>',
            message='<a href="https://evil.example">Click to verify</a>',
        )
        _file(transfer, '<img src=x onerror=alert(1)>.pdf')

        with mock.patch('apps.core.services.email.boto3.client') as client_factory:
            emails.send_transfer_notification.call(str(transfer.id), 'to@example.com')

        html = client_factory.return_value.send_email.call_args.kwargs['Message']['Body']['Html']
        assert '<a href="https://evil.example' not in html['Data']
        assert '<img' not in html['Data']
        assert '<b>' not in html['Data']
        # The title is only the subject.
        assert 'Urgent' not in html['Data']
        assert (
            '&lt;a href=&quot;https://evil.example&quot;&gt;Click to verify&lt;/a&gt;'
            in (html['Data'])
        )
        assert '&lt;img src=x onerror=alert(1)&gt;.pdf' in html['Data']
