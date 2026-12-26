"""The SES email backend: what it hands to SES, that a text-only email's HTML part is escaped, and
the From of an email sent on a person's behalf (issue #489)."""

from email.header import decode_header, make_header
from email.utils import parseaddr
from unittest import mock

import pytest

from apps.core.services.email import (
    SENDER_NAME_MAX,
    SesEmailBackend,
    from_header,
    send_email,
    sender_display_name,
)

pytestmark = pytest.mark.unit


def _sent_message(text_body: str, html_body: str | None = None) -> dict:
    with mock.patch('apps.core.services.email.boto3.client') as client_factory:
        SesEmailBackend(sender='no-reply@ziptrigo.com').send_email(
            to='to@example.com', subject='Subject', text_body=text_body, html_body=html_body
        )
    client_factory.return_value.send_email.assert_called_once()
    return client_factory.return_value.send_email.call_args.kwargs['Message']


class TestSesEmailBackend:
    def test_text_only_email_gets_an_escaped_html_part(self):
        message = _sent_message('Hi <b>there</b> & <script>alert(1)</script>\nsecond line')

        assert message['Body']['Html']['Data'] == (
            '<pre>Hi &lt;b&gt;there&lt;/b&gt; &amp; &lt;script&gt;alert(1)&lt;/script&gt;\n'
            'second line</pre>'
        )
        assert message['Body']['Text']['Data'] == (
            'Hi <b>there</b> & <script>alert(1)</script>\nsecond line'
        )

    def test_an_explicit_html_body_is_sent_as_given(self):
        message = _sent_message('plain', '<p>Already <strong>escaped</strong> by its template</p>')

        assert message['Body']['Html']['Data'] == (
            '<p>Already <strong>escaped</strong> by its template</p>'
        )

    def test_links_in_a_text_only_email_survive_escaping(self):
        message = _sent_message('Download: https://app.example.com/t/abc/?a=1&b=2')

        # `&` becomes `&amp;`, which a mail client reads back as `&`: the URL is unchanged.
        assert message['Body']['Html']['Data'] == (
            '<pre>Download: https://app.example.com/t/abc/?a=1&amp;b=2</pre>'
        )


SENDER = 'no-reply@ziptrigo.com'


def _decoded(header: str) -> tuple[str, str]:
    name, address = parseaddr(header)
    return str(make_header(decode_header(name))), address


class TestSenderName:
    def test_no_name_leaves_the_sender_as_configured(self):
        assert from_header(SENDER) == SENDER
        assert from_header(SENDER, '   ') == SENDER

    def test_the_name_is_followed_by_via_ziptrigo_at_our_address(self):
        assert from_header(SENDER, 'John Doe') == f'John Doe via ZipTrigo <{SENDER}>'

    def test_a_display_name_already_configured_is_replaced(self):
        header = from_header(f'ZipTrigo <{SENDER}>', 'John Doe')

        assert header == f'John Doe via ZipTrigo <{SENDER}>'

    @pytest.mark.parametrize('name', ['Doe, John', 'John "JD" Doe', 'John <boss at evil.example>'])
    def test_specials_stay_inside_the_name(self, name):
        assert parseaddr(from_header(SENDER, name)) == (f'{name} via ZipTrigo', SENDER)

    @pytest.mark.parametrize('name', ['john@evil.example', 'Support \uff20 bank'])
    def test_a_name_with_an_at_sign_is_not_used(self, name):
        assert from_header(SENDER, name) == SENDER

    def test_line_breaks_and_bidi_controls_are_dropped(self):
        name = 'John\r\nBcc: x\u202eDoe\u200b'

        assert sender_display_name(name) == 'John Bcc: xDoe via ZipTrigo'

    def test_a_long_name_is_cut(self):
        assert sender_display_name('a' * 200) == f'{"a" * SENDER_NAME_MAX} via ZipTrigo'

    @pytest.mark.parametrize('name', ['João Coelho', '山田太郎' * 16])
    def test_a_non_ascii_name_is_encoded_on_one_line(self, name):
        header = from_header(SENDER, name)

        assert header.isascii()
        assert '\n' not in header
        assert all(len(word) <= 76 for word in header.split(' '))
        assert _decoded(header) == (f'{name} via ZipTrigo', SENDER)

    def test_ses_gets_it_as_the_source(self):
        with mock.patch('apps.core.services.email.boto3.client') as client_factory:
            SesEmailBackend(sender=SENDER).send_email(
                to='to@example.com', subject='S', text_body='B', sender_name='John Doe'
            )

        source = client_factory.return_value.send_email.call_args.kwargs['Source']
        assert source == f'John Doe via ZipTrigo <{SENDER}>'

    def test_send_email_passes_the_name_to_the_backends(self):
        backend = mock.Mock()
        with mock.patch('apps.core.services.email.build_email_backend', return_value=backend):
            send_email(
                to='to@example.com',
                subject='S',
                text_body='B',
                sender_name='John Doe',
                backend_classes=[mock.Mock()],
            )

        assert backend.send_email.call_args.kwargs['sender_name'] == 'John Doe'
