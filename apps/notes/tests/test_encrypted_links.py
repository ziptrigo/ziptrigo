"""Share links of encrypted notes (issue #468): what the owner makes, what a visitor gets and when,
the openings, and that nothing usable is left of a dead link."""

import json
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services.timezones import user_today
from apps.core.models import Notification
from apps.core.secure_page import CONTENT_SECURITY_POLICY

from .. import jobs, public_urls
from ..models import Note, NoteReport, NotesSettings, NoteVersion, ShareLink
from ..services import (
    LinkUnavailableError,
    create_note,
    encrypted_links,
    encryption,
    links,
    trash,
)
from ..services.envelopes import Encryption
from . import crypto_reference as reference
from .api_support import auth, delete, get, patch  # noqa: F401
from .encryption_support import fake_key, fake_text, make_encrypted, really_encrypt

TOKEN = 'A' * 43
OTHER_TOKEN = 'B' * 43


@pytest.fixture
def visitor(db) -> Client:
    return Client()


@pytest.fixture
def note(funded_user) -> Note:
    return make_encrypted(funded_user, title='Office Wi-Fi')


def fields(**changes) -> dict:
    return {
        'label': 'Dana',
        'key': fake_key(),
        'access_token': TOKEN,
        'max_views': 1,
        'deletes_note': False,
        'expiry_days': 7,
        **changes,
    }


def share(note: Note, **changes) -> ShareLink:
    return encrypted_links.create_link(note, encrypted_links.clean_new_link(**fields(**changes)))


def url(name: str, link: ShareLink) -> str:
    return reverse(f'n:{name}', args=[link.code])


def open_as(client: Client, link: ShareLink, token: object = TOKEN):
    body = json.dumps({'token': token})
    return client.post(url('open', link), body, content_type='application/json')


def is_erased(link: ShareLink) -> bool:
    link.refresh_from_db()
    return link.wrapped_key is None and link.access_hash == ''


class TestMakingOne:
    def test_what_is_stored(self, note, funded_user):
        link = share(note)
        assert (link.mode, link.label, link.max_views, link.view_count) == ('read', 'Dana', 1, 0)
        assert link.is_password_protected and TOKEN not in repr(vars(link))
        assert link.expires_at is not None
        assert link.expires_at.date() - user_today(funded_user) in (
            timedelta(days=7),
            timedelta(days=8),
        )
        assert share(note, expiry_days=None, max_views=None).expires_at is None

    @pytest.mark.parametrize(
        'change, field',
        [
            ({'access_token': 'short'}, '__all__'),
            ({'access_token': None}, '__all__'),
            ({'key': {}}, 'content'),
            ({'max_views': 0}, 'max_views'),
            ({'max_views': True}, 'max_views'),
            ({'max_views': 1001}, 'max_views'),
            ({'expiry_days': 366}, 'expires_on'),
            ({'deletes_note': True, 'max_views': None}, 'deletes_note'),
            ({'deletes_note': 'yes'}, 'deletes_note'),
            ({'label': 'x' * 101}, 'label'),
        ],
    )
    def test_refusals(self, change, field):
        with pytest.raises(ValidationError) as refused:
            encrypted_links.clean_new_link(**fields(**change))
        assert field in refused.value.message_dict

    def test_a_normal_or_read_only_note_and_the_cap(self, note, funded_user):
        with pytest.raises(ValidationError, match='not encrypted'):
            share(create_note(funded_user, title='Normal', content='x'))
        NotesSettings.objects.update_or_create(pk=1, defaults={'max_links_per_note': 1})
        first = share(note)
        with pytest.raises(ValidationError, match='at most 1 active'):
            share(note)
        encrypted_links.open_link(first)  # used up: it no longer counts
        share(note)
        trash(note)
        note.refresh_from_db()
        with pytest.raises(ValidationError, match='Trash'):
            share(note)

    def test_the_database_refuses_a_mixed_link(self, note):
        link = share(note)
        for change in ({'mode': 'edit'}, {'password_hash': 'x'}, {'access_hash': ''}):
            with pytest.raises(IntegrityError), transaction.atomic():
                ShareLink.objects.filter(pk=link.pk).update(**change)

    def test_the_page(self, web, note, other_user):
        address = reverse('notes:encrypted-share', args=[note.pk])

        def send(client=web, **changes):
            return client.post(
                address, json.dumps(fields(**changes)), content_type='application/json'
            )

        response = send()
        link = ShareLink.objects.get()
        answer = response.json()
        assert response.status_code == 200 and answer['url'] == links.link_url(link)
        assert answer['revoke_url'] == reverse('notes:share-revoke', args=[note.pk, link.pk])
        assert answer['expires']
        assert send(expiry_days=None).json()['expires'] == ''
        refused = send(max_views=0)
        assert refused.status_code == 422
        assert refused.json()['errors'] == [
            'Times it can be opened: Choose how many times it can be opened.'
        ]
        stranger = Client()
        stranger.force_login(other_user)
        assert send(stranger).status_code == 404
        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()
        assert links.link_url(link) in html and 'Opened 0 of 1 time' in html

    def test_a_refusal_spends_no_budget(self, web, note, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_EDIT_USER': (1, 60)}
        address = reverse('notes:encrypted-share', args=[note.pk])
        codes = [
            web.post(address, json.dumps(data), content_type='application/json').status_code
            for data in (fields(max_views=0), fields(), fields())
        ]
        assert codes == [422, 200, 429]


class TestVisiting:
    def test_the_page_says_nothing_of_the_note_and_uses_nothing_up(self, visitor, note):
        link = share(note)
        for _ in range(3):
            response = visitor.get(url('page', link))
        html = response.content.decode()
        assert response.status_code == 200
        assert response['Content-Security-Policy'] == CONTENT_SECURITY_POLICY
        assert response['Cache-Control'] == 'no-store, private'
        assert response['Referrer-Policy'] == 'strict-origin'
        assert response['X-Robots-Tag'] == 'noindex, nofollow'
        assert 'You can open this note once.' in html and 'Office' not in html
        assert link.wrapped_key is not None and note.encrypted_content is not None
        assert link.wrapped_key['kdf']['salt'] in html
        assert link.wrapped_key['ct'] not in html and note.encrypted_content['ct'] not in html
        assert 'Dana' not in html and note.user.email not in html
        link.refresh_from_db()
        assert link.view_count == 0

    def test_the_right_password_really_opens_it(self, visitor, funded_user):
        """From the text to the visitor and back, with the independent implementation."""
        encrypted, owner_key = really_encrypt('alarm code 0000', 'the owner password')
        note = create_note(
            funded_user, title='Real', encryption=Encryption(text=encrypted, key=owner_key)
        )
        note_key = reference.unwrap(owner_key, 'the owner password')
        kdf = fake_key()['kdf']
        link = share(
            note,
            key=reference.wrap(note_key, 'the link password', kdf, b'123456789012'),
            access_token=reference.derive('the link password', kdf)[1],
        )
        parameters = encrypted_links.parameters(link)
        assert open_as(visitor, link, reference.derive('wrong', parameters)[1]).status_code == 422
        answer = open_as(visitor, link, reference.derive('the link password', parameters)[1]).json()
        opened = reference.unwrap(answer['key'], 'the link password')
        assert reference.decrypt_text(opened, answer['encrypted']) == 'alarm code 0000'
        assert answer['title'] == 'Real'

    def test_a_wrong_password_gets_nothing_and_uses_nothing_up(self, visitor, note):
        link = share(note)
        for token in (OTHER_TOKEN, 'short', None, 5, {'a': 1}, 'x' * 5000):
            response = open_as(visitor, link, token)
            assert response.status_code == 422 and list(response.json()) == ['error']
        for body in ('', '[]', 'nonsense', '\xff'):
            response = visitor.post(url('open', link), body, content_type='application/json')
            assert response.status_code == 422
        link.refresh_from_db()
        assert link.view_count == 0
        assert open_as(visitor, link).status_code == 200

    def test_the_last_opening_ends_the_link_and_tells_the_owner(self, visitor, note):
        link = share(note, max_views=2)
        first = open_as(visitor, link).json()
        assert (first['views_left'], first['note_deleted']) == (1, False)
        assert not Notification.objects.exists()
        page = visitor.get(url('page', link)).content.decode()
        assert 'You can open this note once.' in page
        assert open_as(visitor, link).json()['views_left'] == 0
        assert is_erased(link) and link.view_count == 2 and links.state(link) == 'used'
        assert open_as(visitor, link).status_code == 404
        assert visitor.get(url('page', link)).status_code == 404
        notice = Notification.objects.get()
        assert notice.title == 'Your encrypted note "Office Wi-Fi" was opened'
        assert 'the link for Dana' in notice.body
        assert notice.url == reverse('notes:note', args=[note.pk])
        assert Note.objects.filter(pk=note.pk).exists()

    def test_the_last_opening_can_delete_the_note(self, visitor, note, funded_user):
        other = share(note, max_views=None)
        link = share(note, deletes_note=True)
        answer = open_as(visitor, link).json()
        assert answer['note_deleted'] and answer['encrypted'] == note.encrypted_content
        assert not Note.objects.filter(user=funded_user).exists()
        assert not ShareLink.objects.exists() and not NoteVersion.objects.exists()
        assert visitor.get(url('page', other)).status_code == 404
        notice = Notification.objects.get()
        assert notice.title.endswith('was opened and deleted')
        assert notice.url == reverse('notes:list')

    def test_no_limit(self, visitor, note):
        link = share(note, max_views=None)
        assert 'id="how-often"' not in visitor.get(url('page', link)).content.decode()
        assert [open_as(visitor, link).json()['views_left'] for _ in range(3)] == [None] * 3
        assert not is_erased(link)

    def test_of_two_last_openings_one_succeeds(self, note):
        link = share(note)
        same = ShareLink.objects.select_related('note', 'note__user').get(pk=link.pk)
        encrypted_links.open_link(link)
        with pytest.raises(LinkUnavailableError):  # it had passed the token check already
            encrypted_links.open_link(same)

    def test_the_owner_is_told_that_it_counts(self, web, visitor, note):
        link = share(note)
        assert 'id="is-owner"' in web.get(url('page', link)).content.decode()
        assert 'id="is-owner"' not in visitor.get(url('page', link)).content.decode()

    def test_every_other_route_is_the_neutral_page(self, visitor, note):
        link = share(note)
        for pattern in public_urls.urlpatterns:
            if pattern.name in ('page', 'open', 'report'):
                continue
            args = [link.code] + (['x'] if pattern.name == 'image' else [])
            address = reverse(f'n:{pattern.name}', args=args)
            for call in (visitor.get, visitor.post):
                response = call(address)
                assert response.status_code in (404, 405), pattern.name
                assert b'Office' not in response.content
        link.refresh_from_db()
        assert link.view_count == 0

    @pytest.mark.parametrize('change', ['revoked', 'expired', 'trashed', 'locked', 'taken down'])
    def test_a_link_that_stopped_working(self, visitor, note, change):
        link, now = share(note), timezone.now()
        if change == 'revoked':
            links.revoke_link(link)
        elif change == 'expired':
            ShareLink.objects.filter(pk=link.pk).update(expires_at=now)
        else:
            column = {'trashed': 'deleted_at', 'locked': 'locked_at'}.get(change, 'taken_down_at')
            Note.objects.filter(pk=note.pk).update(**{column: now})
        page = visitor.get(url('page', link))
        unknown = visitor.get(reverse('n:page', args=['nothing']))
        assert page.status_code == 404 and page.content == unknown.content
        assert open_as(visitor, link).json() == {'error': 'This link no longer works.'}

    def test_wrong_passwords_are_limited(self, visitor, note, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_PASSWORD_LINK': (2, 600)}
        link = share(note)
        codes = [open_as(visitor, link, OTHER_TOKEN).status_code for _ in range(3)]
        assert codes == [422, 422, 429]
        response = open_as(visitor, link)  # even the right one has to wait
        assert response.status_code == 429 and response['Retry-After']
        link.refresh_from_db()
        assert link.view_count == 0

    def test_a_request_from_another_site_is_refused(self, note):
        link = share(note)
        assert open_as(Client(enforce_csrf_checks=True), link).status_code == 403


class TestDeadLinks:
    def test_revoking_erases_the_key(self, web, note):
        link = share(note)
        response = web.post(reverse('notes:share-revoke', args=[note.pk, link.pk]), follow=True)
        assert is_erased(link) and link.is_revoked
        assert 'Link revoked.' in response.content.decode()

    def test_the_daily_job_erases_expired_ones_only(self, note):
        dead, alive = share(note), share(note)
        ShareLink.objects.filter(pk=dead.pk).update(expires_at=timezone.now())
        jobs.erase_link_keys()
        assert is_erased(dead) and not is_erased(alive)

    def test_changing_the_owners_password_leaves_links_alone(self, visitor, note):
        link = share(note)
        encryption.change_password(note, fake_key())
        assert open_as(visitor, link).status_code == 200

    def test_a_link_opens_what_the_note_says_now(self, visitor, note, web):
        link = share(note)
        text = fake_text()
        web.post(
            reverse('notes:encrypted-save', args=[note.pk]),
            json.dumps({'title': 'Renamed', 'encrypted': text, 'base_version': 1}),
            content_type='application/json',
        )
        answer = open_as(visitor, link).json()
        assert (answer['title'], answer['encrypted']) == ('Renamed', text)


class TestReports:
    def report(self, client, link, **changes):
        return client.post(url('report', link), {'reason': 'spam', **changes})

    def test_reporting_shows_nothing_of_the_note(self, visitor, note):
        link = share(note)
        refused = self.report(visitor, link, reason='')
        assert refused.status_code == 422 and b'Report this note' in refused.content
        response = self.report(visitor, link)
        assert response.status_code == 200 and b'report has been submitted' in response.content
        for answer in (refused, response):
            assert answer['Content-Security-Policy'] == CONTENT_SECURITY_POLICY
            assert b'Office' not in answer.content
        assert NoteReport.objects.get().link == link

    def test_it_stays_possible_for_a_day_after_the_last_opening(self, visitor, note):
        link = share(note)
        open_as(visitor, link)
        assert self.report(visitor, link).status_code == 200
        NoteReport.objects.all().delete()
        ShareLink.objects.filter(pk=link.pk).update(
            last_viewed_at=timezone.now() - timedelta(days=1, minutes=1)
        )
        assert self.report(visitor, link).status_code == 404
        assert not NoteReport.objects.exists()

    def test_not_through_a_revoked_link(self, visitor, note):
        link = share(note)
        open_as(visitor, link)
        links.revoke_link(link)
        assert self.report(visitor, link).status_code == 404


class TestOtherClients:
    def test_the_api_lists_and_revokes_but_does_not_change(self, client, auth, note):  # noqa: F811
        link = share(note)
        path = f'/notes/{note.pk}/links'
        (item,) = get(client, path, auth).json()
        assert item['password_protected'] and item['active']
        assert not {'wrapped_key', 'access_hash'} & set(item)
        assert (item['max_views'], item['view_count'], item['deletes_note']) == (1, 0, False)
        assert item['last_viewed_at'] is None
        for change in ({'mode': 'edit'}, {'password': 'x'}, {'label': 'New'}):
            assert patch(client, f'{path}/{link.pk}', auth, change).status_code == 409
        assert delete(client, f'{path}/{link.pk}', auth).status_code == 204
        assert is_erased(link)

    def test_the_admin_shows_no_secret(self, admin_client, note):
        link = share(note)
        page = reverse('custom_admin:notes_sharelink_change', args=[link.pk])
        html = admin_client.get(page).content.decode()
        assert link.wrapped_key is not None
        for secret in (link.code, link.access_hash, link.wrapped_key['ct']):
            assert secret not in html
        listing = reverse('custom_admin:notes_sharelink_changelist')
        assert b'note unavailable' not in admin_client.get(listing).content
        assert admin_client.get(f'{listing}?access_hash__startswith=a').status_code == 400
