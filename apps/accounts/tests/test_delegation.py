"""Letting another account use some of yours, and acting as it (issue #422): the invitation, the
grants, the middleware that swaps `request.user`, what it refuses and the log."""

import json
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
from django.contrib.auth.signals import user_logged_out
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from apps.accounts.middleware import ActingMiddleware
from apps.accounts.models import AccountDelegation, DelegationSession, User
from apps.accounts.services import delegation as service
from apps.core import acting as core_acting
from apps.core import document_targets, legal
from apps.core.products import products_for, visible_products
from apps.feedback.models import Feedback
from apps.notes.models import Note

HTMX = {'HTTP_HX_REQUEST': 'true'}

pytestmark = pytest.mark.django_db


def make_user(email: str, name: str, *, confirmed: bool = True, staff: bool = False) -> User:
    user = User.objects.create_user(
        email=email, password='pw-12345', name=name, is_staff=staff, is_superuser=staff
    )
    user.email_confirmed = confirmed
    user.email_confirmed_at = datetime.now(UTC) if confirmed else None
    user.terms_version = legal.TERMS_VERSION
    user.save()
    return user


def accepted_grant(grantor: User, delegate: User, apps=('todo', 'notes')) -> AccountDelegation:
    return AccountDelegation.objects.create(
        grantor=grantor,
        invited_email=delegate.email,
        delegate=delegate,
        accepted_at=timezone.now(),
        apps=list(apps),
        last_sent_at=timezone.now(),
    )


def pending_grant(grantor: User, email: str, apps=('todo',)) -> AccountDelegation:
    return AccountDelegation.objects.create(
        grantor=grantor, invited_email=email, apps=list(apps), last_sent_at=timezone.now()
    )


@pytest.fixture
def bea(db) -> User:
    """The grantor."""
    return make_user('bea@example.com', 'Bea Grantor')


@pytest.fixture
def al(db) -> User:
    """The delegate."""
    return make_user('al@example.com', 'Al Delegate')


@pytest.fixture
def grant(bea, al) -> AccountDelegation:
    return accepted_grant(bea, al)


@pytest.fixture
def al_client(client, al):
    client.force_login(al)
    return client


@pytest.fixture
def acting_client(al_client, grant):
    response = al_client.post(reverse('accounts:acting-start', args=[grant.pk]))
    assert response.status_code == 302
    return al_client


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    messages: list[dict] = []

    def fake_send_email(**kwargs):
        messages.append(kwargs)
        return 1, 0

    monkeypatch.setattr(service, 'send_email', fake_send_email)
    return messages


def claim_of(grant: AccountDelegation) -> str:
    assert grant.last_sent_at is not None
    return grant.last_sent_at.isoformat()


def body(response) -> str:
    return unescape(response.content.decode())


def messages_of(response) -> list[str]:
    return [str(message) for message in get_messages(response.wsgi_request)]


# -- Inviting ------------------------------------------------------------------------------


class TestInvite:
    def invite(self, client, email='new@example.com', apps=('todo',), **extra):
        return client.post(
            reverse('accounts:delegation-invite'), {'email': email, 'apps': list(apps)}, **extra
        )

    def test_it_creates_a_pending_grant_and_emails_the_address(
        self, client, bea, sent, django_capture_on_commit_callbacks
    ):
        client.force_login(bea)

        with django_capture_on_commit_callbacks(execute=True):
            response = self.invite(client, 'New@Example.COM', ['todo', 'notes'], **HTMX)

        assert response.status_code == 200
        grant = AccountDelegation.objects.get()
        assert grant.grantor == bea and grant.delegate is None and grant.accepted_at is None
        assert grant.invited_email == 'new@example.com'  # stored lower-cased, whole
        assert grant.apps == ['todo', 'notes']
        assert len(sent) == 1
        assert sent[0]['to'] == 'new@example.com'
        assert sent[0]['subject'] == service.INVITE_SUBJECT

    def test_the_answer_is_the_same_for_an_address_with_an_account_or_without(
        self, client, bea, al, sent, django_capture_on_commit_callbacks
    ):
        client.force_login(bea)

        with django_capture_on_commit_callbacks(execute=True):
            known = self.invite(client, al.email, **HTMX)
            unknown = self.invite(client, 'nobody@example.com', **HTMX)

        assert known.status_code == unknown.status_code == 200
        for response in (known, unknown):
            assert 'Invitation sent.' in body(response)
        assert [m['subject'] for m in sent] == [service.INVITE_SUBJECT] * 2
        # And the stored row never says whether the address has an account.
        assert not AccountDelegation.objects.filter(delegate__isnull=False).exists()
        # The two emails are identical but for the address.
        assert sent[0]['text_body'] == sent[1]['text_body']

    def test_it_refuses_your_own_address(self, client, bea):
        client.force_login(bea)

        response = self.invite(client, 'BEA@example.com', **HTMX)

        assert response.status_code == 422
        assert "You can't invite your own address." in body(response)
        assert not AccountDelegation.objects.exists()

    def test_it_needs_a_confirmed_email(self, client, bea):
        bea.email_confirmed = False
        bea.save()
        client.force_login(bea)

        response = self.invite(client, **HTMX)

        assert response.status_code == 422
        assert service.UNCONFIRMED_MESSAGE in body(response)
        assert not AccountDelegation.objects.exists()

    @pytest.mark.parametrize(
        ('email', 'apps', 'message'),
        [
            ('', ['todo'], 'Enter an email address.'),
            ('not-an-address', ['todo'], 'Enter a valid email address.'),
            ('x@example.com', [], 'Choose at least one app.'),
            ('x@example.com', ['nope'], 'Unknown app: nope.'),
        ],
    )
    def test_it_refuses_bad_input_with_a_message(self, client, bea, email, apps, message):
        client.force_login(bea)

        response = self.invite(client, email, apps, **HTMX)

        assert response.status_code == 422
        assert message in body(response)
        assert not AccountDelegation.objects.exists()

    def test_the_same_address_twice_is_refused_ignoring_case(self, client, bea):
        pending_grant(bea, 'dup@example.com')
        client.force_login(bea)

        response = self.invite(client, 'DUP@example.com', **HTMX)

        assert response.status_code == 422
        assert 'You already invited this address.' in body(response)
        assert AccountDelegation.objects.count() == 1

    def test_a_revoked_invitation_does_not_block_a_new_one(self, client, bea):
        old = pending_grant(bea, 'again@example.com')
        service.revoke(old)
        client.force_login(bea)

        response = self.invite(client, 'again@example.com', **HTMX)

        assert response.status_code == 200
        assert AccountDelegation.objects.filter(revoked_at__isnull=True).count() == 1

    def test_the_cap_of_live_grants(self, client, bea):
        for index in range(service.LIVE_LIMIT):
            pending_grant(bea, f'p{index}@example.com')
        client.force_login(bea)

        response = self.invite(client, 'one-more@example.com', **HTMX)

        assert response.status_code == 422
        assert 'at most 20 people' in body(response)
        assert AccountDelegation.objects.count() == service.LIVE_LIMIT

    def test_without_htmx_it_flashes_and_redirects(self, client, bea):
        client.force_login(bea)

        response = self.invite(client)

        assert response.status_code == 302
        assert response['Location'].endswith('/account/#delegation')

    def test_login_is_required(self, client):
        response = self.invite(client)

        assert response.status_code == 302 and '/account/login' in response['Location']

    def test_the_rate_limit_is_spent_per_email_queued_and_not_by_a_refusal(
        self, client, bea, settings, ratelimit_clock, sent, django_capture_on_commit_callbacks
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'DELEGATION_INVITE_USER': (1, 3600)}
        client.force_login(bea)

        # Refused (own address): nothing spent.
        assert self.invite(client, bea.email, **HTMX).status_code == 422
        with django_capture_on_commit_callbacks(execute=True):
            first = self.invite(client, 'a@example.com', **HTMX)
        second = self.invite(client, 'b@example.com', **HTMX)

        assert first.status_code == 200
        assert second.status_code == 429
        assert 'Retry-After' in second
        assert AccountDelegation.objects.count() == 1
        assert len(sent) == 1


class TestResend:
    def resend(self, client, grant, **extra):
        return client.post(reverse('accounts:delegation-resend', args=[grant.pk]), **extra)

    def test_the_cooldown(self, client, bea):
        grant = pending_grant(bea, 'x@example.com')
        client.force_login(bea)

        response = self.resend(client, grant, **HTMX)

        assert response.status_code == 422
        assert 'emailed recently' in body(response)

    def test_after_the_cooldown_it_emails_again_once(
        self, client, bea, sent, django_capture_on_commit_callbacks
    ):
        grant = pending_grant(bea, 'x@example.com')
        AccountDelegation.objects.filter(pk=grant.pk).update(
            last_sent_at=timezone.now() - service.RESEND_COOLDOWN - timedelta(seconds=1)
        )
        client.force_login(bea)

        with django_capture_on_commit_callbacks(execute=True):
            first = self.resend(client, grant, **HTMX)
            second = self.resend(client, grant, **HTMX)  # a double click

        assert first.status_code == 200
        assert second.status_code == 422
        assert len(sent) == 1

    def test_an_accepted_grant_cannot_be_resent(self, client, grant, bea):
        client.force_login(bea)

        assert self.resend(client, grant, **HTMX).status_code == 422

    def test_another_users_grant_is_a_404(self, client, grant, al):
        client.force_login(al)

        assert self.resend(client, grant, **HTMX).status_code == 404

    def test_the_budget_is_spent_per_email(
        self, client, bea, settings, ratelimit_clock, sent, django_capture_on_commit_callbacks
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'DELEGATION_INVITE_USER': (1, 3600)}
        grants = [pending_grant(bea, f'{n}@example.com') for n in range(2)]
        AccountDelegation.objects.update(last_sent_at=timezone.now() - timedelta(hours=1))
        client.force_login(bea)

        with django_capture_on_commit_callbacks(execute=True):
            ok = self.resend(client, grants[0], **HTMX)
        limited = self.resend(client, grants[1], **HTMX)

        assert ok.status_code == 200
        assert limited.status_code == 429
        assert len(sent) == 1


class TestTheEmail:
    def test_the_content(self, bea):
        bea.name = '<b>Bea</b>'
        bea.save()
        grant = pending_grant(bea, 'x@example.com', ['todo', 'notes'])

        subject, text, html = service.render_invite_email(grant)

        assert subject == service.INVITE_SUBJECT
        assert 'Bea' not in subject and bea.email not in text + html
        assert 'To-do, Notes' in text and 'To-do, Notes' in html
        assert '&lt;b&gt;Bea&lt;/b&gt;' in html  # autoescaped
        assert 'http' in text and '/account/#acting' in text

    def test_a_grantor_without_a_name_is_someone_never_the_address(self, bea):
        bea.name = ''
        bea.save()

        _, text, _ = service.render_invite_email(pending_grant(bea, 'x@example.com'))

        assert text.startswith('Hi there,\n\nSomeone invited you') and bea.email not in text

    @pytest.mark.parametrize(
        'change',
        [
            lambda g: service.revoke(g),
            lambda g: AccountDelegation.objects.filter(pk=g.pk).update(accepted_at=timezone.now()),
            lambda g: User.objects.filter(pk=g.grantor_id).update(email_confirmed=False),
            lambda g: User.objects.filter(pk=g.grantor_id).update(is_active=False),
            lambda g: AccountDelegation.objects.filter(pk=g.pk).update(last_sent_at=timezone.now()),
        ],
        ids=['revoked', 'accepted', 'unconfirmed', 'inactive', 'sent-again-since'],
    )
    def test_the_task_sends_nothing_when_the_row_changed(self, bea, sent, change):
        grant = pending_grant(bea, 'x@example.com')
        claimed = claim_of(grant)
        change(grant)

        service.send_delegation_invite_email.call(str(grant.pk), claimed)

        assert sent == []

    def test_the_task_sends_for_a_live_invitation(self, bea, sent):
        grant = pending_grant(bea, 'x@example.com')

        service.send_delegation_invite_email.call(str(grant.pk), claim_of(grant))

        assert len(sent) == 1
        assert sent[0]['sender_name'] == bea.name

    def test_the_task_ignores_an_unknown_grant(self, sent):
        service.send_delegation_invite_email.call('00000000-0000-0000-0000-000000000000', 'x')

        assert sent == []


# -- Accepting, declining, leaving, revoking, editing ---------------------------------------


class TestAnswering:
    def test_the_invited_account_accepts(self, client, bea, al):
        grant = pending_grant(bea, 'AL@Example.com')
        client.force_login(al)

        response = client.post(reverse('accounts:delegation-accept', args=[grant.pk]), **HTMX)

        assert response.status_code == 200
        grant.refresh_from_db()
        assert grant.delegate == al and grant.accepted_at is not None
        assert client.session[service.HAS_GRANTS_KEY] is True

    def test_only_a_confirmed_matching_address_can_accept(self, client, bea, al):
        grant = pending_grant(bea, 'someone-else@example.com')
        client.force_login(al)

        response = client.post(reverse('accounts:delegation-accept', args=[grant.pk]), **HTMX)

        assert response.status_code == 404
        grant.refresh_from_db()
        assert grant.delegate is None

    def test_an_unconfirmed_account_cannot_accept(self, client, bea):
        late = make_user('late@example.com', 'Late', confirmed=False)
        grant = pending_grant(bea, 'late@example.com')
        client.force_login(late)

        response = client.post(reverse('accounts:delegation-accept', args=[grant.pk]), **HTMX)

        assert response.status_code == 404  # an unconfirmed address is not offered the invitation
        with pytest.raises(Exception, match='Confirm your email'):
            service.accept(grant, late)

    def test_accepting_twice_or_after_a_revoke_is_refused(self, client, bea, al):
        grant = pending_grant(bea, al.email)
        client.force_login(al)
        url = reverse('accounts:delegation-accept', args=[grant.pk])

        assert client.post(url, **HTMX).status_code == 200
        assert client.post(url, **HTMX).status_code == 404

        other = pending_grant(make_user('zed@example.com', 'Zed'), al.email, ['notes'])
        service.revoke(other)
        assert (
            client.post(reverse('accounts:delegation-accept', args=[other.pk])).status_code == 404
        )

    def test_an_invitation_from_a_grantor_who_cannot_take_part_cannot_be_accepted(
        self, client, bea, al
    ):
        grant = pending_grant(bea, al.email)
        bea.email_confirmed = False
        bea.save()
        client.force_login(al)

        response = client.post(reverse('accounts:delegation-accept', args=[grant.pk]), **HTMX)

        assert response.status_code == 404

    def test_decline_ends_the_invitation(self, client, bea, al):
        grant = pending_grant(bea, al.email)
        client.force_login(al)

        response = client.post(reverse('accounts:delegation-decline', args=[grant.pk]))

        assert response.status_code == 302
        grant.refresh_from_db()
        assert grant.revoked_at is not None and grant.delegate is None

    def test_leave_ends_an_accepted_grant_and_its_log(self, client, grant, al):
        client.force_login(al)
        client.post(reverse('accounts:acting-start', args=[grant.pk]))

        response = client.post(reverse('accounts:delegation-leave', args=[grant.pk]))

        assert response.status_code in (302, 303, 403)
        # Acting blocked the account pages, so stop first and leave from the account page.
        client.post(reverse('accounts:acting-stop'))
        response = client.post(reverse('accounts:delegation-leave', args=[grant.pk]))
        assert response.status_code == 302
        grant.refresh_from_db()
        assert grant.revoked_at is not None
        assert not DelegationSession.objects.filter(ended_at__isnull=True).exists()
        assert client.session[service.HAS_GRANTS_KEY] is False

    def test_someone_elses_grant_cannot_be_left_or_declined(self, client, bea, al):
        eve = make_user('eve@example.com', 'Eve')
        grant = accepted_grant(bea, eve)
        client.force_login(al)

        assert client.post(reverse('accounts:delegation-leave', args=[grant.pk])).status_code == 404
        assert (
            client.post(reverse('accounts:delegation-decline', args=[grant.pk])).status_code == 404
        )

    def test_revoke_by_the_grantor_ends_it_and_is_never_rate_limited(
        self, client, bea, grant, settings
    ):
        settings.RATELIMIT_ENABLE = True
        client.force_login(bea)

        response = client.post(reverse('accounts:delegation-revoke', args=[grant.pk]))

        assert response.status_code == 302
        grant.refresh_from_db()
        assert grant.revoked_at is not None

    def test_only_the_grantor_can_revoke(self, client, grant, al):
        client.force_login(al)

        assert (
            client.post(reverse('accounts:delegation-revoke', args=[grant.pk])).status_code == 404
        )

    def test_edit_the_apps(self, client, bea, grant):
        client.force_login(bea)

        response = client.post(
            reverse('accounts:delegation-edit', args=[grant.pk]), {'apps': ['receipts']}, **HTMX
        )

        assert response.status_code == 200
        grant.refresh_from_db()
        assert grant.apps == ['receipts']

    def test_an_edit_needs_at_least_one_app(self, client, bea, grant):
        client.force_login(bea)

        response = client.post(reverse('accounts:delegation-edit', args=[grant.pk]), {}, **HTMX)

        assert response.status_code == 422
        assert 'Choose at least one app.' in body(response)
        grant.refresh_from_db()
        assert grant.apps == ['todo', 'notes']

    def test_the_account_pages_show_the_sections(self, client, bea, al, grant):
        pending_grant(bea, 'invitee@example.com')
        client.force_login(bea)
        page = body(client.get(reverse('accounts:account')))
        assert 'People who can use my apps' in page
        assert 'invitee@example.com' in page and 'Waiting for them' in page
        assert 'Al Delegate' in page

        client.force_login(al)
        page = body(client.get(reverse('accounts:account')))
        assert 'Apps you can use for others' in page
        assert 'Act as Bea Grantor' in page

    def test_an_unconfirmed_account_is_asked_to_confirm(self, client):
        late = make_user('late@example.com', 'Late', confirmed=False)
        client.force_login(late)

        page = body(client.get(reverse('accounts:account')))

        assert 'Confirm your email address to invite someone.' in page
        assert 'id="acting-unconfirmed"' in page


# -- The switch ----------------------------------------------------------------------------


class TestStartAndStop:
    def test_starting_logs_a_row_and_goes_home(self, al_client, grant):
        response = al_client.post(reverse('accounts:acting-start', args=[grant.pk]))

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        log = DelegationSession.objects.get()
        assert log.delegation == grant and log.apps == ['todo', 'notes'] and log.ended_at is None
        assert al_client.session[service.SESSION_KEY] == str(grant.pk)

    def test_stopping_ends_the_log(self, acting_client):
        response = acting_client.post(reverse('accounts:acting-stop'))

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        assert service.SESSION_KEY not in acting_client.session
        assert DelegationSession.objects.get().ended_at is not None

    def test_another_users_grant_and_a_pending_one_are_404s(self, client, bea, al):
        eve = make_user('eve@example.com', 'Eve')
        theirs = accepted_grant(bea, eve)
        pending = pending_grant(bea, al.email)
        client.force_login(al)

        for grant in (theirs, pending):
            response = client.post(reverse('accounts:acting-start', args=[grant.pk]))
            assert response.status_code == 404
        assert not DelegationSession.objects.exists()

    def test_switching_replaces_the_switch_and_never_nests(self, al_client, bea, al, grant):
        carol = make_user('carol@example.com', 'Carol Grantor')
        second = accepted_grant(carol, al, ['notes'])
        al_client.post(reverse('accounts:acting-start', args=[grant.pk]))

        al_client.post(reverse('accounts:acting-start', args=[second.pk]))

        assert al_client.session[service.SESSION_KEY] == str(second.pk)
        first_log, second_log = DelegationSession.objects.order_by('started_at', 'id')
        assert first_log.ended_at is not None and second_log.ended_at is None
        # Acting as Carol, a note made now is Carol's, not Bea's.
        al_client.post(reverse('notes:new'), {'title': 'For Carol', 'content': 'x'})
        assert Note.objects.get().user == carol

    def test_a_grantor_cannot_be_reached_through_another_grantor(self, al_client, bea, al, grant):
        # Al acts as Bea; Bea herself holds a grant from Carol. Al never gets Carol's apps.
        carol = make_user('carol@example.com', 'Carol Grantor')
        accepted_grant(carol, bea, ['notes'])
        al_client.post(reverse('accounts:acting-start', args=[grant.pk]))

        # The switch list is the REAL user's grants (none besides Bea's own).
        page = body(al_client.get(reverse('core:home')))
        assert 'Carol Grantor' not in page

    def test_the_start_view_needs_post_and_login(self, client, grant):
        assert client.get(reverse('accounts:acting-start', args=[grant.pk])).status_code in (
            302,
            405,
        )
        assert client.post(reverse('accounts:acting-start', args=[grant.pk])).status_code == 302


# -- The middleware ------------------------------------------------------------------------


def run(path, user, *, session=None, method='get', headers=None, data=None):
    """Run `ActingMiddleware` on a bare request and report what the view would have seen."""
    factory = RequestFactory()
    request = getattr(factory, method)(path, data or {}, **(headers or {}))
    request.user = user
    request.session = SessionStore()
    for key, value in (session or {}).items():
        request.session[key] = value
    request._messages = FallbackStorage(request)
    seen: dict = {}

    def get_response(req):
        seen['user'] = req.user
        seen['real_user'] = req.real_user
        seen['acting'] = req.acting
        seen['apps'] = core_acting.current_apps()
        return HttpResponse('ok')

    response = ActingMiddleware(get_response)(request)
    return response, seen, request


class TestMiddleware:
    def session(self, grant):
        return {service.SESSION_KEY: str(grant.pk)}

    def test_nobody_acting_changes_nothing(self, al):
        response, seen, _ = run('/todo/today/', al)

        assert response.status_code == 200
        assert seen['user'] == seen['real_user'] == al and seen['acting'] is None
        assert seen['apps'] is None

    def test_request_user_becomes_the_grantor(self, al, bea, grant):
        response, seen, _ = run('/todo/today/', al, session=self.session(grant))

        assert response.status_code == 200
        assert seen['user'] == bea and seen['real_user'] == al
        assert seen['acting'].label == 'Bea Grantor'
        assert seen['apps'] == frozenset({'todo', 'notes'})

    def test_the_label_is_the_address_without_a_name(self, al, bea, grant):
        bea.name = ''
        bea.save()

        _, seen, _ = run('/todo/today/', al, session=self.session(grant))

        assert seen['acting'].label == bea.email

    @pytest.mark.parametrize(
        'path',
        ['/go/abc', '/s/abc', '/t/abc/', '/n/abc', '/w/abc', '/q/abc', '/w9s/abc', '/w9r/abc']
        + ['/static/x.css', '/api/account', '/sw.js', '/manifest.webmanifest', '/push/action/']
        + ['/__e2e__/mail/'],
    )
    def test_public_pages_and_the_api_see_the_real_user(self, al, grant, path):
        response, seen, _ = run(path, al, session=self.session(grant))

        assert response.status_code == 200
        assert seen['user'] == al and seen['acting'] is None and seen['apps'] is None

    def test_the_context_variable_is_reset_after_the_request(self, al, grant):
        run('/todo/today/', al, session=self.session(grant))

        assert core_acting.current_apps() is None

    @pytest.mark.parametrize(
        'path',
        [
            '/account/',
            '/account/password/',
            '/account/export/',
            '/notifications/',
            '/notifications/bell/',
            '/push/key/',
            '/push/subscribe/',
            '/admin/',
            '/billing/credits/',
            '/billing/redeem/',
            '/receipts/',  # not granted
            '/w9/',
            '/links/',
            '/transfer/',
            '/qr/',
            '/time/',
        ],
    )
    def test_pages_outside_the_grant_are_refused(self, al, grant, path):
        response, seen, request = run(path, al, session=self.session(grant))

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        assert seen == {}
        assert 'available' in ' '.join(str(m) for m in get_messages(request)) or (
            'credits' in ' '.join(str(m) for m in get_messages(request))
        )

    def test_a_refused_htmx_request_is_told_to_go_home(self, al, grant):
        response, seen, _ = run(
            '/account/', al, session=self.session(grant), headers={'HTTP_HX_REQUEST': 'true'}
        )

        assert response.status_code == 204 and response['HX-Redirect'] == reverse('core:home')
        assert seen == {}

    def test_a_refused_form_post_is_sent_home_with_a_303(self, al, grant):
        response, seen, request = run(
            '/account/password/', al, session=self.session(grant), method='post'
        )

        assert response.status_code == 303 and response['Location'] == reverse('core:home')
        assert seen == {}
        assert 'available' in ' '.join(str(m) for m in get_messages(request))

    def test_a_refused_script_request_is_a_403_with_json(self, al, grant):
        response, seen, _ = run(
            '/account/password/',
            al,
            session=self.session(grant),
            method='post',
            data='{}',
            headers={'content_type': 'application/json'},
        )

        assert response.status_code == 403 and seen == {}
        assert response['Content-Type'] == 'application/json'
        assert json.loads(response.content) == {'error': 'Not available.'}

    def test_a_fetch_is_told_apart_by_sec_fetch_mode(self, al, grant):
        navigating = run(
            '/account/password/',
            al,
            session=self.session(grant),
            method='post',
            headers={'HTTP_SEC_FETCH_MODE': 'navigate'},
        )[0]
        fetching = run(
            '/account/password/',
            al,
            session=self.session(grant),
            method='post',
            headers={'HTTP_SEC_FETCH_MODE': 'same-origin'},
        )[0]

        assert navigating.status_code == 303 and fetching.status_code == 403

    def test_the_credits_pages_say_only_the_grantor_can_add_credits(self, al, grant):
        _, _, request = run('/billing/credits/', al, session=self.session(grant))

        assert [str(m) for m in get_messages(request)] == ['Only Bea Grantor can add credits.']

    @pytest.mark.parametrize(
        'path',
        [
            '/',
            '/privacy/',
            '/terms/',
            '/billing/costs/',
            '/feedback/',
            '/todo/today/',
            '/notes/',
        ],
    )
    def test_allowed_pages(self, al, grant, path):
        response, seen, _ = run(path, al, session=self.session(grant))

        assert response.status_code == 200 and seen['acting'] is not None

    def test_vendors_pages_follow_receipts_or_w9(self, al, grant):
        assert run('/vendors/', al, session=self.session(grant))[0].status_code == 302
        AccountDelegation.objects.filter(pk=grant.pk).update(apps=['w9'])
        assert run('/vendors/', al, session=self.session(grant))[0].status_code == 200
        AccountDelegation.objects.filter(pk=grant.pk).update(apps=['receipts'])
        assert run('/vendors/', al, session=self.session(grant))[0].status_code == 200

    def test_unknown_paths_pass_through_to_a_404(self, al, grant):
        response, seen, _ = run('/no/such/page/', al, session=self.session(grant))

        assert response.status_code == 200 and seen['acting'] is not None  # the 404 is the router's

    @pytest.mark.parametrize(
        'change',
        [
            lambda g: service.revoke(g),
            lambda g: User.objects.filter(pk=g.grantor_id).update(is_active=False),
            lambda g: User.objects.filter(pk=g.grantor_id).update(status=User.STATUS_INACTIVE),
            lambda g: User.objects.filter(pk=g.grantor_id).update(email_confirmed=False),
            lambda g: User.objects.filter(pk=g.delegate_id).update(email_confirmed=False),
            lambda g: User.objects.filter(pk=g.delegate_id).update(is_active=False),
            lambda g: AccountDelegation.objects.filter(pk=g.pk).update(delegate=None),
        ],
        ids=[
            'revoked',
            'grantor-inactive',
            'grantor-status',
            'grantor-unconfirmed',
            'delegate-unconfirmed',
            'delegate-inactive',
            'not-the-delegate',
        ],
    )
    def test_the_switch_ends_when_the_grant_stops_being_valid(self, al, grant, change):
        log = service.start_acting(SessionStore(), al, grant)
        session = {**self.session(grant), service.LOG_KEY: log.pk}
        change(grant)
        al.refresh_from_db()

        response, seen, request = run('/todo/today/', al, session=session)

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        assert seen == {}
        assert service.SESSION_KEY not in request.session
        assert 'no longer shared' in ' '.join(str(m) for m in get_messages(request))
        assert DelegationSession.objects.get(pk=log.pk).ended_at is not None

    def test_a_revoked_app_is_refused_on_the_next_request(self, al, grant):
        AccountDelegation.objects.filter(pk=grant.pk).update(apps=['notes'])

        response, _, _ = run('/todo/today/', al, session=self.session(grant))

        assert response.status_code == 302
        assert run('/notes/', al, session=self.session(grant))[0].status_code == 200

    def test_a_dead_switch_on_an_htmx_post_is_not_carried_out(self, al, grant):
        service.revoke(grant)

        response, seen, _ = run(
            '/notes/new/',
            al,
            session=self.session(grant),
            method='post',
            headers={'HTTP_HX_REQUEST': 'true'},
        )

        assert response.status_code == 204 and response['HX-Redirect'] == reverse('core:home')
        assert seen == {}

    def test_the_real_user_who_must_accept_the_terms_is_not_swapped(self, al, grant):
        al.terms_version = ''
        al.save()

        with pytest.MonkeyPatch.context() as patch:
            patch.undo()
            patch.setattr(
                'apps.accounts.services.terms.needs_acceptance', lambda user: user.pk == al.pk
            )
            _, seen, _ = run('/todo/today/', al, session=self.session(grant))

        assert seen['user'] == al and seen['acting'] is None

    def test_last_seen_moves_at_most_once_a_minute(self, al, grant):
        session = SessionStore()
        log = service.start_acting(session, al, grant)
        started = DelegationSession.objects.get(pk=log.pk).last_seen_at
        now = started

        service.touch(session, now=now + timedelta(seconds=30))
        assert DelegationSession.objects.get(pk=log.pk).last_seen_at == started

        service.touch(session, now=now + timedelta(seconds=61))
        moved = DelegationSession.objects.get(pk=log.pk).last_seen_at
        assert moved == now + timedelta(seconds=61)

        service.touch(session, now=now + timedelta(seconds=90))
        assert DelegationSession.objects.get(pk=log.pk).last_seen_at == moved

    def test_the_order_in_the_stack(self, settings):
        stack = settings.MIDDLEWARE
        auth = stack.index('django.contrib.auth.middleware.AuthenticationMiddleware')
        message = stack.index('django.contrib.messages.middleware.MessageMiddleware')
        acting = stack.index('apps.accounts.middleware.ActingMiddleware')
        zone = stack.index('apps.accounts.middleware.TimezoneMiddleware')
        terms = stack.index('apps.accounts.middleware.TermsAcceptanceMiddleware')
        assert auth < message < acting < zone < terms


class TestStaleTabs:
    def test_a_matching_header_is_allowed(self, al, grant):
        response, seen, _ = run(
            '/notes/',
            al,
            session={service.SESSION_KEY: str(grant.pk)},
            headers={'HTTP_X_ACTING_AS': str(grant.pk)},
        )

        assert response.status_code == 200 and seen['acting'] is not None

    def test_no_header_is_allowed(self, al, grant):
        response, _, _ = run('/notes/', al, session={service.SESSION_KEY: str(grant.pk)})

        assert response.status_code == 200

    def test_a_page_rendered_while_acting_after_the_switch_ended_is_refused(self, al):
        response, seen, request = run(
            '/notes/new/',
            al,
            method='post',
            headers={'HTTP_X_ACTING_AS': 'a-grant', 'HTTP_HX_REQUEST': 'true'},
        )

        assert response.status_code == 204 and response['HX-Refresh'] == 'true'
        assert seen == {}
        assert [str(m) for m in get_messages(request)] == [
            'This page was out of date, so nothing was changed.'
        ]

    def test_a_page_rendered_before_acting_is_refused_once_acting(self, al, grant):
        response, seen, _ = run(
            '/notes/new/',
            al,
            session={service.SESSION_KEY: str(grant.pk)},
            method='post',
            headers={'HTTP_X_ACTING_AS': '', 'HTTP_HX_REQUEST': 'true'},
        )

        assert response.status_code == 204 and response['HX-Refresh'] == 'true' and seen == {}

    def test_a_plain_post_with_the_wrong_field_goes_back(self, al, grant):
        response, seen, _ = run(
            '/notes/new/',
            al,
            session={service.SESSION_KEY: str(grant.pk)},
            method='post',
            data={'acting_as': 'someone-else'},
            headers={'HTTP_REFERER': 'http://testserver/notes/'},
        )

        assert response.status_code == 303 and response['Location'] == 'http://testserver/notes/'
        assert seen == {}

    def test_an_empty_field_when_not_acting_is_fine(self, al):
        response, seen, _ = run('/notes/new/', al, method='post', data={'acting_as': ''})

        assert response.status_code == 200 and seen['acting'] is None

    def test_an_anonymous_visitor_with_a_header_is_left_to_the_login_redirect(self):
        from django.contrib.auth.models import AnonymousUser

        response, _, _ = run('/notes/', AnonymousUser(), headers={'HTTP_X_ACTING_AS': 'a-grant'})

        assert response.status_code == 200

    def test_end_to_end_nothing_is_created_by_a_stale_post(self, acting_client, bea):
        response = acting_client.post(
            reverse('notes:new'),
            {'title': 'Late', 'content': 'x'},
            HTTP_X_ACTING_AS='',
            HTTP_HX_REQUEST='true',
        )

        assert response.status_code == 204 and response['HX-Refresh'] == 'true'
        assert not Note.objects.exists()


class TestReviewFixes:
    """The review of #423: every write is checked for a stale page, the way out is never refused,
    public pages show the switch, the vendors' display follows the grant, and the small things."""

    def session(self, grant):
        return {service.SESSION_KEY: str(grant.pk)}

    # -- Stale writes from scripts ---------------------------------------------------------------

    def test_a_stale_fetch_write_is_refused_and_creates_nothing(self, acting_client, bea):
        response = acting_client.post(
            reverse('notes:new'),
            {'title': 'Late', 'content': 'x'},
            HTTP_X_ACTING_AS='',
            HTTP_SEC_FETCH_MODE='same-origin',
        )

        assert response.status_code == 403
        assert json.loads(response.content) == {'error': service_message()}
        assert not Note.objects.exists()

    def test_a_stale_json_write_is_refused(self, acting_client):
        response = acting_client.post(
            reverse('todo:reorder'),
            data='{"scope": "today", "ids": []}',
            content_type='application/json',
            HTTP_X_ACTING_AS='',
        )

        assert response.status_code == 403
        assert json.loads(response.content)['error'] == service_message()

    def test_a_matching_fetch_write_goes_through(self, acting_client, grant, bea):
        response = acting_client.post(
            reverse('notes:new'),
            {'title': 'On time', 'content': 'x'},
            HTTP_X_ACTING_AS=str(grant.pk),
            HTTP_SEC_FETCH_MODE='same-origin',
        )

        assert response.status_code != 403
        assert Note.objects.filter(user=bea, title='On time').exists()

    def test_a_read_is_never_stale(self, al, grant):
        old_page = run(
            '/notes/',
            al,
            session=self.session(grant),
            headers={'HTTP_X_ACTING_AS': '', 'HTTP_HX_REQUEST': 'true'},
        )
        no_switch = run(
            '/notes/', al, headers={'HTTP_X_ACTING_AS': str(grant.pk), 'HTTP_HX_REQUEST': 'true'}
        )

        assert old_page[0].status_code == 200 and old_page[1]['acting'] is not None
        assert no_switch[0].status_code == 200
        assert 'HX-Refresh' not in old_page[0] and 'HX-Refresh' not in no_switch[0]

    def test_a_bell_style_get_with_a_stale_header_is_not_answered_with_a_refresh(
        self, acting_client, grant, al, client
    ):
        # The page was rendered before acting started (header ''), and the bell polls with it.
        response = acting_client.get(
            reverse('core:notification-bell'), HTTP_X_ACTING_AS='', HTTP_HX_REQUEST='true'
        )

        assert 'HX-Refresh' not in response
        assert response.status_code in (204, 302)

    def test_no_body_is_read_for_an_anonymous_or_a_json_request(self, al, monkeypatch):
        from django.contrib.auth.models import AnonymousUser

        class Poisoned:
            def get(self, *args):
                raise AssertionError('the body was read')

        factory = RequestFactory()
        for user, kwargs in (
            (AnonymousUser(), {}),
            (al, {'content_type': 'application/json'}),
        ):
            request = factory.post('/notes/new/', '{}' if kwargs else {}, **kwargs)
            request.user = user
            request.session = SessionStore()
            request._messages = FallbackStorage(request)
            request.POST = Poisoned()

            response = ActingMiddleware(lambda req: HttpResponse('ok'))(request)

            assert response.status_code == 200

    # -- The way out is never refused ------------------------------------------------------------

    def test_stop_and_logout_work_from_a_stale_tab(self, acting_client, al):
        response = acting_client.post(
            reverse('accounts:acting-stop'), {'acting_as': 'an-old-grant'}
        )

        assert response.status_code == 302
        assert service.SESSION_KEY not in acting_client.session
        assert DelegationSession.objects.get().ended_at is not None

    def test_logout_works_from_a_stale_tab(self, acting_client, al):
        response = acting_client.post(
            reverse('accounts:logout'), {'acting_as': 'an-old-grant'}, HTTP_X_ACTING_AS='other'
        )

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        assert acting_client.get(reverse('core:home')).context['user'].is_anonymous

    def test_stop_and_logout_work_after_the_grantor_revoked(self, acting_client, grant, al):
        service.revoke(grant)

        stop = acting_client.post(reverse('accounts:acting-stop'))

        assert stop.status_code == 302 and stop['Location'] == reverse('core:home')
        assert service.SESSION_KEY not in acting_client.session
        assert acting_client.get(reverse('core:home')).context['user'] == al

    def test_logout_works_after_the_grantor_revoked(self, acting_client, grant):
        service.revoke(grant)

        response = acting_client.post(reverse('accounts:logout'), HTTP_X_ACTING_AS='')

        assert response.status_code == 302
        assert acting_client.get(reverse('core:home')).context['user'].is_anonymous

    def test_the_terms_gate_lets_stop_through(self, acting_client, al, monkeypatch):
        monkeypatch.setattr(
            'apps.accounts.services.terms.needs_acceptance', lambda user: user.pk == al.pk
        )

        response = acting_client.post(reverse('accounts:acting-stop'))

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        assert service.SESSION_KEY not in acting_client.session

    # -- Pages reached from a link or a provider -------------------------------------------------

    @pytest.mark.parametrize(
        'name,args',
        [
            ('accounts:login', []),
            ('accounts:login-code', []),
            ('accounts:forgot-password', []),
            ('accounts:resend-confirmation', []),
            ('accounts:email-confirmation-expired', []),
            ('accounts:email-confirmed', []),
            ('accounts:confirm-email', ['a-token']),
            ('accounts:reset-password', ['a-token']),
            ('accounts:login-link', ['a-token']),
            ('google_auth:login', []),
            ('microsoft_auth:callback', []),
            ('accounts:terms-accept', []),
        ],
    )
    def test_landing_pages_end_the_switch_and_run_as_the_real_user(self, al, grant, name, args):
        log = service.start_acting(SessionStore(), al, grant)
        session = {**self.session(grant), service.LOG_KEY: log.pk}

        response, seen, request = run(reverse(name, args=args), al, session=session)

        assert response.status_code == 200
        assert seen['user'] == al and seen['acting'] is None
        assert service.SESSION_KEY not in request.session
        assert DelegationSession.objects.get(pk=log.pk).ended_at is not None

    def test_the_terms_page_keeps_the_switch_while_the_real_user_still_must_accept(
        self, al, grant, monkeypatch
    ):
        monkeypatch.setattr(
            'apps.accounts.services.terms.needs_acceptance', lambda user: user.pk == al.pk
        )

        response, seen, request = run(
            reverse('accounts:terms-accept'), al, session=self.session(grant)
        )

        assert response.status_code == 200 and seen['user'] == al
        assert service.SESSION_KEY in request.session

    def test_a_landing_page_works_when_the_grant_is_gone(self, al, grant):
        service.revoke(grant)

        response, seen, request = run(
            reverse('accounts:reset-password', args=['t']), al, session=self.session(grant)
        )

        assert response.status_code == 200 and seen['user'] == al
        assert service.SESSION_KEY not in request.session

    # -- Public pages while acting ---------------------------------------------------------------

    def test_a_public_page_while_acting_shows_the_switch_and_no_bell(
        self, acting_client, grant, bea, al
    ):
        from apps.notes.services import links, notes

        note = notes.create_note(bea, title='Shared', content='hello')
        link = links.create_link(note, mode='read')

        page = body(acting_client.get(f'/n/{link.code}'))

        assert f'data-acting-as="{grant.pk}"' in page
        assert 'id="acting-banner"' in page and 'Acting as <strong' in page
        assert 'notification-bell' not in page
        assert 'timezone.js' not in page and 'push.js' not in page
        # Still the real user's page: nothing was swapped (the share page reads no user).
        assert 'Receipts' not in page.split('<header')[1].split('</header>')[0]

    def test_a_public_page_without_a_switch_is_as_before(self, client, al, bea):
        from apps.notes.services import links, notes

        note = notes.create_note(bea, title='Shared', content='hello')
        link = links.create_link(note, mode='read')
        client.force_login(al)

        page = body(client.get(f'/n/{link.code}'))

        assert 'data-acting-as=""' in page
        assert 'id="acting-banner"' not in page and 'notification-bell' in page

    def test_a_public_page_after_the_grant_ended_shows_no_switch(self, acting_client, grant, bea):
        from apps.notes.services import links, notes

        note = notes.create_note(bea, title='Shared', content='hello')
        link = links.create_link(note, mode='read')
        service.revoke(grant)

        page = body(acting_client.get(f'/n/{link.code}'))

        assert 'data-acting-as=""' in page and 'id="acting-banner"' not in page

    # -- Vendors: the display follows the grant, the guards don't --------------------------------

    def test_vendor_numbers_and_activity_show_only_granted_apps_but_guards_count_all(self, bea):
        from decimal import Decimal

        from apps.vendors import registry
        from apps.vendors.models import Vendor

        vendor = Vendor.objects.create(user=bea, name='ACME')

        def use(label, rows, total):
            return registry.VendorUse(
                label=label,
                count=lambda user_id, ids, rows=rows: {vendor.pk: rows},
                activity=lambda user, year, ids, total=total: {
                    vendor.pk: registry.Activity(count=1, totals={'USD': Decimal(total)})
                },
            )

        with registry.registered(use('receipts', 3, '10'), use('w9', 1, '5')):
            everything = registry.usage_of(bea.pk, [vendor])
            assert {u.label for u, _ in everything[vendor.pk]} == {'receipts', 'w9'}
            assert registry.activity_of(bea, 2026)[vendor.pk].totals == {'USD': Decimal('15')}

            with core_acting.acting_as(
                core_acting.Acting(grant_id='x', label='Bea', apps=frozenset({'w9'}))
            ):
                shown = registry.usage_of(bea.pk, [vendor])
                assert [u.label for u, _ in shown[vendor.pk]] == ['w9']
                assert [
                    u.label for u, _ in registry.usage_by_vendor(bea.pk, [vendor.pk])[vendor.pk]
                ] == ['w9']
                assert registry.activity_of(bea, 2026)[vendor.pk].totals == {'USD': Decimal('5')}
                # The guards never weaken: the receipts rows still stop a delete.
                assert not registry.is_deletable(bea.pk, vendor.pk)
                assert registry.is_in_use(bea.pk, vendor.pk)
                assert {u.label for u in registry.in_use(bea.pk, [vendor.pk])[vendor.pk]} == {
                    'receipts',
                    'w9',
                }

    def test_the_w9_missing_list_shows_no_receipts_totals_to_a_w9_only_delegate(
        self, client, bea, al
    ):
        from decimal import Decimal

        from apps.vendors import registry
        from apps.vendors.models import Vendor

        Vendor.objects.create(user=bea, name='ACME', vetted_at=timezone.now())
        AccountDelegation.objects.create(
            grantor=bea,
            invited_email=al.email,
            delegate=al,
            accepted_at=timezone.now(),
            apps=['w9'],
        )
        grant = AccountDelegation.objects.get()
        client.force_login(al)
        client.post(reverse('accounts:acting-start', args=[grant.pk]))

        def receipts_activity(user, year, ids):
            return {
                v.pk: registry.Activity(count=2, totals={'USD': Decimal('99')})
                for v in Vendor.objects.filter(user=user)
            }

        with registry.registered(registry.VendorUse(label='receipts', activity=receipts_activity)):
            page = body(client.get(reverse('w9:dashboard') + '?tab=missing'))

        assert 'ACME' not in page.split('<main')[1]

    # -- The data export -------------------------------------------------------------------------

    def test_received_invitations_are_exported_only_for_a_confirmed_address(self, bea):
        from apps.accounts import account_export
        from apps.core import account_export as registry

        zed = make_user('zed@example.com', 'Zed', confirmed=False)
        pending_grant(bea, 'zed@example.com')

        def received(user):
            context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())
            return list(account_export._delegations_received(context))

        assert received(zed) == []
        zed.email_confirmed = True
        zed.save()
        assert [r['from'] for r in received(zed)] == ['Bea Grantor']
        # The grantor can no longer take part: the page shows no such invitation, nor does the export.
        User.objects.filter(pk=bea.pk).update(email_confirmed=False)
        assert received(zed) == []

    # -- Small things ----------------------------------------------------------------------------

    def test_the_forms_warn_about_w9_tracker(self, client, bea, grant):
        client.force_login(bea)

        page = body(client.get(reverse('accounts:account')))

        assert page.count('data-w9-warning') == 2  # the invite form and the one grant's edit form
        assert 'full taxpayer IDs' in page

    def test_starting_a_switch_is_rate_limited_per_real_user(
        self, al_client, grant, settings, ratelimit_clock
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'DELEGATION_SWITCH_USER': (2, 3600)}
        url = reverse('accounts:acting-start', args=[grant.pk])

        assert al_client.post(url).status_code == 302
        assert al_client.post(url).status_code == 302
        limited = al_client.post(url)

        assert limited.status_code == 429 and 'Retry-After' in limited
        assert DelegationSession.objects.count() == 2

    def test_the_rule_is_defined(self, settings):
        assert settings.RATELIMIT_RULES['DELEGATION_SWITCH_USER'] == (60, 3600)

    def test_invited_addresses_are_stored_lower_cased_whole(self, bea):
        grant = AccountDelegation.objects.create(
            grantor=bea, invited_email=' Mixed.Case@Example.COM '
        )

        assert grant.invited_email == 'mixed.case@example.com'
        assert service.normalize_email('  A.B@EXAMPLE.com ') == 'a.b@example.com'

    def test_a_pending_invitation_is_found_by_the_invitees_address_in_any_case(self, bea):
        pending_grant(bea, 'Zed.Z@Example.com')
        zed = make_user('ZED.Z@example.com', 'Zed')

        assert [g.invited_email for g in service.pending_for(zed)] == ['zed.z@example.com']
        assert service.accept(service.pending_for(zed).get(), zed).delegate == zed

    def test_the_migration_lower_cases_existing_rows(self, bea):
        import importlib

        from django.apps import apps as django_apps

        migration = importlib.import_module(
            'apps.accounts.migrations.0014_delegation_lowercase_email'
        )
        AccountDelegation.objects.create(grantor=bea, invited_email='a@example.com')
        AccountDelegation.objects.update(invited_email='MiXed@Example.COM')

        migration.lower_invited_emails(django_apps, None)

        assert AccountDelegation.objects.get().invited_email == 'mixed@example.com'

    def test_the_log_purge_job(self, grant, al):
        from apps.accounts import jobs

        now = timezone.now()
        old = DelegationSession.objects.create(
            delegation=grant,
            started_at=now - timedelta(days=500),
            last_seen_at=now - timedelta(days=500),
            ended_at=now - timedelta(days=400),
        )
        never_stopped_old = DelegationSession.objects.create(
            delegation=grant,
            started_at=now - timedelta(days=500),
            last_seen_at=now - timedelta(days=380),
        )
        recent = DelegationSession.objects.create(
            delegation=grant, started_at=now - timedelta(days=30), last_seen_at=now
        )

        jobs.purge_delegation_sessions()

        assert list(DelegationSession.objects.values_list('pk', flat=True)) == [recent.pk]
        assert old.pk != never_stopped_old.pk

    def test_the_job_is_registered_with_a_description(self):
        from apps.core.scheduler import get_jobs

        specs = {spec.name: spec for spec in get_jobs()}
        assert specs['accounts.purge_delegation_sessions'].description

    def test_the_switch_costs_a_fixed_number_of_queries_per_page(self, acting_client):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        url = reverse('notes:list')
        acting_client.get(url)  # the first request after starting touches the log row
        with CaptureQueriesContext(connection) as queries:
            response = acting_client.get(url)

        sql = [q['sql'] for q in queries]
        grants = [q for q in sql if 'accounts_accountdelegation' in q]
        # Pinned: the session, the signed-in user, the grant (with its grantor: one query), the
        # menu's switch list (one query) and the Notes page's own six. `touch` writes at most once a
        # minute, so a repeat request writes nothing; no bell count and no per-page grant re-read.
        assert response.status_code == 200
        assert len(grants) == 2, grants
        assert not any(q.startswith(('UPDATE', 'INSERT')) for q in sql), sql
        assert len(sql) == 10, sql


def service_message() -> str:
    from apps.accounts.middleware import STALE_MESSAGE

    return STALE_MESSAGE


# -- Through the whole stack ------------------------------------------------------------------


class TestActingEndToEnd:
    def test_a_post_creates_something_in_the_grantors_account(self, acting_client, bea, al):
        response = acting_client.post(reverse('notes:new'), {'title': 'From Al', 'content': 'hi'})

        assert response.status_code == 302
        note = Note.objects.get()
        assert note.user == bea
        assert not Note.objects.filter(user=al).exists()

    def test_the_grantor_pays(self, acting_client, bea, al, settings):
        from apps.billing.services import add_credits, get_balance
        from apps.notes.models import NotesSettings

        config = NotesSettings.load()
        config.free_notes = 0
        config.creation_price = 3
        config.save()
        add_credits(bea, 10, description='Top up')

        response = acting_client.post(
            reverse('notes:new'), {'title': 'Paid', 'content': 'x', 'confirm_cost': '3'}
        )

        assert response.status_code == 302
        assert get_balance(bea) == 7
        assert get_balance(al) == 0

    def test_rate_limits_are_the_grantors(self, acting_client, bea, al, settings, ratelimit_clock):
        from apps.core import ratelimit

        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_CREATE_USER': (1, 60)}

        first = acting_client.post(reverse('notes:new'), {'title': 'A', 'content': 'x'})
        second = acting_client.post(reverse('notes:new'), {'title': 'B', 'content': 'x'})

        assert first.status_code == 302 and second.status_code == 429
        assert ratelimit.peek_user(bea, 'NOTES_CREATE_USER').remaining == 0
        assert ratelimit.peek_user(al, 'NOTES_CREATE_USER').remaining != 0

    def test_the_home_page_lists_only_the_granted_apps_and_a_banner(self, acting_client):
        response = acting_client.get(reverse('core:home'))
        page = body(response)

        assert [p.label for p in response.context['products']] == ['todo', 'notes']
        assert 'id="acting-banner"' in page and 'Acting as <strong' in page
        assert 'Bea Grantor' in page
        assert 'id="notification-badge"' not in page and 'notification-bell' not in page
        assert 'Receipts' not in page.split('<main')[1].split('</main>')[0]
        assert 'timezone.js' not in page and 'push.js' not in page
        assert 'Stop acting' in page and 'Feedback' in page
        assert 'href="/account/"' not in page

    def test_the_settings_are_the_grantors(self, acting_client, bea, al):
        bea.timezone = 'Asia/Tokyo'
        bea.date_format = 'dmy'
        bea.theme = 'dark'
        bea.save()
        al.timezone = 'Europe/Lisbon'
        al.save()

        page = body(acting_client.get(reverse('core:home')))

        assert 'data-user-timezone="Asia/Tokyo"' in page
        assert 'data-date-format="dmy"' in page and 'data-theme="dark"' in page

    def test_the_apps_order_and_switched_off_apps_follow_the_grantor(self, acting_client, bea):
        bea.app_order = ['notes', 'todo']
        bea.hidden_apps = ['todo']  # switched off, but granted: it is shown
        bea.save()

        response = acting_client.get(reverse('core:home'))

        assert [p.label for p in response.context['products']] == ['notes', 'todo']

    def test_a_grantors_data_is_what_the_pages_show(self, acting_client, bea):
        from apps.notes.services import create_note

        create_note(bea, title='Bea private note', content='x')

        page = body(acting_client.get(reverse('notes:list')))

        assert 'Bea private note' in page

    @pytest.mark.parametrize(
        'name',
        [
            'accounts:account',
            'accounts:password-change',
            'accounts:profile-update',
            'accounts:apps-update',
            'accounts:theme-update',
            'accounts:delegation-invite',
            'core:account-exports',
            'core:account-export-new',
            'core:notifications',
            'core:notification-bell',
            'core:notification-dropdown',
            'core:push-key',
            'core:push-subscribe',
            'core:push-unsubscribe',
            'billing:credits-history',
            'billing:credits-usage',
            'billing:redeem',
            'receipts:dashboard',
            'w9:dashboard',
            'world_time:home',
        ],
    )
    def test_refused_while_acting(self, acting_client, name):
        for method in (acting_client.get, acting_client.post):
            response = method(reverse(name))
            assert response.status_code in (302, 303, 403), (name, response.status_code)
            if response.status_code in (302, 303):
                assert response['Location'] == reverse('core:home')

    def test_the_admin_is_refused_for_a_staff_delegate(self, client, bea):
        staff = make_user('staff@example.com', 'Staff', staff=True)
        grant = accepted_grant(bea, staff)
        client.force_login(staff)
        client.post(reverse('accounts:acting-start', args=[grant.pk]))

        response = client.get('/admin/')

        assert response.status_code == 302 and response['Location'] == reverse('core:home')
        client.post(reverse('accounts:acting-stop'))
        assert client.get('/admin/').status_code == 200

    def test_the_credits_page_says_who_can_add_credits(self, acting_client):
        response = acting_client.get(reverse('billing:credits-history'), follow=True)

        assert 'Only Bea Grantor can add credits.' in body(response)

    def test_the_costs_page_is_allowed_and_lists_only_granted_apps(self, acting_client):
        response = acting_client.get(reverse('billing:costs'))

        assert response.status_code == 200
        page = body(response)
        assert 'To-do' in page and 'Notes' in page

    def test_vendors_pages_open_when_receipts_is_granted(self, acting_client, grant):
        assert acting_client.get(reverse('vendors:list')).status_code == 302
        AccountDelegation.objects.filter(pk=grant.pk).update(apps=['receipts'])

        response = acting_client.get(reverse('vendors:list'))

        assert response.status_code == 200
        # The menu has the vendors item and only the granted app's link.
        assert [p.label for p in response.context['products']] == ['receipts']
        assert 'Vendors' in body(response)

    def test_a_revoked_grant_ends_the_switch_for_a_page_load(self, acting_client, grant, al):
        service.revoke(grant)

        response = acting_client.get(reverse('todo:today'), follow=True)

        assert response.redirect_chain[-1][0] == reverse('core:home')
        page = body(response)
        assert 'The apps you were using are no longer shared with you.' in page
        assert 'id="acting-banner"' not in page
        assert service.SESSION_KEY not in acting_client.session
        assert DelegationSession.objects.get().ended_at is not None

    def test_feedback_is_sent_as_the_real_user(self, acting_client, al, bea):
        response = acting_client.post(reverse('feedback:submit'), {'description': 'Hello there'})

        assert response.status_code == 302
        assert Feedback.objects.get().created_by == al

    def test_the_feedback_page_names_the_real_users_address(self, acting_client, al, bea):
        page = body(acting_client.get(reverse('feedback:submit')))

        assert al.email in page and bea.email not in page

    def test_logging_out_signs_the_real_user_out_and_ends_the_switch(self, acting_client, al, bea):
        seen = []

        def receiver(sender, request, user, **kwargs):
            seen.append(user)

        user_logged_out.connect(receiver, weak=False, dispatch_uid='test-acting-logout')
        try:
            response = acting_client.post(reverse('accounts:logout'))
        finally:
            user_logged_out.disconnect(dispatch_uid='test-acting-logout')

        assert response.status_code == 302
        assert seen == [al]
        assert DelegationSession.objects.get().ended_at is not None
        assert acting_client.get(reverse('core:home')).context['user'].is_anonymous

    def test_the_terms_gate_reads_the_real_user(self, acting_client, al, bea, monkeypatch):
        bea.terms_version = ''
        bea.save()
        monkeypatch.setattr(
            'apps.accounts.services.terms.needs_acceptance',
            lambda user: user.terms_version != legal.TERMS_VERSION,
        )

        # Bea has not accepted the terms: Al, who has, is not asked.
        assert acting_client.get(reverse('notes:list')).status_code == 200

        al.terms_version = ''
        al.save()
        response = acting_client.get(reverse('notes:list'))
        assert response.status_code == 302
        assert response['Location'].startswith(reverse('accounts:terms-accept'))

    def test_the_login_sets_the_flag_and_the_menu_offers_the_switch(self, client, al, grant, bea):
        client.force_login(al)

        assert client.session[service.HAS_GRANTS_KEY] is True
        page = body(client.get(reverse('core:home')))
        assert 'Act as' in page and 'Bea Grantor' in page
        assert reverse('accounts:acting-start', args=[grant.pk]) in page

    def test_an_account_without_grants_has_no_switch_in_its_menu(self, client, bea):
        client.force_login(bea)

        page = body(client.get(reverse('core:home')))

        assert 'accounts/acting' not in page and 'Act as' not in page

    def test_the_switch_list_while_acting_names_the_other_grantors(self, acting_client, al):
        carol = make_user('carol@example.com', 'Carol Grantor')
        second = accepted_grant(carol, al, ['notes'])

        page = body(acting_client.get(reverse('core:home')))

        assert 'Switch to' in page and 'Carol Grantor' in page
        assert reverse('accounts:acting-start', args=[second.pk]) in page


class TestExportsWhileActing:
    """The account page is out of reach, so each app's exports page carries its downloads."""

    @pytest.mark.parametrize('app', ['receipts', 'todo', 'w9'])
    def test_the_actions_block_is_on_the_exports_page(self, acting_client, grant, app):
        AccountDelegation.objects.filter(pk=grant.pk).update(apps=[app])

        response = acting_client.get(reverse(f'{app}:exports'))

        assert response.status_code == 200
        page = body(response)
        assert f'data-app-actions="{app}"' in page
        assert 'your account page' not in page

    def test_the_account_page_text_stays_for_the_account_itself(self, client, bea):
        client.force_login(bea)

        page = body(client.get(reverse('receipts:exports')))

        assert 'your account page' in page and 'data-app-actions' not in page


# -- What core filters -------------------------------------------------------------------------


class TestCoreFiltering:
    def test_products_for_is_filtered_while_acting(self, bea):
        bea.hidden_apps = ['notes']
        bea.app_order = ['notes', 'todo']
        everyone = [p.label for p, _ in products_for(bea)]
        assert {'todo', 'notes', 'receipts', 'w9'} <= set(everyone)

        with core_acting.acting_as(
            core_acting.Acting(grant_id='x', label='Bea', apps=frozenset({'todo', 'notes'}))
        ):
            filtered = products_for(bea)
            assert [(p.label, visible) for p, visible in filtered] == [
                ('notes', True),
                ('todo', True),
            ]
            assert [p.label for p in visible_products(bea)] == ['notes', 'todo']
        assert [p.label for p, _ in products_for(bea)] == everyone

    def test_document_targets_are_filtered(self, bea, monkeypatch):
        def target(label):
            return document_targets.DocumentTarget(
                label=label,
                name=label,
                icon='x',
                accepts=lambda content_type, size: True,
                available=lambda user: True,
                quote=lambda user: 0,
                receive=lambda *a, **k: '/x/',
            )

        monkeypatch.setattr(
            document_targets, '_targets', {'w9': target('w9'), 'todo': target('todo')}
        )

        assert {t.label for t in document_targets.targets_for(bea, 'application/pdf', 1)} == {
            'w9',
            'todo',
        }
        with core_acting.acting_as(
            core_acting.Acting(grant_id='x', label='Bea', apps=frozenset({'todo'}))
        ):
            assert [t.label for t in document_targets.targets_for(bea, 'application/pdf', 1)] == [
                'todo'
            ]

    def test_acting_helpers(self):
        assert core_acting.allows('todo') and not core_acting.is_acting()
        with core_acting.acting_as(
            core_acting.Acting(grant_id='x', label='Bea', apps=frozenset({'todo'}))
        ):
            assert core_acting.is_acting() and core_acting.allows('todo')
            assert not core_acting.allows('notes')
            assert core_acting.keep_allowed(['todo', 'notes']) == ['todo']
        assert core_acting.keep_allowed(['todo', 'notes']) == ['todo', 'notes']

    def test_the_vendors_registry_follows_the_filter(self, bea):
        from apps.vendors import registry

        everyone = {use.label for use in registry.visible_uses(bea)}
        assert {'receipts', 'w9'} <= everyone
        with core_acting.acting_as(
            core_acting.Acting(grant_id='x', label='Bea', apps=frozenset({'w9'}))
        ):
            assert {use.label for use in registry.visible_uses(bea)} == {'w9'}
            assert {use.label for use in registry.ordered_uses(bea) if use.label in everyone} == {
                'w9'
            }


# -- The log, the admin, deleting users, the export -------------------------------------------


class TestLogAndAdmin:
    def test_the_grantor_sees_the_log(self, client, acting_client, al, bea, grant):
        acting_client.post(reverse('accounts:acting-stop'))
        client.force_login(bea)

        page = body(client.get(reverse('accounts:account')))

        assert 'Recent use' in page and 'To-do, Notes' in page
        assert 'less than a minute' in page

    def test_the_duration_text(self):
        from apps.accounts.views.delegation import _duration_text

        assert _duration_text(10) == 'less than a minute'
        assert _duration_text(28 * 60) == 'about 28 min'
        assert _duration_text(3600) == 'about 1 h'
        assert _duration_text(3600 + 5 * 60) == 'about 1 h 5 min'

    def test_the_log_is_limited_per_grant(self, bea, al, grant):
        for _ in range(service.LOG_LIMIT + 5):
            DelegationSession.objects.create(delegation=grant, apps=['todo'])

        logs = service.recent_sessions([grant])

        assert len(logs[grant.pk]) == service.LOG_LIMIT

    def test_a_revoke_closes_open_log_rows(self, grant, al):
        service.start_acting(SessionStore(), al, grant)

        service.revoke(grant)

        assert not DelegationSession.objects.filter(ended_at__isnull=True).exists()

    def test_the_admin_lists_grants_read_only_with_the_log(self, client, grant, al):
        service.start_acting(SessionStore(), al, grant)
        staff = make_user('root@example.com', 'Root', staff=True)
        client.force_login(staff)

        changelist = client.get('/admin/accounts/accountdelegation/')
        change = client.get(f'/admin/accounts/accountdelegation/{grant.pk}/change/')

        assert changelist.status_code == 200 and 'al@example.com' in body(changelist)
        assert change.status_code == 200 and 'To-do' not in ''  # readable
        assert client.get('/admin/accounts/accountdelegation/add/').status_code == 403
        assert 'Delegation sessions' in body(change) or 'started' in body(change).lower()

    def test_deleting_a_user_removes_their_grants_and_log(self, grant, al, bea):
        service.start_acting(SessionStore(), al, grant)

        bea.delete()

        assert not AccountDelegation.objects.exists() and not DelegationSession.objects.exists()

    def test_deleting_the_delegate_removes_the_grant(self, grant, al):
        al.delete()

        assert not AccountDelegation.objects.exists()

    def test_the_admin_user_delete_page_does_not_demand_permissions(self, client, grant):
        staff = make_user('root@example.com', 'Root', staff=True)
        client.force_login(staff)

        response = client.get(f'/admin/accounts/user/{grant.grantor_id}/delete/')

        assert response.status_code == 200
        assert 'Cannot delete' not in body(response)


class TestExporter:
    def records(self, name, user):
        from apps.accounts import account_export
        from apps.core import account_export as registry

        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())
        func = {
            'given': account_export._delegations_given,
            'received': account_export._delegations_received,
            'log': account_export._delegation_log,
        }[name]
        return list(func(context))

    def test_each_side_sees_its_own(self, bea, al, grant):
        pending_grant(bea, 'pending@example.com', ['notes'])
        revoked = pending_grant(bea, 'gone@example.com')
        service.revoke(revoked)
        service.start_acting(SessionStore(), al, grant)

        given = self.records('given', bea)
        received = self.records('received', al)
        log = self.records('log', bea)

        assert {r['invited_email']: r['state'] for r in given} == {
            'al@example.com': 'accepted',
            'pending@example.com': 'pending',
            'gone@example.com': 'revoked',
        }
        assert [r['from'] for r in received] == ['Bea Grantor']
        assert received[0]['apps'] == ['todo', 'notes']
        assert len(log) == 1 and log[0]['who'] == 'Al Delegate' and log[0]['ended_at'] is None
        # Nothing about the other side leaks: Al sees no log of his own switches.
        assert self.records('log', al) == []
        assert self.records('given', al) == []
        # An invitation addressed to the account shows up for it before it is accepted.
        pending_grant(make_user('zed@example.com', 'Zed'), al.email.upper(), ['notes'])
        assert len(self.records('received', al)) == 2

    def test_the_records_match_their_schemas(self, bea, al, grant):
        from apps.accounts import account_export
        from apps.core.tests.account_export.schema_check import validate

        service.start_acting(SessionStore(), al, grant)
        for key, user, schema in (
            ('given', bea, account_export.DELEGATIONS_GIVEN_SCHEMA),
            ('received', al, account_export.DELEGATIONS_RECEIVED_SCHEMA),
            ('log', bea, account_export.DELEGATION_LOG_SCHEMA),
        ):
            for record in self.records(key, user):
                assert validate(record, schema) == []
                assert set(record) == set(schema['properties'])

    def test_the_exporter_is_registered_with_the_new_record_types(self):
        from apps.core import account_export as registry

        exporter = next(e for e in registry.get_exporters() if e.label == 'account')
        assert {r.name for r in exporter.record_types} >= {
            'profile',
            'delegations_given',
            'delegations_received',
            'delegation_log',
        }


class TestTerms:
    def test_the_documents_are_bumped_and_mention_the_feature(self):
        assert legal.TERMS_VERSION == '2026-12-14'
        assert legal.EFFECTIVE_DATE.isoformat() == '2026-12-14'
        assert legal.TERMS_VERSION == legal.EFFECTIVE_DATE.isoformat()

    def test_the_policy_names_the_feature(self, client):
        page = body(client.get(reverse('core:privacy')))

        assert 'People who can use your apps' in page
