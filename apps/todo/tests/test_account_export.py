"""To-do's part of "Download your data" (issue #416): the records, the files and what they cost,
built through the real engine against the fake buckets."""

from datetime import date, time, timedelta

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
    Attachment,
    CommentRevision,
    InboundEmail,
    InboundMessage,
    InboxCode,
    Project,
    Recurrence,
    Reminder,
    ReminderDelivery,
    SavedFilter,
    Section,
    TaskBlocker,
    TaskEvent,
    TaskReference,
    TodoAccount,
    TodoExport,
    TodoSettings,
)
from ..services import get_account
from ..services.storage import attachment_key
from .factories import make_attachment, make_comment, make_label, make_task, make_user

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def stocked(funded_user, fake_storage):
    """A user with a bit of everything: a repeating task in a project and section with labels,
    blockers, a reminder, comments (one edited, one deleted), attachments (one shrunk with its
    original kept, one on a comment, one on a trashed task), activity and settings."""
    home = make_label(funded_user, 'Home', color='#336699')
    project = Project.objects.create(user=funded_user, name='Website', description='Relaunch')
    section = Section.objects.create(project=project, name='Design')
    recurrence = Recurrence.objects.create(
        user=funded_user,
        rrule='FREQ=MONTHLY;BYMONTHDAY=1',
        anchor_date=date(2026, 12, 1),
        occurrences_created=2,
    )
    rent = make_task(
        funded_user,
        number=1000,
        title='Pay **rent**',
        description='Every month. See #1001',
        priority=1,
        due_date=date(2026, 12, 1),
        due_time=time(9, 30),
        project=project,
        section=section,
        recurrence=recurrence,
        recurrence_anchor=date(2026, 12, 1),
        labels=[home],
        source='email',
        email_from='landlord@example.com',
        email_from_authenticated=True,
        charged_credits=5,
        today_position=3,
    )
    subtask = make_task(funded_user, number=1001, title='Find the invoice', parent=rent)
    done = make_task(
        funded_user,
        number=1002,
        title='Old thing',
        completed_at=timezone.now(),
        resolution='wont_do',
    )
    trashed = make_task(funded_user, number=1003, title='Gone', deleted_at=timezone.now())
    TaskBlocker.objects.create(blocker=done, blocked=rent)
    TaskReference.objects.create(from_task=rent, to_task=subtask)
    Reminder.objects.create(
        task=rent, minutes_before=15, channel='both', fire_at=timezone.now() + timedelta(days=1)
    )
    ReminderDelivery.objects.create(
        user=funded_user,
        task=rent,
        task_number=1000,
        task_title='Pay **rent**',
        channel='email',
        sent_at=timezone.now(),
        fire_at=timezone.now(),
        fire_token='6f1c2f2e-0000-4000-8000-000000000001',
        push_id='6f1c2f2e-0000-4000-8000-000000000002',
    )
    edited = make_comment(rent, 'Second version', edited_at=timezone.now(), revision_count=1)
    CommentRevision.objects.create(comment=edited, body='First version', replaced_at=timezone.now())
    make_comment(rent, 'Deleted text', deleted_at=timezone.now())
    TaskEvent.objects.create(
        task=rent, user=funded_user, kind='created', data={'source': 'email'}, channel='email'
    )
    SavedFilter.objects.create(user=funded_user, name='Home stuff', params={'q': 'rent'})
    account = get_account(funded_user)
    account.sender_allowlist = ['*@example.com']
    account.default_reminder_minutes = 10
    account.save()
    InboxCode.issue(account)
    message = InboundMessage.objects.create(s3_key='todo/inbound/x')
    InboundEmail.objects.create(
        user=funded_user,
        message=message,
        recipient='todo+x@ziptrigo.com',
        from_address='landlord@example.com',
        subject='Pay rent',
        status='accepted',
        task=rent,
    )
    TodoExport.objects.create(
        user=funded_user,
        status='ready',
        file_count=1,
        charged_credits=3,
        filters={'summary': ['Created: any date']},
    )
    # The files.
    shrunk = make_attachment(rent, fake_storage, data=b'\x89PNG-small', filename='photo.webp')
    original_key = attachment_key(funded_user.pk, 'original-of-photo')
    fake_storage.seed(original_key, b'\x89PNG-the-original-is-bigger')
    Attachment.objects.filter(pk=shrunk.pk).update(
        kept_file_key=original_key,
        kept_filename='photo.png',
        kept_declared_type='image/png',
        kept_size_bytes=len(b'\x89PNG-the-original-is-bigger'),
        kept_until=timezone.now() + timedelta(days=9),
        shrink={
            'state': 'shrunk',
            'from_bytes': 28,
            'to_bytes': 10,
            'at': '2026-12-01T10:00:00+00:00',
        },
    )
    on_comment = make_attachment(
        rent, fake_storage, data=b'COMMENT FILE', filename='note.txt', for_comment=True
    )
    Attachment.objects.filter(pk=on_comment.pk).update(comment=edited)
    on_trashed = make_attachment(trashed, fake_storage, data=b'TRASHED FILE', filename='t.txt')
    # Not in the site: a draft nobody saved, and an upload in flight.
    make_attachment(rent, fake_storage, data=b'DRAFT', filename='draft.txt', for_comment=True)
    make_attachment(rent, fake_storage, filename='half.png', uploaded=False)
    return {
        'rent': rent,
        'subtask': subtask,
        'done': done,
        'trashed': trashed,
        'shrunk': shrunk,
        'on_comment': on_comment,
        'on_trashed': on_trashed,
        'edited': edited,
        'account': account,
    }


class TestRecords:
    def test_a_hidden_task_says_how(self, funded_user, bucket):
        due = date(2027, 6, 22)
        rule = {'hide_before_amount': 1, 'hide_before_unit': 'month'}
        make_task(funded_user, number=1, due_date=due, hidden_until=date(2027, 5, 22), **rule)
        make_task(funded_user, number=2, hidden_until=date(2027, 1, 12))
        make_task(funded_user, number=3, hidden_indefinitely=True)

        tasks = built(funded_user, bucket, 'todo').json('todo/tasks.json')

        assert [task['hide'] for task in tasks] == [
            {'amount': 1, 'unit': 'month', 'until': None, 'indefinitely': False},
            {'amount': None, 'unit': None, 'until': '2027-01-12', 'indefinitely': False},
            {'amount': None, 'unit': None, 'until': None, 'indefinitely': True},
        ]

    def test_a_task_holds_every_field_the_site_shows(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'todo')
        tasks = {row['number']: row for row in zipped.json('todo/tasks.json')}
        assert set(tasks) == {1000, 1001, 1002, 1003}
        rent = tasks[1000]
        assert rent['title'] == 'Pay **rent**' and rent['description'] == 'Every month. See #1001'
        assert rent['priority'] == 1 and rent['due_date'] == '2026-12-01'
        assert rent['due_time'] == '09:30:00' and rent['state'] == 'todo'
        assert rent['resolution'] is None and rent['closed_at'] is None and rent['hide'] is None
        assert rent['labels'] == ['Home'] and rent['project'] == 'Website'
        assert rent['section'] == 'Design' and rent['blocked_by'] == [1002]
        assert rent['recurrence']['rrule'] == 'FREQ=MONTHLY;BYMONTHDAY=1'
        assert (
            rent['recurrence']['mode'] == 'fixed' and rent['recurrence']['occurrences_created'] == 2
        )
        assert rent['source'] == 'email' and rent['email_from'] == 'landlord@example.com'
        assert rent['today_position'] == 3 and rent['charged_credits'] == 5
        assert tasks[1001]['parent'] == 1000 and tasks[1000]['parent'] is None
        # A closed task has no state, and says how it was closed; the Trash is flagged.
        assert tasks[1002]['state'] is None and tasks[1002]['resolution'] == 'wont_do'
        assert tasks[1002]['closed_at']
        assert tasks[1003]['deleted_at'] and tasks[1000]['deleted_at'] is None
        assert tasks[1000]['email_from'] == 'landlord@example.com'
        assert tasks[1001]['email_from'] is None

    def test_comments_have_their_revisions_and_the_deleted_ones_are_flagged(
        self, funded_user, bucket, stocked
    ):
        rows = built(funded_user, bucket, 'todo').json('todo/comments.json')
        by_body = {row['body']: row for row in rows}
        edited = by_body['Second version']
        assert edited['task'] == 1000 and edited['revision_count'] == 1
        assert [rev['body'] for rev in edited['revisions']] == ['First version']
        assert edited['attachment_ids'] == [str(stocked['on_comment'].pk)]
        assert by_body['Deleted text']['deleted_at'] is not None

    def test_the_rest_of_the_records(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'todo')
        (label,) = zipped.json('todo/labels.json')
        assert (label['name'], label['color']) == ('Home', '#336699')
        (project,) = zipped.json('todo/projects.json')
        assert project['name'] == 'Website' and [x['name'] for x in project['sections']] == [
            'Design'
        ]
        (reminder,) = zipped.json('todo/reminders.json')
        assert reminder['task'] == 1000 and reminder['minutes_before'] == 15
        (delivery,) = zipped.json('todo/reminder_history.json')
        assert delivery['task'] == 1000 and delivery['channel'] == 'email'
        assert 'push_id' not in delivery and 'fire_token' not in delivery
        (event,) = zipped.json('todo/activity.json')
        assert event['task'] == 1000 and event['kind'] == 'created'
        assert event['data'] == {'source': 'email'} and event['channel'] == 'email'
        assert zipped.json('todo/references.json') == [
            {'from_task': 1000, 'to_task': 1001, 'comment_id': None}
        ]
        (saved,) = zipped.json('todo/saved_filters.json')
        assert saved['name'] == 'Home stuff' and saved['params']['q'] == 'rent'
        assert (
            saved['params']['include_closed'] is False
            and 'include_completed' not in saved['params']
        )
        (email,) = zipped.json('todo/inbound_emails.json')
        assert email['task'] == 1000 and email['from_address'] == 'landlord@example.com'
        (past,) = zipped.json('todo/exports.json')
        assert past['selection'] == ['Created: any date'] and past['charged_credits'] == 3

    def test_settings_hold_the_address_and_the_choices(self, funded_user, bucket, stocked):
        code = InboxCode.objects.get(account=stocked['account'], active=True).code
        settings_ = built(funded_user, bucket, 'todo').json('todo/settings.json')
        assert settings_['inbox_address'] == f'todo+{code}@ziptrigo.com'
        assert settings_['sender_allowlist'] == ['*@example.com']
        assert settings_['default_reminder_minutes'] == 10
        assert settings_['default_view'] == 'today' and settings_['shrink_new_images'] is True

    def test_attachment_records_say_what_was_shrunk_and_kept_and_skip_what_is_not_in_the_site(
        self, funded_user, bucket, stocked
    ):
        rows = built(funded_user, bucket, 'todo').json('todo/attachments.json')
        assert {row['filename'] for row in rows} == {'photo.webp', 'note.txt', 't.txt'}
        shrunk = {row['filename']: row for row in rows}['photo.webp']
        assert shrunk['shrink']['state'] == 'shrunk' and shrunk['shrink']['to_bytes'] == 10
        assert shrunk['original']['filename'] == 'photo.png'
        assert shrunk['original']['size_bytes'] == len(b'\x89PNG-the-original-is-bigger')
        assert shrunk['file'] is None and shrunk['original']['file'] is None
        comment_file = {row['filename']: row for row in rows}['note.txt']
        assert comment_file['comment_id'] == str(stocked['edited'].pk)

    def test_nothing_secret_is_in_the_export(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'todo', json=True, xlsx=True)
        text = all_text(zipped, 'todo')
        for secret in (
            'attachments/original-of-photo',
            'file_key',
            'users/',
            'todo/inbound',
            '6f1c2f2e',
            'sha256',
            'body_text',
            'title_text',
        ):
            assert secret not in text, secret
        assert 'description_text' not in text

    def test_another_users_data_is_not_in_it(self, funded_user, bucket, stocked, fake_storage):
        other = make_user()
        theirs = make_task(other, title='THEIR TASK')
        make_comment(theirs, 'THEIR COMMENT')
        make_label(other, 'THEIR LABEL')
        make_attachment(theirs, fake_storage, filename='THEIR FILE.png')
        assert 'THEIR' not in all_text(built(funded_user, bucket, 'todo'), 'todo')

    def test_exporting_makes_no_account(self, user, bucket):
        zipped = built(user, bucket, 'todo')
        assert zipped.json('todo/tasks.json') == [] and zipped.json('todo/settings.json') is None
        assert not TodoAccount.objects.filter(user=user).exists()

    def test_every_file_matches_its_schema(self, funded_user, bucket, stocked):
        zipped = built(funded_user, bucket, 'todo', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'todo') == 13
        assert 'todo/todo.xlsx' in zipped.names

    def test_the_number_of_queries_does_not_grow_with_the_data(
        self, funded_user, bucket, stocked, fake_storage
    ):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'todo']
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
        label = make_label(funded_user, 'Another', position=4)
        for number in range(30):
            task = make_task(funded_user, number=2000 + number, labels=[label])
            comment = make_comment(task, f'c{number}')
            CommentRevision.objects.create(comment=comment, body='old', replaced_at=timezone.now())
            TaskEvent.objects.create(task=task, user=funded_user, kind='created')
            make_attachment(task, fake_storage, filename=f'f{number}.png')
        assert count() == few


class TestFiles:
    def test_every_attachment_is_offered_with_its_price_and_path(self, funded_user, stocked):
        offer = plan(funded_user, 'todo')
        assert offer.price_per_file == 3
        paths = {entry.ref: entry.path for entry in offer.entries}
        assert paths == {
            f'attachment:{stocked["shrunk"].pk}': '1000 - Pay rent/photo.webp',
            f'attachment:{stocked["on_comment"].pk}': '1000 - Pay rent/comments/note.txt',
            f'attachment:{stocked["on_trashed"].pk}': '_Trash/1003 - Gone/t.txt',
        }
        assert all(entry.kind == 'current' for entry in offer.entries)

    def test_a_title_is_one_folder_and_never_one_of_the_special_ones(
        self, funded_user, stocked, fake_storage
    ):
        slashed = make_attachment(
            make_task(funded_user, number=4001, title='Q1/Q2 \\ plan'), fake_storage
        )
        marked = make_attachment(
            make_task(funded_user, number=4002, title='**_Trash**'), fake_storage
        )
        paths = {entry.ref: entry.path for entry in plan(funded_user, 'todo').entries}
        assert paths[f'attachment:{slashed.pk}'] == '4001 - Q1_Q2 _ plan/photo.png'
        # The number comes first, so no title can be the name of a special folder; it is also
        # still one folder when the title says `/`.
        assert paths[f'attachment:{marked.pk}'] == '4002 - _Trash/photo.png'

    def test_kept_originals_are_a_kind_of_their_own(self, funded_user, stocked):
        offer = plan(funded_user, 'todo', current=False, originals=True)
        (entry,) = offer.entries
        assert entry.kind == 'original' and entry.path == '_Originals/1000 - Pay rent/photo.png'
        assert entry.size_bytes == len(b'\x89PNG-the-original-is-bigger')
        assert len(plan(funded_user, 'todo', current=True, originals=True).entries) == 4

    def test_a_frozen_account_still_plans(self, funded_user, stocked):
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        assert len(plan(funded_user, 'todo').entries) == 3

    def test_a_shrunk_attachment_is_offered_at_its_own_key(self, funded_user, stocked):
        # The key of a shrunk file is a new object next to the original.
        shrunk_key = attachment_key(funded_user.pk, 'shrunk-copy')
        Attachment.objects.filter(pk=stocked['shrunk'].pk).update(file_key=shrunk_key)
        entries = {e.ref: e for e in plan(funded_user, 'todo').entries}
        assert entries[f'attachment:{stocked["shrunk"].pk}'].key == shrunk_key

    def test_the_plan_costs_a_constant_number_of_queries(self, funded_user, stocked, fake_storage):
        plan(funded_user, 'todo')
        with CaptureQueriesContext(connection) as few:
            plan(funded_user, 'todo')
        task = make_task(funded_user, number=3000)
        for number in range(20):
            make_attachment(task, fake_storage, filename=f'm{number}.png')
        with CaptureQueriesContext(connection) as many:
            plan(funded_user, 'todo')
        assert len(many) == len(few)

    def test_files_are_charged_written_and_found_by_the_records(self, funded_user, bucket, stocked):
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'todo', files=True, apps=('todo',))
        assert export.file_count == 3 and export.charged_credits == 9
        assert get_balance(funded_user) == balance - 9
        spent = CreditTransaction.objects.filter(user=funded_user, amount__lt=0).latest('pk')
        assert (spent.source, spent.amount) == ('todo', -9)
        assert spent.description == 'Data export: 3 To-do file(s)'
        rows = {row['filename']: row for row in zipped.json('todo/attachments.json')}
        assert zipped.names[f'todo/{rows["photo.webp"]["file"]}'] == b'\x89PNG-small'
        assert zipped.names[f'todo/{rows["note.txt"]["file"]}'] == b'COMMENT FILE'
        assert rows['photo.webp']['file'] == 'files/1000 - Pay rent/photo.webp'
        assert rows['photo.webp']['original']['file'] is None

    def test_originals_are_written_when_ticked(self, funded_user, bucket, stocked):
        export, zipped = build_export(
            funded_user, bucket, 'todo', files=True, current=True, originals=True, apps=('todo',)
        )
        assert export.file_count == 4 and export.charged_credits == 12
        rows = {row['filename']: row for row in zipped.json('todo/attachments.json')}
        original = rows['photo.webp']['original']['file']
        assert original == 'files/_Originals/1000 - Pay rent/photo.png'
        assert zipped.names[f'todo/{original}'] == b'\x89PNG-the-original-is-bigger'

    def test_not_enough_credits_creates_nothing(self, funded_user, bucket, stocked):
        from apps.core.models import AccountExport
        from apps.core.services.account_export.errors import NotEnoughCreditsError

        spend_credits(funded_user, get_balance(funded_user) - 4, description='x', source='test')
        with registry.registered(*[e for e in registry.get_exporters() if e.label == 'todo']):
            with pytest.raises(NotEnoughCreditsError):
                start(funded_user, files=True, apps=('todo',))
        assert get_balance(funded_user) == 4
        assert not AccountExport.objects.filter(user=funded_user).exists()

    def test_a_file_that_is_gone_is_skipped_and_refunded(
        self, funded_user, bucket, stocked, fake_storage
    ):
        del fake_storage.objects[attachment_key(funded_user.pk, stocked['on_trashed'].pk)]
        balance = get_balance(funded_user)
        export, zipped = build_export(funded_user, bucket, 'todo', files=True, apps=('todo',))
        assert get_balance(funded_user) == balance - 9 + 3
        assert zipped.manifest['apps']['todo']['files'] == {'count': 2, 'skipped': 1}

    def test_a_frozen_account_still_exports_its_files(self, funded_user, bucket, stocked):
        TodoAccount.objects.filter(pk=funded_user.pk).update(frozen_at=timezone.now())
        export, zipped = build_export(funded_user, bucket, 'todo', files=True, apps=('todo',))
        assert export.file_count == 3
        assert zipped.json('todo/settings.json')['storage_paused'] is True

    def test_a_zero_price_makes_files_free(self, funded_user, bucket, stocked):
        TodoSettings.objects.update_or_create(pk=1, defaults={'export_price_per_file': 0})
        balance = get_balance(funded_user)
        export, _ = build_export(funded_user, bucket, 'todo', files=True, apps=('todo',))
        assert export.charged_credits == 0 and get_balance(funded_user) == balance
