"""Email sending with multiple backend support, shared by every app."""

import logging
import unicodedata
from dataclasses import dataclass
from email.header import Header
from email.utils import formataddr, parseaddr
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.exceptions import ClientError
from django.conf import settings
from django.utils.html import escape

if TYPE_CHECKING:
    # `mypy_boto3_ses` ships in the dev-only `boto3-stubs` group (see `pyproject.toml`), so it
    # isn't installed in production. Keep this import type-checking-only -- the annotations below
    # are local variables, which Python never evaluates at runtime -- rather than reintroducing the
    # `ImportError` this used to raise as soon as this module was imported in prod.
    from mypy_boto3_ses import SESClient

logger = logging.getLogger(__name__)

#: The longest personal name put in a From; a longer one is cut.
SENDER_NAME_MAX = 64


def sender_display_name(sender_name: str) -> str:
    """`John Doe via ZipTrigo`, for an email sent on a person's behalf, or `''` for the plain
    sender (issue #489).

    The name is free text someone typed: control and format characters (line breaks, bidi
    overrides) are dropped, white space is collapsed, it is cut to `SENDER_NAME_MAX`, and one
    holding an `@` is not used at all, since an address in a From name reads as a forged sender
    to people and to spam filters. `via ZipTrigo` is always added: the address stays ours, and
    the name must not read as if the person's own mailbox had sent the email."""
    name = ' '.join(sender_name.split())
    name = ''.join(char for char in name if not unicodedata.category(char).startswith('C'))
    name = ' '.join(name.split())[:SENDER_NAME_MAX].rstrip()
    if not name or '@' in unicodedata.normalize('NFKC', name):
        return ''
    return f'{name} via ZipTrigo'


def from_header(sender: str, sender_name: str = '') -> str:
    """The From of an email: `sender` as configured or, with a usable `sender_name`,
    `John Doe via ZipTrigo <the sender's address>`. The result is ASCII whatever the name is
    (SES takes nothing else), provided `sender` is."""
    display = sender_display_name(sender_name)
    if not display:
        return sender
    address = parseaddr(sender)[1]
    if display.isascii():
        return formataddr((display, address))
    # RFC 2047 encoded words, several for a long name; `linesep=''` keeps them on one line.
    return f'{Header(display, "utf-8").encode(linesep="")} <{address}>'


class EmailBackend(Protocol):
    """Protocol for sending a single email."""

    def send_email(
        self,
        to: str,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        sender_name: str = '',
    ):
        """Send an email."""


type EmailBackendClass = type[EmailBackend]


@dataclass(slots=True)
class SesEmailBackend:
    """Email backend using AWS SES."""

    sender: str

    def send_email(
        self,
        to: str,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        sender_name: str = '',
    ):
        if html_body is None:
            # A text-only email still needs an HTML part for SES. Its text is plain text, often
            # with something a sender typed in it (a transfer's message, a file name), so it is
            # escaped: `<b>` must show as `<b>` in the recipient's mail client, not as bold.
            html_body = f'<pre>{escape(text_body)}</pre>'

        region = getattr(settings, 'AWS_REGION', 'us-east-1')
        client: SESClient = boto3.client('ses', region_name=region)

        try:
            client.send_email(
                Source=from_header(self.sender, sender_name),
                Destination={'ToAddresses': [to]},
                Message={
                    'Subject': {'Data': subject, 'Charset': 'UTF-8'},
                    'Body': {
                        'Text': {'Data': text_body, 'Charset': 'UTF-8'},
                        'Html': {'Data': html_body, 'Charset': 'UTF-8'},
                    },
                },
            )
        except ClientError as exc:  # pragma: no cover - network error path
            raise RuntimeError(f'Error sending email via SES: {exc}') from exc


@dataclass(slots=True)
class ConsoleEmailBackend:
    """Email backend that logs emails to stdout.

    Useful for development and tests.
    """

    def send_email(
        self,
        to: str,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        sender_name: str = '',
    ):
        print('=== Email ===')
        if display := sender_display_name(sender_name):
            print(f'From: {display}')
        print(f'To: {to}')
        print(f'Subject: {subject}')
        print('Text:')
        print(text_body)
        if html_body:
            print('HTML:')
            print(html_body)


EMAIL_BACKEND_KIND_TO_CLASS: dict[str, EmailBackendClass] = {
    'console': ConsoleEmailBackend,
    'ses': SesEmailBackend,
}


def parse_email_backend_kinds(raw: str) -> list[str]:
    return list({kind.strip().lower() for kind in raw.split(',') if kind.strip()})


def get_email_backend() -> list[EmailBackendClass]:
    """Return the configured email backend classes.

    Selection is controlled via the `EMAIL_BACKENDS` setting (comma-separated kinds).
    Startup validation happens in `apps/core/checks.py`.
    """

    raw_backends = getattr(settings, 'EMAIL_BACKENDS', '')
    kinds = parse_email_backend_kinds(raw_backends)

    # Validation is expected to happen at startup; keep this defensive anyway.
    if not kinds:
        raise RuntimeError('EMAIL_BACKENDS is not configured.')

    unknown = [k for k in kinds if k not in EMAIL_BACKEND_KIND_TO_CLASS]
    if unknown:
        raise RuntimeError(f'Unknown EMAIL_BACKENDS kind(s): {unknown}')

    return [EMAIL_BACKEND_KIND_TO_CLASS[k] for k in kinds]


def build_email_backend(backend_cls: EmailBackendClass) -> EmailBackend:
    if backend_cls is SesEmailBackend:
        return SesEmailBackend(
            sender=getattr(settings, 'AWS_SES_SENDER', 'no-reply@ziptrigo.com'),
        )
    return backend_cls()


def send_email(
    *,
    to: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
    backend_classes: list[EmailBackendClass] | None = None,
    sender_name: str = '',
) -> tuple[int, int]:
    """Send the same email using all configured backends.

    `sender_name` is the person the email is sent for (an email to somebody else that they
    asked for): the From then reads `<name> via ZipTrigo`, at our own address (see
    `sender_display_name`).

    Returns a tuple of (success_count, failure_count).
    """

    if backend_classes is None:
        backend_classes = get_email_backend()

    successes = 0
    failures = 0

    for backend_cls in backend_classes:
        backend_name = getattr(backend_cls, '__name__', str(backend_cls))
        try:
            backend = build_email_backend(backend_cls)
            backend.send_email(
                to=to,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                sender_name=sender_name,
            )
            successes += 1
        except Exception:
            failures += 1
            logger.exception('Email backend %s failed to send email', backend_name)

    return successes, failures
