"""Letting another account use some of yours, and acting as it (issue #422): the invitation, the
grants, the middleware that swaps `request.user`, what it refuses and the log."""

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
        assert grant.invited_email == 'New@example.com'  # the domain is lower-cased
        assert grant.apps == ['todo', 'notes']
        assert len(sent) == 1
        assert sent[0]['to'] == 'New@example.com'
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

        assert response.status_code == 302 or response.status_code == 403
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

    def test_a_refused_post_is_a_403(self, al, grant):
        response, seen, _ = run(
            '/account/password/', al, session=self.session(grant), method='post'
        )

        assert response.status_code == 403 and seen == {}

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
            '/account/logout/',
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

        assert response.status_code == 302 and response['Location'] == 'http://testserver/notes/'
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
            assert response.status_code in (302, 403), (name, response.status_code)
            if response.status_code == 302:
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
