"""The "Download your data" dialog, the emailed code and the export's pages (issue #416)."""

import html as htmllib
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import add_credits, get_balance
from apps.core import account_export as registry
from apps.core import ratelimit
from apps.core.datetime_format import DisplayFormats, format_date
from apps.core.models import AccountExport, EmailVerification
from apps.core.models.exports import ExportStatus
from apps.core.services.account_export import code as export_code
from apps.core.services.account_export import limits
from apps.core.services.account_export import storage as export_storage
from apps.core.services.account_export.errors import NotEnoughCreditsError

from .support import FakeFile, build_all, make_files_exporter, make_user, start

pytestmark = [pytest.mark.django_db]

#: What a signed-in user with the default settings reads (`11/05/2026`).
MDY = DisplayFormats('mdy', '12h')

HTMX = {'HTTP_HX_REQUEST': 'true'}
NEW = 'core:account-export-new'
CODE = 'core:account-export-code'


def text(response) -> str:
    """The page as text: what a person reads (quotes and ampersands unescaped)."""
    return htmllib.unescape(response.content.decode())


def post(client, name, data, **extra):
    return client.post(reverse(name), data, **{**HTMX, **extra})


def started_at(user, when, status=ExportStatus.READY) -> AccountExport:
    """An export started `when` (an export row is what counts toward the quota)."""
    export = AccountExport.objects.create(user=user, status=status)
    AccountExport.objects.filter(pk=export.pk).update(created_at=when)
    return export


def options(**overrides) -> dict:
    data = {'options_posted': '1', 'json': '1', 'confirm_cost': '0'}
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not None}


@pytest.fixture
def shop(bucket):
    return make_files_exporter(
        'shop',
        bucket,
        [FakeFile('a', 'a.txt', b'x' * 2048), FakeFile('b', 'b.txt', b'y' * 10)],
        price=3,
        warning='These files hold full taxpayer IDs.',
        name='Shop',
    )


@pytest.fixture
def with_shop(shop, only_core_exporters):
    with registry.registered(*only_core_exporters, shop):
        yield shop


class TestTheDialog:
    def test_it_opens_with_json_ticked_and_the_code_button(self, signed_in, only_core_exporters):
        response = signed_in.get(reverse(NEW), **HTMX)
        assert response.status_code == 200
        html = response.content.decode()
        assert 'role="dialog"' in html and 'Download your data' in html
        assert 'id="account-export-json" name="json" value="1" checked' in html
        assert 'id="account-export-xlsx" name="xlsx" value="1" checked' not in html
        assert 'Send me a code' in html
        assert 'This is free.' in html
        assert 'Also download files' not in html  # no app has files

    def test_without_htmx_it_goes_to_the_account_page(self, signed_in):
        response = signed_in.get(reverse(NEW))
        assert response.status_code == 302
        assert response['Location'] == reverse('accounts:account') + '#your-data'

    def test_it_needs_a_session(self, client):
        response = client.get(reverse(NEW), **HTMX)
        assert response.status_code in (302, 200) and response.status_code != 500
        assert 'Download your data' not in response.content.decode()

    def test_files_are_offered_with_each_apps_count_size_and_price(self, signed_in, with_shop):
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'Also download files' in html
        assert 'data-export-files' not in html  # not ticked yet: the choices are hidden

        html = signed_in.get(
            reverse(NEW),
            {
                'options_posted': '1',
                'json': '1',
                'files': '1',
                'files_posted': '1',
                'file_current': '1',
            },
            **HTMX,
        ).content.decode()
        assert 'data-export-files' in html
        assert 'id="account-export-app-shop"' in html
        assert '2 files (2.0\xa0KB), 6 credits (3 each)' in html
        assert 'data-export-warning' not in html  # the app is not ticked
        assert '0 files' not in html

    def test_the_apps_are_ticked_by_default_and_their_warning_shows_when_ticked(
        self, signed_in, with_shop
    ):
        html = signed_in.get(
            reverse(NEW),
            {
                'options_posted': '1',
                'json': '1',
                'files': '1',
                'files_posted': '1',
                'file_current': '1',
                'file_app': 'shop',
            },
            **HTMX,
        ).content.decode()
        assert 'data-export-warning="shop"' in html and 'full taxpayer IDs' in html
        assert 'This costs <strong class="font-semibold">6 credits</strong>' in html
        assert '<strong class="font-semibold">2 files</strong>' in html

    def test_ticking_files_for_the_first_time_shows_the_usual_choices_ticked(
        self, signed_in, with_shop, bucket, only_core_exporters
    ):
        # The form that ticks "Also download files" does not have the choices yet. An app with a
        # warning (the shop's files "hold full taxpayer IDs") is not ticked for the user: they
        # tick it, and then see the warning.
        plain = make_files_exporter('plain', bucket, [FakeFile('p', 'p.txt', b'z')], name='Plain')
        with registry.registered(*only_core_exporters, with_shop, plain):
            html = signed_in.get(
                reverse(NEW), {'options_posted': '1', 'json': '1', 'files': '1'}, **HTMX
            ).content.decode()
        assert 'data-export-files' in html and 'name="files_posted"' in html
        current = html.split('id="account-export-current"')[1].split('>')[0]
        shop_box = html.split('id="account-export-app-shop"')[1].split('>')[0]
        plain_box = html.split('id="account-export-app-plain"')[1].split('>')[0]
        assert 'checked' in current and 'checked' in plain_box and 'checked' not in shop_box
        assert 'checked' not in html.split('id="account-export-originals"')[1].split('>')[0]
        assert 'data-export-warning' not in html

    def test_a_change_of_options_answers_the_form_alone(self, signed_in, with_shop):
        whole = signed_in.get(reverse(NEW), **HTMX).content.decode()
        form = signed_in.get(
            reverse(NEW),
            {'options_posted': '1', 'json': '1', 'files': '1', 'files_posted': '1'},
            **HTMX,
            HTTP_HX_TARGET='account-export-form',
        ).content.decode()
        assert 'role="dialog"' in whole and 'role="dialog"' not in form
        assert form.lstrip().startswith('<form id="account-export-form"')

    def test_the_cost_follows_what_is_ticked(self, signed_in, with_shop):
        def cost(**extra):
            data = {
                'options_posted': '1',
                'json': '1',
                'files': '1',
                'files_posted': '1',
                'file_current': '1',
                **extra,
            }
            data = {key: value for key, value in data.items() if value is not None}
            html = signed_in.get(reverse(NEW), data, **HTMX).content.decode()
            return int(html.split('name="confirm_cost" value="')[1].split('"')[0])

        assert cost() == 0  # no app ticked
        assert cost(file_app='shop') == 6
        assert cost(file_app='shop', file_current=None) == 0  # neither kind ticked: nothing

    def test_it_says_when_the_balance_is_short_with_a_top_up_link(self, signed_in, with_shop, user):
        html = signed_in.get(
            reverse(NEW),
            {
                'options_posted': '1',
                'json': '1',
                'files': '1',
                'files_posted': '1',
                'file_current': '1',
                'file_app': 'shop',
            },
            **HTMX,
        ).content.decode()
        assert 'Your balance is 0' in html and 'Top up your credits' in html

    def test_it_is_refused_with_a_reason_when_no_storage_is_registered(
        self, signed_in, only_core_exporters
    ):
        export_storage.set_storage(None)
        html = text(signed_in.get(reverse(NEW), **HTMX))
        assert "Downloading your data isn't available on this site right now." in html
        assert 'Send me a code' not in html

    def test_it_is_refused_while_an_export_is_being_prepared(
        self, signed_in, funded, only_core_exporters
    ):
        start(funded)
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'An export is already being prepared' in html
        assert 'Send me a code' not in html

    def test_it_says_when_the_next_export_is_allowed_once_three_were_started(
        self, signed_in, user, only_core_exporters
    ):
        """A rolling window of 30 days over the exports started: the next one is allowed when the
        oldest counted one leaves it (here the first, 20 days ago: in 10 days)."""
        now = timezone.now()
        for days_ago in (20, 10, 1):
            started_at(user, now - timedelta(days=days_ago))
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'You can download your data 3 times every 30 days' in html
        allowed = timezone.localdate(now + timedelta(days=10))
        assert f'The next one is allowed on {format_date(allowed, "full", MDY)}.' in html
        assert 'Send me a code' not in html

    def test_an_export_that_failed_or_was_deleted_still_counts(
        self, signed_in, user, only_core_exporters
    ):
        now = timezone.now()
        for status in (ExportStatus.FAILED, ExportStatus.DELETED, ExportStatus.EXPIRED):
            started_at(user, now - timedelta(days=2), status=status)
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'You can download your data 3 times every 30 days' in html

    def test_two_are_not_enough_and_old_ones_leave_the_window(
        self, signed_in, user, only_core_exporters
    ):
        now = timezone.now()
        started_at(user, now - timedelta(days=31))  # out of the window
        started_at(user, now - timedelta(days=29, hours=23))
        started_at(user, now - timedelta(days=5))
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'Send me a code' in html

    def test_the_quota_does_not_depend_on_rate_limiting_being_on(
        self, signed_in, user, settings, only_core_exporters
    ):
        settings.RATELIMIT_ENABLE = False
        for days_ago in (3, 2, 1):
            started_at(user, timezone.now() - timedelta(days=days_ago))
        html = signed_in.get(reverse(NEW), **HTMX).content.decode()
        assert 'The next one is allowed on' in html and 'Send me a code' not in html

    def test_the_dialog_is_rate_limited(
        self, signed_in, settings, ratelimit_clock, only_core_exporters
    ):
        settings.RATELIMIT_ENABLE = True
        for _ in range(30):
            assert signed_in.get(reverse(NEW), **HTMX).status_code == 200
        response = signed_in.get(reverse(NEW), **HTMX)
        assert response.status_code == 429 and 'Retry-After' in response


class TestAskingForTheCode:
    def test_it_emails_a_code_and_shows_the_code_step(
        self, signed_in, user, sent, only_core_exporters
    ):
        response = post(signed_in, CODE, options(json=None, xlsx='1'))
        assert response.status_code == 200
        html = response.content.decode()
        assert 'Enter your code' in html and 't•••@example.com' in html
        assert 'name="xlsx" value="1"' in html and 'name="json"' not in html
        assert 'name="confirm_cost" value="0"' in html
        (email,) = sent.to('data export code')
        assert email['to'] == user.email
        assert email['subject'] == 'Your ZipTrigo data export code'
        assert sent.code not in email['subject']
        assert 'expires in 10 minutes' in email['text_body'].replace('works once and ', '')
        assert sent.code in email['html_body']

    def test_the_code_is_valid_for_ten_minutes_and_bound_to_the_user_and_this_flow(
        self, signed_in, user, sent, only_core_exporters
    ):
        post(signed_in, CODE, options())
        row = EmailVerification.objects.get()
        assert row.purpose == f'core.account_export:{user.pk}'
        assert (
            timedelta(minutes=9, seconds=50)
            < row.expires_at - row.created_at
            <= timedelta(minutes=10)
        )

    @pytest.mark.parametrize(
        ('overrides', 'message'),
        [
            ({'json': None}, 'Choose at least one format: JSON, XLSX or both.'),
            ({'confirm_cost': None}, 'Confirm the total to continue.'),
        ],
    )
    def test_a_refusal_is_a_422_that_sends_no_code_and_spends_no_budget(
        self,
        signed_in,
        user,
        sent,
        only_core_exporters,
        overrides,
        message,
        settings,
        ratelimit_clock,
    ):
        settings.RATELIMIT_ENABLE = True
        response = post(signed_in, CODE, options(**overrides))
        assert response.status_code == 422
        assert message in response.content.decode()
        assert not sent.items and not EmailVerification.objects.exists()
        assert ratelimit.peek_user(user, 'ACCOUNT_EXPORT_CODE_USER').remaining == 5
        assert not AccountExport.objects.filter(user=user).exists()

    def test_a_field_error_is_under_the_field(self, signed_in, only_core_exporters):
        response = post(signed_in, CODE, options(json=None))
        assert '<li data-field-error="json">Choose at least one format' in response.content.decode()

    def test_files_need_a_kind_and_an_app(self, signed_in, with_shop, sent):
        response = post(signed_in, CODE, options(files='1', files_posted='1', file_app='shop'))
        assert 'Choose current files, kept originals or both.' in response.content.decode()
        response = post(signed_in, CODE, options(files='1', files_posted='1', file_current='1'))
        assert (
            'Choose at least one app, or untick Also download files.' in response.content.decode()
        )
        assert not sent.items

    def test_a_changed_total_shows_the_new_one_and_sends_no_code(
        self, signed_in, funded, with_shop, sent
    ):
        response = post(
            signed_in,
            CODE,
            options(
                files='1', files_posted='1', file_current='1', file_app='shop', confirm_cost='4'
            ),
        )
        assert response.status_code == 422
        html = response.content.decode()
        assert 'The total changed to 6 credits.' in html
        assert 'name="confirm_cost" value="6"' in html
        assert not sent.items

    def test_too_few_credits_is_refused_with_a_top_up_link_before_the_code_is_sent(
        self, signed_in, user, with_shop, sent
    ):
        add_credits(user, 5, description='x', source='test')
        response = post(
            signed_in,
            CODE,
            options(
                files='1', files_posted='1', file_current='1', file_app='shop', confirm_cost='6'
            ),
        )
        assert response.status_code == 422
        html = text(response)
        assert "You don't have enough credits for the files." in html
        assert 'Top up your credits' in html
        assert not sent.items

    def test_a_second_request_within_the_cooldown_says_so_and_keeps_the_first_code(
        self, signed_in, sent, only_core_exporters
    ):
        post(signed_in, CODE, options())
        response = post(signed_in, CODE, options())
        assert response.status_code == 422
        html = response.content.decode()
        assert 'A code was sent a moment ago.' in html and 'Enter your code' in html
        assert len(sent.codes()) == 1

    def test_codes_asked_for_are_limited_per_user(
        self, signed_in, sent, only_core_exporters, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        from apps.core.models import CoreSettings

        CoreSettings.objects.update_or_create(
            pk=1, defaults={'email_verification_resend_cooldown_seconds': 0}
        )
        for _ in range(5):
            assert post(signed_in, CODE, options()).status_code == 200
        response = post(signed_in, CODE, options())
        assert response.status_code == 429 and len(sent.codes()) == 5

    def test_nothing_is_offered_while_the_feature_is_off_or_one_is_being_built(
        self, signed_in, funded, sent, only_core_exporters
    ):
        start(funded)
        response = post(signed_in, CODE, options())
        assert response.status_code == 422
        assert 'An export is already being prepared' in response.content.decode()
        assert not sent.items
        export_storage.set_storage(None)
        response = post(signed_in, CODE, options())
        assert "isn't available on this site right now" in text(response)

    def test_without_htmx_a_refusal_is_a_flash_and_a_redirect(self, signed_in, only_core_exporters):
        response = signed_in.post(reverse(CODE), options(json=None))
        assert response.status_code == 302
        assert response['Location'] == reverse('accounts:account') + '#your-data'
        assert [str(m) for m in get_messages(response.wsgi_request)] == [
            'Choose at least one format: JSON, XLSX or both.'
        ]

    def test_it_needs_a_session(self, client, only_core_exporters):
        response = post(client, CODE, options())
        assert response.status_code == 302 or response.status_code == 200
        assert 'Enter your code' not in response.content.decode()


class TestStarting:
    def start_request(self, client, **overrides):
        return post(client, NEW, options(**overrides))

    def get_code(self, client, sent, **overrides):
        post(client, CODE, options(**overrides))
        return sent.code

    def test_the_right_code_starts_the_export_and_goes_to_its_page(
        self, signed_in, user, sent, only_core_exporters, django_capture_on_commit_callbacks
    ):
        code = self.get_code(signed_in, sent)
        with django_capture_on_commit_callbacks(execute=False) as callbacks:
            response = self.start_request(signed_in, code=code)
        assert response.status_code == 200
        export = AccountExport.objects.get(user=user)
        assert response['HX-Redirect'] == reverse('core:account-export-detail', args=[export.pk])
        assert export.status == ExportStatus.BUILDING
        assert export.options['json'] is True and export.options['xlsx'] is False
        assert callbacks  # the first part is queued
        assert (
            "We're preparing your data" in [str(m) for m in get_messages(response.wsgi_request)][0]
        )

    def test_a_code_works_once(self, signed_in, user, sent, only_core_exporters):
        code = self.get_code(signed_in, sent)
        self.start_request(signed_in, code=code)
        build_all(AccountExport.objects.get(user=user))
        again = self.start_request(signed_in, code=code)
        assert again.status_code == 422
        assert export_code.INVALID_CODE_MESSAGE in again.content.decode()
        assert AccountExport.objects.filter(user=user).count() == 1

    def test_a_code_with_spaces_or_hyphens_is_accepted(
        self, signed_in, user, sent, only_core_exporters
    ):
        code = self.get_code(signed_in, sent)
        spaced = f'{code[:3]} {code[3:]}'
        assert self.start_request(signed_in, code=spaced).status_code == 200
        assert AccountExport.objects.filter(user=user).exists()

    def test_a_wrong_code_is_refused_with_the_code_kept_and_no_export(
        self, signed_in, user, sent, only_core_exporters, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        self.get_code(signed_in, sent)
        response = self.start_request(signed_in, code='000000')
        assert response.status_code == 422
        html = response.content.decode()
        assert export_code.INVALID_CODE_MESSAGE in html and 'Enter your code' in html
        assert '<li data-field-error="code">' in html
        assert not AccountExport.objects.exists()
        # A refusal that is only a wrong code starts nothing, so none of the quota is used.
        assert not limits.next_allowed(user) and not AccountExport.objects.filter(user=user)

    def test_the_code_burns_after_too_many_wrong_guesses_even_for_the_right_one(
        self, signed_in, sent, only_core_exporters
    ):
        code = self.get_code(signed_in, sent)
        wrong = '000000' if code != '000000' else '111111'
        for _ in range(5):
            self.start_request(signed_in, code=wrong)
        response = self.start_request(signed_in, code=code)
        assert response.status_code == 422 and not AccountExport.objects.exists()

    def test_an_expired_code_is_refused(self, signed_in, sent, only_core_exporters):
        code = self.get_code(signed_in, sent)
        EmailVerification.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        assert self.start_request(signed_in, code=code).status_code == 422
        assert not AccountExport.objects.exists()

    def test_a_newer_code_replaces_the_older_one(self, signed_in, sent, only_core_exporters):
        from apps.core.models import CoreSettings

        CoreSettings.objects.update_or_create(
            pk=1, defaults={'email_verification_resend_cooldown_seconds': 0}
        )
        first = self.get_code(signed_in, sent)
        second = self.get_code(signed_in, sent)
        assert first != second
        assert self.start_request(signed_in, code=first).status_code == 422
        # The wrong guess did not burn the new one.
        assert self.start_request(signed_in, code=second).status_code == 200

    def test_no_code_typed_is_a_field_error(self, signed_in, sent, only_core_exporters):
        self.get_code(signed_in, sent)
        response = self.start_request(signed_in, code='')
        assert response.status_code == 422
        assert 'Enter the code we emailed you.' in response.content.decode()
        assert not AccountExport.objects.exists()

    def test_a_code_made_for_another_purpose_does_not_start_an_export(
        self, signed_in, user, sent, only_core_exporters
    ):
        from apps.core.services.email_verification import start as start_verification

        start_verification(
            user.email,
            'accounts.login_otp',
            build_email=lambda ctx: ('subject', f'\n{ctx.code}\n', '<p>x</p>'),
        )
        # The sign-in code sits in its own row; try it here.
        import re

        match = re.search(r'\d{6}', sent.items[-1]['text_body'])
        assert match is not None
        login_code = match.group()
        post(signed_in, CODE, options())
        assert self.start_request(signed_in, code=login_code).status_code == 422
        assert not AccountExport.objects.exists()

    def test_a_correct_code_confirms_an_unconfirmed_address(
        self, client, sent, only_core_exporters
    ):
        user = make_user('fresh@example.com', confirmed=False)
        client.force_login(user)
        code = self.get_code(client, sent)
        html = post(client, CODE, options()).content.decode()
        assert 'Entering it also confirms this address' in html
        assert self.start_request(client, code=code).status_code == 200
        user.refresh_from_db()
        assert user.email_confirmed and user.email_confirmed_at is not None

    def test_a_wrong_code_does_not_confirm_the_address(self, client, sent, only_core_exporters):
        user = make_user('fresh2@example.com', confirmed=False)
        client.force_login(user)
        self.get_code(client, sent)
        self.start_request(client, code='000000')
        user.refresh_from_db()
        assert not user.email_confirmed

    def test_the_quota_is_three_starts_and_the_fourth_names_the_date(
        self, signed_in, user, sent, only_core_exporters
    ):
        from apps.core.models import CoreSettings

        CoreSettings.objects.update_or_create(
            pk=1, defaults={'email_verification_resend_cooldown_seconds': 0}
        )
        for _ in range(3):
            code = self.get_code(signed_in, sent)
            assert self.start_request(signed_in, code=code).status_code == 200
            build_all(AccountExport.objects.filter(user=user).latest('created_at'))
        response = post(signed_in, CODE, options())
        assert response.status_code == 422
        html = response.content.decode()
        assert 'You can download your data 3 times every 30 days' in html
        assert 'Send me a code' not in html
        assert AccountExport.objects.filter(user=user).count() == 3
        first = AccountExport.objects.filter(user=user).earliest('created_at')
        allowed = timezone.localdate(first.created_at + timedelta(days=30))
        assert f'allowed on {format_date(allowed, "full", MDY)}' in html

    def test_a_refusal_after_the_code_uses_none_of_the_quota(
        self, signed_in, user, sent, only_core_exporters, monkeypatch
    ):
        """A start that is refused (here: the balance went elsewhere after the preflight) writes
        no export, and the quota is a count of the exports written."""
        from apps.core.views import account_export as views

        def refuse(*args, **kwargs):
            raise NotEnoughCreditsError()

        monkeypatch.setattr(views, 'create_export', refuse)
        code = self.get_code(signed_in, sent)
        response = self.start_request(signed_in, code=code)
        assert response.status_code == 422
        assert not AccountExport.objects.filter(user=user).exists()
        assert limits.next_allowed(user) is None

    def test_the_quota_is_decided_again_when_the_export_is_written(
        self, signed_in, user, sent, only_core_exporters
    ):
        """Three started between the preflight and the write (another tab) refuse the fourth, with
        nothing created and no credits taken."""
        code = self.get_code(signed_in, sent)
        for days_ago in (3, 2, 1):
            started_at(user, timezone.now() - timedelta(days=days_ago))
        response = self.start_request(signed_in, code=code)
        assert response.status_code == 422
        assert 'The next one is allowed on' in response.content.decode()
        assert AccountExport.objects.filter(user=user).count() == 3

    def test_a_changed_cost_is_refused_without_consuming_the_code(
        self, signed_in, funded, sent, with_shop
    ):
        data = {'files': '1', 'files_posted': '1', 'file_current': '1', 'file_app': 'shop'}
        code = self.get_code(signed_in, sent, confirm_cost='6', **data)
        response = self.start_request(signed_in, code=code, confirm_cost='2', **data)
        assert response.status_code == 422
        assert 'The total changed to 6 credits' in response.content.decode()
        assert get_balance(funded) == 1000
        # The code is still good.
        assert self.start_request(signed_in, code=code, confirm_cost='6', **data).status_code == 200
        assert get_balance(funded) == 994

    def test_a_balance_that_no_longer_covers_it_is_refused_without_consuming_the_code(
        self, signed_in, user, sent, with_shop
    ):
        add_credits(user, 6, description='x', source='test')
        data = {
            'files': '1',
            'files_posted': '1',
            'file_current': '1',
            'file_app': 'shop',
            'confirm_cost': '6',
        }
        code = self.get_code(signed_in, sent, **data)
        from apps.billing.services import spend_credits

        spend_credits(user, 3, description='x', source='test')
        response = self.start_request(signed_in, code=code, **data)
        assert response.status_code == 422
        assert "You don't have enough credits" in text(response)
        assert self.start_request(signed_in, code=code, **{**data}).status_code == 422
        assert not AccountExport.objects.exists()

    def test_files_ticked_for_the_first_time_never_select_an_app_with_a_warning(
        self, signed_in, funded, sent, only_core_exporters, bucket
    ):
        # Free, so only the warning stands between a fast click and the files (price 0).
        free = make_files_exporter(
            'free', bucket, [FakeFile('f', 'f.txt', b'x')], price=0, warning='Taxpayer IDs.'
        )
        with registry.registered(*only_core_exporters, free):
            # Both steps parse the same way: the box was ticked but its choices never shown.
            data = {'files': '1', 'file_current': '1', 'file_app': 'free'}
            response = post(signed_in, CODE, options(**data))
            assert response.status_code == 422 and not sent.codes()
            assert 'Choose at least one app' in text(response)
            response = post(signed_in, NEW, options(code='123456', **data))
            assert response.status_code == 422
            assert not AccountExport.objects.exists()
            # Shown and ticked on purpose (`files_posted`), it is accepted.
            ticked = {**data, 'files_posted': '1'}
            code = self.get_code(signed_in, sent, **ticked)
            assert self.start_request(signed_in, code=code, **ticked).status_code == 200
        assert AccountExport.objects.get(user=funded).options['apps'] == ['free']

    def test_the_files_are_charged_to_their_apps_when_it_starts(
        self, signed_in, funded, sent, with_shop
    ):
        data = {
            'files': '1',
            'files_posted': '1',
            'file_current': '1',
            'file_app': 'shop',
            'confirm_cost': '6',
        }
        code = self.get_code(signed_in, sent, **data)
        assert self.start_request(signed_in, code=code, **data).status_code == 200
        export = AccountExport.objects.get(user=funded)
        assert export.charged_credits == 6 and export.file_count == 2
        assert get_balance(funded) == 994

    def test_it_is_refused_while_one_is_being_built(
        self, signed_in, funded, sent, only_core_exporters
    ):
        code = self.get_code(signed_in, sent)
        start(funded)
        response = self.start_request(signed_in, code=code)
        assert response.status_code == 422
        assert 'An export is already being prepared' in response.content.decode()
        assert AccountExport.objects.filter(user=funded).count() == 1

    def test_it_needs_a_session(self, client, only_core_exporters):
        response = post(client, NEW, options(code='123456'))
        assert response.status_code in (200, 302) and not AccountExport.objects.exists()


class TestThePages:
    @pytest.fixture
    def ready(self, funded, only_core_exporters):
        export = start(funded)
        build_all(export)
        export.refresh_from_db()
        return export

    def test_a_ready_export_has_a_download_button_per_zip(self, signed_in, ready):
        response = signed_in.get(reverse('core:account-export-detail', args=[ready.pk]))
        assert response.status_code == 200
        html = response.content.decode()
        assert 'Available to download until' in html
        assert 'ziptrigo-data-' in html and '.zip' in html
        assert reverse('core:account-export-part-download', args=[ready.pk, 1]) in html
        assert 'README.txt' in html
        assert 'Delete' in html

    def test_the_download_redirects_to_a_presigned_url_named_for_the_owners_day(
        self, signed_in, ready, bucket
    ):
        response = signed_in.get(reverse('core:account-export-part-download', args=[ready.pk, 1]))
        assert response.status_code == 302
        assert response['Location'].startswith('https://fake-s3.test/transfers/account-exports/')
        assert response['Cache-Control'] == 'private, no-store'
        name = bucket.get_urls[-1]['filename']
        assert name == f'ziptrigo-data-{timezone.localdate(ready.created_at).isoformat()}.zip'
        assert bucket.get_urls[-1]['disposition'] == 'attachment'

    def test_a_part_that_does_not_exist_is_refused(self, signed_in, ready):
        response = signed_in.get(reverse('core:account-export-part-download', args=[ready.pk, 7]))
        assert response.status_code == 302
        assert response['Location'] == reverse('core:account-export-detail', args=[ready.pk])

    def test_downloads_are_rate_limited(self, signed_in, ready, settings, ratelimit_clock):
        settings.RATELIMIT_ENABLE = True
        url = reverse('core:account-export-part-download', args=[ready.pk, 1])
        for _ in range(60):
            assert signed_in.get(url).status_code == 302
        assert signed_in.get(url).status_code == 429

    def test_a_building_export_polls_itself(self, signed_in, funded, only_core_exporters):
        export = start(funded)
        html = signed_in.get(
            reverse('core:account-export-detail', args=[export.pk])
        ).content.decode()
        assert 'Preparing your data' in html
        assert f'hx-get="{reverse("core:account-export-panel", args=[export.pk])}?polls=1"' in html
        panel = signed_in.get(
            reverse('core:account-export-panel', args=[export.pk]) + '?polls=40', **HTMX
        ).content.decode()
        assert 'hx-trigger="every 3s"' not in panel and 'Reload the page' in panel

    def test_the_panel_opened_directly_goes_to_the_page(self, signed_in, ready):
        response = signed_in.get(reverse('core:account-export-panel', args=[ready.pk]))
        assert response.status_code == 302

    def test_another_users_export_is_a_404_everywhere(self, client, ready):
        stranger = make_user()
        client.force_login(stranger)
        for name, args in (
            ('core:account-export-detail', [ready.pk]),
            ('core:account-export-panel', [ready.pk]),
            ('core:account-export-part-download', [ready.pk, 1]),
        ):
            assert client.get(reverse(name, args=args), **HTMX).status_code == 404
        assert (
            client.post(reverse('core:account-export-delete', args=[ready.pk])).status_code == 404
        )
        ready.refresh_from_db()
        assert ready.status == ExportStatus.READY

    def test_the_pages_need_a_session(self, client, ready):
        for name, args in (
            ('core:account-exports', []),
            ('core:account-export-detail', [ready.pk]),
            ('core:account-export-part-download', [ready.pk, 1]),
        ):
            response = client.get(reverse(name, args=args))
            assert response.status_code == 302 and '/login' in response['Location']

    def test_deleting_removes_the_zips_and_the_row_from_the_list(self, signed_in, ready, bucket):
        assert bucket.keys('transfers/account-exports/')
        response = signed_in.post(reverse('core:account-export-delete', args=[ready.pk]))
        assert response.status_code == 302 and response['Location'] == reverse(
            'core:account-exports'
        )
        ready.refresh_from_db()
        assert ready.status == ExportStatus.DELETED
        assert not bucket.keys('transfers/account-exports/')
        assert (
            signed_in.get(reverse('core:account-export-detail', args=[ready.pk])).status_code == 404
        )
        assert ready.pk.hex not in signed_in.get(reverse('core:account-exports')).content.decode()

    def test_an_export_still_being_built_cannot_be_deleted(
        self, signed_in, funded, only_core_exporters
    ):
        export = start(funded)
        response = signed_in.post(reverse('core:account-export-delete', args=[export.pk]))
        assert response.status_code == 302
        export.refresh_from_db()
        assert export.status == ExportStatus.BUILDING

    def test_the_list_shows_the_choices_and_the_status(self, signed_in, ready, funded):
        html = signed_in.get(reverse('core:account-exports')).content.decode()
        assert 'Formats: JSON.' in html and 'Files: not included.' in html
        assert 'Ready' in html and reverse('core:account-export-detail', args=[ready.pk]) in html
        assert 'No exports yet' not in html

    def test_the_list_is_empty_for_a_new_user(self, signed_in, only_core_exporters):
        assert 'No exports yet' in signed_in.get(reverse('core:account-exports')).content.decode()

    def test_a_failed_export_says_what_was_refunded(self, signed_in, ready):
        AccountExport.objects.filter(pk=ready.pk).update(
            status=ExportStatus.FAILED, refunded_credits=4, charged_credits=4
        )
        html = signed_in.get(
            reverse('core:account-export-detail', args=[ready.pk])
        ).content.decode()
        assert (
            "We couldn't prepare your data." in html and '4 credits you paid were refunded' in html
        )


class TestTheAccountPage:
    def test_the_section_is_there_with_the_button_and_the_link(
        self, signed_in, only_core_exporters
    ):
        html = signed_in.get(reverse('accounts:account')).content.decode()
        assert 'id="your-data"' in html and 'Your data' in html
        assert 'id="account-export-open"' in html
        assert f'hx-get="{reverse(NEW)}"' in html
        assert 'id="account-export-modal"' in html
        # Below the apps and the password, and where "Delete account" will go: after it.
        assert html.index('id="apps"') < html.index('id="your-data"')

    def test_the_dialog_script_is_loaded_once_whether_or_not_the_app_blocks_did(
        self, signed_in, only_core_exporters
    ):
        # With the products' App actions blocks on the page they load `fragmentModal` first...
        html = signed_in.get(reverse('accounts:account')).content.decode()
        assert html.count('core/js/fragment_modal.js') == 1
        # ...and without any, this section does.
        with patch('apps.core.templatetags.app_actions._blocks', return_value=([], [])):
            html = signed_in.get(reverse('accounts:account')).content.decode()
        assert html.count('core/js/fragment_modal.js') == 1

    def test_with_no_storage_it_says_it_is_off_and_how_to_ask_instead(self, signed_in):
        export_storage.set_storage(None)
        html = signed_in.get(reverse('accounts:account')).content.decode()
        assert 'data-export-off' in html and 'info@ziptrigo.com' in html
        assert 'id="account-export-open"' not in html
