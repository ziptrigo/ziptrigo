"""W-9 Tracker's part of "Download your data" (issue #416): the records, the files and what they
cost, built through the real engine against the fake buckets. The point of most of it: a W-9
holds a taxpayer ID, so nothing but its last four digits ever leaves the site."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing.models import CreditTransaction
from apps.billing.services import get_balance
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
from apps.vendors.models import Vendor

from ..models import (
    Decision,
    W9Account,
    W9Contact,
    W9Decision,
    W9Export,
    W9InboundEmail,
    W9InboundMessage,
    W9InboxCode,
    W9NotNeeded,
    W9Request,
    W9Settings,
    W9Share,
    W9ShareDownload,
    W9ShareRecipient,
    W9VendorEmail,
)
from ..services.accounts import get_account
from .conftest import create_w9

pytestmark = [pytest.mark.django_db]

WHOLE_EIN = '12-3456789'


@pytest.fixture
def northwind(funded_user):
    return Vendor.objects.create(user=funded_user, name='Northwind', vetted_at=timezone.now())


@pytest.fixture
def stocked(funded_user, fake_storage, northwind):
    """Two W-9s (one with a whole taxpayer ID typed where it must not be, as legacy data could
    hold it), one in the Trash, a share, a request, a decision and the rest."""
    ready = create_w9(
        funded_user,
        fake_storage,
        data=b'%PDF-1.4 NORTHWIND FILE',
        vendor=northwind,
        status='ready',
        legal_name='Northwind LLC',
        business_name=f'Northwind {WHOLE_EIN} Trading',
        tax_classification='llc',
        llc_tax_class='s',
        address='1 Main St\nAustin TX 78701-1234',
        tin_type='ein',
        tin_last4='6789',
        signed_on=date(2026, 3, 4),
        form_revision='March 2024',
        notes='Sent in March',
        user_edited_fields=['legal_name'],
        original_filename=f'w9_{WHOLE_EIN}.pdf',
        source='email',
        email_from='bill@northwind.example',
        email_from_authenticated=True,
        sent_at=timezone.now(),
        sent_note='By post',
        upload_checksum_sha256='CHECKSUM-SECRET',
        sha256='b' * 64,
    )
    trashed = create_w9(
        funded_user,
        fake_storage,
        data=b'%PDF-1.4 TRASHED FILE',
        original_filename='old.pdf',
        deleted_at=timezone.now(),
    )
    W9Decision.objects.create(
        user=funded_user,
        vendor=northwind,
        tax_year=2026,
        decision=Decision.NEEDED,
        note='Over 600',
        decided_at=timezone.now(),
    )
    W9NotNeeded.objects.create(user=funded_user, vendor=northwind)
    W9Contact.objects.create(user=funded_user, name='Pat Ledger', email='pat@books.example')
    share = W9Share.objects.create(
        user=funded_user,
        message='Here you go',
        expires_at=timezone.now() + timedelta(days=14),
    )
    share.forms.add(ready)
    recipient = W9ShareRecipient.objects.create(
        share=share, email='pat@books.example', last_sent_at=timezone.now()
    )
    W9ShareDownload.objects.create(
        share=share,
        form=ready,
        label='Northwind - Northwind LLC',
        email=recipient.email,
        ip='203.0.113.77',
    )
    request = W9Request.objects.create(
        user=funded_user,
        vendor=northwind,
        vendor_name='Northwind',
        email='ap@northwind.example',
        message='Please send your W-9',
        expires_at=timezone.now() + timedelta(days=30),
    )
    W9VendorEmail.objects.create(user=funded_user, vendor=northwind, email='ap@northwind.example')
    return ready, trashed, share, request


class TestRecords:
    def test_a_w9_holds_what_the_page_shows_and_never_a_whole_taxpayer_id(
        self, funded_user, bucket, stocked, northwind
    ):
        ready, trashed, share, request = stocked
        zipped = built(funded_user, bucket, 'w9', json=True, xlsx=True)
        rows = {row['id']: row for row in zipped.json('w9/forms.json')}
        row = rows[str(ready.pk)]
        assert row['legal_name'] == 'Northwind LLC'
        assert row['tax_classification'] == 'llc' and row['llc_tax_class'] == 's'
        assert row['tin_type'] == 'ein' and row['tin_last4'] == '6789'
        assert row['vendor'] == 'Northwind' and row['vendor_id'] == northwind.pk
        assert row['signed_on'] == '2026-03-04' and row['form_revision'] == 'March 2024'
        assert row['address'] == '1 Main St\nAustin TX 78701-1234'  # a ZIP+4 stays
        assert row['sent_note'] == 'By post' and row['sent_at']
        assert row['source'] == 'email' and row['email_from'] == 'bill@northwind.example'
        assert row['user_edited_fields'] == ['legal_name']
        assert row['reading'] == {'credits_charged': 0, 'refunded': False, 'never_read': True}
        assert rows[str(trashed.pk)]['deleted_at'] is not None
        # No whole taxpayer ID anywhere: masked where it was typed (a name, a file name).
        text = all_text(zipped, 'w9')
        assert WHOLE_EIN not in text and '123456789' not in text
        assert row['business_name'] == 'Northwind ••6789 Trading'
        assert row['original_filename'] == 'w9_••6789.pdf'

    def test_tin_last4_is_cut_to_four_digits_whatever_is_stored(self, funded_user, bucket, stocked):
        from ..models import W9Form

        W9Form.objects.filter(pk=stocked[0].pk).update(tin_last4='123456789')
        zipped = built(funded_user, bucket, 'w9')
        row = {r['id']: r for r in zipped.json('w9/forms.json')}[str(stocked[0].pk)]
        assert row['tin_last4'] == '6789' and '123456789' not in all_text(zipped, 'w9')

    def test_nothing_secret_is_in_the_export(self, funded_user, bucket, stocked):
        ready, trashed, share, request = stocked
        zipped = built(funded_user, bucket, 'w9', json=True, xlsx=True)
        text = all_text(zipped, 'w9')
        for secret in (
            ready.file_key,
            'CHECKSUM-SECRET',
            'b' * 64,
            '203.0.113.77',
            'file_key',
            'attempt_id',
            'zip_key',
            'users/',
        ):
            assert secret not in text, secret
        assert '"ip"' not in text

    def test_decisions_marks_contacts_and_vendor_emails(
        self, funded_user, bucket, stocked, northwind
    ):
        zipped = built(funded_user, bucket, 'w9')
        (decision,) = zipped.json('w9/decisions.json')
        assert decision['tax_year'] == 2026 and decision['decision'] == 'needed'
        assert decision['note'] == 'Over 600' and decision['vendor_id'] == northwind.pk
        (mark,) = zipped.json('w9/not_needed.json')
        assert mark['vendor'] == 'Northwind'
        (contact,) = zipped.json('w9/contacts.json')
        assert (contact['name'], contact['email']) == ('Pat Ledger', 'pat@books.example')
        (vendor_email,) = zipped.json('w9/vendor_emails.json')
        assert vendor_email['email'] == 'ap@northwind.example'

    def test_a_share_has_its_link_in_full_its_people_and_downloads_without_ips(
        self, funded_user, bucket, stocked
    ):
        ready, trashed, share, request = stocked
        zipped = built(funded_user, bucket, 'w9')
        (row,) = zipped.json('w9/shares.json')
        assert row['code'] == share.code
        assert (
            row['url'].startswith('http')
            and row['url'].endswith(f'/w9s/{share.code}')
            and row['state'] == 'active'
        )
        assert row['form_ids'] == [str(ready.pk)] and row['message'] == 'Here you go'
        assert [r['email'] for r in row['recipients']] == ['pat@books.example']
        (download,) = row['downloads']
        assert download['email'] == 'pat@books.example' and download['form_id'] == str(ready.pk)
        assert set(download) == {'form_id', 'is_zip', 'label', 'email', 'created_at'}

    def test_share_children_are_loaded_without_the_columns_that_are_never_exported(
        self, funded_user, stocked
    ):
        # Structural, not by omission: the IP of a download is not even read from the database.
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'w9']
        (record_type,) = [r for r in exporter.record_types if r.name == 'shares']
        context = registry.ExportContext(
            user=funded_user, export_id='x', as_of=timezone.now(), paths={}
        )
        with CaptureQueriesContext(connection) as captured:
            assert len(list(record_type.records(context))) == 1
        downloads = [q['sql'] for q in captured if 'w9_w9sharedownload' in q['sql']]
        assert downloads and not any('"ip"' in sql for sql in downloads)

    def test_a_requests_form_is_named_only_when_it_is_in_forms_json(
        self, funded_user, bucket, fake_storage, stocked, northwind
    ):
        ready, trashed, share, request = stocked
        in_flight = create_w9(funded_user, fake_storage, uploaded=False)
        pending = W9Request.objects.create(
            user=funded_user,
            vendor=northwind,
            vendor_name='Northwind',
            form=in_flight,
            expires_at=timezone.now() + timedelta(days=30),
        )
        done = W9Request.objects.create(
            user=funded_user,
            vendor=northwind,
            vendor_name='Northwind',
            form=ready,
            fulfilled_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=30),
        )
        zipped = built(funded_user, bucket, 'w9')
        forms = {row['id'] for row in zipped.json('w9/forms.json')}
        by_id = {row['id']: row for row in zipped.json('w9/requests.json')}
        assert str(in_flight.pk) not in forms
        assert by_id[str(pending.pk)]['form_id'] is None
        assert str(ready.pk) in forms
        assert by_id[str(done.pk)]['form_id'] == str(ready.pk)
        assert by_id[str(request.pk)]['form_id'] is None

    def test_a_request_has_its_link_in_full_and_its_state(self, funded_user, bucket, stocked):
        ready, trashed, share, request = stocked
        (row,) = built(funded_user, bucket, 'w9').json('w9/requests.json')
        assert row['code'] == request.code and row['url'].endswith(f'/w9r/{request.code}')
        assert row['state'] == 'open' and row['vendor_name'] == 'Northwind'
        assert row['email'] == 'ap@northwind.example' and row['message'] == 'Please send your W-9'

    def test_inbox_inbound_emails_and_exports(self, funded_user, bucket, stocked):
        ready, trashed, share, request = stocked
        account = get_account(funded_user)
        account.sender_allowlist = ['*@northwind.example']
        account.save()
        W9InboxCode.issue(account)
        message = W9InboundMessage.objects.create(s3_key='w9/inbound/abc', failed_key='w9/failed/x')
        email = W9InboundEmail.objects.create(
            user=funded_user,
            message=message,
            recipient='w9+x@ziptrigo.com',
            from_address='bill@northwind.example',
            envelope_sender='bounce@northwind.example',
            subject=f'W-9 for {WHOLE_EIN}',
            status='accepted',
            note='1 of 2 files skipped',
        )
        from ..models import W9Form

        W9Form.objects.filter(pk=ready.pk).update(inbound_email=email)
        W9Export.objects.create(
            user=funded_user, status='ready', file_count=2, charged_credits=6, price_per_file=3
        )
        zipped = built(funded_user, bucket, 'w9')
        code = W9InboxCode.objects.get(account=account, active=True).code
        inbox = zipped.json('w9/inbox.json')
        assert inbox['address'] == f'w9+{code}@ziptrigo.com'
        assert inbox['sender_allowlist'] == ['*@northwind.example']
        (mail,) = zipped.json('w9/inbound_emails.json')
        assert mail['subject'] == 'W-9 for ••6789' and mail['form_ids'] == [str(ready.pk)]
        assert mail['envelope_sender'] == 'bounce@northwind.example'
        assert 'w9/inbound' not in all_text(zipped, 'w9') and 'w9/failed' not in all_text(
            zipped, 'w9'
        )
        (past,) = zipped.json('w9/exports.json')
        assert past['charged_credits'] == 6 and past['status'] == 'ready'

    def test_exporting_makes_no_account_and_leaves_the_single_files_null(self, user, bucket):
        zipped = built(user, bucket, 'w9')
        assert zipped.json('w9/forms.json') == [] and zipped.json('w9/inbox.json') is None
        assert not W9Account.objects.filter(user=user).exists()

    def test_other_users_data_is_not_in_it(
        self, funded_user, bucket, stocked, other_user, fake_storage
    ):
        create_w9(other_user, fake_storage, legal_name='THEIR LEGAL NAME')
        W9Contact.objects.create(user=other_user, name='THEIR CONTACT', email='x@y.example')
        assert 'THEIR' not in all_text(built(funded_user, bucket, 'w9'), 'w9')

    def test_every_file_matches_its_schema(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'w9', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'w9') == 10
        assert 'w9/w9.xlsx' in zipped.names

    def test_the_records_cost_a_constant_number_of_queries(
        self, funded_user, fake_storage, stocked, northwind
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'w9']
        context = registry.ExportContext(
            user=funded_user, export_id='x', as_of=timezone.now(), paths={}
        )

        def count() -> int:
            total = 0
            for record_type in exporter.record_types:
                with CaptureQueriesContext(connection) as captured:
                    list(record_type.records(context))
                total += len(captured)
            return total

        few = count()
        for number in range(12):
            form = create_w9(funded_user, fake_storage, vendor=northwind, legal_name=f'N{number}')
            share = W9Share.objects.create(
                user=funded_user, expires_at=timezone.now() + timedelta(days=1)
            )
            share.forms.add(form)
            W9ShareRecipient.objects.create(share=share, email=f'p{number}@x.example')
            W9ShareDownload.objects.create(share=share, form=form, email='p@x.example')
        assert count() == few

    def test_the_prefetches_run_once_per_chunk_not_once_per_row(
        self, funded_user, stocked, northwind
    ):
        # `shares` reads in chunks of 200: past one chunk the count grows by exactly the
        # prefetches (recipients, downloads, forms), never by a query per share.
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'w9']
        (shares,) = [r for r in exporter.record_types if r.name == 'shares']
        context = registry.ExportContext(
            user=funded_user, export_id='x', as_of=timezone.now(), paths={}
        )

        def count() -> int:
            with CaptureQueriesContext(connection) as captured:
                list(shares.records(context))
            return len(captured)

        one_chunk = count()
        expires = timezone.now() + timedelta(days=1)
        W9Share.objects.bulk_create(
            [W9Share(user=funded_user, expires_at=expires) for _ in range(200)]
        )  # 201 shares: a second chunk
        assert count() == one_chunk + 3


class TestFiles:
    def test_every_file_is_offered_with_the_price_and_a_safe_path(
        self, funded_user, stocked, northwind
    ):
        ready, trashed, share, request = stocked
        offer = plan(funded_user, 'w9')
        assert offer.price_per_file == 3
        paths = {entry.ref: entry.path for entry in offer.entries}
        assert set(paths) == {f'w9:{ready.pk}', f'w9:{trashed.pk}'}
        assert paths[f'w9:{ready.pk}'] == 'Northwind/Northwind LLC - 2026-03-04.pdf'
        assert paths[f'w9:{trashed.pk}'].startswith('_Trash/No vendor/')
        assert WHOLE_EIN not in ' '.join(paths.values())

    def test_a_vendor_named_like_the_special_folders_is_never_taken_for_them(
        self, funded_user, fake_storage
    ):
        names = ['_Trash', '_originals', 'Trash', 'a/b']
        forms = {
            name: create_w9(
                funded_user,
                fake_storage,
                vendor=Vendor.objects.create(user=funded_user, name=name),
                legal_name='Acme',
            )
            for name in names
        }
        trashed = create_w9(
            funded_user,
            fake_storage,
            vendor=Vendor.objects.create(user=funded_user, name='Gone'),
            legal_name='Acme',
            deleted_at=timezone.now(),
        )
        paths = {entry.ref: entry.path for entry in plan(funded_user, 'w9').entries}
        for name in ('_Trash', '_originals'):
            first = paths[f'w9:{forms[name].pk}'].split('/')[0]
            assert first == f'{name} (1)'
        assert paths[f'w9:{forms["Trash"].pk}'].startswith('Trash/')  # only `_Trash` is special
        assert paths[f'w9:{forms["a/b"].pk}'].startswith('a_b/')
        live = [path for ref, path in paths.items() if ref != f'w9:{trashed.pk}']
        assert not any(path.casefold().startswith(('_trash/', '_originals/')) for path in live)
        assert paths[f'w9:{trashed.pk}'].startswith('_Trash/Gone/')

    def test_there_are_no_originals(self, funded_user, stocked):
        assert plan(funded_user, 'w9', current=False, originals=True).entries == []

    def test_a_frozen_account_still_plans(self, funded_user, stocked):
        from django.utils import timezone as tz

        W9Account.objects.filter(pk=funded_user.pk).update(frozen_at=tz.now())
        assert len(plan(funded_user, 'w9').entries) == 2

    def test_storage_that_is_not_set_up_means_no_files(
        self, funded_user, bucket, stocked, unconfigured
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'w9']
        assert exporter.storage is not None and exporter.storage() is None
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'w9', files=True, apps=('w9',))
        assert export.file_count == 0 and export.charged_credits == 0
        assert get_balance(funded_user) == balance
        assert zipped.manifest['apps']['w9']['files'] == {'status': 'unavailable'}
        assert "storage isn't set up" in zipped.text('README.txt')
        assert zipped.json('w9/forms.json')[0]['file'] is None

    def test_the_files_are_charged_written_and_found_by_the_records(
        self, funded_user, bucket, stocked
    ):
        ready, trashed, share, request = stocked
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'w9', files=True, apps=('w9',))
        assert export.file_count == 2 and export.charged_credits == 6
        assert get_balance(funded_user) == balance - 6
        spent = CreditTransaction.objects.filter(user=funded_user, amount__lt=0).latest('pk')
        assert (spent.source, spent.amount) == ('w9', -6)
        assert spent.description == 'Data export: 2 W-9 Tracker file(s)'
        rows = {row['id']: row for row in zipped.json('w9/forms.json')}
        path = rows[str(ready.pk)]['file']
        assert path == 'files/Northwind/Northwind LLC - 2026-03-04.pdf'
        assert zipped.names[f'w9/{path}'] == b'%PDF-1.4 NORTHWIND FILE'
        assert zipped.names[f'w9/{rows[str(trashed.pk)]["file"]}'] == b'%PDF-1.4 TRASHED FILE'
        assert rows[str(trashed.pk)]['file'].startswith('files/_Trash/')

    def test_the_warning_is_in_the_readme_when_the_files_are_ticked(
        self, funded_user, bucket, stocked
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'w9']
        assert 'full taxpayer ID' in exporter.warning and 'not encrypted' in exporter.warning
        _, with_files = build_export(funded_user, bucket, 'w9', files=True, apps=('w9',))
        assert 'full taxpayer ID' in with_files.text('README.txt')
        _, without = build_export(funded_user, bucket, 'w9')
        assert (
            'full taxpayer ID' not in without.text('README.txt').split('HELD BUT NOT EXPORTED')[0]
        )

    def test_a_file_that_is_gone_is_skipped_and_refunded(
        self, funded_user, bucket, stocked, fake_storage
    ):
        ready = stocked[0]
        del fake_storage.objects[ready.file_key]
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'w9', files=True, apps=('w9',))
        assert get_balance(funded_user) == balance - 6 + 3
        assert zipped.manifest['apps']['w9']['files'] == {'count': 1, 'skipped': 1}

    def test_a_zero_price_makes_files_free(self, funded_user, bucket, stocked):
        W9Settings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        balance = get_balance(funded_user)
        export, _ = build_export(funded_user, bucket, 'w9', files=True, apps=('w9',))
        assert export.charged_credits == 0 and get_balance(funded_user) == balance
