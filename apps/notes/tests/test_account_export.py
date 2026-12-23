"""Notes' part of "Download your data" (issue #416): the records, the Markdown files, the images
and what they cost, built through the real engine against the fake buckets."""

import json
import posixpath
import re
import subprocess
import sys
from datetime import timedelta
from urllib.parse import unquote

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing.models import CreditTransaction
from apps.billing.services import get_balance, spend_credits
from apps.core import account_export as registry
from apps.core.tests.account_export.app_support import (  # noqa: F401
    all_text,
    assert_matches_schemas,
    bucket,
    build_export,
    built,
    export_bucket,
    plan,
)
from apps.core.tests.account_export.support import start

from ..account_export.files import current_ref, original_ref
from ..account_export.markdown import link_images
from ..models import NoteImage, NoteReport, NotesAccount, NotesSettings, SavedFilter
from ..services import create_note, envelopes
from ..services.storage import image_key
from . import crypto_reference as reference
from .encryption_support import really_encrypt
from .factories import make_link, make_note, make_report, make_tag, make_user, make_version

pytestmark = [pytest.mark.django_db]


def make_image(user, note, fake_storage, data=b'IMAGE', filename='photo.png', **fields):
    fields.setdefault('content_type', 'image/png')
    image = NoteImage.objects.create(
        user=user, note=note, filename=filename, size_bytes=len(data), uploaded=True, **fields
    )
    fake_storage.seed(image_key(user.pk, image.pk), data)
    return image


@pytest.fixture
def stocked(funded_user, fake_storage):
    work = make_tag(funded_user, 'Work', color='#336699', description='Job stuff')
    note = make_note(
        funded_user,
        title='Weekly plan',
        content='# Plan\n\n- [ ] ship it',
        tags=[work],
        paid_through=timezone.now() + timedelta(days=100),
        is_free=False,
        charged_credits=3,
        version=4,
        takedown_internal_note='STAFF ONLY NOTE',
        position=2,
    )
    trashed = make_note(funded_user, title='Old plan', content='bye', deleted_at=timezone.now())
    taken_down = make_note(
        funded_user,
        title='Removed',
        taken_down_at=timezone.now(),
        takedown_reason='It broke the rules',
        takedown_internal_note='STAFF ONLY NOTE',
    )
    other_editor = make_user(name='Sam Editor')
    make_version(note, 1, title='Weekly plan', content='first draft', editor=funded_user)
    make_version(note, 2, content='second', editor_kind='user', editor=other_editor)
    link = make_link(
        note, mode='edit', label='for Sam', expires_at=timezone.now() + timedelta(days=3)
    )
    make_version(note, 3, content='anon edit', editor_kind='anonymous', link=link)
    revoked = make_link(note, revoked_at=timezone.now())
    make_report(note, link, details='REPORTER SECRET', reporter_email='reporter@example.com')
    SavedFilter.objects.create(user=funded_user, name='Work notes', params={'q': 'plan'})
    account = NotesAccount.objects.get(user=funded_user)
    account.shrink_new_images = False
    account.save()
    # Images: one on the note (shrunk, original kept), one on a trashed note, one in flight.
    shown = make_image(funded_user, note, fake_storage, data=b'SMALL-WEBP', filename='photo.webp')
    original_key = image_key(funded_user.pk, 'original-of-photo')
    fake_storage.seed(original_key, b'THE-BIG-ORIGINAL')
    NoteImage.objects.filter(pk=shown.pk).update(
        kept_file_key=original_key,
        kept_filename='photo.jpg',
        kept_content_type='image/jpeg',
        kept_size_bytes=len(b'THE-BIG-ORIGINAL'),
        kept_until=timezone.now() + timedelta(days=9),
        shrink={
            'state': 'shrunk',
            'from_bytes': 16,
            'to_bytes': 10,
            'at': '2026-12-01T10:00:00+00:00',
        },
        content_type='image/webp',
        width=10,
        height=20,
    )
    in_trash = make_image(funded_user, trashed, fake_storage, data=b'TRASH-IMG', filename='t.png')
    NoteImage.objects.create(
        user=funded_user, note=note, filename='half.png', size_bytes=3, uploaded=False
    )
    note.content += f'\n\n![photo](image:{shown.pk})\n![trashed](image:{in_trash.pk})'
    note.save()
    return {
        'note': note,
        'trashed': trashed,
        'taken_down': taken_down,
        'link': link,
        'revoked': revoked,
        'shown': shown,
        'in_trash': in_trash,
        'work': work,
    }


class TestRecords:
    def test_a_note_holds_what_the_site_shows(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes')
        rows = {row['title']: row for row in zipped.json('notes/notes.json')}
        assert set(rows) == {'Weekly plan', 'Old plan', 'Removed'}
        row = rows['Weekly plan']
        assert row['content'].startswith('# Plan\n\n- [ ] ship it')
        assert row['version'] == 4 and row['tags'] == ['Work'] and row['position'] == 2
        assert row['tag_ids'] == [str(stocked['work'].pk)] and row['charged_credits'] == 3
        assert row['is_free'] is False and row['paid_through'] and row['locked'] is False
        assert rows['Old plan']['deleted_at'] is not None and row['deleted_at'] is None
        removed = rows['Removed']
        assert removed['taken_down'] is True and removed['takedown_reason'] == 'It broke the rules'

    def test_versions_name_their_editors_like_the_site_does(self, funded_user, bucket, stocked):
        rows = built(funded_user, bucket, 'notes').json('notes/versions.json')
        by_number = {row['number']: row for row in rows}
        assert by_number[1]['editor_kind'] == 'owner' and by_number[1]['via_link'] is False
        assert (
            by_number[1]['editor_name'] == 'Test User' or by_number[1]['editor_name'] == 'Someone'
        )
        assert by_number[2]['editor_kind'] == 'user' and by_number[2]['editor_name'] == 'Sam Editor'
        assert (
            by_number[3]['editor_kind'] == 'anonymous' and by_number[3]['editor_name'] == 'Someone'
        )
        assert by_number[3]['via_link'] is True and by_number[3]['link_id'] == str(
            stocked['link'].pk
        )
        assert by_number[3]['content'] == 'anon edit'

    def test_links_have_their_code_in_full_and_revoked_ones_are_listed(
        self, funded_user, bucket, stocked
    ):
        rows = {
            row['id']: row for row in built(funded_user, bucket, 'notes').json('notes/links.json')
        }
        link = rows[str(stocked['link'].pk)]
        assert link['code'] == stocked['link'].code and link['url'].endswith(f'/n/{link["code"]}')
        assert link['mode'] == 'edit' and link['label'] == 'for Sam' and link['active'] is True
        assert link['password_protected'] is False and link['deletes_note'] is False
        revoked = rows[str(stocked['revoked'].pk)]
        assert revoked['revoked_at'] is not None and revoked['active'] is False

    def test_tags_filters_images_and_settings(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes')
        (tag,) = zipped.json('notes/tags.json')
        assert (tag['name'], tag['color'], tag['description']) == ('Work', '#336699', 'Job stuff')
        (saved,) = zipped.json('notes/saved_filters.json')
        assert saved['name'] == 'Work notes' and saved['params']['q'] == 'plan'
        images = {row['filename']: row for row in zipped.json('notes/images.json')}
        assert set(images) == {'photo.webp', 't.png'}  # not the upload in flight
        shown = images['photo.webp']
        assert shown['reference'] == f'![photo](image:{stocked["shown"].pk})'
        assert shown['shrink']['state'] == 'shrunk' and (shown['width'], shown['height']) == (
            10,
            20,
        )
        assert shown['original']['filename'] == 'photo.jpg' and shown['file'] is None
        assert zipped.json('notes/settings.json')['shrink_new_images'] is False

    def test_nothing_secret_or_staff_is_in_the_export(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes', json=True, xlsx=True)
        text = all_text(zipped, 'notes')
        for secret in (
            'STAFF ONLY NOTE',
            'internal_note',
            'REPORTER SECRET',
            'reporter@example.com',
            '203.0.113.9',
            'reporter_ip',
            'original-of-photo',
            'file_key',
            'users/',
            'content_text',
            'title_text',
        ):
            assert secret not in text, secret
        assert NoteReport.objects.count() == 1

    def test_other_users_notes_are_not_in_it(self, funded_user, bucket, stocked, other_user):
        theirs = make_note(other_user, title='THEIR NOTE', content='THEIR CONTENT')
        make_link(theirs)
        make_tag(other_user, 'THEIR TAG')
        assert 'THEIR' not in all_text(built(funded_user, bucket, 'notes'), 'notes')

    def test_exporting_makes_no_account(self, user, bucket):
        zipped = built(user, bucket, 'notes')
        assert zipped.json('notes/notes.json') == [] and zipped.json('notes/settings.json') is None
        assert not NotesAccount.objects.filter(user=user).exists()

    def test_every_file_matches_its_schema(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'notes') == 7
        assert 'notes/notes.xlsx' in zipped.names

    def test_the_number_of_queries_does_not_grow_with_the_data(
        self, funded_user, bucket, stocked, fake_storage
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'notes']
        context = registry.ExportContext(
            user=funded_user, export_id='x', as_of=timezone.now(), paths={}
        )

        def count() -> int:
            total = 0
            for record_type in exporter.record_types:
                with CaptureQueriesContext(connection) as captured:
                    list(record_type.records(context))
                total += len(captured)
            assert exporter.extra_files is not None
            with CaptureQueriesContext(connection) as captured:
                list(exporter.extra_files(context))
            return total + len(captured)

        few = count()
        tag = make_tag(funded_user, 'More', position=3)
        for number in range(20):
            note = make_note(funded_user, title=f'N{number}', tags=[tag])
            make_version(note, 1)
            make_link(note)
            make_image(funded_user, note, fake_storage, filename=f'i{number}.png')
        assert count() == few


class TestEncryptedNotes:
    def test_the_export_has_what_is_needed_to_open_one(self, funded_user, bucket):
        secret, password = 'Harbor-Office example-only-4821', 'a password of 12+'
        encrypted, key = really_encrypt(secret, password)
        create_note(
            funded_user, title='Wi-Fi', encryption=envelopes.clean_encryption(encrypted, key)
        )
        create_note(funded_user, title='Normal', content='hello')
        zipped = built(funded_user, bucket, 'notes')
        records = {note['title']: note for note in zipped.json('notes/notes.json')}
        exported = records['Wi-Fi']
        note_key = reference.unwrap(exported['wrapped_key'], password)
        assert reference.decrypt_text(note_key, exported['encrypted_content']) == secret
        assert exported['encrypted'] and exported['content'] == ''
        assert records['Normal']['encrypted'] is False
        assert 'This note is encrypted' in zipped.text('notes/markdown/Wi-Fi.md')
        assert not any(secret.encode() in data for data in zipped.names.values())
        assert assert_matches_schemas(zipped, 'notes') > 3

    def test_the_explained_program_really_opens_one(self, funded_user, bucket, tmp_path):
        """The program in ENCRYPTED_NOTES.txt, cut out of the export and run on its file, whatever
        formats were ticked."""
        secret, password = (
            'S\u00e3o Jo\u00e3o\nexample-only-4821 \U0001f511\n',
            'cora\u00e7\u00e3o caf\u00e9 12',
        )
        encrypted, key = really_encrypt(secret, password)
        create_note(
            funded_user, title='Wi-Fi', encryption=envelopes.clean_encryption(encrypted, key)
        )
        zipped = built(funded_user, bucket, 'notes', json=False, xlsx=True)
        text = zipped.text('notes/ENCRYPTED_NOTES.txt')
        program = text.split('----- decrypt.py -----\n')[1].split('----- end of')[0]
        (tmp_path / 'decrypt.py').write_text(program, encoding='utf-8')
        note = tmp_path / 'note.json'
        note.write_bytes(zipped.names['notes/markdown/Wi-Fi.encrypted.json'])
        assert json.loads(note.read_text(encoding='utf-8'))['title'] == 'Wi-Fi'

        def run(typed: str) -> subprocess.CompletedProcess:
            # `getpass` reads the terminal; here it is answered from the outside.
            asked = f'import getpass, runpy; getpass.getpass = lambda *a: {typed!r}; '
            return subprocess.run(
                [sys.executable, '-c', asked + "runpy.run_path('decrypt.py')", str(note)],
                cwd=tmp_path,
                capture_output=True,
                timeout=60,
            )

        # `-c` leaves argv as ['-c', path], which is what the program expects after its own name.
        assert run(password).stdout.decode() == secret
        wrong = run('something else')
        assert wrong.returncode != 0 and b'InvalidTag' in wrong.stderr and not wrong.stdout

    def test_someone_with_none_gets_no_explanation(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes')
        assert not [name for name in zipped.names if 'encrypted' in name.lower()]


class TestMarkdownFiles:
    def test_every_note_is_a_markdown_file_whatever_the_formats(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'notes', json=False, xlsx=True)
        names = sorted(n for n in zipped.names if n.endswith('.md'))
        assert names == [
            'notes/markdown/Removed.md',
            'notes/markdown/Weekly plan.md',
            'notes/markdown/_Trash/Old plan.md',
        ]
        assert zipped.text('notes/markdown/_Trash/Old plan.md') == 'bye'
        assert zipped.text('notes/markdown/Weekly plan.md').startswith('# Plan\n\n- [ ] ship it')

    def test_two_notes_with_one_title_get_two_files(self, funded_user, bucket, stocked):
        make_note(funded_user, title='Weekly plan', content='another')
        zipped = built(funded_user, bucket, 'notes')
        names = [n for n in zipped.names if n.startswith('notes/markdown/Weekly plan')]
        assert sorted(names) == [
            'notes/markdown/Weekly plan (1).md',
            'notes/markdown/Weekly plan.md',
        ]

    def test_images_that_are_in_the_export_are_linked_by_their_path(
        self, funded_user, bucket, stocked
    ):
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        text = zipped.text('notes/markdown/Weekly plan.md')
        shown = {r['filename']: r for r in zipped.json('notes/images.json')}['photo.webp']
        assert f'(../{shown["file"].replace(" ", "%20")})' in text
        # Both images were written (the trashed note's too), so neither is an `image:` reference.
        assert 'image:' not in text and '(../files/_Trash/Old%20plan/t.png)' in text
        # The note's own image, as a relative link that resolves inside the zip.
        assert zipped.names[f'notes/{shown["file"]}'] == b'SMALL-WEBP'

    def test_a_title_with_slashes_is_one_file_and_its_images_still_resolve(
        self, funded_user, bucket, fake_storage
    ):
        # `Q1/Q2 plan` must not become `markdown/Q1/Q2 plan.md`: the links count the depth.
        for title, trashed in (('Q1/Q2 \\ plan', None), ('A/B', timezone.now())):
            note = make_note(funded_user, title=title, deleted_at=trashed)
            image = make_image(funded_user, note, fake_storage, data=b'IMG-' + title[:2].encode())
            note.content = f'![x](image:{image.pk})'
            note.save()
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        names = sorted(n for n in zipped.names if n.endswith('.md'))
        assert names == ['notes/markdown/Q1_Q2 _ plan.md', 'notes/markdown/_Trash/A_B.md']
        for name in names:
            (target,) = re.findall(r'\]\(([^)]*)\)', zipped.text(name))
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(target)))
            assert resolved in zipped.names and zipped.names[resolved].startswith(b'IMG-')

    def test_titles_named_like_the_special_folders_are_not_mistaken_for_them(
        self, funded_user, fake_storage
    ):
        for title in ('_Trash', '_originals', 'Trash'):
            note = make_note(funded_user, title=title)
            make_image(funded_user, note, fake_storage, filename='i.png')
        paths = sorted(entry.path for entry in plan(funded_user, 'notes').entries)
        assert [p for p in paths if 'plan' not in p and 'photo' not in p] == [
            'Trash/i.png',
            '_Trash (1)/i.png',
            '_originals (1)/i.png',
        ]

    def test_images_that_were_not_downloaded_keep_their_reference(
        self, funded_user, bucket, stocked
    ):
        zipped = built(funded_user, bucket, 'notes')
        assert f'(image:{stocked["shown"].pk})' in zipped.text('notes/markdown/Weekly plan.md')
        # The JSON keeps the Markdown exactly as stored, in every case.
        export, with_files = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        note = {r['title']: r for r in with_files.json('notes/notes.json')}['Weekly plan']
        assert f'(image:{stocked["shown"].pk})' in note['content']


class TestLinkingImages:
    ID = '9f2c3d1e-0000-4000-8000-000000000001'

    def link(self, content, paths=None, depth=1):
        paths = {current_ref(self.ID): 'files/My note/a b.png'} if paths is None else paths
        return link_images(content, paths, depth)

    def test_only_a_markdown_image_target_is_rewritten(self):
        target = '../files/My%20note/a%20b.png'
        assert self.link(f'![x](image:{self.ID})') == f'![x]({target})'
        assert self.link(f'[a link](image:{self.ID})') == f'[a link]({target})'
        # A title after the target is kept, with either kind of quotes.
        assert self.link(f'![x](image:{self.ID} "A title")') == f'![x]({target} "A title")'
        assert self.link(f"![x](image:{self.ID} 'T')") == f"![x]({target} 'T')"
        # The same text elsewhere is plain text, not a link target.
        for text in (
            f'a note about (image:{self.ID}) in words',
            f'`image:{self.ID}`',
            f'![x](image:{self.ID} not a title)',
            '![x](image:other)',
        ):
            assert self.link(text) == text

    def test_the_depth_is_how_far_the_file_is_from_the_notes_folder(self):
        assert self.link(f'![x](image:{self.ID})', depth=2).startswith('![x](../../files/')
        assert self.link(f'![x](image:{self.ID})', depth=0).startswith('![x](files/')

    def test_an_original_only_export_links_the_kept_original(self):
        paths = {original_ref(self.ID): 'files/_Originals/My note/a.jpg'}
        assert self.link(f'![x](image:{self.ID})', paths) == (
            '![x](../files/_Originals/My%20note/a.jpg)'
        )
        both = {**paths, current_ref(self.ID): 'files/My note/a.webp'}
        assert 'a.webp' in self.link(f'![x](image:{self.ID})', both)  # the current one wins


class TestFiles:
    def test_every_image_is_offered_with_its_price_and_path(self, funded_user, stocked):
        offer = plan(funded_user, 'notes')
        assert offer.price_per_file == 3
        paths = {entry.ref: entry.path for entry in offer.entries}
        assert paths == {
            f'image:{stocked["shown"].pk}': 'Weekly plan/photo.webp',
            f'image:{stocked["in_trash"].pk}': '_Trash/Old plan/t.png',
        }

    def test_kept_originals_are_a_kind_of_their_own(self, funded_user, stocked):
        offer = plan(funded_user, 'notes', current=False, originals=True)
        (entry,) = offer.entries
        assert entry.kind == 'original' and entry.path == '_Originals/Weekly plan/photo.jpg'
        assert len(plan(funded_user, 'notes', current=True, originals=True).entries) == 3

    def test_a_frozen_account_still_plans(self, funded_user, stocked):
        NotesAccount.objects.filter(user=funded_user).update(frozen_at=timezone.now())
        assert len(plan(funded_user, 'notes').entries) == 2

    def test_storage_that_is_not_set_up_means_no_files(
        self, funded_user, bucket, stocked, unconfigured
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'notes']
        assert exporter.storage is not None and exporter.storage() is None
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        assert export.file_count == 0 and export.charged_credits == 0
        assert get_balance(funded_user) == balance
        assert zipped.manifest['apps']['notes']['files'] == {'status': 'unavailable'}
        assert "storage isn't set up" in zipped.text('README.txt')
        # The notes themselves still export.
        assert len(zipped.json('notes/notes.json')) == 3

    def test_the_plan_costs_a_constant_number_of_queries(self, funded_user, stocked, fake_storage):
        plan(funded_user, 'notes')
        with CaptureQueriesContext(connection) as few:
            plan(funded_user, 'notes')
        note = make_note(funded_user, title='Many')
        for number in range(20):
            make_image(funded_user, note, fake_storage, filename=f'm{number}.png')
        with CaptureQueriesContext(connection) as many:
            plan(funded_user, 'notes')
        assert len(many) == len(few)

    def test_files_are_charged_written_and_found_by_the_records(self, funded_user, bucket, stocked):
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        assert export.file_count == 2 and export.charged_credits == 6
        assert get_balance(funded_user) == balance - 6
        spent = CreditTransaction.objects.filter(user=funded_user, amount__lt=0).latest('pk')
        assert (spent.source, spent.amount) == ('notes', -6)
        assert spent.description == 'Data export: 2 Notes file(s)'
        images = {r['filename']: r for r in zipped.json('notes/images.json')}
        assert images['photo.webp']['file'] == 'files/Weekly plan/photo.webp'
        assert zipped.names['notes/files/_Trash/Old plan/t.png'] == b'TRASH-IMG'
        assert images['photo.webp']['original']['file'] is None

    def test_originals_are_written_when_ticked(self, funded_user, bucket, stocked):
        export, zipped = build_export(
            funded_user, bucket, 'notes', files=True, current=True, originals=True, apps=('notes',)
        )
        assert export.file_count == 3 and export.charged_credits == 9
        images = {r['filename']: r for r in zipped.json('notes/images.json')}
        original = images['photo.webp']['original']['file']
        assert original == 'files/_Originals/Weekly plan/photo.jpg'
        assert zipped.names[f'notes/{original}'] == b'THE-BIG-ORIGINAL'

    def test_only_originals_still_leaves_the_markdown_showing_its_pictures(
        self, funded_user, bucket, stocked
    ):
        export, zipped = build_export(
            funded_user, bucket, 'notes', files=True, current=False, originals=True, apps=('notes',)
        )
        text = zipped.text('notes/markdown/Weekly plan.md')
        assert '![photo](../files/_Originals/Weekly%20plan/photo.jpg)' in text
        assert f'![trashed](image:{stocked["in_trash"].pk})' in text  # it has no original

    def test_not_enough_credits_creates_nothing(self, funded_user, bucket, stocked):
        from apps.core.models import AccountExport
        from apps.core.services.account_export.errors import NotEnoughCreditsError

        spend_credits(funded_user, get_balance(funded_user) - 2, description='x', source='test')
        with registry.registered(*[e for e in registry.get_exporters() if e.label == 'notes']):
            with pytest.raises(NotEnoughCreditsError):
                start(funded_user, files=True, apps=('notes',))
        assert get_balance(funded_user) == 2
        assert not AccountExport.objects.filter(user=funded_user).exists()

    def test_a_file_that_is_gone_is_skipped_and_refunded(
        self, funded_user, bucket, stocked, fake_storage
    ):
        del fake_storage.objects[image_key(funded_user.pk, stocked['in_trash'].pk)]
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        assert get_balance(funded_user) == balance - 6 + 3
        assert zipped.manifest['apps']['notes']['files'] == {'count': 1, 'skipped': 1}
        images = {r['filename']: r for r in zipped.json('notes/images.json')}
        assert images['t.png']['file'] is None
        # The note still links an image that was not written by its reference.
        assert f'(image:{stocked["in_trash"].pk})' in zipped.text('notes/markdown/Weekly plan.md')

    def test_a_frozen_account_still_exports_its_files(self, funded_user, bucket, stocked):
        NotesAccount.objects.filter(user=funded_user).update(frozen_at=timezone.now())
        export, zipped = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        assert export.file_count == 2
        assert zipped.json('notes/settings.json')['storage_paused'] is True

    def test_a_zero_price_makes_files_free(self, funded_user, bucket, stocked):
        NotesSettings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        balance = get_balance(funded_user)
        export, _ = build_export(funded_user, bucket, 'notes', files=True, apps=('notes',))
        assert export.charged_credits == 0 and get_balance(funded_user) == balance

    def test_the_price_is_on_the_costs_page(self, funded_user):
        from ..services.costs import cost_section

        lines = cost_section(funded_user).lines
        line = next(item for item in lines if 'Download your data' in item.action)
        assert (line.cost, line.unit) == ('3 credits', 'per file')
        NotesSettings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        free_line = next(
            item for item in cost_section(funded_user).lines if 'Download your data' in item.action
        )
        assert free_line.cost == 'Free'
