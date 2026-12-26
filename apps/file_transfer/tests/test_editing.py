"""Changing a transfer after it was sent (`services.editing`, `views.edit`): what may be changed and
when, what follows from it (billing, zips, an album's copies, the download log), the page and its
endpoints, and emailing the recipients again."""

import base64
import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AccountDelegation, User
from apps.billing.models import CreditAccount

from .. import services
from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    AlbumZip,
    BlockedSender,
    BlockedSenderKind,
    DownloadEvent,
    Transfer,
    TransferFile,
    TransferRecipient,
    TransferStatus,
    ZipStatus,
)
from ..services import album, album_choices, blocklist, editing, requests
from . import album_images as images
from .support import new_user

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

PARTS = [{'PartNumber': 1, 'ETag': 'etag'}]


def _seed_file(transfer, storage, name, *, photo=False, content=b'x' * 100, **fields):
    """A finished upload, written directly."""
    file = TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=len(content),
        part_size_bytes=100,
        uploaded=True,
        uploaded_at=timezone.now(),
        photo_type='image/jpeg' if photo else '',
        storage_key=f'transfers/{transfer.pk}/{uuid4()}',
        **fields,
    )
    storage.objects[file.storage_key] = content
    if photo:
        position = AlbumPhoto.objects.filter(file__transfer=transfer).count()
        AlbumPhoto.objects.create(
            file=file, position=position, status=AlbumPhotoStatus.READY, low_bytes=10, thumb_bytes=1
        )
        storage.objects[album.low_key(transfer.pk, file.pk)] = b'low'
    return file


def _send(transfer, **fields) -> Transfer:
    """Written directly: active, with what is billed following its files."""
    transfer.status = TransferStatus.ACTIVE
    transfer.completed_at = transfer.last_billed_at = timezone.now()
    transfer.size_bytes = sum(f.size for f in transfer.files.all())
    for key, value in fields.items():
        setattr(transfer, key, value)
    transfer.save()
    return transfer


@pytest.fixture
def sent(draft_transfer, fake_storage) -> Transfer:
    _seed_file(draft_transfer, fake_storage, 'one.txt')
    _seed_file(draft_transfer, fake_storage, 'two.txt')
    return _send(draft_transfer)


@pytest.fixture
def sent_album(draft_transfer, fake_storage) -> Transfer:
    """b.jpg, a.jpg and notes.txt; the originals may be had."""
    for name in ('b.jpg', 'a.jpg'):
        _seed_file(draft_transfer, fake_storage, name, photo=True)
    _seed_file(draft_transfer, fake_storage, 'notes.txt')
    return _send(draft_transfer, is_album=True, derived_bytes=22)


@pytest.fixture
def web(client, funded_user):
    client.force_login(funded_user)
    return client


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def _named(transfer, name) -> TransferFile:
    return transfer.files.get(name=name)


def _id(file: TransferFile) -> UUID:
    return UUID(str(file.pk))


def _fresh(transfer) -> Transfer:
    return Transfer.objects.get(pk=transfer.pk)


def _start(transfer, storage, name='new.txt', content=b'new'):
    file = editing.add_file(transfer, name, len(content), storage=storage)
    storage.seed_object(file.storage_key, len(content), content)
    return file


def _photo_names(transfer) -> list[str]:
    return [str(photo.file.name) for photo in album_choices.ordered_photos(_fresh(transfer))]


# -- When it can be changed ------------------------------------------------------------------------

STATES = [
    ({'status': TransferStatus.DISABLED}, editing.NOT_ACTIVE_MESSAGE),
    ({'status': TransferStatus.SUSPENDED}, editing.NOT_ACTIVE_MESSAGE),
    ({'status': TransferStatus.EXPIRED}, editing.NOT_ACTIVE_MESSAGE),
    ({'status': TransferStatus.TAKEN_DOWN}, editing.NOT_ACTIVE_MESSAGE),
    ({'expires_at': timezone.now() - timedelta(hours=1)}, editing.NOT_ACTIVE_MESSAGE),
    ({'held_for_review_at': timezone.now()}, 'review'),
]


class TestWhen:
    @pytest.mark.parametrize(('fields', 'message'), STATES)
    def test_only_while_the_link_works(self, sent_album, fake_storage, fields, message):
        Transfer.objects.filter(pk=sent_album.pk).update(**fields)
        transfer = _fresh(sent_album)
        file = _named(transfer, 'a.jpg')
        for change in (
            lambda: editing.add_file(transfer, 'x.txt', 3, storage=fake_storage),
            lambda: editing.remove_file(transfer, file, storage=fake_storage),
            lambda: editing.set_sort(transfer, 'name'),
            lambda: editing.set_order(transfer, [_id(file)]),
            lambda: editing.set_cover(transfer, _id(file)),
        ):
            with pytest.raises(ValidationError, match=message):
                change()
        assert transfer.files.count() == 3

    def test_decided_again_under_the_lock(self, sent, fake_storage):
        """Ended in another tab after this one read it."""
        stale = _fresh(sent)
        Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.DISABLED)
        with pytest.raises(ValidationError, match='active'):
            editing.add_file(stale, 'x.txt', 3, storage=fake_storage)
        with pytest.raises(ValidationError, match='active'):
            editing.remove_file(stale, _named(sent, 'one.txt'), storage=fake_storage)
        assert sent.files.count() == 2

    def test_a_request_is_not_edited_here(self, make_request, fake_storage):
        assert not editing.is_editable(make_request())


# -- Adding ----------------------------------------------------------------------------------------


class TestAdding:
    def test_a_file_is_on_the_page_and_billed_once_uploaded(self, sent, fake_storage, commit):
        file = _start(sent, fake_storage)
        assert _fresh(sent).size_bytes == 200
        with commit():
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        file.refresh_from_db()
        assert file.uploaded and file.uploaded_at
        assert _fresh(sent).size_bytes == 203

    def test_the_limits_count_every_file(self, sent, fake_storage, ft_settings):
        ft_settings.logged_in_max_files = 3
        ft_settings.save()
        _start(sent, fake_storage)
        with pytest.raises(ValidationError):
            editing.add_file(sent, 'x.txt', 3, storage=fake_storage)

    def test_needs_a_credit(self, sent, fake_storage):
        CreditAccount.objects.filter(user=sent.owner).update(balance=0)
        with pytest.raises(ValidationError, match='at least 1 credit'):
            editing.add_file(_fresh(sent), 'x.txt', 3, storage=fake_storage)

    @pytest.mark.parametrize('kind', [BlockedSenderKind.EMAIL, BlockedSenderKind.IP])
    def test_a_blocked_sender_adds_nothing_but_removes(self, sent, fake_storage, kind):
        file = _start(sent, fake_storage)
        value = sent.owner.email if kind == BlockedSenderKind.EMAIL else '1.2.3.4'
        BlockedSender.objects.create(kind=kind, value=value, reason='spam')
        with pytest.raises(blocklist.BlockedSenderError):
            editing.add_file(sent, 'x.txt', 3, ip='1.2.3.4', storage=fake_storage)
        with pytest.raises(blocklist.BlockedSenderError):
            editing.complete_file(sent, file, PARTS, ip='1.2.3.4', storage=fake_storage)
        editing.remove_file(sent, _named(sent, 'one.txt'), storage=fake_storage)
        assert not sent.files.filter(name='one.txt').exists()

    def test_one_that_finishes_after_the_transfer_ended_is_deleted(
        self, sent, fake_storage, monkeypatch, commit
    ):
        file = _start(sent, fake_storage)
        finish = fake_storage.complete_multipart_upload

        def _end_meanwhile(*args, **kwargs):
            Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.DISABLED)
            return finish(*args, **kwargs)

        monkeypatch.setattr(fake_storage, 'complete_multipart_upload', _end_meanwhile)
        with commit(), pytest.raises(ValidationError, match='active'):
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        assert file.storage_key not in fake_storage.objects
        assert not TransferFile.objects.filter(pk=file.pk).exists()
        assert _fresh(sent).size_bytes == 200

    def test_completing_twice_keeps_the_file(self, sent, fake_storage, commit):
        file = _start(sent, fake_storage)
        with commit():
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        with pytest.raises(ValidationError, match='no longer being uploaded'):
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        assert file.storage_key in fake_storage.objects

    def test_a_photo_joins_the_album_with_its_copies(self, sent_album, fake_storage, commit):
        file = _start(sent_album, fake_storage, 'c.jpg', images.jpeg())
        with commit():
            editing.complete_file(sent_album, file, PARTS, storage=fake_storage)
        row = AlbumPhoto.objects.get(file=file)
        assert row.status == AlbumPhotoStatus.READY
        assert album.low_key(sent_album.pk, file.pk) in fake_storage.objects
        assert _fresh(sent_album).derived_bytes == 22 + row.low_bytes + row.thumb_bytes
        # The order was by date: undated photos by name.
        assert _photo_names(sent_album) == ['a.jpg', 'b.jpg', 'c.jpg']

    def test_a_photo_goes_last_in_an_order_made_by_hand(self, sent_album, fake_storage, commit):
        editing.set_order(
            sent_album, [_id(_named(sent_album, 'b.jpg')), _id(_named(sent_album, 'a.jpg'))]
        )
        file = _start(sent_album, fake_storage, '0.jpg', images.jpeg())
        with commit():
            editing.complete_file(sent_album, file, PARTS, storage=fake_storage)
        assert _photo_names(sent_album) == ['b.jpg', 'a.jpg', '0.jpg']

    def test_a_photo_in_an_ordinary_transfer_gets_no_copies(self, sent, fake_storage, commit):
        file = _start(sent, fake_storage, 'c.jpg', images.jpeg())
        with commit():
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        assert not AlbumPhoto.objects.exists()

    def test_the_zip_of_everything_is_forgotten(self, sent, fake_storage, commit):
        fake_storage.objects['old.zip'] = b'old'
        Transfer.objects.filter(pk=sent.pk).update(zip_status=ZipStatus.READY, zip_key='old.zip')
        file = _start(sent, fake_storage)
        with commit():
            editing.complete_file(sent, file, PARTS, storage=fake_storage)
        assert _fresh(sent).zip_status == ZipStatus.NONE
        assert 'old.zip' not in fake_storage.objects

    def test_an_upload_left_unfinished_is_cleaned_up(self, sent, fake_storage):
        file = _start(sent, fake_storage)
        TransferFile.objects.filter(pk=file.pk).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        assert requests.cleanup_abandoned_files(storage=fake_storage) == 1
        assert sent.files.count() == 2

    def test_also_when_the_transfer_ended_meanwhile(self, sent, fake_storage):
        file = _start(sent, fake_storage)
        TransferFile.objects.filter(pk=file.pk).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.EXPIRED)
        assert requests.cleanup_abandoned_files(storage=fake_storage) == 1

    def test_an_unfinished_upload_never_names_the_page(self, sent, fake_storage):
        _start(sent, fake_storage, 'unfinished.txt')
        _seed_file(sent, fake_storage, 'three.txt')
        for name in ('one.txt', 'two.txt'):
            editing.remove_file(sent, _named(sent, name), storage=fake_storage)
        assert _fresh(sent).display_name == 'three.txt'

    def test_an_unfinished_upload_of_a_draft_is_not_theirs_to_clean(
        self, draft_transfer, fake_storage
    ):
        file = services.add_file(draft_transfer, 'x.txt', 3, storage=fake_storage)
        TransferFile.objects.filter(pk=file.pk).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        assert requests.cleanup_abandoned_files(storage=fake_storage) == 0


# -- Removing --------------------------------------------------------------------------------------


class TestRemoving:
    def test_the_file_goes_for_good_and_is_no_longer_billed(self, sent, fake_storage, commit):
        file = _named(sent, 'one.txt')
        event = DownloadEvent.objects.create(transfer=sent, file=file, ip='1.2.3.4')
        fake_storage.objects['old.zip'] = b'old'
        Transfer.objects.filter(pk=sent.pk).update(zip_status=ZipStatus.READY, zip_key='old.zip')
        with commit():
            editing.remove_file(sent, file, storage=fake_storage)
        assert file.storage_key not in fake_storage.objects
        assert 'old.zip' not in fake_storage.objects
        assert _fresh(sent).size_bytes == 100
        event.refresh_from_db()
        assert (event.file, event.file_name) == (None, 'one.txt')

    def test_one_removed_while_it_is_being_asked_for(self, client, sent, fake_storage):
        file = _named(sent, 'one.txt')
        editing.remove_file(sent, file, storage=fake_storage)
        with pytest.raises(ValidationError, match='not part of'):
            services.record_download(sent, file, '1.2.3.4', storage=fake_storage)
        assert not DownloadEvent.objects.exists()

    def test_the_last_file_stays(self, sent, fake_storage):
        # An upload on its way is not a file yet.
        _start(sent, fake_storage)
        editing.remove_file(sent, _named(sent, 'one.txt'), storage=fake_storage)
        with pytest.raises(ValidationError, match='at least one file'):
            editing.remove_file(sent, _named(sent, 'two.txt'), storage=fake_storage)
        editing.remove_file(sent, _named(sent, 'new.txt'), storage=fake_storage)

    def test_the_last_photo_of_an_album_stays_whatever_else_it_holds(
        self, sent_album, fake_storage
    ):
        editing.remove_file(sent_album, _named(sent_album, 'a.jpg'), storage=fake_storage)
        with pytest.raises(ValidationError, match='at least one photo'):
            editing.remove_file(sent_album, _named(sent_album, 'b.jpg'), storage=fake_storage)
        editing.remove_file(sent_album, _named(sent_album, 'notes.txt'), storage=fake_storage)

    def test_a_photo_takes_its_copies_the_zips_with_it_and_the_cover(
        self, sent_album, fake_storage, commit
    ):
        a, b = _named(sent_album, 'a.jpg'), _named(sent_album, 'b.jpg')
        editing.set_cover(sent_album, _id(b))
        for key, ids in (('with.zip', [str(a.pk), str(b.pk)]), ('without.zip', [str(a.pk)])):
            AlbumZip.objects.create(
                transfer=sent_album,
                quality='low',
                selection_hash=key,
                file_ids=ids,
                key=key,
                status=ZipStatus.READY,
                last_used_at=timezone.now(),
            )
            fake_storage.objects[key] = b'zip'
        with commit():
            editing.remove_file(sent_album, b, storage=fake_storage)
        transfer = _fresh(sent_album)
        assert album.low_key(transfer.pk, b.pk) not in fake_storage.objects
        assert (transfer.size_bytes, transfer.derived_bytes) == (200, 11)
        assert [z.key for z in AlbumZip.objects.all()] == ['without.zip']
        assert 'with.zip' not in fake_storage.objects
        assert transfer.cover_file is None
        assert album_choices.cover_photo(transfer, album_choices.ordered_photos(transfer)).file == a

    def test_a_storage_error_leaves_the_file_removed(self, sent, fake_storage, monkeypatch):
        def _down(*args, **kwargs):
            raise RuntimeError('S3 is down')

        monkeypatch.setattr(fake_storage, 'delete_object', _down)
        editing.remove_file(sent, _named(sent, 'one.txt'), storage=fake_storage)
        assert sent.files.count() == 1

    def test_the_transfer_is_locked_first(self, sent_album, fake_storage, monkeypatch):
        locked = []
        select = QuerySet.select_for_update

        def _spy(self, *args, **kwargs):
            locked.append(self.model)
            return select(self, *args, **kwargs)

        monkeypatch.setattr(QuerySet, 'select_for_update', _spy)
        editing.remove_file(sent_album, _named(sent_album, 'a.jpg'), storage=fake_storage)
        assert locked[0] is Transfer


# -- An album's order and cover --------------------------------------------------------------------


class TestArranging:
    def test_order_sort_and_cover(self, sent_album):
        a, b = _named(sent_album, 'a.jpg'), _named(sent_album, 'b.jpg')
        editing.set_order(sent_album, [_id(b), _id(a)])
        assert _photo_names(sent_album) == ['b.jpg', 'a.jpg']
        editing.set_sort(sent_album, 'name')
        assert _photo_names(sent_album) == ['a.jpg', 'b.jpg']
        editing.set_cover(sent_album, _id(b))
        assert _fresh(sent_album).cover_file == b

    def test_the_cover_is_one_of_its_photos(self, sent_album):
        with pytest.raises(ValidationError):
            editing.set_cover(sent_album, _id(_named(sent_album, 'notes.txt')))

    def test_an_ordinary_transfer_has_none(self, sent):
        with pytest.raises(ValidationError, match='not a photo album'):
            editing.set_sort(sent, 'name')


# -- Telling the recipients ------------------------------------------------------------------------


class TestEmailAgain:
    @pytest.fixture
    def told(self, sent, fake_storage) -> Transfer:
        """Two recipients emailed an hour ago, and one file added since."""
        hour_ago = timezone.now() - timedelta(hours=1)
        sent.files.update(uploaded_at=hour_ago - timedelta(minutes=1))
        for email in ('a@example.com', 'b@example.com'):
            TransferRecipient.objects.create(transfer=sent, email=email, last_sent_at=hour_ago)
        _seed_file(sent, fake_storage, 'new.txt')
        return sent

    def test_what_they_were_not_told_of(self, told):
        news = services.unannounced(told)
        assert news is not None
        assert (news.count, news.noun, news.recipients) == (1, 'file', 2)

    def test_nothing_to_tell(self, sent):
        assert services.unannounced(sent) is None
        TransferRecipient.objects.create(
            transfer=sent, email='a@example.com', last_sent_at=timezone.now()
        )
        assert services.unannounced(sent) is None
        with pytest.raises(ValidationError, match='already been emailed'):
            services.email_recipients_again(sent)

    def test_photos_are_called_photos(self, sent_album):
        TransferRecipient.objects.create(
            transfer=sent_album,
            email='a@example.com',
            last_sent_at=timezone.now() - timedelta(hours=1),
        )
        sent_album.files.filter(name='notes.txt').update(uploaded_at=None)
        news = services.unannounced(sent_album)
        assert news is not None and news.noun == 'photo'

    def test_emails_everyone_once(self, told, sent_emails):
        charged = []
        assert services.email_recipients_again(told, charge=charged.append) == 2
        assert sorted(e['to'] for e in sent_emails) == ['a@example.com', 'b@example.com']
        assert charged == [2]
        assert services.unannounced(told) is None

    def test_only_those_who_were_not_told(self, told, sent_emails):
        told.recipients.filter(email='a@example.com').update(last_sent_at=timezone.now())
        assert services.email_recipients_again(told) == 1
        assert [e['to'] for e in sent_emails] == ['b@example.com']

    def test_the_cooldown_emails_nobody_and_charges_nothing(self, told, sent_emails):
        told.files.filter(name='new.txt').update(uploaded_at=timezone.now())
        told.recipients.filter(email='a@example.com').update(
            last_sent_at=timezone.now() - timedelta(minutes=2)
        )
        charged = []
        with pytest.raises(ValidationError, match='They were emailed recently; .* in 8 minutes'):
            services.email_recipients_again(told, charge=charged.append)
        assert (sent_emails, charged) == ([], [])

    @pytest.mark.parametrize(
        'fields',
        [
            {'status': TransferStatus.DISABLED},
            {'status': TransferStatus.SUSPENDED},
            {'expires_at': timezone.now() - timedelta(hours=1)},
        ],
    )
    def test_never_a_link_that_does_not_work(self, told, sent_emails, fields):
        Transfer.objects.filter(pk=told.pk).update(**fields)
        with pytest.raises(ValidationError, match="link doesn't work"):
            services.email_recipients_again(_fresh(told))
        assert sent_emails == []

    def test_the_button(self, web, told, sent_emails, settings):
        url = reverse('file_transfer:email-again', args=[told.pk])
        page = reverse('t:download', args=[told.slug])
        assert b'You added 1 file.' in web.get(page).content
        response = web.post(url, follow=True)
        assert response.redirect_chain == [(page, 302)]
        assert 'Emailed 2 recipients again.' in response.content.decode()
        assert b'data-unannounced' not in response.content
        assert len(sent_emails) == 2

    def test_the_budget(self, web, told, sent_emails, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'FT_RECIPIENT_EMAIL_USER': (1, 3600),
        }
        response = web.post(reverse('file_transfer:email-again', args=[told.pk]), follow=True)
        assert 'Too many requests' in response.content.decode()
        assert sent_emails == []


# -- The page and its endpoints --------------------------------------------------------------------

JSON_VIEWS = [
    ('edit-add-file', False, {'name': 'x.txt', 'size': 3}),
    ('edit-part-urls', True, {'parts': [{'part_number': 1, 'checksum_sha256': 'x'}]}),
    ('edit-resume-file', True, {}),
    ('edit-complete-file', True, {'parts': PARTS}),
    ('edit-remove-file', True, {}),
    ('edit-album-sort', False, {'sort': 'name'}),
    ('edit-album-order', False, {'file_ids': []}),
    ('edit-album-cover', False, {'file_id': None}),
]
GET_VIEWS = [('edit', False), ('edit-album', False), ('edit-album-thumb', True)]


def _post(client, name, *args, body=None):
    return client.post(
        reverse(f'file_transfer:{name}', args=args),
        json.dumps(body or {}),
        content_type='application/json',
    )


class TestAccess:
    def _calls(self, client, transfer, file):
        for name, with_file, body in JSON_VIEWS:
            yield (
                name,
                _post(client, name, transfer.pk, *([file.pk] if with_file else []), body=body),
            )
        for name, with_file in GET_VIEWS:
            url = reverse(
                f'file_transfer:{name}', args=[transfer.pk, *([file.pk] if with_file else [])]
            )
            yield name, client.get(url)
        for name in ('edit-details', 'email-again'):
            url = reverse(f'file_transfer:{name}', args=[transfer.pk])
            yield name, client.post(url, {'title': 'x', 'message': ''})

    def test_another_account_finds_nothing(self, client, sent_album):
        client.force_login(new_user(name='Other', email='other@example.com'))
        for name, response in self._calls(client, sent_album, _named(sent_album, 'a.jpg')):
            assert response.status_code == 404, name
        assert sent_album.files.count() == 3

    def test_a_visitor_signs_in(self, client, sent_album):
        for name, response in self._calls(client, sent_album, _named(sent_album, 'a.jpg')):
            assert response.status_code == 302, name
            assert reverse('accounts:login') in response['Location'], name

    @pytest.mark.parametrize('kind', ['draft', 'request'])
    def test_nor_is_a_draft_or_a_request_edited(
        self, web, kind, draft_transfer, make_request, fake_storage
    ):
        transfer = draft_transfer if kind == 'draft' else make_request()
        file = _seed_file(transfer, fake_storage, 'a.jpg')
        for name, response in self._calls(web, transfer, file):
            assert response.status_code == 404, name

    def test_a_file_of_another_transfer_is_not_found(self, web, sent, fake_storage, funded_user):
        other = _send(Transfer.objects.create(owner=funded_user))
        file = _seed_file(other, fake_storage, 'x.txt')
        response = _post(web, 'edit-remove-file', sent.pk, file.pk)
        assert response.status_code == 404
        assert TransferFile.objects.filter(pk=file.pk).exists()


class TestPage:
    def test_an_album(self, web, sent_album):
        response = web.get(reverse('file_transfer:edit', args=[sent_album.pk]))
        html = response.content.decode()
        assert 'Editing this album' in html and 'Change cover' in html
        assert response.context['album_state']['photos'][0]['name'] == 'a.jpg'
        assert 'no-store' in response['Cache-Control']

    def test_a_low_res_album_says_who_gets_the_other_files(self, web, sent_album):
        Transfer.objects.filter(pk=sent_album.pk).update(album_quality='low')
        html = web.get(reverse('file_transfer:edit', args=[sent_album.pk])).content.decode()
        assert "This album is low res only, so recipients don't get them." in html

    def test_an_ordinary_transfer(self, web, sent):
        html = web.get(reverse('file_transfer:edit', args=[sent.pk])).content.decode()
        assert 'Editing this transfer' in html and 'Change cover' not in html

    @pytest.mark.parametrize(('fields', 'message'), STATES)
    def test_one_that_cannot_be_changed_goes_back_to_the_dashboard(
        self, web, sent, fields, message
    ):
        Transfer.objects.filter(pk=sent.pk).update(**fields)
        response = web.get(reverse('file_transfer:edit', args=[sent.pk]), follow=True)
        assert response.redirect_chain[0][0] == reverse('file_transfer:dashboard')
        assert message in response.content.decode()

    def test_the_way_in_is_the_owners(self, web, client, sent):
        url = reverse('file_transfer:edit', args=[sent.pk])
        page = reverse('t:download', args=[sent.slug])
        assert url in web.get(page).content.decode()
        assert url in web.get(reverse('file_transfer:dashboard')).content.decode()
        Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.DISABLED)
        assert url not in web.get(reverse('file_transfer:dashboard')).content.decode()
        Transfer.objects.filter(pk=sent.pk).update(status=TransferStatus.ACTIVE)
        client.logout()
        assert url not in client.get(page).content.decode()

    def test_the_dashboard_counts_finished_files_and_names_removed_ones(
        self, web, sent, fake_storage
    ):
        _start(sent, fake_storage)
        file = _named(sent, 'one.txt')
        DownloadEvent.objects.create(transfer=sent, file=file)
        html = web.get(reverse('file_transfer:dashboard')).content.decode()
        assert '2 files' in html
        editing.remove_file(sent, file, storage=fake_storage)
        html = web.get(reverse('file_transfer:dashboard')).content.decode()
        assert 'one.txt (removed)' in html and '1 file\n' in html


class TestActingAsAnotherAccount:
    def _acting(self, client, grantor, apps):
        for user in (grantor, delegate := new_user(name='Al', email='al@example.com')):
            User.objects.filter(pk=user.pk).update(email_confirmed=True)
        grant = AccountDelegation.objects.create(
            grantor=grantor,
            invited_email=delegate.email,
            delegate=delegate,
            accepted_at=timezone.now(),
            apps=apps,
            last_sent_at=timezone.now(),
        )
        client.force_login(delegate)
        client.post(reverse('accounts:acting-start', args=[grant.pk]))

    def test_their_transfers_can_be_edited(self, client, sent, fake_storage):
        self._acting(client, sent.owner, ['file_transfer'])
        assert client.get(reverse('file_transfer:edit', args=[sent.pk])).status_code == 200
        response = _post(client, 'edit-remove-file', sent.pk, _named(sent, 'one.txt').pk)
        assert response.status_code == 200
        assert sent.files.count() == 1

    def test_not_without_the_app(self, client, sent, fake_storage):
        self._acting(client, sent.owner, ['notes'])
        assert client.get(reverse('file_transfer:edit', args=[sent.pk])).status_code == 302
        _post(client, 'edit-remove-file', sent.pk, _named(sent, 'one.txt').pk)
        assert sent.files.count() == 2


class TestDetails:
    def test_saves_and_shows_them_without_leaving(self, web, sent):
        response = web.post(
            reverse('file_transfer:edit-details', args=[sent.pk]),
            {'title': 'New <b>title</b>', 'message': '**Hi**'},
            HTTP_HX_REQUEST='true',
        )
        html = response.content.decode()
        assert response.status_code == 200
        assert '<strong>Hi</strong>' in html
        assert 'innerHTML:#edit-title' in html and 'New &lt;b&gt;title' in html
        assert _fresh(sent).title == 'New <b>title</b>'

    def test_a_refusal_keeps_what_was_typed(self, web, sent):
        response = web.post(
            reverse('file_transfer:edit-details', args=[sent.pk]),
            {'title': 'x' * 101, 'message': ''},
            HTTP_HX_REQUEST='true',
        )
        assert response.status_code == 422
        assert response['HX-Retarget'] == '#edit-details-msg'
        assert 'Title' in response.content.decode()


class TestEndpoints:
    def test_a_whole_upload(self, web, sent_album, fake_storage, commit):
        content = images.jpeg()
        response = _post(
            web, 'edit-add-file', sent_album.pk, body={'name': 'c.jpg', 'size': len(content)}
        )
        assert response.status_code == 201
        file = sent_album.files.get(pk=response.json()['file_id'])
        parts = [{'part_number': 1, 'checksum_sha256': base64.b64encode(b'0' * 32).decode()}]
        response = _post(web, 'edit-part-urls', sent_album.pk, file.pk, body={'parts': parts})
        assert list(response.json()['urls']) == ['1']
        fake_storage.seed_object(file.storage_key, len(content), content)
        with commit():
            response = _post(
                web, 'edit-complete-file', sent_album.pk, file.pk, body={'parts': PARTS}
            )
        assert response.json() == {'ok': True, 'is_photo': True}
        state = web.get(reverse('file_transfer:edit-album', args=[sent_album.pk])).json()
        assert [(p['name'], p['state']) for p in state['photos']][-1] == ('c.jpg', 'ready')
        # The upload is already done: a resume says so.
        response = _post(web, 'edit-resume-file', sent_album.pk, file.pk)
        assert response.json()['uploaded'] is True

    def test_bad_bodies(self, web, sent):
        file = _named(sent, 'one.txt')
        for name, args, body in (
            ('edit-add-file', [], {'name': 'x', 'size': '1e400'}),
            ('edit-add-file', [], {'name': ' ', 'size': 3}),
            ('edit-add-file', [], {'name': 'x', 'size': 0}),
            ('edit-part-urls', [file.pk], {'parts': []}),
            ('edit-complete-file', [file.pk], {'parts': 'x'}),
        ):
            response = _post(web, name, sent.pk, *args, body=body)
            assert response.status_code == 422, name
            assert response.json()['error']

    def test_refusals_are_told(self, web, sent):
        _post(web, 'edit-remove-file', sent.pk, _named(sent, 'one.txt').pk)
        response = _post(web, 'edit-remove-file', sent.pk, _named(sent, 'two.txt').pk)
        assert response.status_code == 422
        assert response.json() == {'error': editing.LAST_FILE_MESSAGE}

    def test_arranging_answers_the_album(self, web, sent_album):
        a, b = _named(sent_album, 'a.jpg'), _named(sent_album, 'b.jpg')
        state = _post(
            web, 'edit-album-order', sent_album.pk, body={'file_ids': [str(b.pk), str(a.pk)]}
        ).json()
        assert [p['name'] for p in state['photos']] == ['b.jpg', 'a.jpg']
        assert (state['sort'], state['cover_chosen']) == ('manual', False)
        state = _post(web, 'edit-album-cover', sent_album.pk, body={'file_id': str(a.pk)}).json()
        assert (state['cover'], state['cover_chosen']) == (str(a.pk), True)

    def test_arranging_works_with_albums_switched_off(self, web, sent_album, ft_settings):
        assert not ft_settings.albums_enabled
        response = _post(web, 'edit-album-sort', sent_album.pk, body={'sort': 'name'})
        assert response.status_code == 200

    @pytest.mark.parametrize('size', ['thumb', 'low'])
    def test_the_copies(self, web, sent_album, size):
        url = reverse(
            f'file_transfer:edit-album-{size}',
            args=[sent_album.pk, _named(sent_album, 'a.jpg').pk],
        )
        assert web.get(url).status_code == 302

    def test_a_disabled_album_says_why(self, web, sent_album):
        Transfer.objects.filter(pk=sent_album.pk).update(status=TransferStatus.DISABLED)
        response = _post(web, 'edit-album-sort', sent_album.pk, body={'sort': 'name'})
        assert response.status_code == 422
        assert response.json() == {'error': editing.NOT_ACTIVE_MESSAGE}

    def test_the_draft_endpoints_refuse_a_sent_album(self, web, sent_album, ft_settings):
        ft_settings.albums_enabled = True
        ft_settings.save()
        response = _post(web, 'send-album-sort', sent_album.pk, body={'sort': 'name'})
        assert response.status_code == 404

    def test_uploads_share_the_senders_budget(self, web, sent, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_UPLOAD_USER': (1, 3600)}
        body = {'name': 'x.txt', 'size': 3}
        assert _post(web, 'edit-add-file', sent.pk, body=body).status_code == 201
        assert _post(web, 'edit-add-file', sent.pk, body=body).status_code == 429
