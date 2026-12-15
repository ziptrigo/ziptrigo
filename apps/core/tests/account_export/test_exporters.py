"""What the exporters of account, billing, notifications and feedback write (issue #416): exactly
what the user can see, nothing secret, nothing of anyone else's, and records that match the schema
they ship."""

import io
import json
import zipfile
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing.models import (
    CreditTransactionType,
    PromoCode,
    PromoRedemption,
    PromoRedemptionSource,
    PromoRedemptionStatus,
    WelcomeCredit,
)
from apps.billing.services import add_credits, spend_credits
from apps.core.models import Notification
from apps.core.services import notifications
from apps.feedback.models import Feedback

from .schema_check import check_schema, validate
from .support import build_all, make_user, read_export, start

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def everything(user, only_core_exporters):
    """A user with something in every app, and another user with their own."""
    user.timezone = 'Europe/Lisbon'
    user.google_sub = 'google-subject-123456'
    user.microsoft_id = 'tenant:object-654321'
    user.app_order = ['todo', 'notes']
    user.hidden_apps = ['notes']
    user.terms_version = '2026-11-30'
    user.terms_accepted_at = timezone.now()
    user.set_password('s3cret-passw0rd!')
    user.save()
    add_credits(user, 100, tx_type=CreditTransactionType.PURCHASE, description='Top up', source='')
    spend_credits(user, 7, description='Receipts: x.pdf', source='receipts')
    code = PromoCode.objects.create(
        code='LAUNCH2026',
        credits=10,
        campaign='Launch',
        notes='STAFF ONLY NOTE',
        allowed_emails=['x'],
    )
    PromoRedemption.objects.create(
        code=code,
        user=user,
        status=PromoRedemptionStatus.GRANTED,
        source=PromoRedemptionSource.FORM,
        credits=10,
        granted_at=timezone.now(),
    )
    WelcomeCredit.objects.create(
        user=user, status='granted', credits=1000, decided_at=timezone.now()
    )
    notifications.notify(user, source='todo', title='Hello', body='A body', url='/todo/1/')
    gone = notifications.notify(user, source='todo', title='Dismissed one')
    Notification.objects.filter(pk=gone.pk).update(dismissed_at=timezone.now())
    Feedback.objects.create(
        created_by=user, description='Please add dark mode', status='in_process'
    )

    other = make_user('other@example.com')
    add_credits(other, 55, description='their top up', source='')
    notifications.notify(other, source='todo', title='THEIRS')
    Feedback.objects.create(created_by=other, description='THEIR FEEDBACK')
    return user


def built(user, bucket, **options):
    export = start(user, **options)
    build_all(export)
    export.refresh_from_db()
    return read_export(bucket, export)


def test_every_record_matches_the_schema_it_ships(everything, bucket):
    zipped = built(everything, bucket, json=True, xlsx=True)
    assert 'schemas' in ' '.join(zipped.names)
    checked = 0
    for name in zipped.paths():
        if not name.endswith('.schema.json'):
            continue
        schema = zipped.json(name)
        assert not check_schema(schema, name), name
        data_name = name.replace('/schemas/', '/').replace('.schema.json', '.json')
        problems = validate(zipped.json(data_name), schema)
        assert problems == [], (data_name, problems)
        checked += 1
    assert checked == 10  # profile + 3 delegation types, 4 of billing, notifications, feedback


class TestTheProfile:
    def test_it_holds_what_the_account_page_shows(self, everything, bucket):
        profile = built(everything, bucket).json('account/profile.json')
        assert profile['id'] == str(everything.pk)
        assert profile['email'] == everything.email and profile['name'] == 'Test User'
        assert profile['email_confirmed'] is True
        assert profile['timezone'] == 'Europe/Lisbon'
        assert profile['date_format'] == 'mdy' and profile['time_format'] == '12h'
        assert profile['theme'] == 'system' and profile['color_scheme'] == 'sage'
        assert profile['app_order'] == ['todo', 'notes'] and profile['hidden_apps'] == ['notes']
        assert profile['terms_version'] == '2026-11-30'
        assert profile['has_password'] is True

    def test_linked_sign_ins_are_yes_or_no_never_the_id(self, everything, bucket):
        zipped = built(everything, bucket)
        profile = zipped.json('account/profile.json')
        assert profile['google_linked'] is True and profile['microsoft_linked'] is True
        everything_text = ' '.join(
            zipped.text(name) for name in zipped.paths() if name.endswith('.json')
        )
        assert 'google-subject-123456' not in everything_text
        assert 'object-654321' not in everything_text

    def test_nothing_secret_is_in_the_profile(self, everything, bucket):
        zipped = built(everything, bucket)
        profile = zipped.json('account/profile.json')
        assert not [key for key in profile if key in ('password', 'google_sub', 'microsoft_id')]
        assert everything.password not in zipped.text('account/profile.json')
        assert 's3cret' not in zipped.text('account/profile.json')

    def test_an_unset_zone_and_a_missing_password_are_null_and_false(
        self, user, bucket, only_core_exporters
    ):
        user.set_unusable_password()
        user.save()
        profile = built(user, bucket).json('account/profile.json')
        assert profile['timezone'] is None and profile['has_password'] is False
        assert profile['google_linked'] is False


class TestBilling:
    def test_the_balance_and_the_whole_ledger_oldest_first(self, everything, bucket):
        zipped = built(everything, bucket)
        assert zipped.json('billing/account.json')['balance'] == 93
        ledger = zipped.json('billing/transactions.json')
        assert [(row['amount'], row['type'], row['app']) for row in ledger] == [
            (100, 'purchase', None),
            (-7, 'spend', 'receipts'),
        ]
        assert ledger[1]['description'] == 'Receipts: x.pdf'
        assert [row['created_at'] for row in ledger] == sorted(row['created_at'] for row in ledger)

    def test_a_promo_redemption_names_the_code_but_not_what_staff_wrote(self, everything, bucket):
        zipped = built(everything, bucket)
        (redemption,) = zipped.json('billing/promo_redemptions.json')
        assert redemption['code'] == 'LAUNCH2026' and redemption['campaign'] == 'Launch'
        assert redemption['status'] == 'granted' and redemption['credits'] == 10
        text = zipped.text('billing/promo_redemptions.json')
        assert 'STAFF ONLY NOTE' not in text and 'allowed_emails' not in text

    def test_the_welcome_credit_and_its_absence(self, everything, bucket, user):
        assert built(everything, bucket).json('billing/welcome_credit.json')['credits'] == 1000
        WelcomeCredit.objects.all().delete()
        from apps.core.tests.account_export.support import FakeBucket

        assert (
            built(everything, FakeBucket() if False else bucket).json('billing/welcome_credit.json')
            is None
        )

    def test_a_user_with_no_credit_account_has_a_zero_balance(
        self, user, bucket, only_core_exporters
    ):
        zipped = built(user, bucket)
        assert zipped.json('billing/account.json') == {'balance': 0, 'updated_at': None}
        assert zipped.json('billing/transactions.json') == []


class TestNotifications:
    def test_only_the_users_own_undismissed_ones(self, everything, bucket):
        zipped = built(everything, bucket)
        rows = zipped.json('notifications/notifications.json')
        assert [row['title'] for row in rows] == ['Hello']
        assert rows[0]['url'] == '/todo/1/' and rows[0]['read_at'] is None
        assert 'THEIRS' not in zipped.text('notifications/notifications.json')
        assert 'Dismissed one' not in zipped.text('notifications/notifications.json')
        assert 'opened_at' not in rows[0] and 'dismissed_at' not in rows[0]

    def test_newest_first_and_read_state(self, user, bucket, only_core_exporters):
        old = notifications.notify(user, source='x', title='old')
        new = notifications.notify(user, source='x', title='new')
        Notification.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        notifications.mark_read(user, [new.pk])
        rows = built(user, bucket).json('notifications/notifications.json')
        assert [row['title'] for row in rows] == ['new', 'old']
        assert rows[0]['read_at'] is not None and rows[1]['read_at'] is None


class TestFeedback:
    def test_what_the_user_sent_with_its_status(self, everything, bucket):
        zipped = built(everything, bucket)
        (item,) = zipped.json('feedback/feedback.json')
        assert item['description'] == 'Please add dark mode' and item['status'] == 'in_process'
        assert 'THEIR FEEDBACK' not in zipped.text('feedback/feedback.json')


def test_nothing_of_another_user_is_anywhere_in_the_zip(everything, bucket):
    export = start(everything, json=True, xlsx=True)
    build_all(export)
    export.refresh_from_db()
    blob = b''
    for part in export.parts.all():
        with zipfile.ZipFile(io.BytesIO(bucket.objects[part.key])) as archive:
            for info in archive.infolist():
                blob += archive.read(info)
    assert b'other@example.com' not in blob
    assert b'THEIR' not in blob and b'their top up' not in blob


def test_no_secret_looking_key_is_in_any_record(everything, bucket):
    zipped = built(everything, bucket)
    suspect = {
        'password',
        'google_sub',
        'microsoft_id',
        'endpoint',
        'p256dh',
        'token',
        'ip',
        'sha256',
        'file_key',
        'key',
    }
    for name in zipped.paths():
        if name.endswith('.json') and '/schemas/' not in name and name != 'manifest.json':
            data = zipped.json(name)
            for row in data if isinstance(data, list) else [data] if data else []:
                assert not suspect & set(row), (name, suspect & set(row))
    assert json.dumps(zipped.manifest).count('google') == 0
