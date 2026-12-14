"""QR Codes' part of "Download your data" (issue #416): the records, the generated pictures and
what is held back, built through the real engine against the fake bucket."""

import io
import struct
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from PIL import Image

from apps.core import account_export as registry
from apps.core.tests.account_export.app_support import (  # noqa: F401
    all_text,
    assert_matches_schemas,
    bucket,
    built,
    export_bucket,
)

from ..account_export.images import MAX_SIDE_PX, PicturePaths, drawable, image_path
from ..models import QRCode, QRShareRecipient, QRShareReport
from .share_support import make_link, make_qrcode, make_report, make_user

pytestmark = [pytest.mark.django_db]

PNG_MAGIC = b'\x89PNG\r\n\x1a\n'


@pytest.fixture
def stocked(user):
    """A tracked code, a plain one, a deleted one and a taken-down one, with links and a report."""
    tracked = make_qrcode(
        user,
        name='Shop door',
        content='https://example.com/long',
        original_url='https://example.com/long',
        use_url_shortening=True,
        short_code='abcd1234',
        size=8,
        border=2,
        error_correction='H',
        foreground_color='#112233',
        background_color='transparent',
        scan_count=7,
        last_scanned_at=timezone.now(),
    )
    plain = make_qrcode(user, name='Wifi', content='WIFI:S:home;;', qr_type='text')
    deleted = make_qrcode(user, name='Old poster', deleted_at=timezone.now())
    removed = make_qrcode(
        user,
        name='Removed',
        taken_down_at=timezone.now(),
        takedown_reason='It broke the rules',
        takedown_internal_note='STAFF ONLY NOTE',
    )
    link = make_link(tracked, label='for Sam', expires_at=timezone.now() + timedelta(days=3))
    revoked = make_link(tracked, revoked_at=timezone.now())
    QRShareRecipient.objects.create(link=link, email='sam@example.com', last_sent_at=timezone.now())
    make_report(tracked, link, details='REPORTER SECRET', reporter_email='rep@example.com')
    return {
        'tracked': tracked,
        'plain': plain,
        'deleted': deleted,
        'removed': removed,
        'link': link,
        'revoked': revoked,
    }


class TestRecords:
    def test_a_code_holds_what_the_dashboard_shows(self, user, bucket, stocked):
        zipped = built(user, bucket, 'qr_code')
        rows = {row['name']: row for row in zipped.json('qr_code/qr_codes.json')}
        assert set(rows) == {'Shop door', 'Wifi', 'Old poster', 'Removed'}
        row = rows['Shop door']
        assert row['id'] == str(stocked['tracked'].pk)
        assert (row['qr_type'], row['content']) == ('url', 'https://example.com/long')
        assert row['use_url_shortening'] is True and row['short_code'] == 'abcd1234'
        assert row['redirect_url'].endswith('/go/abcd1234')
        assert row['original_url'] == 'https://example.com/long'
        assert (row['size'], row['border'], row['error_correction']) == (8, 2, 'H')
        assert (row['foreground_color'], row['background_color']) == ('#112233', 'transparent')
        assert row['scan_count'] == 7 and row['last_scanned_at']
        assert row['has_active_link'] is True and row['taken_down'] is False
        assert row['takedown_reason'] is None and row['deleted_at'] is None
        plain = rows['Wifi']
        assert plain['use_url_shortening'] is False and plain['redirect_url'] is None
        assert plain['has_active_link'] is False

    def test_a_deleted_code_is_flagged_and_a_taken_down_one_has_its_reason(
        self, user, bucket, stocked
    ):
        rows = {
            row['name']: row for row in built(user, bucket, 'qr_code').json('qr_code/qr_codes.json')
        }
        assert rows['Old poster']['deleted_at'] is not None
        removed = rows['Removed']
        assert removed['taken_down'] is True and removed['takedown_reason'] == 'It broke the rules'
        assert removed['has_active_link'] is False

    def test_share_links_have_their_code_and_address_in_full(self, user, bucket, stocked):
        rows = {
            row['id']: row
            for row in built(user, bucket, 'qr_code').json('qr_code/share_links.json')
        }
        link = rows[str(stocked['link'].pk)]
        assert link['code'] == stocked['link'].code
        assert link['url'].endswith(f'/q/{link["code"]}')
        assert link['qr_id'] == str(stocked['tracked'].pk)
        assert link['label'] == 'for Sam' and link['active'] is True and link['state'] == 'active'
        (recipient,) = link['recipients']
        assert recipient['email'] == 'sam@example.com' and recipient['last_sent_at']
        revoked = rows[str(stocked['revoked'].pk)]
        assert revoked['state'] == 'revoked' and revoked['active'] is False
        assert revoked['recipients'] == []

    def test_nothing_secret_or_staff_is_in_the_export(self, user, bucket, stocked):
        zipped = built(user, bucket, 'qr_code', json=True, xlsx=True)
        text = all_text(zipped, 'qr_code')
        for secret in (
            'STAFF ONLY NOTE',
            'internal_note',
            'REPORTER SECRET',
            'rep@example.com',
            '203.0.113.9',
            'reporter_ip',
            'image_file',
            'x.png',
            'taken_down_by',
        ):
            assert secret not in text, secret
        assert QRShareReport.objects.count() == 1  # held, not exported
        readme = zipped.text('README.txt')
        assert 'reports other people made about a QR code' in readme

    def test_other_users_codes_are_not_in_it(self, user, bucket, stocked):
        other = make_user()
        theirs = make_qrcode(other, name='THEIR CODE', content='THEIR CONTENT')
        make_link(theirs, label='THEIR LINK')
        zipped = built(user, bucket, 'qr_code')
        assert 'THEIR' not in all_text(zipped, 'qr_code')
        assert not any('THEIR' in name for name in zipped.paths())

    def test_a_user_with_no_codes_gets_empty_files(self, user, bucket):
        zipped = built(user, bucket, 'qr_code')
        assert zipped.json('qr_code/qr_codes.json') == []
        assert zipped.json('qr_code/share_links.json') == []
        assert not [name for name in zipped.paths() if name.startswith('qr_code/images/')]

    def test_every_file_matches_its_schema(self, user, bucket, stocked):
        zipped = built(user, bucket, 'qr_code', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'qr_code') == 2
        assert 'qr_code/qr_code.xlsx' in zipped.names


class TestPictures:
    def test_every_code_has_a_png_where_its_record_says(self, user, bucket, stocked):
        zipped = built(user, bucket, 'qr_code')
        rows = zipped.json('qr_code/qr_codes.json')
        assert len(rows) == 4
        for row in rows:
            path = f'qr_code/{row["image"]}'
            data = zipped.names[path]
            assert data.startswith(PNG_MAGIC) and len(data) > 0
            with Image.open(io.BytesIO(data)) as picture:
                picture.verify()
            assert row['id'][:8] in path
        images = [name for name in zipped.paths() if name.startswith('qr_code/images/')]
        assert len(images) == 4

    def test_a_deleted_codes_picture_is_in_the_trash_folder(self, user, bucket, stocked):
        rows = {
            row['name']: row for row in built(user, bucket, 'qr_code').json('qr_code/qr_codes.json')
        }
        assert rows['Old poster']['image'].startswith('images/_Trash/')
        assert rows['Wifi']['image'].startswith('images/') and '_Trash' not in rows['Wifi']['image']

    def test_the_pictures_come_whatever_the_formats(self, user, bucket, stocked):
        zipped = built(user, bucket, 'qr_code', json=False, xlsx=True)
        assert 'qr_code/qr_codes.json' not in zipped.names
        assert len([n for n in zipped.paths() if n.startswith('qr_code/images/')]) == 4

    def test_the_picture_is_the_one_the_site_draws(self, user, bucket, stocked):
        from ..services import QRCodeGenerator

        zipped = built(user, bucket, 'qr_code')
        row = next(r for r in zipped.json('qr_code/qr_codes.json') if r['name'] == 'Shop door')
        assert zipped.names[f'qr_code/{row["image"]}'] == QRCodeGenerator.render_png(
            stocked['tracked']
        )

    def test_two_codes_with_one_name_get_two_files(self, user, bucket):
        make_qrcode(user, name='Same')
        make_qrcode(user, name='Same')
        zipped = built(user, bucket, 'qr_code')
        rows = zipped.json('qr_code/qr_codes.json')
        assert len({row['image'] for row in rows}) == 2
        assert all(f'qr_code/{row["image"]}' in zipped.names for row in rows)

    def test_a_name_with_slashes_and_a_long_name_stay_one_clean_file(self, user, bucket):
        make_qrcode(user, name='a/b\\c: "d"?' + 'x' * 400)
        zipped = built(user, bucket, 'qr_code')
        (row,) = zipped.json('qr_code/qr_codes.json')
        assert f'qr_code/{row["image"]}' in zipped.names
        assert row['image'].count('/') == 1 and row['image'].endswith('.png')
        assert row['id'][:8] in row['image']

    def test_the_path_is_what_the_record_computes(self, user, stocked):
        assert image_path(stocked['tracked']).startswith('images/Shop door - ')

    def test_a_picture_that_fails_unexpectedly_is_reported_partial_and_the_rest_written(
        self, user, bucket, stocked, monkeypatch
    ):
        from ..services import QRCodeGenerator

        real = QRCodeGenerator.render_png

        def broken(qrcode):
            if qrcode.name == 'Wifi':
                raise ValueError('cannot draw')
            return real(qrcode)

        monkeypatch.setattr(QRCodeGenerator, 'render_png', staticmethod(broken))
        export, zipped = _build(user, bucket)
        assert export.status == 'ready'
        assert len([n for n in zipped.paths() if n.startswith('qr_code/images/')]) == 3
        assert zipped.manifest['apps']['qr_code']['status'] == 'partial'
        assert 'generated files could not be written' in zipped.text('README.txt')

    def test_a_code_too_big_to_draw_has_a_null_image_and_is_never_drawn(
        self, user, bucket, stocked, monkeypatch
    ):
        from ..services import QRCodeGenerator

        make_qrcode(user, name='Huge', size=MAX_SIDE_PX, border=20)
        drawn = []
        real = QRCodeGenerator.render_png

        def spy(qrcode):
            drawn.append(qrcode.name)
            return real(qrcode)

        monkeypatch.setattr(QRCodeGenerator, 'render_png', staticmethod(spy))
        export, zipped = _build(user, bucket)
        rows = {r['name']: r for r in zipped.json('qr_code/qr_codes.json')}
        assert export.status == 'ready' and rows['Huge']['image'] is None
        assert 'Huge' not in drawn and drawn  # skipped before drawing; the others were drawn
        images = [n for n in zipped.paths() if n.startswith('qr_code/images/')]
        assert len(images) == 4 and all(
            f'qr_code/{r["image"]}' in zipped.names for r in rows.values() if r['image']
        )
        assert zipped.manifest['apps']['qr_code']['status'] == 'ok'

    def test_colours_the_site_would_not_accept_make_the_code_undrawable(self, user, bucket):
        make_qrcode(user, name='Bad colour', foreground_color='not-a-colour')
        make_qrcode(user, name='Fine')
        zipped = built(user, bucket, 'qr_code')
        rows = {r['name']: r for r in zipped.json('qr_code/qr_codes.json')}
        assert rows['Bad colour']['image'] is None and rows['Fine']['image']
        assert len([n for n in zipped.paths() if n.startswith('qr_code/images/')]) == 1

    def test_the_biggest_code_the_site_accepts_is_drawn(self, user, bucket):
        import random
        import time

        random.seed(3)
        content = ''.join(
            random.choice('abcdefghijklmnopqrstuvwxyz0123456789') for _ in range(1000)
        )
        biggest = make_qrcode(
            user, name='Biggest', content=content, error_correction='H', size=50, border=20
        )
        assert drawable(biggest)
        started = time.monotonic()
        zipped = built(user, bucket, 'qr_code')
        assert time.monotonic() - started < 30
        (row,) = zipped.json('qr_code/qr_codes.json')
        data = zipped.names[f'qr_code/{row["image"]}']
        assert data.startswith(PNG_MAGIC)
        width, height = struct.unpack('>II', data[16:24])  # the PNG header
        assert width == height > 10_000

    def test_names_that_differ_only_in_case_never_get_the_same_path(self, user, bucket):
        import uuid

        make_qrcode(user, pk=uuid.UUID('abcdef01-0000-4000-8000-000000000001'), name='Same')
        make_qrcode(user, pk=uuid.UUID('abcdef01-0000-4000-8000-000000000002'), name='SAME')
        zipped = built(user, bucket, 'qr_code')
        rows = zipped.json('qr_code/qr_codes.json')
        paths = [r['image'] for r in rows]
        assert len({p.casefold() for p in paths}) == 2
        assert all(f'qr_code/{p}' in zipped.names for p in paths)
        assert len([n for n in zipped.paths() if n.startswith('qr_code/images/')]) == 2

    def test_the_paths_depend_only_on_the_codes_so_both_streams_agree(self, user):
        import uuid

        codes = [
            make_qrcode(user, pk=uuid.UUID(f'abcdef01-0000-4000-8000-00000000000{n}'), name=name)
            for n, name in enumerate(('X', 'x', 'Y'), start=1)
        ]

        def walk():
            paths = PicturePaths()
            return [paths.assign(code) for code in codes]

        first = walk()
        assert first == walk()
        assert first[0] == image_path(codes[0]) and first[1] != first[0]
        assert len({p.casefold() for p in first if p}) == 3

    def test_the_picture_is_generated_lazily_one_at_a_time(self, user, stocked):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'qr_code']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())
        assert exporter.extra_files is not None
        files = exporter.extra_files(context)
        first = next(iter(files))
        assert isinstance(first.chunks, bytes) and first.chunks.startswith(PNG_MAGIC)


def _build(user, bucket):
    from apps.core.tests.account_export.app_support import build_export

    return build_export(user, bucket, 'qr_code')


class TestExporter:
    def test_it_has_no_files_and_no_price(self):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'qr_code']
        assert exporter.has_files is False and exporter.extra_files is not None
        assert {r.name for r in exporter.record_types} == {'qr_codes', 'share_links'}

    def test_the_number_of_queries_does_not_grow_with_the_data(self, user, stocked):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'qr_code']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())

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
        for number in range(20):
            code = make_qrcode(user, name=f'Extra {number}')
            link = make_link(code)
            QRShareRecipient.objects.create(link=link, email=f'p{number}@example.com')
        assert count() == few
        assert QRCode.objects.filter(created_by=user).count() == 24
