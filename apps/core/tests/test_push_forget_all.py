"""`manage.py push_forget_all` (issue #430): every subscription made on the old host (before the
cutover) is dead, so those are deleted and each active user left with none is asked to turn
notifications on again. Subscriptions made after the cutover are never touched."""

from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.core.models import Notification, PushSubscription

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

FCM = 'https://fcm.googleapis.com/fcm/send/'
CUTOVER = datetime(2027, 1, 5, 14, 0, tzinfo=UTC)
BEFORE = CUTOVER.isoformat()


def subscribe(user, name: str, *, new: bool = False) -> PushSubscription:
    """A subscription made before the cutover, or (`new`) after it."""
    sub = PushSubscription.objects.create(user=user, endpoint=FCM + name, p256dh='a', auth='b')
    created = CUTOVER + timedelta(hours=1) if new else CUTOVER - timedelta(days=3)
    PushSubscription.objects.filter(pk=sub.pk).update(created_at=created)
    return sub


def run(*args: str) -> str:
    out = StringIO()
    call_command('push_forget_all', *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def world():
    ann, bob = UserFactory(), UserFactory()
    gone = UserFactory()
    User.objects.filter(email=gone.email).update(status=User.STATUS_INACTIVE)
    subscribe(ann, 'a1')
    subscribe(ann, 'a2')
    subscribe(bob, 'b1')
    subscribe(gone, 'g1')
    return ann, bob, gone


def test_before_is_required_even_for_a_dry_run(world):
    with pytest.raises(CommandError, match='--before is required'):
        run('--yes')
    with pytest.raises(CommandError, match='--before is required'):
        run('--dry-run')
    assert PushSubscription.objects.count() == 4


@pytest.mark.parametrize('value', ['2027-01-05T14:00:00', 'yesterday', '2027-13-45'])
def test_a_naive_or_malformed_cutoff_is_refused(world, value):
    with pytest.raises(CommandError):
        run('--before', value, '--yes')
    assert PushSubscription.objects.count() == 4


def test_a_date_means_the_start_of_that_day_in_utc(world):
    ann, *_ = world
    subscribe(ann, 'a3', new=True)  # 2027-01-05T15:00 UTC

    run('--before', '2027-01-05', '--yes')

    assert PushSubscription.objects.filter(endpoint=FCM + 'a3').exists()
    assert PushSubscription.objects.count() == 1  # the ones made 3 days earlier are gone
    assert not PushSubscription.objects.filter(endpoint=FCM + 'a1').exists()


def test_dry_run_changes_nothing_and_reports_both_counts(world):
    ann, *_ = world
    subscribe(ann, 'a3', new=True)
    bob_new = UserFactory()
    subscribe(bob_new, 'n1', new=True)

    out = run('--before', BEFORE, '--dry-run')

    assert '4 subscription(s) made before' in out and 'of 3 user(s)' in out
    assert '2 newer one(s) are kept' in out
    # Ann keeps a3, so only bob (active) would be notified; gone is inactive.
    assert '1 active user(s) with none left would be notified' in out
    assert PushSubscription.objects.count() == 6
    assert not Notification.objects.exists()


def test_it_deletes_the_old_ones_and_notifies_each_active_user_left_with_none(world):
    ann, bob, gone = world

    out = run('--before', BEFORE, '--yes')

    assert 'Deleted 4 subscription(s); notified 2 user(s).' in out
    assert not PushSubscription.objects.exists()
    notices = Notification.objects.all()
    assert {n.user_id for n in notices} == {ann.pk, bob.pk}
    notice = notices.first()
    assert notice.source == 'core' and notice.key == 'core_push_moved'
    assert notice.title == 'Turn notifications on again'
    assert 'ziptrigo.com' in notice.body
    assert notice.url == '/account/#push-settings'


def test_a_subscription_made_after_the_cutover_survives_and_spares_its_user_the_notice(world):
    ann, bob, _ = world
    new = subscribe(ann, 'a3', new=True)

    out = run('--before', BEFORE, '--yes')

    assert 'Deleted 4 subscription(s); notified 1 user(s).' in out
    assert list(PushSubscription.objects.all()) == [new]
    assert {n.user_id for n in Notification.objects.all()} == {bob.pk}


def test_it_asks_first_and_a_no_changes_nothing(world, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda prompt='': 'n')

    out = run('--before', BEFORE)

    assert 'Nothing changed.' in out
    assert PushSubscription.objects.count() == 4


def test_a_yes_answer_proceeds(world, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda prompt='': 'y')

    run('--before', BEFORE)

    assert not PushSubscription.objects.exists()
    assert Notification.objects.count() == 2


def test_without_a_terminal_it_refuses_unless_confirmed(world, monkeypatch):
    def no_input(prompt=''):
        raise EOFError

    monkeypatch.setattr('builtins.input', no_input)

    with pytest.raises(CommandError, match='--yes'):
        run('--before', BEFORE)
    assert PushSubscription.objects.count() == 4


def test_running_it_again_does_nothing_and_never_duplicates_a_notice(world):
    run('--before', BEFORE, '--yes')

    assert 'There are no push subscriptions made before' in run('--before', BEFORE, '--yes')
    assert Notification.objects.count() == 2
