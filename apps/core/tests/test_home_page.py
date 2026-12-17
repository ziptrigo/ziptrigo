"""The root page (issue #430): the apps' home for a signed-in user, the website for a visitor.

The website is static and served by nginx; with `WEBSITE_ROOT_ACCEL_PATH` set Django answers a
signed-out visitor with an `X-Accel-Redirect` to the internal location that serves it.
"""

from datetime import UTC, datetime

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountDelegation, User
from apps.core import legal

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

ACCEL = '/_website/'


@pytest.fixture
def website(settings):
    settings.WEBSITE_ROOT_ACCEL_PATH = ACCEL


def _user(email: str) -> User:
    user = User.objects.create_user(email=email, password='pw-12345', name='Pat')
    user.email_confirmed = True
    user.email_confirmed_at = datetime.now(UTC)
    user.terms_version = legal.TERMS_VERSION
    user.save()
    return user


def _cache_directives(response) -> set[str]:
    return {part.strip() for part in response.get('Cache-Control', '').split(',') if part.strip()}


def _vary(response) -> set[str]:
    return {part.strip() for part in response.get('Vary', '').split(',') if part.strip()}


class TestWithoutTheSetting:
    """Local runs and tests: `/` is what it always was, for everyone."""

    def test_a_visitor_gets_the_apps_home(self, client):
        response = client.get('/')

        assert response.status_code == 200
        assert 'Welcome to ZipTrigo' in response.content.decode()
        assert 'X-Accel-Redirect' not in response

    def test_a_post_is_a_405(self, client):
        assert client.post('/').status_code == 405

    def test_nothing_is_added_to_the_headers(self, client, user):
        client.force_login(user)

        response = client.get('/')

        assert response.status_code == 200
        assert 'no-store' not in _cache_directives(response)
        assert 'X-Accel-Redirect' not in response


class TestWithTheSetting:
    def test_a_signed_out_visitor_is_handed_to_nginx(self, client, website):
        response = client.get('/')

        assert response.status_code == 200
        assert response['X-Accel-Redirect'] == ACCEL
        assert response.content == b''

    def test_a_signed_out_visit_without_a_cookie_costs_no_query(
        self, client, website, django_assert_num_queries
    ):
        # Every signed-out visit to the site's root goes through gunicorn after the move (#430);
        # the infra runbook relies on it costing no database work.
        with django_assert_num_queries(0):
            response = client.get('/')

        assert response['X-Accel-Redirect'] == ACCEL

    def test_head_is_handed_to_nginx_too(self, client, website):
        response = client.head('/')

        assert response.status_code == 200
        assert response['X-Accel-Redirect'] == ACCEL

    @pytest.mark.parametrize('method', ['post', 'put', 'patch', 'delete'])
    def test_only_get_and_head_are_answered(self, client, website, method):
        response = getattr(client, method)('/')

        assert response.status_code == 405
        assert 'X-Accel-Redirect' not in response
        assert 'GET' in response['Allow'] and 'HEAD' in response['Allow']

    def test_a_signed_in_user_gets_the_apps_home(self, client, website, user):
        client.force_login(user)

        response = client.get('/')

        assert response.status_code == 200
        assert 'X-Accel-Redirect' not in response
        assert 'Welcome to ZipTrigo' in response.content.decode()

    @pytest.mark.parametrize('signed_in', [False, True])
    def test_both_answers_are_never_shared_through_a_cache(self, client, website, user, signed_in):
        if signed_in:
            client.force_login(user)

        response = client.get('/')

        assert {'private', 'no-store'} <= _cache_directives(response)
        assert 'Cookie' in _vary(response)

    def test_a_stale_session_cookie_is_a_signed_out_visitor(self, client, website, user):
        client.force_login(user)
        session_key = client.session.session_key
        client.session.flush()
        client.cookies['sessionid'] = session_key  # the session it names no longer exists

        response = client.get('/')

        assert response['X-Accel-Redirect'] == ACCEL

    def test_signing_out_lands_on_the_root(self, client, website, user):
        client.force_login(user)

        response = client.post(reverse('accounts:logout'))

        assert response.status_code == 302
        assert response['Location'] == '/'
        assert client.get(response['Location'])['X-Accel-Redirect'] == ACCEL

    @pytest.mark.terms_gate
    def test_the_terms_gate_leaves_a_visitor_alone_and_stops_a_user_who_has_not_accepted(
        self, client, website
    ):
        assert client.get('/')['X-Accel-Redirect'] == ACCEL

        pending = User.objects.create_user(
            email='pending@example.com', password='pw-12345', email_confirmed=True
        )
        client.force_login(pending)
        response = client.get('/')

        assert response.status_code == 302
        assert response['Location'].startswith('/account/terms/')

    def test_acting_as_another_account_still_opens_the_root(self, client, website):
        grantor, delegate = _user('bea@example.com'), _user('al@example.com')
        grant = AccountDelegation.objects.create(
            grantor=grantor,
            invited_email=delegate.email,
            delegate=delegate,
            accepted_at=timezone.now(),
            apps=['todo'],
            last_sent_at=timezone.now(),
        )
        client.force_login(delegate)
        assert client.post(reverse('accounts:acting-start', args=[grant.pk])).status_code == 302

        response = client.get('/')

        assert response.status_code == 200
        assert 'X-Accel-Redirect' not in response
        assert 'acting-banner' in response.content.decode()
