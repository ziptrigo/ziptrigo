"""Passwords on share links (issue #468): the service, every public route refusing until the password
was entered, the limits on guessing it, the owner's panel, the JWT API and the admin."""

import pytest
from django.contrib.auth.hashers import identify_hasher
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User

from .. import public_urls
from ..models import Note, NoteReport, NoteVersion, ShareLink
from ..services import (
    Editor,
    LinkPasswordChangedError,
    create_note,
    duplicate_shared,
    links,
    passwords,
    save_note,
)
from .api_support import auth as auth
from .api_support import bearer, get, limit_rule, patch, post
from .api_support import other_auth as other_auth
from .factories import make_link
from .images_support import add_image

pytestmark = pytest.mark.django_db

HTMX = {'HTTP_HX_REQUEST': 'true'}
SECRET = 'copper-lantern-river'
TITLE = 'Harbor plans'
CONTENT = 'the hidden cove\n\n- [ ] dig it up\n'


def public(name: str, code: str, *args) -> str:
    return reverse(f'n:{name}', args=[code, *args])


def text(response) -> str:
    return response.content.decode()


def reveals(response) -> bool:
    """Whether anything of the note is in the answer: its body, or a header (a file name)."""
    haystack = (text(response) + str(response.headers)).lower()
    return any(word in haystack for word in ('harbor', 'hidden cove', 'dig it up'))


@pytest.fixture
def note(funded_user):
    return create_note(funded_user, title=TITLE, content=CONTENT)


@pytest.fixture
def link(note):
    return links.create_link(note, mode='edit', password=SECRET)


@pytest.fixture
def visitor():
    return Client()


def enter(client, link, password=SECRET, **extra):
    return client.post(public('unlock', link.code), {'password': password}, **extra)


class TestService:
    def test_the_password_is_stored_hashed(self, link):
        assert SECRET not in link.password_hash
        identify_hasher(link.password_hash)  # raises for anything that is not a Django hash
        assert passwords.check_password(link, SECRET)
        assert not passwords.check_password(link, SECRET.upper())
        assert link.is_password_protected

    def test_a_link_without_one_never_matches(self, note):
        plain = links.create_link(note, mode='read')
        assert plain.password_hash == '' and not plain.is_password_protected
        assert not passwords.check_password(plain, '')

    @pytest.mark.parametrize(
        ('value', 'message'),
        [('', 'Enter a password.'), ('   ', 'Enter a password.'), ('x' * 129, 'Use at most 128')],
    )
    def test_a_bad_password_is_refused_on_the_password_field(self, note, link, value, message):
        for call in (
            lambda: links.check_create(note, mode='read', password=value),
            lambda: links.create_link(note, mode='read', password=value),
            lambda: links.check_update(link, password=value),
            lambda: links.update_link(link, password=value),
        ):
            with pytest.raises(ValidationError) as caught:
                call()
            assert message in caught.value.message_dict['password'][0]
        assert ShareLink.objects.count() == 1

    def test_update_leaves_replaces_and_removes_it(self, link):
        before = link.password_hash
        link = links.update_link(link, label='for Sam')
        assert link.password_hash == before
        link = links.update_link(link, password='another one')
        assert passwords.check_password(link, 'another one')
        assert not passwords.check_password(link, SECRET)
        link = links.update_link(link, password=None)
        assert ShareLink.objects.get(pk=link.pk).password_hash == ''

    def test_a_save_that_raced_a_new_password_writes_nothing(self, note, link):
        links.update_link(link, password='changed meanwhile')
        with pytest.raises(LinkPasswordChangedError):
            save_note(
                note,
                editor=Editor.for_user(note, None, link),
                content='x',
                base_version=note.version,
                link=link,
            )
        assert Note.objects.get(pk=note.pk).content == CONTENT

    def test_a_copy_that_raced_a_new_password_is_not_made(self, other_user, link):
        links.update_link(link, password='changed meanwhile')
        with pytest.raises(LinkPasswordChangedError):
            duplicate_shared(link, other_user)
        assert not Note.objects.filter(user=other_user).exists()

    def test_the_session_remembers_a_bounded_number_of_links(self, note):
        session: dict = {}
        made = [make_link(note, password_hash=f'hash-{n}') for n in range(103)]
        for item in made:
            passwords.unlock(session, item)
        assert len(session[passwords.SESSION_KEY]) == passwords.MAX_REMEMBERED
        assert not passwords.is_unlocked(session, made[0])
        assert passwords.is_unlocked(session, made[-1])

    @pytest.mark.parametrize('junk', [None, 'x', 3, ['a']])
    def test_a_damaged_session_value_is_locked(self, link, junk):
        assert not passwords.is_unlocked({passwords.SESSION_KEY: junk}, link)


class TestEveryRouteAsksFirst:
    def requests(self, visitor, link, image):
        """Each public route of a link, by name, as a call that would show or change the note."""
        edit = {'content': 'overwritten', 'base_version': '1'}
        return {
            'page': lambda **h: visitor.get(public('page', link.code), **h),
            'raw': lambda **h: visitor.get(public('raw', link.code), **h),
            'download': lambda **h: visitor.get(public('download', link.code), **h),
            'edit': lambda **h: visitor.post(public('edit', link.code), edit, **h),
            'preview': lambda **h: visitor.post(
                public('preview', link.code), {'content': 'x'}, **h
            ),
            'checklist': lambda **h: visitor.post(
                public('checklist', link.code), {'index': '0', 'checked': 'true'}, **h
            ),
            'duplicate': lambda **h: visitor.post(public('duplicate', link.code), **h),
            'report': lambda **h: visitor.post(public('report', link.code), {'reason': 'x'}, **h),
            'unlock': lambda **h: visitor.post(
                public('unlock', link.code), {'password': 'no'}, **h
            ),
            'open': lambda **h: visitor.post(
                public('open', link.code), '{"token": "x"}', content_type='application/json', **h
            ),
            'image': lambda **h: visitor.get(public('image', link.code, image.pk), **h),
        }

    @pytest.mark.parametrize('headers', [{}, HTMX], ids=['plain', 'htmx'])
    def test_no_route_reveals_or_changes_the_note(self, visitor, note, link, headers):
        requests = self.requests(visitor, link, add_image(note))
        # A route added later has to be added here, so it can't be forgotten.
        assert set(requests) == {pattern.name for pattern in public_urls.urlpatterns}
        for name, call in requests.items():
            response = call(**headers)
            assert not reveals(response), name
            assert response['Cache-Control'] == 'no-store, private', name
            assert response['X-Robots-Tag'] == 'noindex, nofollow', name
        note.refresh_from_db()
        assert (note.content, note.version) == (CONTENT, 1)
        assert NoteVersion.objects.filter(note=note).count() == 1

    def test_the_page_is_the_password_form(self, visitor, link):
        response = visitor.get(public('page', link.code))
        body = text(response)
        assert response.status_code == 200 and 'Password needed' in body
        assert f'action="{public("unlock", link.code)}"' in body
        assert 'csrftoken' in response.cookies

    def test_the_other_pages_go_to_it(self, visitor, link):
        for name in ('raw', 'download', 'edit', 'unlock'):
            response = visitor.get(public(name, link.code))
            assert (response.status_code, response['Location']) == (302, public('page', link.code))

    def test_the_image_is_the_neutral_page(self, visitor, note, link):
        response = visitor.get(public('image', link.code, add_image(note).pk))
        assert response.status_code == 404 and "isn't available" in text(response)

    def test_a_signed_in_visitor_and_the_owner_are_asked_too(self, web, link):
        assert 'Password needed' in text(web.get(public('page', link.code)))
        response = web.post(public('duplicate', link.code))
        assert response['Location'] == public('page', link.code)
        assert Note.objects.count() == 1

    def test_a_dead_link_never_asks(self, visitor, link):
        links.revoke_link(link)
        for response in (visitor.get(public('page', link.code)), enter(visitor, link)):
            assert response.status_code == 404 and 'Password' not in text(response)

    def test_a_link_without_a_password_is_as_before(self, visitor, note):
        plain = links.create_link(note, mode='read')
        assert TITLE in text(visitor.get(public('page', plain.code)))
        assert visitor.post(public('unlock', plain.code)).status_code == 302
        assert passwords.SESSION_KEY not in visitor.session


class TestEnteringIt:
    def test_the_right_one_opens_every_route(self, visitor, note, link):
        response = enter(visitor, link)
        assert (response.status_code, response['Location']) == (302, public('page', link.code))
        assert TITLE in text(visitor.get(public('page', link.code)))
        assert text(visitor.get(public('raw', link.code))) == CONTENT
        assert visitor.get(public('download', link.code)).status_code == 200
        assert visitor.get(public('edit', link.code)).status_code == 200
        image = add_image(note)
        assert visitor.get(public('image', link.code, image.pk)).status_code == 302
        saved = visitor.post(
            public('edit', link.code), {'content': 'new text', 'base_version': '1'}, **HTMX
        )
        assert saved['HX-Redirect'] == public('page', link.code)
        assert Note.objects.get(pk=note.pk).content == 'new text'

    @pytest.mark.parametrize('wrong', ['', 'nope', 'x' * 500])
    def test_a_wrong_one_says_so_and_opens_nothing(self, visitor, link, wrong):
        response = enter(visitor, link, wrong)
        assert response.status_code == 422
        assert 'Incorrect password.' in text(response) and 'aria-invalid="true"' in text(response)
        assert not reveals(visitor.get(public('page', link.code)))

    def test_it_opens_that_link_only_in_that_browser_only(self, visitor, note, link):
        other = links.create_link(note, mode='read', password=SECRET)
        enter(visitor, link)
        assert not reveals(visitor.get(public('page', other.code)))
        assert not reveals(Client().get(public('page', link.code)))

    def test_the_form_is_csrf_protected(self, link):
        assert enter(Client(enforce_csrf_checks=True), link).status_code == 403

    def test_a_new_password_locks_everyone_out_again(self, visitor, link):
        enter(visitor, link)
        links.update_link(link, password='a new one')
        assert not reveals(visitor.get(public('page', link.code)))
        assert enter(visitor, link).status_code == 422
        enter(visitor, link, 'a new one')
        assert reveals(visitor.get(public('page', link.code)))

    def test_the_same_password_set_again_locks_out_too(self, visitor, link):
        enter(visitor, link)
        links.update_link(link, password=SECRET)  # a new salt: another hash
        assert not reveals(visitor.get(public('page', link.code)))

    def test_removing_it_opens_the_link(self, visitor, link):
        links.update_link(link, password=None)
        assert reveals(visitor.get(public('page', link.code)))

    def test_a_save_after_the_password_changed_keeps_the_visitors_text(self, visitor, note, link):
        enter(visitor, link)
        links.update_link(link, password='a new one')
        response = visitor.post(
            public('edit', link.code), {'content': 'long text', 'base_version': '1'}, **HTMX
        )
        # Only the message slot is swapped, so the textarea keeps what was typed.
        assert response.status_code == 422 and response['HX-Retarget'] == '#editor-msg'
        assert 'needs its password again' in text(response)
        assert Note.objects.get(pk=note.pk).content == CONTENT


class TestGuessing:
    def test_every_attempt_counts_for_the_address(self, visitor, link, settings, ratelimit_clock):
        limit_rule(settings, 'NOTES_PASSWORD_IP', limit=2)
        enter(visitor, link, 'a')
        enter(visitor, link, 'b')
        response = enter(visitor, link)  # the right one, but too many attempts
        assert response.status_code == 429 and 'Too many attempts' in text(response)
        assert int(response['Retry-After']) > 0
        assert not reveals(visitor.get(public('page', link.code)))

    def test_wrong_ones_count_for_the_link_across_addresses(self, link, settings, ratelimit_clock):
        limit_rule(settings, 'NOTES_PASSWORD_LINK', limit=2)
        for n in (1, 2):
            enter(Client(REMOTE_ADDR=f'203.0.113.{n}'), link, 'nope')
        assert enter(Client(REMOTE_ADDR='203.0.113.3'), link).status_code == 429

    def test_right_ones_never_use_up_the_links_budget(self, link, settings, ratelimit_clock):
        limit_rule(settings, 'NOTES_PASSWORD_LINK', limit=1)
        for n in range(4):
            assert enter(Client(REMOTE_ADDR=f'203.0.113.{n}'), link).status_code == 302


class TestReporting:
    def test_it_needs_no_password_and_shows_nothing(self, visitor, link):
        assert 'Report this note' in text(visitor.get(public('page', link.code)))
        response = visitor.post(public('report', link.code), {'reason': 'spam', 'details': 'ads'})
        assert response.status_code == 200 and not reveals(response)
        assert 'Thank you' in text(response) and 'Password needed' in text(response)
        assert NoteReport.objects.get().link_id == link.pk

    def test_once_entered_the_plain_form_shows_the_note_again(self, visitor, link):
        enter(visitor, link)
        assert reveals(visitor.post(public('report', link.code), {'reason': 'spam'}))


class TestOwnersPanel:
    def url(self, name, *args):
        return reverse(f'notes:{name}', args=args)

    def test_creating_one(self, web, note):
        response = web.post(
            self.url('share-create', note.pk),
            {'password_choice': 'set', 'password': SECRET},
            **HTMX,
        )
        body = text(response)
        assert response.status_code == 200 and 'fa-key' in body and SECRET not in body
        assert passwords.check_password(ShareLink.objects.get(), SECRET)

    def test_a_password_without_the_choice_is_ignored(self, web, note):
        web.post(self.url('share-create', note.pk), {'password': SECRET}, **HTMX)
        assert ShareLink.objects.get().password_hash == ''

    def test_an_empty_one_is_refused_and_makes_no_link(self, web, note):
        response = web.post(
            self.url('share-create', note.pk), {'password_choice': 'set', 'password': ''}, **HTMX
        )
        assert response.status_code == 422 and 'Password: Enter a password.' in text(response)
        assert 'data-field-error="password"' in text(response)
        assert not ShareLink.objects.exists()

    def test_editing_keeps_replaces_and_removes(self, web, note, link):
        url = self.url('share-edit', note.pk, link.pk)
        web.post(url, {'label': 'x', 'password_choice': 'keep', 'password': 'ignored'}, **HTMX)
        assert ShareLink.objects.get().password_hash == link.password_hash
        web.post(url, {'password_choice': 'set', 'password': 'second'}, **HTMX)
        assert passwords.check_password(ShareLink.objects.get(), 'second')
        web.post(url, {'password_choice': 'remove'}, **HTMX)
        assert ShareLink.objects.get().password_hash == ''

    def test_the_panel_offers_what_the_link_needs(self, web, note, link):
        body = text(web.get(self.url('share', note.pk), **HTMX))
        assert 'id="new-password-needed"' in body
        assert f'id="{link.pk}-password-remove"' in body and link.password_hash not in body


class TestApi:
    def test_create_read_change_and_remove(self, client, auth, note):
        path = f'/notes/{note.pk}/links'
        created = post(client, path, auth, {'password': SECRET})
        assert created.status_code == 201 and created.json()['password_protected'] is True
        link = ShareLink.objects.get()
        assert passwords.check_password(link, SECRET)
        listed = get(client, path, auth)
        assert listed.json()[0]['password_protected'] is True
        assert SECRET not in text(listed) and link.password_hash not in text(listed)
        patch(client, f'{path}/{link.pk}', auth, {'label': 'x'})
        assert passwords.check_password(ShareLink.objects.get(), SECRET)
        patch(client, f'{path}/{link.pk}', auth, {'password': 'second'})
        assert passwords.check_password(ShareLink.objects.get(), 'second')
        cleared = patch(client, f'{path}/{link.pk}', auth, {'password': None})
        assert cleared.json()['password_protected'] is False

    def test_a_bad_one_is_a_400_that_spends_no_budget(self, client, auth, note, settings):
        limit_rule(settings, 'NOTES_EDIT_USER')
        path = f'/notes/{note.pk}/links'
        for value in ('', 'x' * 129):
            response = post(client, path, auth, {'password': value})
            assert response.status_code == 400 and response.json()['detail'].startswith('password:')
        assert post(client, path, auth, {'password': SECRET}).status_code == 201

    def test_the_shared_copy_needs_it(self, client, other_auth, other_user, link):
        path = f'/shared/{link.code}/duplicate'
        for payload in ({}, {'password': None}, {'password': ''}, {'password': 'nope'}):
            response = post(client, path, other_auth, payload)
            assert response.status_code == 403 and not reveals(response)
        bodyless = client.post(f'/api/notes{path}', '', content_type='text/plain', **other_auth)
        assert bodyless.status_code == 403
        assert not Note.objects.filter(user=other_user).exists()
        copied = post(client, path, other_auth, {'password': SECRET})
        assert copied.status_code == 201 and copied.json()['title'] == TITLE

    def test_without_a_password_no_body_is_needed(self, client, other_auth, note):
        plain = links.create_link(note, mode='read')
        path = f'/api/notes/shared/{plain.code}/duplicate'
        response = client.post(path, '', content_type='text/plain', **other_auth)
        assert response.status_code == 201

    def test_its_attempts_share_the_websites_budget(
        self, client, other_user, link, settings, ratelimit_clock
    ):
        limit_rule(settings, 'NOTES_PASSWORD_LINK', limit=1)
        enter(client, link, 'nope')
        response = post(
            client, f'/shared/{link.code}/duplicate', bearer(other_user), {'password': SECRET}
        )
        assert response.status_code == 429 and 'Retry-After' in response


class TestAdmin:
    @pytest.fixture
    def staff(self, db):
        client = Client()
        client.force_login(User.objects.create_superuser(email='root@example.com', password=None))
        return client

    def test_it_says_there_is_one_and_never_shows_the_hash(self, staff, link):
        for name, args in (('changelist', []), ('change', [link.pk])):
            page = staff.get(reverse(f'custom_admin:notes_sharelink_{name}', args=args))
            assert page.status_code == 200 and link.password_hash not in text(page)
            assert 'Password' in text(page)

    @pytest.mark.parametrize('model', ['sharelink', 'note', 'notereport'])
    def test_no_lookup_reaches_the_hash(self, staff, link, model):
        prefix = {'sharelink': '', 'note': 'links__', 'notereport': 'link__'}[model]
        page = staff.get(
            reverse(f'custom_admin:notes_{model}_changelist'),
            {f'{prefix}password_hash__startswith': 'pbkdf2'},
        )
        assert page.status_code == 400
