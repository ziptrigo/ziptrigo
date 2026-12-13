"""The emailed code that starts an account export (issue #416)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.models import CoreSettings, EmailVerification
from apps.core.services.account_export import code as export_code
from apps.core.services.account_export.errors import CodeCooldownError, CodeError
from apps.core.services.email_verification import start

from .support import make_user

pytestmark = [pytest.mark.django_db]


@pytest.fixture(autouse=True)
def no_cooldown(db):
    CoreSettings.objects.update_or_create(
        pk=1, defaults={'email_verification_resend_cooldown_seconds': 0}
    )


def test_a_code_is_emailed_to_the_users_own_address(user, sent):
    export_code.send_code(user)
    (email,) = sent.to('data export code')
    assert email['to'] == user.email
    assert email['subject'] == 'Your ZipTrigo data export code'
    assert 'Hi Test User' in email['text_body'] and 'Hi Test User' in email['html_body']
    assert sent.code in email['text_body'] and sent.code in email['html_body']
    assert 'expires in 10 minutes' in email['text_body']


def test_the_html_is_autoescaped_because_the_name_is_free_text(user, sent):
    user.name = '<script>alert(1)</script>'
    user.save()
    export_code.send_code(user)
    html = sent.items[-1]['html_body']
    assert '<script>' not in html and '&lt;script&gt;' in html


def test_the_right_code_works_once(user, sent):
    export_code.send_code(user)
    code = sent.code
    assert export_code.check_code(user, code) is True
    assert export_code.check_code(user, code) is False


def test_a_wrong_code_does_not_work_and_costs_an_attempt(user, sent):
    export_code.send_code(user)
    wrong = '000000' if sent.code != '000000' else '111111'
    assert export_code.check_code(user, wrong) is False
    row = EmailVerification.objects.get()
    assert row.attempts == 1 and row.confirmed_at is None
    assert export_code.check_code(user, sent.code) is True


def test_the_code_expires_after_ten_minutes(user, sent):
    export_code.send_code(user)
    row = EmailVerification.objects.get()
    assert abs(row.expires_at - row.created_at - export_code.CODE_VALIDITY) < timedelta(seconds=5)
    EmailVerification.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert export_code.check_code(user, sent.code) is False


def test_a_new_code_replaces_the_old_one(user, sent):
    export_code.send_code(user)
    first = sent.code
    export_code.send_code(user)
    assert export_code.check_code(user, first) is False
    assert export_code.check_code(user, sent.code) is True


def test_spaces_and_hyphens_in_a_typed_code_are_ignored(user, sent):
    export_code.send_code(user)
    code = sent.code
    assert export_code.clean_code(f' {code[:3]} - {code[3:]}\n') == code
    assert export_code.check_code(user, f'{code[:3]}-{code[3:]}') is True


def test_a_code_is_for_one_user_only(user, sent):
    other = make_user('other@example.com')
    export_code.send_code(user)
    assert export_code.check_code(other, sent.code) is False
    assert export_code.check_code(user, sent.code) is True


def test_a_code_from_another_flow_is_not_accepted_and_does_not_confirm(user, sent):
    codes = []

    def build(context):
        codes.append(context.code)
        return 'x', context.code, '<p>x</p>'

    start(user.email, 'accounts.login_otp', build_email=build)
    assert export_code.check_code(user, codes[0]) is False


def test_the_purpose_is_scoped_to_the_user(user):
    assert export_code.purpose_for(user) == f'core.account_export:{user.pk}'


def test_invalidating_pending_codes_retires_them(user, sent):
    export_code.send_code(user)
    assert export_code.invalidate_pending(user) == 1
    assert export_code.check_code(user, sent.code) is False


def test_a_correct_code_confirms_an_unconfirmed_address_and_a_wrong_one_does_not(sent):
    user = make_user('unconfirmed@example.com', confirmed=False)
    export_code.send_code(user)
    assert export_code.check_code(user, '000000') is False
    user.refresh_from_db()
    assert not user.email_confirmed
    assert export_code.check_code(user, sent.code) is True
    user.refresh_from_db()
    assert user.email_confirmed and user.email_confirmed_at is not None


def test_confirming_through_the_code_sends_the_confirmed_signal(
    sent, django_capture_on_commit_callbacks
):
    from apps.accounts.signals import email_confirmed

    user = make_user('signal@example.com', confirmed=False)
    heard = []
    email_confirmed.connect(
        lambda sender, user, **kw: heard.append(user), weak=False, dispatch_uid='t'
    )
    try:
        export_code.send_code(user)
        with django_capture_on_commit_callbacks(execute=True):
            export_code.check_code(user, sent.code)
    finally:
        email_confirmed.disconnect(dispatch_uid='t')
    assert [u.pk for u in heard] == [user.pk]


def test_asking_again_within_the_cooldown_says_how_long(user, sent):
    CoreSettings.objects.update_or_create(
        pk=1, defaults={'email_verification_resend_cooldown_seconds': 60}
    )
    export_code.send_code(user)
    with pytest.raises(CodeCooldownError) as raised:
        export_code.send_code(user)
    assert 'A code was sent a moment ago.' in raised.value.messages[0]
    assert 0 < raised.value.retry_after <= 60
    assert len(sent.codes()) == 1


def test_the_daily_cap_per_address_is_a_clear_message(user, sent, settings, ratelimit_clock):
    settings.RATELIMIT_ENABLE = True
    limit = settings.RATELIMIT_RULES['EMAIL_VERIFICATION_START_EMAIL'][0]
    for _ in range(limit):
        export_code.send_code(user)
    with pytest.raises(CodeError, match='Too many codes were sent'):
        export_code.send_code(user)


def test_the_daily_cap_is_its_own_group_so_it_cannot_starve_other_flows(
    user, sent, settings, ratelimit_clock
):
    settings.RATELIMIT_ENABLE = True
    limit = settings.RATELIMIT_RULES['EMAIL_VERIFICATION_START_EMAIL'][0]
    for _ in range(limit):
        export_code.send_code(user)
    # Another purpose for the same address still gets its own budget.
    start(user.email, 'accounts.login_otp', build_email=lambda c: ('s', c.code, '<p>x</p>'))


def test_a_send_that_fails_everywhere_is_a_message_and_leaves_nothing(user, monkeypatch):
    monkeypatch.setattr('apps.core.services.email_verification.send_email', lambda **kwargs: (0, 1))
    with pytest.raises(CodeError, match="couldn't send the email"):
        export_code.send_code(user)
    assert not EmailVerification.objects.exists()
