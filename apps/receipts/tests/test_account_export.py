"""Receipts' part of "Download your data" (issue #416): the records, the files and what they
cost. Built through the real engine against the fake buckets."""

from datetime import date, timedelta
from decimal import Decimal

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

from ..models import (
    InboxCode,
    Receipt,
    ReceiptCategory,
    ReceiptExport,
    ReceiptPage,
    ReceiptsAccount,
    ReceiptSource,
    ReceiptsSettings,
    ReceiptStatus,
)
from ..services.accounts import get_account
from .factories import create_inbound_email, create_receipt, create_vendor, make_user

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def shop(funded_user, fake_storage):
    """A user with a vendor, a category, a processed receipt, a trashed one and a receipt that
    was emailed."""
    get_account(funded_user)  # seeds the categories
    vendor = create_vendor(funded_user, 'Staples', vetted=True, aliases=('Staples Office',))
    category = ReceiptCategory.objects.filter(user=funded_user).first()
    processed = create_receipt(
        funded_user,
        fake_storage,
        data=b'%PDF-1.4 processed',
        original_filename='staples.pdf',
        content_type='application/pdf',
        status=ReceiptStatus.PROCESSED,
        vendor='Staples',
        vendor_ref=vendor,
        vendor_extracted='STAPLES INC.',
        amount=Decimal('42.10'),
        currency='USD',
        receipt_date=date(2026, 10, 5),
        document_type='receipt',
        document_number='A-1',
        payment_method='VISA 4242',
        category=category,
        notes='Printer paper',
        user_edited_fields=['vendor'],
        ai_result={'raw': 'SECRET AI ANSWER'},
        ai_confidence=0.9,
        processed_at=timezone.now(),
    )
    trashed = create_receipt(
        funded_user,
        fake_storage,
        data=b'%PDF-1.4 trashed',
        original_filename='old.pdf',
        content_type='application/pdf',
        status=ReceiptStatus.NEEDS_REVIEW,
        deleted_at=timezone.now(),
    )
    return processed, trashed


class TestRecords:
    def test_a_receipt_holds_what_the_site_shows_and_the_trash_is_flagged(
        self, funded_user, bucket, shop
    ):
        processed, trashed = shop
        zipped = built(funded_user, bucket, 'receipts')
        records = {row['id']: row for row in zipped.json('receipts/receipts.json')}
        assert set(records) == {str(processed.pk), str(trashed.pk)}
        row = records[str(processed.pk)]
        assert row['vendor'] == 'Staples' and row['vendor_vetted'] is True
        assert row['vendor_id'] == processed.vendor_ref_id
        assert row['vendor_extracted'] == 'STAPLES INC.'
        assert row['amount'] == '42.10' and row['currency'] == 'USD'
        assert row['receipt_date'] == '2026-10-05'
        assert row['document_type'] == 'receipt' and row['document_number'] == 'A-1'
        assert row['payment_method'] == 'VISA 4242'
        assert row['category'] == processed.category.name and row['category_id']
        assert row['notes'] == 'Printer paper'
        assert row['user_edited_fields'] == ['vendor']
        assert row['status'] == 'processed' and row['deleted_at'] is None
        assert row['page_count'] == 1 and len(row['pages']) == 1
        page = row['pages'][0]
        assert page['original_filename'] == 'staples.pdf' and page['file'] is None
        assert records[str(trashed.pk)]['deleted_at'] is not None
        assert records[str(trashed.pk)]['missing_fields'] == ['vendor', 'amount', 'receipt_date']

    def test_nothing_secret_is_in_the_export(self, funded_user, bucket, shop):
        processed, trashed = shop
        zipped = built(funded_user, bucket, 'receipts', json=True, xlsx=True)
        text = all_text(zipped, 'receipts')
        assert 'SECRET AI ANSWER' not in text and 'ai_result' not in text
        for secret in (processed.file_key, trashed.file_key, 'file_key', 'upload_checksum'):
            assert secret not in text
        assert 'users/' not in text  # no storage key

    def test_uploads_still_in_flight_are_not_exported(
        self, funded_user, bucket, shop, fake_storage
    ):
        create_receipt(funded_user, fake_storage, uploaded=False, original_filename='half.pdf')
        zipped = built(funded_user, bucket, 'receipts')
        assert len(zipped.json('receipts/receipts.json')) == 2

    def test_another_users_receipts_are_not_exported(self, funded_user, bucket, shop, fake_storage):
        other = make_user()
        create_receipt(other, fake_storage, vendor='THEIR VENDOR', notes='THEIR NOTES')
        zipped = built(funded_user, bucket, 'receipts')
        assert 'THEIR' not in all_text(zipped, 'receipts')

    def test_categories_inbox_and_inbound_emails(self, funded_user, bucket, shop):
        processed, trashed = shop
        account = get_account(funded_user)
        account.sender_allowlist = ['*@staples.com']
        account.default_currency = 'EUR'
        account.auto_crop_on_upload = False
        account.save()
        email = create_inbound_email(
            funded_user,
            status='forwarding_confirmation',
            forwarding_confirmation_code='123456789',
            forwarding_confirmation_url='https://mail-settings.google.com/x',
            raw_key='receipts/users/x/emails/y.eml',
            envelope_sender='bounce@staples.com',
        )
        Receipt.objects.filter(pk=processed.pk).update(inbound_email=email)
        zipped = built(funded_user, bucket, 'receipts')
        categories = zipped.json('receipts/categories.json')
        assert [c['position'] for c in categories] == sorted(c['position'] for c in categories)
        assert len(categories) == 12
        inbox = zipped.json('receipts/inbox.json')
        code = InboxCode.objects.get(account=account, active=True).code
        assert inbox['address'] == f'receipts+{code}@ziptrigo.com'
        assert inbox['sender_allowlist'] == ['*@staples.com']
        assert inbox['default_currency'] == 'EUR' and inbox['auto_crop_on_upload'] is False
        (mail,) = zipped.json('receipts/inbound_emails.json')
        assert mail['from_address'] == 'orders@staples.com'
        assert mail['envelope_sender'] == 'bounce@staples.com'
        assert mail['receipt_ids'] == [str(processed.pk)]
        text = all_text(zipped, 'receipts')
        assert '123456789' not in text and 'mail-settings.google.com' not in text
        assert '.eml' not in text

    def test_exporting_makes_no_receipts_account(self, user, bucket):
        zipped = built(user, bucket, 'receipts')
        assert zipped.json('receipts/receipts.json') == []
        assert zipped.json('receipts/inbox.json') is None
        assert not ReceiptsAccount.objects.filter(user=user).exists()

    def test_past_exports_are_listed_without_their_files(self, funded_user, bucket, shop):
        ReceiptExport.objects.create(
            user=funded_user,
            status='ready',
            file_count=3,
            total_bytes=300,
            part_count=1,
            price_per_file=3,
            charged_credits=9,
            filters={'summary': ['Last 30 days'], 'params': 'date_range=last_30_days'},
        )
        (row,) = built(funded_user, bucket, 'receipts').json('receipts/exports.json')
        assert row['selection'] == ['Last 30 days']
        assert row['charged_credits'] == 9 and row['layout'] == 'year_vendor'
        assert set(row) >= {'id', 'status', 'file_count', 'created_at', 'expires_at'}

    def test_every_file_matches_its_schema(self, funded_user, bucket, shop):
        zipped = built(funded_user, bucket, 'receipts', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'receipts') == 5
        assert 'receipts/receipts.xlsx' in zipped.names


@pytest.fixture
def stocked(funded_user, fake_storage, shop):
    """`shop` plus a merged receipt of three pages (page 2 shrunk, its original kept), an emailed
    body and a shrunk receipt with its original kept."""
    from ..services.storage import file_key

    processed, trashed = shop
    merged = create_receipt(
        funded_user,
        fake_storage,
        data=b'%PDF-1.4 page one',
        original_filename='long.pdf',
        content_type='application/pdf',
        status=ReceiptStatus.PROCESSED,
        vendor='Costco',
        receipt_date=date(2026, 11, 2),
        page_count=3,
        merge_kind='manual',
        merged_at=timezone.now(),
        first_page_origin={'id': 'x', 'vendor': 'Costco', 'ai_result': {'raw': 'LEAK'}},
    )
    page2_key = file_key(funded_user.pk, 'page2')
    fake_storage.seed(page2_key, b'PAGE2-SHRUNK')
    page2_kept = file_key(funded_user.pk, 'page2-original')
    fake_storage.seed(page2_kept, b'PAGE2-ORIGINAL-BIGGER')
    ReceiptPage.objects.create(
        receipt=merged,
        number=2,
        original_filename='page2.png',
        content_type='image/png',
        file_key=page2_key,
        size_bytes=len(b'PAGE2-SHRUNK'),
        sha256='a' * 64,
        kept_file_key=page2_kept,
        kept_filename='page2-big.jpg',
        kept_content_type='image/jpeg',
        kept_size_bytes=len(b'PAGE2-ORIGINAL-BIGGER'),
        kept_until=timezone.now() + timedelta(days=20),
        shrink={
            'state': 'shrunk',
            'kind': 'bw',
            'from_bytes': 21,
            'to_bytes': 12,
            'at': '2026-12-01T10:00:00+00:00',
        },
        origin={'id': 'y', 'vendor': 'Costco', 'ai_result': {'raw': 'LEAK'}, 'ai_confidence': 0.3},
        image_edit={'quarter': 1, 'fine': 0, 'crop': [0.1, 0.1, 0.5, 0.5]},
    )
    ReceiptPage.objects.create(
        receipt=merged,
        number=3,
        original_filename='page3.png',
        content_type='image/png',
        file_key=file_key(funded_user.pk, 'page3'),
        size_bytes=5,
    )
    fake_storage.seed(file_key(funded_user.pk, 'page3'), b'PAGE3')
    body = create_receipt(
        funded_user,
        fake_storage,
        data=b'<html><body>Thanks for your order, total $10.00 ....</body></html>',
        original_filename='',
        content_type='text/html',
        source=ReceiptSource.EMAIL,
        vendor='Etsy',
    )
    shrunk_kept = file_key(funded_user.pk, 'shrunk-original')
    fake_storage.seed(shrunk_kept, b'THE-ORIGINAL')
    shrunk = create_receipt(
        funded_user,
        fake_storage,
        data=b'SMALL',
        original_filename='scan.pdf',
        content_type='application/pdf',
        vendor='',
        kept_file_key=shrunk_kept,
        kept_filename='scan-huge.pdf',
        kept_content_type='application/pdf',
        kept_size_bytes=len(b'THE-ORIGINAL'),
        kept_until=timezone.now() + timedelta(days=5),
    )
    return processed, trashed, merged, body, shrunk


class TestFilesPlan:
    def test_every_stored_file_is_offered_with_its_price(self, funded_user, stocked):
        offer = plan(funded_user, 'receipts')
        assert offer.price_per_file == 3
        refs = {entry.ref: entry for entry in offer.entries}
        processed, trashed, merged, body, shrunk = stocked
        assert set(refs) == {
            f'receipt:{processed.pk}:1',
            f'receipt:{trashed.pk}:1',
            f'receipt:{merged.pk}:1',
            f'receipt:{merged.pk}:2',
            f'receipt:{merged.pk}:3',
            f'receipt:{body.pk}:1',
            f'receipt:{shrunk.pk}:1',
        }
        assert all(entry.kind == 'current' for entry in offer.entries)
        assert refs[f'receipt:{merged.pk}:2'].size_bytes == len(b'PAGE2-SHRUNK')
        assert refs[f'receipt:{merged.pk}:2'].path == (
            'Costco/Page 2 of 3 - 2026-11-02 - page2.png'
        )
        assert refs[f'receipt:{trashed.pk}:1'].path == '_Trash/No vendor/undated - old.pdf'
        # An emailed body has no name: it is called what the site calls it.
        assert refs[f'receipt:{body.pk}:1'].path == 'Etsy/undated - email.html'

    def test_a_vendor_is_one_folder_and_never_one_of_the_special_ones(
        self, funded_user, fake_storage, stocked
    ):
        slashed = create_receipt(funded_user, fake_storage, vendor='AC/DC \\ Ltd')
        looks_like_trash = create_receipt(funded_user, fake_storage, vendor='_Trash')
        looks_like_originals = create_receipt(funded_user, fake_storage, vendor='_ORIGINALS')
        plain = create_receipt(funded_user, fake_storage, vendor='Trash')
        paths = {entry.ref: entry.path for entry in plan(funded_user, 'receipts').entries}

        def folders(receipt):
            return paths[f'receipt:{receipt.pk}:1'].split('/')[:-1]

        assert folders(slashed) == ['AC_DC _ Ltd']
        assert folders(looks_like_trash) == ['_Trash (1)']
        assert folders(looks_like_originals) == ['_ORIGINALS (1)']
        assert folders(plain) == ['Trash']  # only the underscore names are special
        assert folders(stocked[1]) == ['_Trash', 'No vendor']
        # Kept originals sit under `_Originals/<vendor>`, the vendor still just one folder.
        kept = {e.ref: e.path for e in plan(funded_user, 'receipts', originals=True).entries}
        assert kept[f'receipt:{stocked[4].pk}:1:original'].split('/')[:2] == [
            '_Originals',
            'No vendor',
        ]

    def test_kept_originals_are_a_kind_of_their_own(self, funded_user, stocked):
        processed, trashed, merged, body, shrunk = stocked
        offer = plan(funded_user, 'receipts', current=False, originals=True)
        assert {(entry.ref, entry.kind) for entry in offer.entries} == {
            (f'receipt:{merged.pk}:2:original', 'original'),
            (f'receipt:{shrunk.pk}:1:original', 'original'),
        }
        sizes = {entry.ref: entry.size_bytes for entry in offer.entries}
        assert sizes[f'receipt:{shrunk.pk}:1:original'] == len(b'THE-ORIGINAL')
        both = plan(funded_user, 'receipts', current=True, originals=True)
        assert len(both.entries) == 9

    def test_a_frozen_account_still_plans_its_files(self, funded_user, stocked, freeze):
        assert len(plan(funded_user, 'receipts').entries) == 7

    def test_the_price_follows_the_setting_and_zero_is_free(self, funded_user, stocked):
        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        assert plan(funded_user, 'receipts').price_per_file == 0

    def test_the_plan_does_not_depend_on_how_many_receipts_there_are(
        self, funded_user, fake_storage, stocked
    ):
        plan(funded_user, 'receipts')  # the first call makes the settings row
        with CaptureQueriesContext(connection) as few:
            plan(funded_user, 'receipts')
        for number in range(15):
            create_receipt(funded_user, fake_storage, vendor=f'V{number}')
        with CaptureQueriesContext(connection) as many:
            plan(funded_user, 'receipts')
        assert len(many) == len(few)

    def test_the_records_cost_a_constant_number_of_queries(
        self, funded_user, fake_storage, stocked
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'receipts']
        receipts = next(t for t in exporter.record_types if t.name == 'receipts')
        context = registry.ExportContext(
            user=funded_user, export_id='x', as_of=timezone.now(), paths={}
        )
        with CaptureQueriesContext(connection) as few:
            list(receipts.records(context))
        for number in range(25):
            create_receipt(funded_user, fake_storage, vendor=f'V{number}')
        with CaptureQueriesContext(connection) as many:
            assert len(list(receipts.records(context))) == 30
        assert len(many) == len(few)


class TestFilesInTheExport:
    def start_and_build(self, user, bucket, **options):
        options.setdefault('files', True)
        options.setdefault('apps', ('receipts',))
        return build_export(user, bucket, 'receipts', **options)

    def test_files_are_charged_written_and_found_by_the_records(self, funded_user, bucket, stocked):
        balance = get_balance(funded_user)
        export, zipped = self.start_and_build(funded_user, bucket)
        assert export.file_count == 7 and export.charged_credits == 21
        assert get_balance(funded_user) == balance - 21
        spent = CreditTransaction.objects.filter(user=funded_user, amount__lt=0).latest('pk')
        assert spent.source == 'receipts' and spent.amount == -21
        assert spent.description == 'Data export: 7 Receipts file(s)'
        processed, trashed, merged, body, shrunk = stocked
        by_id = {row['id']: row for row in zipped.json('receipts/receipts.json')}
        merged_pages = by_id[str(merged.pk)]['pages']
        assert [page['number'] for page in merged_pages] == [1, 2, 3]
        for page in merged_pages:
            assert page['file'] and zipped.names[f'receipts/{page["file"]}']
        assert zipped.names[f'receipts/{merged_pages[1]["file"]}'] == b'PAGE2-SHRUNK'
        assert merged_pages[1]['original']['file'] is None  # originals were not ticked
        assert merged_pages[1]['shrink']['state'] == 'shrunk'
        assert merged_pages[1]['image_edit']['quarter'] == 1
        assert zipped.names[f'receipts/{by_id[str(processed.pk)]["pages"][0]["file"]}'] == (
            b'%PDF-1.4 processed'
        )
        # The manifest checksums them and says each one's app.
        files = [
            e for e in zipped.manifest['files'] if e['app'] == 'receipts' and e['kind'] == 'current'
        ]
        assert len(files) == 7

    def test_kept_originals_are_written_when_ticked_and_cost_the_same(
        self, funded_user, bucket, stocked
    ):
        export, zipped = self.start_and_build(funded_user, bucket, current=True, originals=True)
        assert export.file_count == 9 and export.charged_credits == 27
        processed, trashed, merged, body, shrunk = stocked
        by_id = {row['id']: row for row in zipped.json('receipts/receipts.json')}
        original = by_id[str(shrunk.pk)]['pages'][0]['original']
        assert original['filename'] == 'scan-huge.pdf'
        assert zipped.names[f'receipts/{original["file"]}'] == b'THE-ORIGINAL'
        assert original['file'].startswith('files/_Originals/')
        page2 = by_id[str(merged.pk)]['pages'][1]['original']
        assert zipped.names[f'receipts/{page2["file"]}'] == b'PAGE2-ORIGINAL-BIGGER'

    def test_only_originals_leaves_the_current_files_out(self, funded_user, bucket, stocked):
        export, zipped = self.start_and_build(funded_user, bucket, current=False, originals=True)
        assert export.file_count == 2
        by_id = {row['id']: row for row in zipped.json('receipts/receipts.json')}
        processed = stocked[0]
        assert by_id[str(processed.pk)]['pages'][0]['file'] is None

    def test_a_merged_receipts_origin_has_no_raw_ai_answer(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'receipts')
        text = all_text(zipped, 'receipts')
        assert 'LEAK' not in text and 'ai_confidence' not in text
        merged = {r['id']: r for r in zipped.json('receipts/receipts.json')}[str(stocked[2].pk)]
        assert merged['pages'][0]['merged_from'] == {'id': 'x', 'vendor': 'Costco'}
        assert merged['pages'][1]['merged_from']['vendor'] == 'Costco'

    def test_without_the_files_ticked_nothing_is_charged(self, funded_user, bucket, stocked):
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'receipts')
        assert export.charged_credits == 0 and get_balance(funded_user) == balance
        assert not [n for n in zipped.names if n.startswith('receipts/files/')]

    def test_not_enough_credits_charges_nothing_and_creates_no_export(
        self, user, bucket, fake_storage, stocked
    ):
        from apps.core.models import AccountExport
        from apps.core.services.account_export.errors import NotEnoughCreditsError

        funded = stocked[0].user
        balance = get_balance(funded)
        spend = balance - 5  # leave 5: seven files cost 21
        spend_credits(funded, spend, description='drain', source='test')
        with registry.registered(*[e for e in registry.get_exporters() if e.label == 'receipts']):
            with pytest.raises(NotEnoughCreditsError):
                start(funded, files=True, apps=('receipts',))
        assert get_balance(funded) == 5
        assert not AccountExport.objects.filter(user=funded).exists()

    def test_a_file_that_is_gone_is_skipped_and_refunded(
        self, funded_user, bucket, stocked, fake_storage
    ):
        processed = stocked[0]
        del fake_storage.objects[processed.file_key]
        balance = get_balance(funded_user)
        export, zipped = self.start_and_build(funded_user, bucket)
        assert get_balance(funded_user) == balance - 21 + 3
        refund = CreditTransaction.objects.filter(user=funded_user, type='refund').latest('pk')
        assert refund.source == 'receipts' and refund.amount == 3
        assert zipped.manifest['apps']['receipts']['files'] == {'count': 6, 'skipped': 1}
        by_id = {row['id']: row for row in zipped.json('receipts/receipts.json')}
        # The record still names where the file would have been: it was planned. It was not written.
        path = by_id[str(processed.pk)]['pages'][0]['file']
        assert path is None or f'receipts/{path}' not in zipped.names

    def test_a_frozen_account_still_exports_its_files(self, funded_user, bucket, stocked, freeze):
        export, zipped = self.start_and_build(funded_user, bucket)
        assert export.file_count == 7
        assert any(n.startswith('receipts/files/') for n in zipped.names)
        assert zipped.json('receipts/inbox.json')['storage_paused'] is True

    def test_a_zero_price_makes_files_free(self, funded_user, bucket, stocked):
        ReceiptsSettings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        balance = get_balance(funded_user)
        export, _ = self.start_and_build(funded_user, bucket)
        assert export.charged_credits == 0 and get_balance(funded_user) == balance

    def test_the_xlsx_has_a_sheet_per_record_type(self, funded_user, bucket, stocked):
        import io

        from openpyxl import load_workbook

        zipped = built(funded_user, bucket, 'receipts', json=False, xlsx=True)
        workbook = load_workbook(io.BytesIO(zipped.names['receipts/receipts.xlsx']))
        assert workbook.sheetnames == [
            'receipts',
            'categories',
            'inbox',
            'inbound_emails',
            'exports',
        ]
        header = [cell.value for cell in workbook['receipts'][1]]
        assert header[:3] == ['id', 'status', 'failure_reason'] and 'pages' in header
        assert workbook['receipts'].max_row == 6  # the header and five receipts
