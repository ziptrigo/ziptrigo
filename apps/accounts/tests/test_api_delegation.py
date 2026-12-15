"""Acting as another account through the JWT API (issue #422, the API side): the `X-Act-As`
header honoured by `JWTAuth` / `AsyncJWTAuth`, what it opens and refuses, `AdminAuth`, the log the
grantor reads, and the delegate's two endpoints. Over Django's test client, so the real `/api/...`
URLs and the middleware run."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts import auth as api_auth
from apps.accounts.account_export import _delegation_log
from apps.accounts.models import AccountDelegation, DelegationSession, User
from apps.accounts.services import delegation as service
from apps.accounts.tokens import CustomAccessToken
from apps.billing.services import add_credits, get_balance
from apps.core import acting as core_acting
from apps.core import legal
from apps.core.account_export import ExportContext
from apps.core.products import get_products
from apps.qr_code.models import QRCode, QRCodeType
from apps.todo.models import Task, TodoSettings

pytestmark = pytest.mark.django_db

HEADER = 'HTTP_X_ACT_AS'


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


def bearer(user: User, grant=None) -> dict[str, str]:
    headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(user)}'}
    if grant is not None:
        headers[HEADER] = str(grant.pk if isinstance(grant, AccountDelegation) else grant)
    return headers


def post_json(client, path, payload, headers):
    return client.post(path, data=json.dumps(payload), content_type='application/json', **headers)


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
def todo_free(db):
    row = TodoSettings.load()
    row.free_tasks_per_month = 100
    row.task_price = 0
    row.save()
    return row


# -- Answered as the grantor --------------------------------------------------------------------


class TestAnsweredAsTheGrantor:
    def test_without_the_header_nothing_changes(self, client, al, grant):
        response = client.get('/api/account', **bearer(al))
        assert response.status_code == 200
        assert response.json()['email'] == al.email
        assert not DelegationSession.objects.exists()

    def test_an_empty_header_means_not_acting(self, client, al, grant):
        headers = bearer(al)
        headers[HEADER] = '  '
        response = client.get('/api/account', **headers)
        assert response.status_code == 200
        assert response.json()['email'] == al.email

    def test_a_task_is_created_for_the_grantor(self, client, al, bea, grant, todo_free):
        response = post_json(client, '/api/todo/tasks', {'title': 'Pay rent'}, bearer(al, grant))
        assert response.status_code == 201, response.content
        task = Task.objects.get(title='Pay rent')
        assert task.user == bea

    def test_lists_are_the_grantors(self, client, al, bea, grant, todo_free):
        post_json(client, '/api/todo/tasks', {'title': 'Mine'}, bearer(al))
        post_json(client, '/api/todo/tasks', {'title': 'Hers'}, bearer(bea))
        titles = [
            task['title']
            for task in client.get('/api/todo/tasks', {'view': 'all'}, **bearer(al, grant)).json()[
                'results'
            ]
        ]
        assert titles == ['Hers']

    def test_the_grantor_pays(self, client, al, bea, grant):
        row = TodoSettings.load()
        row.free_tasks_per_month = 0
        row.task_price = 5
        row.save()
        add_credits(bea, 20, description='Top-up', source='test')
        add_credits(al, 20, description='Top-up', source='test')
        response = post_json(client, '/api/todo/tasks', {'title': 'Paid'}, bearer(al, grant))
        assert response.status_code == 201, response.content
        assert get_balance(bea) == 15
        assert get_balance(al) == 20

    def test_an_async_endpoint_is_answered_as_the_grantor_too(self, client, al, bea):
        grant = accepted_grant(bea, al, apps=('qr_code',))
        payload = {
            'name': 'Hers',
            'qr_type': QRCodeType.TEXT.value,
            'qr_format': 'png',
            'data': 'x',
        }
        response = post_json(client, '/api/qr/', payload, bearer(al, grant))
        assert response.status_code == 201, response.content
        assert QRCode.objects.get(name='Hers').created_by == bea

    def test_an_async_endpoint_refuses_a_grant_that_no_longer_works(self, client, al, bea):
        grant = accepted_grant(bea, al, apps=('qr_code',))
        service.revoke(grant)
        response = client.get('/api/qr/', **bearer(al, grant))
        assert response.status_code == 403
        assert response.json() == {'detail': api_auth.NO_GRANT_MESSAGE}

    def test_an_async_endpoint_refuses_an_app_that_was_not_granted(self, client, al, grant):
        response = client.get('/api/qr/', **bearer(al, grant))
        assert response.status_code == 403
        assert response.json() == {'detail': api_auth.refused_message('Bea Grantor')}

    def test_the_acting_context_is_set_for_the_endpoint_and_ends_with_it(
        self, client, al, bea, monkeypatch
    ):
        from apps.vendors import registry

        grant = accepted_grant(bea, al, apps=('w9',))
        seen: list = []
        original = registry.display_uses

        def spy():
            seen.append(core_acting.current_apps())
            return original()

        monkeypatch.setattr(registry, 'display_uses', spy)
        response = client.get('/api/vendors/', **bearer(al, grant))
        assert response.status_code == 200
        assert seen and all(apps == frozenset({'w9'}) for apps in seen)
        assert core_acting.current() is None

    def test_a_request_without_the_header_after_one_with_it_is_not_acting(
        self, client, al, bea, monkeypatch
    ):
        from apps.vendors import registry

        receipts_grant = accepted_grant(bea, al, apps=('receipts',))
        client.get('/api/vendors/', **bearer(al, receipts_grant))
        seen: list = []
        original = registry.display_uses

        def spy():
            seen.append(core_acting.current_apps())
            return original()

        monkeypatch.setattr(registry, 'display_uses', spy)
        client.get('/api/vendors/', **bearer(al))
        assert seen and all(apps is None for apps in seen)


# -- Grants that don't work -----------------------------------------------------------------------


class TestRefusedGrants:
    def refused(self, client, al, grant_id):
        response = client.get('/api/todo/tasks', **bearer(al, grant_id))
        assert response.status_code == 403
        assert response.json() == {'detail': api_auth.NO_GRANT_MESSAGE}
        return response

    def test_an_unknown_grant(self, client, al):
        self.refused(client, al, '00000000-0000-0000-0000-000000000000')

    def test_a_malformed_grant(self, client, al):
        self.refused(client, al, 'not-a-uuid')

    def test_someone_elses_grant(self, client, al, bea):
        cy = make_user('cy@example.com', 'Cy')
        theirs = accepted_grant(bea, cy)
        self.refused(client, al, theirs.pk)

    def test_the_grantors_own_token_with_her_grant(self, client, bea, grant):
        response = client.get('/api/todo/tasks', **bearer(bea, grant))
        assert response.status_code == 403

    def test_a_pending_invitation(self, client, al, bea):
        pending = AccountDelegation.objects.create(
            grantor=bea, invited_email=al.email, apps=['todo'], last_sent_at=timezone.now()
        )
        self.refused(client, al, pending.pk)

    def test_a_revoked_grant(self, client, al, grant):
        service.revoke(grant)
        self.refused(client, al, grant.pk)

    def test_a_grantor_who_can_no_longer_take_part(self, client, al, bea, grant):
        bea.status = User.STATUS_INACTIVE
        bea.save()
        self.refused(client, al, grant.pk)

    def test_a_grantor_with_an_unconfirmed_email(self, client, al, bea, grant):
        bea.email_confirmed = False
        bea.save()
        self.refused(client, al, grant.pk)

    def test_a_delegate_with_an_unconfirmed_email(self, client, al, grant):
        al.email_confirmed = False
        al.save()
        self.refused(client, al, grant.pk)

    def test_a_bad_token_is_still_a_401(self, client, grant):
        response = client.get(
            '/api/todo/tasks', HTTP_AUTHORIZATION='Bearer nope', **{HEADER: str(grant.pk)}
        )
        assert response.status_code == 401

    def test_nothing_is_logged(self, client, al, grant):
        service.revoke(grant)
        client.get('/api/todo/tasks', **bearer(al, grant))
        assert not DelegationSession.objects.exists()


# -- What a grant opens -------------------------------------------------------------------------


class TestPaths:
    @pytest.mark.parametrize(
        'path',
        [
            '/api/receipts/receipts',  # an app that was not granted
            '/api/account',
            '/api/billing/usage',
            '/api/delegations/received',
        ],
    )
    def test_refused_while_acting(self, client, al, grant, path):
        response = client.get(path, **bearer(al, grant))
        assert response.status_code == 403
        assert response.json() == {'detail': api_auth.refused_message('Bea Grantor')}

    def test_changing_the_account_is_refused(self, client, al, bea, grant):
        response = client.put(
            '/api/account',
            data=json.dumps({'name': 'Hacked'}),
            content_type='application/json',
            **bearer(al, grant),
        )
        assert response.status_code == 403
        bea.refresh_from_db()
        assert bea.name == 'Bea Grantor'

    def test_the_grantors_email_names_her_when_she_has_no_name(self, client, al, bea, grant):
        bea.name = ''
        bea.save()
        response = client.get('/api/account', **bearer(al, grant))
        assert response.json() == {'detail': api_auth.refused_message('bea@example.com')}

    def test_the_vendors_open_with_receipts_or_w9(self, client, al, bea):
        for apps in (('receipts',), ('w9',)):
            grant = accepted_grant(bea, al, apps=apps)
            assert client.get('/api/vendors/', **bearer(al, grant)).status_code == 200
            assert client.get('/api/vendors', **bearer(al, grant)).status_code == 200
            service.revoke(grant)

    def test_the_vendors_stay_shut_without_them(self, client, al, grant):
        assert client.get('/api/vendors/', **bearer(al, grant)).status_code == 403

    def test_the_login_endpoint_ignores_the_header(self, client, al, grant):
        response = client.post(
            '/api/auth/login',
            data=json.dumps({'email': al.email, 'password': 'pw-12345'}),
            content_type='application/json',
            **{HEADER: str(grant.pk)},
        )
        assert response.status_code == 200

    def test_api_allows_matches_whole_path_segments(self):
        apps = frozenset({'short_url'})
        assert service.api_allows('/api/s/links', apps)
        assert service.api_allows('/api/s', apps)
        assert not service.api_allows('/api/sx/links', apps)
        assert not service.api_allows('/api/todo/tasks', apps)
        assert not service.api_allows('/api/vendors/', apps)

    def test_api_prefixes_lists_what_api_allows_opens(self):
        assert service.api_prefixes(['todo', 'w9']) == ['/api/todo', '/api/w9', '/api/vendors']
        assert service.api_prefixes(['notes']) == ['/api/notes']

    def test_a_path_prefix_in_front_of_the_site_does_not_matter(self, client, al, grant):
        response = client.get('/api/todo/tasks', SCRIPT_NAME='/apps', **bearer(al, grant))
        assert response.status_code == 200

    def test_every_products_api_prefix_is_a_mounted_router(self):
        from config.api import api

        mounted = {f'/api/{prefix.strip("/")}' for prefix, _router in api._routers}
        prefixes = {product.api_prefix for product in get_products()}
        assert all(prefixes), 'every product declares its API prefix'
        assert prefixes <= mounted
        # Everything mounted that isn't a product is refused while acting, except the vendors.
        assert mounted - prefixes == {
            '/api/',
            '/api/auth',
            '/api/delegations',
            '/api/billing',
            service.VENDORS_API_PREFIX,
        }


class TestAdminAuth:
    def test_a_staff_endpoint_is_refused_with_the_header(self, client, bea):
        staff = make_user('staff@example.com', 'Staff', staff=True)
        grant = accepted_grant(bea, staff, apps=('todo',))
        path = f'/api/billing/users/{bea.pk}/credits'
        assert client.get(path, **bearer(staff)).status_code == 200
        response = client.get(path, **bearer(staff, grant))
        assert response.status_code == 403
        assert response.json() == {'detail': api_auth.ADMIN_MESSAGE}

    def test_even_a_made_up_grant_is_refused(self, client):
        staff = make_user('staff@example.com', 'Staff', staff=True)
        path = f'/api/billing/users/{staff.pk}/credits'
        response = client.get(path, **bearer(staff, 'anything'))
        assert response.status_code == 403


# -- The log the grantor reads ------------------------------------------------------------------


class TestLog:
    def test_the_first_request_opens_an_app_row(self, client, al, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))
        row = DelegationSession.objects.get()
        assert row.channel == DelegationSession.Channel.API
        assert row.delegation == grant
        assert row.apps == ['todo', 'notes']
        assert row.ended_at is None

    def test_more_requests_reuse_it(self, client, al, grant):
        for _ in range(3):
            client.get('/api/todo/tasks', **bearer(al, grant))
        assert DelegationSession.objects.count() == 1

    def test_last_seen_moves_at_most_once_a_minute(self, grant):
        start = timezone.now()
        row = service.record_api_use(grant, now=start)
        service.record_api_use(grant, now=start + timedelta(seconds=30))
        row.refresh_from_db()
        assert row.last_seen_at == start
        service.record_api_use(grant, now=start + timedelta(seconds=61))
        row.refresh_from_db()
        assert row.last_seen_at == start + timedelta(seconds=61)

    def test_an_idle_gap_closes_the_row_at_its_last_request_and_opens_another(self, grant):
        start = timezone.now()
        first = service.record_api_use(grant, now=start)
        service.record_api_use(grant, now=start + timedelta(minutes=5))
        second = service.record_api_use(grant, now=start + timedelta(minutes=40))
        assert second.pk != first.pk
        first.refresh_from_db()
        assert first.ended_at == start + timedelta(minutes=5)
        assert second.ended_at is None

    def test_a_website_switch_row_is_left_alone(self, grant, client, al):
        web = DelegationSession.objects.create(delegation=grant, apps=['todo'])
        client.get('/api/todo/tasks', **bearer(al, grant))
        web.refresh_from_db()
        assert web.ended_at is None
        assert DelegationSession.objects.filter(channel='api').count() == 1

    def test_revoking_closes_it(self, client, al, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))
        service.revoke(grant)
        assert DelegationSession.objects.get().ended_at is not None

    def test_the_account_page_says_it_was_from_the_app(self, client, al, bea, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))
        client.force_login(bea)
        page = client.get(reverse('accounts:account')).content.decode()
        assert 'from the app (not stopped)' in page

    def test_the_export_carries_the_channel(self, client, al, bea, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))

        context = ExportContext(user=bea, export_id='test', as_of=timezone.now())
        records = list(_delegation_log(context))
        assert [record['channel'] for record in records] == ['api']


# -- The delegate's endpoints -------------------------------------------------------------------


class TestReceived:
    def test_lists_the_accounts_the_caller_can_act_as(self, client, al, bea):
        accepted_grant(bea, al, apps=('receipts', 'todo'))
        body = client.get('/api/delegations/received', **bearer(al)).json()
        assert len(body) == 1
        entry = body[0]
        assert entry['grantor'] == 'Bea Grantor'
        assert [app['label'] for app in entry['apps']] == ['receipts', 'todo']
        assert entry['apps'][0]['name'] == 'Receipts'
        assert entry['api_prefixes'] == ['/api/receipts', '/api/todo', '/api/vendors']

    def test_the_id_is_the_header_to_send(self, client, al, grant, todo_free):
        grant_id = client.get('/api/delegations/received', **bearer(al)).json()[0]['id']
        assert client.get('/api/todo/tasks', **bearer(al, grant_id)).status_code == 200

    def test_leaves_out_what_does_not_work(self, client, al, bea):
        AccountDelegation.objects.create(
            grantor=bea, invited_email=al.email, apps=['todo'], last_sent_at=timezone.now()
        )
        cy = make_user('cy@example.com', 'Cy', confirmed=False)
        accepted_grant(cy, al)
        dee = make_user('dee@example.com', 'Dee')
        service.revoke(accepted_grant(dee, al))
        assert client.get('/api/delegations/received', **bearer(al)).json() == []

    def test_empty_while_the_callers_email_is_unconfirmed(self, client, al, grant):
        al.email_confirmed = False
        al.save()
        assert client.get('/api/delegations/received', **bearer(al)).json() == []

    def test_needs_a_token(self, client):
        assert client.get('/api/delegations/received').status_code == 401


class TestStop:
    def test_closes_the_app_row(self, client, al, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))
        response = client.post(f'/api/delegations/{grant.pk}/stop', **bearer(al))
        assert response.status_code == 204
        assert DelegationSession.objects.get().ended_at is not None

    def test_the_next_request_opens_a_new_row(self, client, al, grant):
        client.get('/api/todo/tasks', **bearer(al, grant))
        client.post(f'/api/delegations/{grant.pk}/stop', **bearer(al))
        client.get('/api/todo/tasks', **bearer(al, grant))
        assert DelegationSession.objects.count() == 2

    def test_is_idempotent_and_works_on_an_ended_grant(self, client, al, grant):
        service.revoke(grant)
        for _ in range(2):
            assert client.post(f'/api/delegations/{grant.pk}/stop', **bearer(al)).status_code == 204

    def test_only_for_the_caller_s_own_grants(self, client, bea, grant):
        response = client.post(f'/api/delegations/{grant.pk}/stop', **bearer(bea))
        assert response.status_code == 404

    def test_refused_with_the_header(self, client, al, grant):
        response = client.post(f'/api/delegations/{grant.pk}/stop', **bearer(al, grant))
        assert response.status_code == 403
