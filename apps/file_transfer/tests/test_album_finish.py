"""Photo albums (issue #491) outside their pages: the recipient's email and its cover, the JWT API,
"Download your data" and the Costs page."""

import io
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.tokens import CustomAccessToken
from apps.billing.services import get_balance, spend_credits
from apps.core import account_export as registry

from .. import services
from ..models import (
    AlbumPhoto,
    AlbumPhotoStatus,
    DownloadEvent,
    Transfer,
    TransferFile,
    TransferStatus,
)
from ..services import album, album_choices, album_cover, blocklist
from ..services.costs import cost_section
from ..services.emails import send_transfer_notification
from ..services.password import hash_password
from . import album_images as images

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

RED, BLUE = (200, 30, 30), (30, 30, 200)


def _webp(color=RED, size=(1600, 1200), mode='RGB') -> bytes:
    return images.encode(images.solid(*size, color, mode), 'WEBP')


def _photo(transfer, storage, name, *, status=AlbumPhotoStatus.READY, copy=None, **facts):
    file = TransferFile.objects.create(
        transfer=transfer,
        name=name,
        size=100,
        part_size_bytes=100,
        uploaded=True,
        photo_type='image/jpeg',
        storage_key=f'transfers/{transfer.pk}/{uuid4()}',
    )
    position = AlbumPhoto.objects.filter(file__transfer=transfer).count()
    AlbumPhoto.objects.create(file=file, position=position, status=status, **facts)
    if status == AlbumPhotoStatus.READY:
        storage.objects[album.low_key(transfer.pk, file.pk)] = copy or _webp()
    return file


def _other(transfer, name='notes.txt'):
    return TransferFile.objects.create(
        transfer=transfer, name=name, size=50, part_size_bytes=50, uploaded=True
    )


def _set(transfer, **fields) -> Transfer:
    Transfer.objects.filter(pk=transfer.pk).update(**fields)
    transfer.refresh_from_db()
    return transfer


@pytest.fixture
def albums_on(ft_settings):
    ft_settings.albums_enabled = True
    ft_settings.save()
    return ft_settings


@pytest.fixture
def sent(draft_transfer) -> Transfer:
    """A sent album, in the order its files are added; empty for now."""
    return _set(
        draft_transfer,
        is_album=True,
        album_sort='manual',
        status=TransferStatus.ACTIVE,
        completed_at=timezone.now(),
        title='Algarve <b>2026</b>',
        message='Hi & <i>welcome</i>',
    )


def _cover(client, transfer):
    return client.get(reverse('t:album-cover', args=[transfer.slug]))


def _picture(response) -> Image.Image:
    assert (response.status_code, response['Content-Type']) == (200, 'image/jpeg')
    picture = Image.open(io.BytesIO(response.content))
    assert picture.format == 'JPEG'
    return picture


def _near(picture, color) -> bool:
    pixel = picture.getpixel((picture.width // 2, picture.height // 2))
    return all(abs(a - b) < 12 for a, b in zip(pixel, color, strict=True))


class TestCover:
    def test_is_the_chosen_photo_as_a_small_jpeg(self, client, sent, fake_storage):
        _photo(sent, fake_storage, 'a.jpg')
        chosen = _photo(sent, fake_storage, 'b.jpg', copy=_webp(BLUE))
        _set(sent, cover_file=chosen)
        response = _cover(client, sent)
        picture = _picture(response)
        assert picture.size == (1200, 900) and _near(picture, BLUE)
        assert not picture.getexif() and 'icc_profile' not in picture.info
        assert response['Cache-Control'] == 'private, max-age=600'

    def test_a_tall_photo_is_cut_and_a_wide_one_is_not(self, client, sent, fake_storage):
        tall = _photo(sent, fake_storage, 'tall.jpg', copy=_webp(size=(900, 1600)))
        assert _picture(_cover(client, sent)).size == (900, 675)
        wide = _photo(sent, fake_storage, 'wide.jpg', copy=_webp(size=(1600, 400)))
        _set(sent, cover_file=wide)
        assert _picture(_cover(client, sent)).size == (1200, 300)
        assert tall.pk != wide.pk

    def test_what_is_transparent_becomes_white(self, client, sent, fake_storage):
        _photo(sent, fake_storage, 'a.png', copy=_webp((0, 0, 0, 0), mode='RGBA'))
        assert _near(_picture(_cover(client, sent)), (255, 255, 255))

    def test_a_ready_photo_stands_in_while_the_cover_is_prepared(self, client, sent, fake_storage):
        waiting = _photo(sent, fake_storage, 'a.jpg', status=AlbumPhotoStatus.PENDING)
        _set(sent, cover_file=waiting)
        assert _cover(client, sent).status_code == 404
        _photo(sent, fake_storage, 'b.jpg', copy=_webp(BLUE))
        assert _near(_picture(_cover(client, sent)), BLUE)

    def test_never_with_a_password_even_once_entered(self, client, sent, fake_storage):
        _photo(sent, fake_storage, 'a.jpg')
        _set(sent, password_hash=hash_password('sesame'))
        client.post(reverse('t:unlock', args=[sent.slug]), {'password': 'sesame'})
        assert client.get(reverse('t:album', args=[sent.slug])).status_code == 200
        response = _cover(client, sent)
        assert response.status_code == 404 and not response.content
        client.force_login(sent.owner)
        assert _cover(client, sent).status_code == 404

    @pytest.mark.parametrize(
        'fields',
        [
            *({'status': s} for s in TransferStatus.values if s != TransferStatus.ACTIVE),
            # A fixed time: the id is made from it, and every xdist worker must collect the same ids.
            {'held_for_review_at': datetime(2026, 1, 1, tzinfo=UTC)},
            {'is_album': False},
        ],
        ids=str,
    )
    def test_only_of_an_album_that_is_available(self, client, sent, fake_storage, fields):
        _photo(sent, fake_storage, 'a.jpg')
        _set(sent, **fields)
        assert _cover(client, sent).status_code == 404

    def test_a_copy_that_is_gone_or_is_not_one_is_no_error_page(self, client, sent, fake_storage):
        file = _photo(sent, fake_storage, 'a.jpg')
        key = album.low_key(sent.pk, file.pk)
        for data in (b'junk', _webp(size=(1700, 20)), images.jpeg()):
            fake_storage.objects[key] = data
            assert _cover(client, sent).status_code == 404
        del fake_storage.objects[key]
        assert _cover(client, sent).status_code == 404

    def test_is_made_once_and_kept_only_for_who_may_see_it(
        self, client, sent, fake_storage, monkeypatch
    ):
        _photo(sent, fake_storage, 'a.jpg')
        made = []
        make = album_cover._jpeg
        monkeypatch.setattr(album_cover, '_jpeg', lambda data: made.append(1) or make(data))
        assert _cover(client, sent).content == _cover(client, sent).content
        assert len(made) == 1
        _set(sent, password_hash=hash_password('sesame'))
        assert _cover(client, sent).status_code == 404
        _set(sent, password_hash='', status=TransferStatus.DISABLED)
        assert _cover(client, sent).status_code == 404

    def test_has_its_own_limit(self, client, sent, fake_storage, settings, ratelimit_clock):
        _photo(sent, fake_storage, 'a.jpg')
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'FT_ALBUM_COVER_IP': (1, 60)}
        assert [_cover(client, sent).status_code for _ in range(2)] == [200, 429]


class TestEmail:
    def _email(self, transfer, sent_emails) -> dict:
        send_transfer_notification.call(str(transfer.pk), 'ann@example.com')
        return sent_emails[-1]

    def test_shows_the_cover_and_a_count_instead_of_names(self, sent, fake_storage, sent_emails):
        _photo(sent, fake_storage, 'secret-name.jpg')
        _photo(sent, fake_storage, 'b.jpg')
        _other(sent)
        email = self._email(sent, sent_emails)
        assert email['subject'] == 'Algarve <b>2026</b>'
        assert email['sender_name'] == sent.owner.name != ''
        html, text = email['html_body'], email['text_body']
        assert f'/t/{sent.slug}/cover.jpg"' in html and 'src="http' in html
        assert 'Algarve &lt;b&gt;2026&lt;/b&gt;' in html and 'Hi &amp; &lt;i&gt;' in html
        assert 'View the album' in html and sent.absolute_download_url in html
        assert 'Algarve <b>2026</b>' in text and sent.absolute_download_url in text
        said = 'Sent to you by someone using ZipTrigo.'
        assert text.startswith(said)
        assert html.index(said) < html.index('<img') < html.index('Algarve')
        for body in (html, text):
            assert 'a photo album with 2 photos.' in body
            assert 'secret-name' not in body and 'notes.txt' not in body

    def test_without_a_title_the_subject_names_no_file(self, sent, fake_storage, sent_emails):
        _photo(sent, fake_storage, 'secret-name.jpg')
        assert self._email(_set(sent, title=''), sent_emails)['subject'] == (
            'Photo album with 1 photo'
        )

    def test_has_no_cover_with_a_password_or_with_nothing_to_show(
        self, sent, fake_storage, sent_emails
    ):
        file = _photo(sent, fake_storage, 'a.jpg', status=AlbumPhotoStatus.PENDING)
        # Being prepared: it may be there by the time the email is opened.
        assert 'cover.jpg' in self._email(sent, sent_emails)['html_body']
        _set(sent, password_hash=hash_password('sesame'))
        assert '<img' not in self._email(sent, sent_emails)['html_body']
        _set(sent, password_hash='')
        AlbumPhoto.objects.filter(file=file).update(status=AlbumPhotoStatus.UNAVAILABLE)
        assert '<img' not in self._email(sent, sent_emails)['html_body']

    def test_any_other_transfer_keeps_its_email(self, sent, fake_storage, sent_emails):
        _photo(sent, fake_storage, 'a.jpg')
        email = self._email(_set(sent, is_album=False), sent_emails)
        assert 'You have received a file:' in email['html_body'] and 'a.jpg' in email['text_body']


@pytest.fixture
def api(client, funded_user):
    headers = {'HTTP_AUTHORIZATION': f'Bearer {CustomAccessToken.for_user(funded_user)}'}

    class Api:
        def get(self, path):
            return client.get(f'/api/ft/transfers/{path}', **headers)

        def settings(self):
            return client.get('/api/ft/settings', **headers)

        def send(self, transfer, **body):
            url = f'/api/ft/transfers/{transfer.pk}/send'
            return client.post(url, json.dumps(body), content_type='application/json', **headers)

    return Api()


class TestApi:
    @pytest.fixture
    def draft(self, draft_transfer, fake_storage, albums_on):
        """An ordinary draft, as the API makes it: two photos and a text file, no album rows."""
        for name in ('b.jpg', 'a.jpg'):
            _photo(draft_transfer, fake_storage, name)
        AlbumPhoto.objects.all().delete()
        _other(draft_transfer)
        return draft_transfer

    def test_sends_an_album(self, api, draft):
        cover = draft.files.get(name='a.jpg')
        response = api.send(
            draft,
            album=True,
            album_quality='low',
            album_sort='name',
            cover_file_id=str(cover.pk),
            max_downloads=3,
        )
        assert response.status_code == 200, response.content
        body = response.json()
        assert body['album'] == {
            'quality': 'low',
            'sort': 'name',
            'cover_file_id': str(cover.pk),
            'photos': 2,
            'other_files': 1,
            'copies_bytes': 0,
        }
        assert body['status'] == 'active' and body['max_downloads'] is None
        assert AlbumPhoto.objects.filter(file__transfer=draft).count() == 2
        assert api.get(draft.pk).json()['album'] == body['album']
        assert api.get('').json()['results'][0]['album'] == body['album']

    def test_nothing_said_is_no_album(self, api, draft):
        body = api.send(draft).json()
        assert body['status'] == 'active' and body['album'] is None

    def test_what_was_chosen_on_the_website_is_kept_unless_said(self, api, draft):
        services.set_album(draft, True)
        album_choices.set_sort(draft, 'manual')
        body = api.send(draft, album_quality='low').json()
        assert (body['album']['quality'], body['album']['sort']) == ('low', 'manual')

    def test_an_album_can_be_turned_back_into_files(self, api, draft):
        services.set_album(draft, True)
        assert api.send(draft, album=False).json()['album'] is None
        assert not AlbumPhoto.objects.exists()

    @pytest.mark.parametrize(
        ('body', 'message'),
        [
            ({'album_quality': 'low'}, 'album_quality, album_sort and cover_file_id need'),
            ({'album': False, 'album_sort': 'name'}, 'album_quality, album_sort and'),
            ({'album': True, 'cover_file_id': str(uuid4())}, 'Choose a photo of this album.'),
            ({'album': True, 'recipients': ['nobody']}, 'not a valid email'),
        ],
        ids=['quality alone', 'not an album', 'strange cover', 'a refusal after choosing'],
    )
    def test_a_refusal_leaves_the_draft_as_it_was(self, api, draft, body, message):
        response = api.send(draft, **body)
        assert response.status_code == 400 and message in response.json()['detail']
        draft.refresh_from_db()
        assert draft.status == TransferStatus.DRAFT and not draft.is_album
        assert not AlbumPhoto.objects.exists()

    def test_photos_and_emails_are_queued_once_it_is_sent(
        self, api, draft, sent_emails, monkeypatch, django_capture_on_commit_callbacks
    ):
        built = []
        monkeypatch.setattr(album, 'run_build', built.append)
        body = {'album': True, 'recipients': ['ann@example.com']}
        with django_capture_on_commit_callbacks(execute=True):
            assert api.send(draft, **body, cover_file_id=str(uuid4())).status_code == 400
        assert not built and not sent_emails
        with django_capture_on_commit_callbacks(execute=True):
            assert api.send(draft, **body).status_code == 200
        photos = {str(file.pk) for file in draft.files.exclude(name='notes.txt')}
        assert set(built) == photos and len(built) == 2
        assert sent_emails[0]['subject'] == 'Photo album with 2 photos'

    @pytest.mark.parametrize('status', [402, 403])
    def test_no_credits_or_a_blocked_sender_undo_the_choices(
        self, api, draft, funded_user, monkeypatch, status
    ):
        if status == 402:
            spend_credits(funded_user, get_balance(funded_user), source='test')
        else:
            monkeypatch.setattr(blocklist, 'is_blocked', lambda **kwargs: True)
        assert api.send(draft, album=True).status_code == status
        draft.refresh_from_db()
        assert not draft.is_album and not AlbumPhoto.objects.exists()

    def test_manual_is_not_an_order_to_ask_for(self, api, draft):
        assert api.send(draft, album=True, album_sort='manual').status_code == 422

    def test_needs_photos_and_the_switch(self, api, draft, albums_on):
        TransferFile.objects.exclude(name='notes.txt').delete()
        assert 'no photos' in api.send(draft, album=True).json()['detail']
        albums_on.albums_enabled = False
        albums_on.save()
        assert api.send(draft, album=True).json()['detail'] == album.NOT_AVAILABLE_MESSAGE

    def _refusal(self, api, draft, **body) -> dict:
        response = api.send(draft, **body)
        assert response.status_code == 400, response.content
        return response.json()

    def test_a_refused_album_has_a_code(self, api, draft, albums_on, monkeypatch):
        """Released apps compare the codes, and find the word "album" in the wording."""
        assert self._refusal(api, draft, album=True, cover_file_id=str(uuid4())) == {
            'detail': 'Choose a photo of this album.',
            'code': 'album_invalid_cover',
        }
        with monkeypatch.context() as patch:
            # The lookup finds no anonymous transfer or file request, so only a race gets here.
            patch.setattr(Transfer, 'is_request', True)
            assert self._refusal(api, draft, album=True) == {
                'detail': 'This transfer cannot be a photo album.',
                'code': 'album_not_possible',
            }
        TransferFile.objects.exclude(name='notes.txt').delete()
        assert self._refusal(api, draft, album=True) == {
            'detail': album_choices.NO_PHOTOS_MESSAGE,
            'code': 'album_no_photos',
        }
        albums_on.albums_enabled = False
        albums_on.save()
        assert self._refusal(api, draft, album=True) == {
            'detail': 'Photo albums are not available.',
            'code': 'album_unavailable',
        }

    def test_the_code_when_albums_went_off_after_the_website_ticked_it(self, api, draft, albums_on):
        services.set_album(draft, True)
        albums_on.albums_enabled = False
        albums_on.save()
        for body in ({}, {'album_quality': 'low'}):
            assert self._refusal(api, draft, **body)['code'] == 'album_unavailable'
        assert api.send(draft, album=False).status_code == 200

    @pytest.mark.parametrize(
        'body',
        [
            {'recipients': ['nobody']},
            {'expiry_choice': 'nonsense'},
            {'max_downloads': 0},
            {'title': 'x' * 101},
        ],
        ids=['address', 'expiry', 'downloads', 'title'],
    )
    @pytest.mark.parametrize('as_album', [True, False])
    def test_any_other_refusal_has_no_code(self, api, draft, body, as_album):
        assert self._refusal(api, draft, album=as_album, **body).keys() == {'detail'}

    def test_album_options_without_an_album_and_a_second_send_have_no_code(self, api, draft):
        assert self._refusal(api, draft, album_quality='low').keys() == {'detail'}
        assert api.send(draft).status_code == 200
        assert self._refusal(api, draft, album=True).keys() == {'detail'}

    def test_settings_say_whether_albums_are_available(self, api, client, albums_on):
        assert api.settings().json() == {'albums_available': True}
        albums_on.albums_enabled = False
        albums_on.save()
        assert api.settings().json() == {'albums_available': False}
        assert client.get('/api/ft/settings').status_code == 401

    def test_someone_elses_photo_is_no_cover(self, api, draft, fake_storage, regular_user):
        theirs = Transfer.objects.create(owner=regular_user, status=TransferStatus.DRAFT)
        file = _photo(theirs, fake_storage, 'theirs.jpg')
        response = api.send(draft, album=True, cover_file_id=str(file.pk))
        assert response.json()['detail'] == album_choices.NOT_A_PHOTO_MESSAGE


def _records(user, name) -> list[dict]:
    (exporter,) = [e for e in registry.get_exporters() if e.label == 'file_transfer']
    (kind,) = [r for r in exporter.record_types if r.name == name]
    context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())
    return list(kind.records(context))


class TestExport:
    def test_holds_the_choices_and_what_was_read(self, sent, fake_storage):
        info = {'camera': 'NIKON Z 6', 'f_number': 8.0, 'iso': 100}
        photo = _photo(
            sent,
            fake_storage,
            'a.jpg',
            width=40,
            height=30,
            taken_at='2026-06-14T21:05:00',
            info=info,
            has_location=True,
        )
        _other(sent)
        _set(sent, cover_file=photo, derived_bytes=7)
        (record,) = _records(sent.owner, 'transfers')
        assert record['album'] == {
            'quality': 'both',
            'sort': 'manual',
            'cover_file_id': str(photo.pk),
            'copies_bytes': 7,
        }
        facts = {file['name']: file['photo'] for file in record['files']}
        assert facts['notes.txt'] is None
        assert facts['a.jpg'] == {
            'width': 40,
            'height': 30,
            'taken_at': '2026-06-14T21:05:00',
            'has_location': True,
            'camera': 'NIKON Z 6',
            'lens': None,
            'exposure_time': None,
            'f_number': 8.0,
            'iso': 100,
            'focal_length': None,
            'focal_length_35mm': None,
        }

    def test_the_log_tells_a_zip_of_photos_from_everything(self, sent):
        DownloadEvent.objects.create(transfer=sent, photo_count=12)
        DownloadEvent.objects.create(transfer=sent)
        rows = _records(sent.owner, 'downloads')
        assert [(row['kind'], row['photo_count']) for row in rows] == [
            ('photos_zip', 12),
            ('zip_or_removed_file', None),
        ]


def test_costs_mention_the_copies_once_albums_are_on(funded_user, ft_settings):
    def said() -> str:
        return ' '.join(line.note for line in cost_section(funded_user).lines)

    assert 'smaller copy' not in said()
    ft_settings.albums_enabled = True
    ft_settings.save()
    assert 'A photo album also stores a smaller copy of each photo.' in said()
