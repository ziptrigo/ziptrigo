"""`manage.py push_forget_all` (issue #430): every subscription made on the old host is dead, so
they are all deleted and each active user is asked to turn notifications on again."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import User
from apps.accounts.tests.factories import UserFactory
from apps.core.models import Notification, PushSubscription

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

FCM = 'https://fcm.googleapis.com/fcm/send/'


def subscribe(user, name: str) -> PushSubscription:
    return PushSubscription.objects.create(user=user, endpoint=FCM + name, p256dh='a', auth='b')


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


def test_dry_run_changes_nothing(world):
    out = run('--dry-run')

    assert '4 subscription(s) of 3 user(s); 2 active user(s)' in out
    assert PushSubscription.objects.count() == 4
    assert not Notification.objects.exists()


def test_it_deletes_all_and_notifies_each_active_user_once(world):
    ann, bob, gone = world

    out = run('--yes')

    assert 'Deleted 4 subscription(s); notified 2 user(s).' in out
    assert not PushSubscription.objects.exists()
    notices = Notification.objects.all()
    assert {n.user_id for n in notices} == {ann.pk, bob.pk}
    notice = notices.first()
    assert notice.source == 'core' and notice.key == 'core_push_moved'
    assert notice.title == 'Turn notifications on again'
    assert 'ziptrigo.com' in notice.body
    assert notice.url == '/account/#push-settings'


def test_it_asks_first_and_a_no_changes_nothing(world, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda prompt='': 'n')

    out = run()

    assert 'Nothing changed.' in out
    assert PushSubscription.objects.count() == 4


def test_a_yes_answer_proceeds(world, monkeypatch):
    monkeypatch.setattr('builtins.input', lambda prompt='': 'y')

    run()

    assert not PushSubscription.objects.exists()
    assert Notification.objects.count() == 2


def test_without_a_terminal_it_refuses_unless_confirmed(world, monkeypatch):
    def no_input(prompt=''):
        raise EOFError

    monkeypatch.setattr('builtins.input', no_input)

    with pytest.raises(CommandError, match='--yes'):
        run()
    assert PushSubscription.objects.count() == 4


def test_running_it_again_does_nothing_and_never_duplicates_a_notice(world):
    run('--yes')

    assert 'no push subscriptions' in run('--yes')
    assert Notification.objects.count() == 2
