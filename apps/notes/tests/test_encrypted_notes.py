"""Encrypted notes for their owner (issue #468): the shape of what is accepted, the services, the pages
and their JSON answers, and that no readable text is left or let in anywhere. What the browser does
is `test_note_crypto.py` and `tests_e2e/test_encrypted_notes.py`."""

import copy
import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from django.apps import apps as django_apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.billing.services import get_balance
from apps.core.models import AccountExport
from apps.core.secure_page import CONTENT_SECURITY_POLICY

from ..models import Note, NoteImage, NoteVersion
from ..services import (
    Editor,
    NoteConflictError,
    NoteEncryptedError,
    archive,
    create_note,
    duplicate,
    encryption,
    envelopes,
    images,
    links,
    restore_version,
    save_note,
    search_notes,
    set_tags,
    toggle_checklist,
    trash,
)
from .api_support import auth, get, other_auth, patch, post  # noqa: F401
from .encryption_support import fake_key, fake_text, make_encrypted
from .factories import make_link, make_note, make_tag

SECRET = 'Harbor-Office example-only-4821'
TEMPLATES = Path(__file__).parents[1] / 'templates' / 'notes'


def make_image(note: Note, *, uploaded: bool = True) -> NoteImage:
    return NoteImage.objects.create(
        note=note, user_id=note.user_id, filename='a.png', size_bytes=5, uploaded=uploaded
    )


def everything_stored() -> str:
    """Every column of every row of the site's own models, as one text."""
    return '\n'.join(
        repr(row)
        for model in django_apps.get_models()
        if model.__module__.startswith(('apps.', 'django_tasks', 'django.contrib.sessions'))
        for row in model._base_manager.values_list()
    )


def stored(note: Note) -> tuple[dict, dict]:
    """The encrypted text and the wrapped key of an encrypted note."""
    assert note.encrypted_content is not None and note.wrapped_key is not None
    return note.encrypted_content, note.wrapped_key


def send(client: Client, name: str, note: Note | None = None, **data):
    url = reverse(f'notes:{name}', args=[note.pk] if note else [])
    return client.post(url, data=json.dumps(data), content_type='application/json')


class TestEnvelopes:
    def test_only_the_known_parts_are_kept(self):
        text, key = fake_text(), fake_key()
        assert envelopes.clean_text(text) == text and envelopes.clean_key(key) == key

    @pytest.mark.parametrize(
        'change',
        [
            {'v': 2},
            {'v': True},
            {'v': '1'},
            {'alg': 'none'},
            {'iv': 'AAAA'},
            {'iv': None},
            {'ct': 'not base64!'},
            {'ct': ''},
            {'ct': 'AAAA'},
            {'ct': 5},
            {'text': SECRET},
        ],
    )
    def test_a_text_of_another_shape_is_refused(self, change):
        with pytest.raises(ValidationError):
            envelopes.clean_text({**fake_text(), **change})

    @pytest.mark.parametrize('value', [None, 'text', [], {}, 5])
    def test_something_else_is_refused(self, value):
        with pytest.raises(ValidationError):
            envelopes.clean_text(value)
        with pytest.raises(ValidationError):
            envelopes.clean_key(value)

    def test_the_length_has_to_be_a_padded_one_and_within_the_limit(self):
        for size in (0, 100, 257):
            with pytest.raises(ValidationError):
                envelopes.clean_text(fake_text(size))
        largest = envelopes.TEXT_BYTES_MAX - envelopes.TAG_BYTES
        assert largest >= 150_000 + 1  # 50,000 characters of three bytes, and the padding's own
        envelopes.clean_text(fake_text(largest))
        with pytest.raises(ValidationError) as refused:
            envelopes.clean_text(fake_text(largest + 256))
        assert refused.value.message_dict == {'content': [envelopes.TOO_LONG_MESSAGE]}

    @pytest.mark.parametrize(
        'kdf',
        [
            {'iterations': 599_999},
            {'iterations': 10_000_001},
            {'iterations': 600_000.0},
            {'iterations': True},
            {'salt': 'AAAA'},
            {'kdf': 'MD5'},
            {'password': 'x'},
        ],
    )
    def test_a_key_with_weaker_or_unknown_parameters_is_refused(self, kdf):
        with pytest.raises(ValidationError):
            envelopes.clean_key(fake_key(**kdf))

    def test_a_key_of_another_length_is_refused(self):
        with pytest.raises(ValidationError):
            envelopes.clean_key({**fake_key(), 'ct': fake_text()['ct']})


class TestServices:
    def test_a_new_encrypted_note_holds_no_readable_text(self, funded_user):
        note = make_encrypted(funded_user)
        note.refresh_from_db()
        assert note.is_encrypted and note.content == note.content_text == ''
        assert note.wrapped_key is not None and note.encrypted_content is not None
        version = note.versions.get()
        assert (version.content, version.encrypted_content) == ('', note.encrypted_content)

    def test_it_is_billed_like_any_note(self, funded_user, config):
        config.free_notes = 0
        config.save()
        before = get_balance(funded_user)
        note = make_encrypted(funded_user, expected_cost=3)
        assert not note.is_free and get_balance(funded_user) == before - 3

    def test_the_database_refuses_readable_text_in_an_encrypted_note(self, funded_user):
        note = make_encrypted(funded_user)
        for change in (
            {'content': SECRET},
            {'content_text': SECRET},
            {'wrapped_key': None},
            {'encrypted_content': None},
            {'is_encrypted': False},
        ):
            with pytest.raises(IntegrityError), transaction.atomic():
                Note.objects.filter(pk=note.pk).update(**change)
        with pytest.raises(IntegrityError), transaction.atomic():
            NoteVersion.objects.filter(note=note).update(content=SECRET)
        normal = make_note(funded_user, content='hello')
        with pytest.raises(IntegrityError), transaction.atomic():
            Note.objects.filter(pk=normal.pk).update(wrapped_key=fake_key())

    def test_saving_replaces_the_text_and_keeps_the_earlier_one_encrypted(self, funded_user):
        note = make_encrypted(funded_user)
        first, second = note.encrypted_content, fake_text()
        editor = Editor.for_user(note, funded_user)
        saved = save_note(
            note, editor=editor, title='New', encrypted=second, base_version=1, coalesce=False
        )
        assert (saved.title, saved.version, saved.encrypted_content) == ('New', 2, second)
        assert saved.wrapped_key == note.wrapped_key
        kept = [version.encrypted_content for version in note.versions.order_by('number')]
        assert kept == [first, second]
        # A save within ten minutes overwrites one's own last version, as for any note.
        third = fake_text()
        save_note(saved, editor=editor, encrypted=third, base_version=2)
        kept = [version.encrypted_content for version in note.versions.order_by('number')]
        assert kept == [first, third]

    def test_a_stale_save_is_a_conflict_that_carries_what_is_stored(self, funded_user):
        note = make_encrypted(funded_user)
        editor = Editor.for_user(note, funded_user)
        newer = fake_text()
        save_note(note, editor=editor, encrypted=newer, base_version=1)
        with pytest.raises(NoteConflictError) as conflict:
            save_note(note, editor=editor, encrypted=fake_text(), base_version=1)
        assert conflict.value.current_encrypted == newer
        note.refresh_from_db()
        assert note.encrypted_content == newer

    def test_restoring_a_version_needs_no_password(self, funded_user):
        note = make_encrypted(funded_user)
        first = note.versions.get()
        editor = Editor.for_user(note, funded_user)
        save_note(note, editor=editor, encrypted=fake_text(), base_version=1, coalesce=False)
        restored = restore_version(note, first)
        assert restored.encrypted_content == first.encrypted_content and restored.version == 3

    def test_what_an_encrypted_note_cannot_do(self, funded_user):
        note = make_encrypted(funded_user)
        editor = Editor.for_user(note, funded_user)
        stale = copy.copy(note)
        stale.is_encrypted = False  # loaded before it was encrypted
        for attempt in (
            lambda: save_note(note, editor=editor, content=SECRET, base_version=1),
            lambda: save_note(stale, editor=editor, content='', base_version=1),
            lambda: duplicate(note, funded_user),
            lambda: duplicate(stale, funded_user),
            lambda: links.create_link(stale, mode='read'),
            lambda: images.start_upload(note, filename='a.png', size=5, checksum_sha256='x'),
            lambda: encryption.encrypt_note(
                stale, envelopes.Encryption(fake_text(), fake_key()), base_version=1
            ),
        ):
            with pytest.raises(NoteEncryptedError):
                attempt()
        with pytest.raises(ValidationError):
            toggle_checklist(note, 0, True, editor=editor)
        assert Note.objects.filter(user=funded_user).count() == 1

    def test_a_normal_note_takes_no_encrypted_text(self, funded_user):
        note = create_note(funded_user, title='Normal', content='hello')
        with pytest.raises(ValidationError):
            save_note(
                note,
                editor=Editor.for_user(note, funded_user),
                encrypted=fake_text(),
                base_version=1,
            )
        with pytest.raises(ValidationError):
            encryption.change_password(note, fake_key())

    def test_titles_tags_archive_trash_and_search_still_work(self, funded_user):
        note = make_encrypted(funded_user, 'Alarm code')
        tag = make_tag(funded_user)
        set_tags(note, [tag.pk])
        archive(note)
        page = search_notes(funded_user, q='alarm', scope='all')
        assert [found.pk for found in page.object_list] == [note.pk]
        assert trash(note).is_trashed

    def test_changing_the_password_changes_only_the_wrapped_key(self, funded_user):
        note = make_encrypted(funded_user)
        new = fake_key()
        changed = encryption.change_password(note, new)
        changed.refresh_from_db()
        assert changed.wrapped_key == new
        assert (changed.encrypted_content, changed.version, changed.updated_at) == (
            note.encrypted_content,
            note.version,
            note.updated_at,
        )
        trash(note)
        note.refresh_from_db()
        with pytest.raises(ValidationError):
            encryption.change_password(note, fake_key())


class TestEncryptingANote:
    def encrypt(self, note, version=None):
        return encryption.encrypt_note(
            note,
            envelopes.Encryption(fake_text(), fake_key()),
            base_version=note.version if version is None else version,
        )

    def test_nothing_readable_is_left_in_the_database(self, funded_user):
        note = create_note(funded_user, title='Onboarding', content=f'# Old {SECRET}')
        editor = Editor.for_user(note, funded_user)
        note = save_note(
            note, editor=editor, content=f'# New {SECRET}', base_version=1, coalesce=False
        )
        link = make_link(note)
        assert SECRET in everything_stored() and SECRET.lower().split()[1] in everything_stored()
        assert encryption.consequences(note) == encryption.Consequences(1, 1, 0, 0)

        encrypted = self.encrypt(note)

        stored = everything_stored().lower()
        assert not re.search(r'harbor|4821', stored)
        assert encrypted.is_encrypted and encrypted.version == 3
        assert encrypted.versions.count() == 1
        link.refresh_from_db()
        assert link.is_revoked and links.get_available(link.code) is None

    def test_an_edit_made_meanwhile_is_not_lost(self, funded_user):
        note = create_note(funded_user, title='Plan', content='one')
        save_note(note, editor=Editor.for_user(note, funded_user), content='two', base_version=1)
        with pytest.raises(NoteConflictError):
            self.encrypt(note, version=1)
        note.refresh_from_db()
        assert (note.content, note.is_encrypted, note.versions.count()) == ('two', False, 1)

    def test_a_note_with_images_is_refused(self, funded_user):
        note = make_note(funded_user, content='x')
        make_image(note, uploaded=False)  # still on its way
        with pytest.raises(ValidationError, match='Remove its 1 image first'):
            self.encrypt(note)

    @pytest.mark.parametrize('column', ['deleted_at', 'locked_at', 'taken_down_at'])
    def test_a_read_only_note_is_refused(self, funded_user, column):
        note = make_note(funded_user, content='x', **{column: timezone.now()})
        with pytest.raises(ValidationError):
            self.encrypt(note)

    def test_a_link_made_for_a_readable_note_never_serves_an_encrypted_one(self, funded_user):
        note = make_encrypted(funded_user)
        assert links.get_available(make_link(note).code) is None


class TestPages:
    def test_every_page_has_the_policy_and_no_field_that_could_be_sent(self, web, funded_user):
        note = make_encrypted(funded_user)
        normal = create_note(funded_user, title='Normal', content=SECRET)
        make_tag(funded_user)
        version = note.versions.get()
        for url in (
            reverse('notes:new-encrypted'),
            reverse('notes:note', args=[note.pk]),
            reverse('notes:history-version', args=[note.pk, version.pk]),
            reverse('notes:encrypt', args=[normal.pk]),
        ):
            response = web.get(url)
            html = response.content.decode()
            assert response.status_code == 200, url
            assert response['Content-Security-Policy'] == CONTENT_SECURITY_POLICY, url
            assert response['Cache-Control'] == 'no-store, private'
            assert 'https://' not in re.sub(r'<svg.*?</svg>', '', html), url
            fields = re.findall(r'<(?:input|textarea)[^>]*>', html)
            private = [field for field in fields if re.search(r'type="password"|<textarea', field)]
            assert private, url
            assert not [field for field in private if ' name=' in field], url
            assert all('spellcheck="false"' in field for field in private), url
            assert not re.search(r'\s(?:style|on\w+|x-\w+)=', html), url

    def test_the_note_page_hands_over_only_what_is_stored(self, web, funded_user):
        note = make_encrypted(funded_user)
        html = web.get(reverse('notes:note', args=[note.pk])).content.decode()
        text, key = stored(note)
        assert text['ct'] in html and key['ct'] in html
        for absent in ('Duplicate', 'Download', 'notes:edit'):
            assert absent not in html

    def test_a_normal_note_offers_to_be_encrypted_unless_read_only(self, web, funded_user):
        note = create_note(funded_user, title='Normal', content='x')
        url = reverse('notes:encrypt', args=[note.pk])
        assert url in web.get(reverse('notes:note', args=[note.pk])).content.decode()
        trash(note)
        assert url not in web.get(reverse('notes:note', args=[note.pk])).content.decode()
        assert web.get(url).status_code == 302

    def test_the_page_that_encrypts_says_what_goes(self, web, funded_user):
        note = create_note(funded_user, title='Plan', content='one')
        editor = Editor.for_user(note, funded_user)
        save_note(note, editor=editor, content='two', base_version=1, coalesce=False)
        make_link(note)
        html = web.get(reverse('notes:encrypt', args=[note.pk])).content.decode()
        assert '1 earlier version is deleted' in html and '1 share link stops working' in html
        assert 'old-exports' not in html
        make_image(note)
        html = web.get(reverse('notes:encrypt', args=[note.pk])).content.decode()
        assert 'Remove its 1 image first' in html and 'Encrypt note</button>' not in html

    def test_it_says_which_data_exports_still_hold_the_text(self, web, funded_user, other_user):
        note = create_note(funded_user, title='Plan', content='one')
        before, now = note.created_at - timedelta(minutes=1), timezone.now()
        for user, status, ready_at in (
            (funded_user, 'ready', before),  # finished before the note existed
            (funded_user, 'expired', now),
            (other_user, 'ready', now),
        ):
            AccountExport.objects.create(user=user, status=status, ready_at=ready_at)
        assert encryption.consequences(note).exports == 0
        AccountExport.objects.create(user=funded_user, status='ready', ready_at=now)
        html = web.get(reverse('notes:encrypt', args=[note.pk])).content.decode()
        assert '1 data export you asked for earlier still holds the readable text' in html
        assert f'href="{reverse("core:account-exports")}"' in html
        AccountExport.objects.create(user=funded_user, status='building')
        assert encryption.consequences(note).exports == 2

    @pytest.mark.parametrize('name', ['list', 'search', 'history'])
    def test_no_list_loads_what_is_encrypted(self, web, funded_user, name):
        note = make_encrypted(funded_user)
        address = reverse(f'notes:{name}', args=[note.pk] if name == 'history' else [])
        with CaptureQueriesContext(connection) as queries:
            assert web.get(address, {'q': 'office'}).status_code == 200
        columns = [q['sql'].split(' FROM ')[0] for q in queries]
        table = 'notes_noteversion' if name == 'history' else 'notes_note'
        assert any(f'"{table}"."title"' in sql for sql in columns)
        assert not [sql for sql in columns if f'"{table}"."encrypted_content"' in sql]

    def test_the_list_marks_it_and_hides_what_it_cannot_do(self, web, funded_user):
        note = make_encrypted(funded_user)
        html = web.get(reverse('notes:list')).content.decode()
        assert 'Encrypted' in html and 'Open it with its password to read it.' in html
        for name in ('edit', 'duplicate'):
            assert reverse(f'notes:{name}', args=[note.pk]) not in html

    def test_the_other_pages_lead_back_to_it(self, web, funded_user):
        note = make_encrypted(funded_user)
        page = reverse('notes:note', args=[note.pk])
        for name in ('edit', 'download', 'encrypt'):
            assert web.get(reverse(f'notes:{name}', args=[note.pk])).url == page
        web.post(reverse('notes:edit', args=[note.pk]), {'title': 'x', 'content': SECRET})
        note.refresh_from_db()
        assert note.content == '' and note.title == 'Office Wi-Fi'

    def test_another_users_note_is_not_found(self, web, other_user):
        note = make_encrypted(other_user)
        for name in ('note', 'encrypt'):
            assert web.get(reverse(f'notes:{name}', args=[note.pk])).status_code == 404
        for name in ('encrypted-save', 'encrypted-password', 'encrypt'):
            assert send(web, name, note, key=fake_key()).status_code == 404

    def test_a_visitor_is_sent_to_sign_in(self, db):
        assert '/account/login/' in Client().get(reverse('notes:new-encrypted')).url


class TestAnswers:
    def test_creating(self, web, funded_user):
        tag = make_tag(funded_user)
        text, key = fake_text(), fake_key()
        response = send(
            web, 'new-encrypted', title='Wi-Fi', tags=[str(tag.pk)], encrypted=text, key=key
        )
        note = Note.objects.get(user=funded_user)
        assert response.json() == {'url': reverse('notes:note', args=[note.pk])}
        assert (note.encrypted_content, note.wrapped_key) == (text, key)
        assert [found.pk for found in note.tags.all()] == [tag.pk]

    def test_creating_asks_before_it_costs(self, web, funded_user, config):
        config.free_notes = 0
        config.save()
        data: dict[str, Any] = {'title': 'Wi-Fi', 'encrypted': fake_text(), 'key': fake_key()}
        asked = send(web, 'new-encrypted', **data)
        assert asked.status_code == 422 and asked.json()['cost']['credits'] == 3
        assert send(web, 'new-encrypted', **data, confirm_cost=2).status_code == 422
        assert not Note.objects.exists()
        assert send(web, 'new-encrypted', **data, confirm_cost=3).status_code == 200

    @pytest.mark.parametrize(
        ('change', 'field'),
        [
            ({'title': ' '}, 'title'),
            ({'title': 'x' * 201}, 'title'),
            ({'tags': ['nope']}, 'tags'),
            ({'encrypted': SECRET}, 'content'),
            ({'key': None}, 'content'),
        ],
    )
    def test_a_refusal_names_the_field_and_repeats_nothing(self, web, change, field):
        data: dict[str, Any] = {
            'title': 'Wi-Fi',
            'encrypted': fake_text(),
            'key': fake_key(),
            **change,
        }
        response = send(web, 'new-encrypted', **data)
        assert response.status_code == 422 and list(response.json()['fields']) == [field]
        assert SECRET not in response.content.decode()
        assert not Note.objects.exists()

    @pytest.mark.parametrize(
        'body',
        [b'', b'[]', b'nonsense', b'{"title": 5}', b'\xff']
        + [b'{"title": "a\\u0000b"}', b'{"title": "a\\ud800b"}', b'[' * 200_000],
    )
    def test_a_body_that_cannot_be_read(self, web, body):
        response = web.post(reverse('notes:new-encrypted'), body, content_type='application/json')
        assert response.status_code == 422 and 'could not be read' in response.json()['errors'][0]

    def test_saving_only_the_title_and_a_conflict(self, web, funded_user):
        note = make_encrypted(funded_user)
        saved = send(web, 'encrypted-save', note, title='Renamed', base_version=1)
        assert saved.json() == {'version': 2, 'title': 'Renamed'}
        stale = send(
            web, 'encrypted-save', note, title='Mine', base_version=1, encrypted=fake_text()
        )
        assert stale.status_code == 409
        assert stale.json()['conflict'] == {
            'version': 2,
            'title': 'Renamed',
            'encrypted': note.encrypted_content,
        }
        assert send(web, 'encrypted-save', note, title='x').status_code == 422

    def test_changing_the_password(self, web, funded_user):
        note = make_encrypted(funded_user)
        key = fake_key()
        assert send(web, 'encrypted-password', note, key=key).status_code == 200
        note.refresh_from_db()
        assert note.wrapped_key == key
        assert send(web, 'encrypted-password', note, key='password').status_code == 422

    def test_encrypting_a_note(self, web, funded_user):
        note = create_note(funded_user, title='Plan', content=SECRET)
        data: dict[str, Any] = {'encrypted': fake_text(), 'key': fake_key()}
        assert send(web, 'encrypt', note, **data, base_version=9).status_code == 422
        assert send(web, 'encrypt', note, **data).status_code == 422
        assert send(web, 'encrypt', note, **data, base_version=1).status_code == 200
        note.refresh_from_db()
        assert note.is_encrypted and SECRET not in everything_stored()

    def test_a_refusal_spends_no_budget_and_the_limit_is_kept(self, web, funded_user, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'NOTES_EDIT_USER': (1, 3600)}
        note = make_encrypted(funded_user)
        for _ in range(3):
            assert send(web, 'encrypted-password', note, key='x').status_code == 422
        assert send(web, 'encrypted-password', note, key=fake_key()).status_code == 200
        limited = send(web, 'encrypted-save', note, title='x', base_version=1)
        assert limited.status_code == 429 and 'error' in limited.json()

    def test_a_request_from_another_site_is_refused(self, funded_user):
        client = Client(enforce_csrf_checks=True)
        client.force_login(funded_user)
        note = make_encrypted(funded_user)
        assert send(client, 'encrypted-password', note, key=fake_key()).status_code == 403


@pytest.mark.usefixtures('auth')
class TestOtherClients:
    def test_the_api_returns_it_encrypted_and_takes_no_text(self, client, auth, funded_user):  # noqa: F811
        note = make_encrypted(funded_user)
        body = get(client, f'/notes/{note.pk}', auth).json()
        assert body['encrypted'] and body['content'] == body['content_html'] == ''
        text, key = stored(note)
        assert (body['encrypted_content'], body['wrapped_key']) == (text, key)
        (item,) = get(client, '/notes', auth).json()['results']
        assert item['encrypted'] and item['excerpt'] == ''
        assert not {'encrypted_content', 'wrapped_key'} & set(item)
        (version,) = get(client, f'/notes/{note.pk}/versions', auth).json()
        assert 'encrypted_content' not in version
        version = get(client, f'/notes/{note.pk}/versions/{version["id"]}', auth).json()
        assert version['content'] == '' and version['encrypted_content'] == text
        path = f'/notes/{note.pk}'
        assert patch(client, path, auth, {'content': 'x', 'base_version': 1}).status_code == 409
        assert patch(client, path, auth, {'title': 'New', 'base_version': 1}).status_code == 200
        assert post(client, f'{path}/duplicate', auth).status_code == 409
        assert post(client, f'{path}/links', auth, {'mode': 'read'}).status_code == 409
        note.refresh_from_db()
        assert note.title == 'New' and note.content == ''

    def test_the_api_of_a_normal_note_and_of_someone_else(  # noqa: F811
        self, client, auth, other_auth, funded_user
    ):
        normal = create_note(funded_user, title='Normal', content='x')
        body = get(client, f'/notes/{normal.pk}', auth).json()
        assert body['encrypted_content'] is None and body['wrapped_key'] is None
        note = make_encrypted(funded_user)
        assert get(client, f'/notes/{note.pk}', other_auth).status_code == 404

    def test_a_list_leaves_the_encrypted_text_in_the_database(  # noqa: F811
        self, client, auth, funded_user
    ):
        make_encrypted(funded_user)
        with CaptureQueriesContext(connection) as queries:
            assert get(client, '/notes', auth).json()['count'] == 1
        assert not [q for q in queries if 'encrypted_content' in q['sql']]

    def test_the_admin_shows_neither_the_text_nor_the_key(self, funded_user, admin_client):
        note = make_encrypted(funded_user)
        page = admin_client.get(f'/admin/notes/note/{note.pk}/change/').content.decode()
        text, key = stored(note)
        assert text['ct'][:40] not in page
        assert key['ct'] not in page and key['kdf']['salt'] not in page
        for lookup in ('wrapped_key__ct__startswith=A', 'encrypted_content__ct__startswith=A'):
            assert admin_client.get(f'/admin/notes/note/?{lookup}').status_code == 400


def test_every_partial_the_pages_use_has_its_styles():
    """Tailwind only makes the classes of the files `secure.css` lists."""
    css = (Path(__file__).parents[2] / 'core' / 'css' / 'secure.css').read_text()
    seen: set[str] = set()

    def visit(path: Path) -> None:
        for name in re.findall(r"{% include '(notes/partials/[^']+)'", path.read_text()):
            if name not in seen:
                seen.add(name)
                visit(TEMPLATES.parent / name)

    for path in (TEMPLATES / 'encrypted').glob('*.html'):
        visit(path)
    seen.discard('notes/partials/search_help.html')  # left out on these pages (`static_page`)
    assert len(seen) >= 5
    for name in seen:
        assert f'templates/{name}"' in css, name
