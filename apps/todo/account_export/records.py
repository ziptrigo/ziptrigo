"""To-do's records for "Download your data" (issue #416): what each record type holds, its
schema and the streams that produce it. See the package docstring for the rule they follow.

Every stream reads in chunks (`.iterator(chunk_size=...)` with the related rows prefetched per
chunk, or one joined `values_list`), so there is no query per row and memory stays bounded. The
count is exact per *chunk*: Django runs the prefetches once for every chunk, so it grows by that
many queries for each 200 to 2,000 rows (the chunk size of the stream), never per row."""

from collections.abc import Iterator
from typing import Any

from django.db.models import F, Prefetch, Q

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import (
    FILE_EXPORT_PROPERTIES,
    file_export_record,
    iso,
    text,
)

from ..models import (
    Attachment,
    Comment,
    DefaultView,
    EventChannel,
    EventKind,
    HideUnit,
    InboundEmail,
    InboundEmailStatus,
    InboxCode,
    Label,
    MutedOverdue,
    Project,
    Reminder,
    ReminderChannel,
    ReminderDelivery,
    Resolution,
    SavedFilter,
    Task,
    TaskBlocker,
    TaskEvent,
    TaskReference,
    TaskSource,
    TaskState,
    TodoAccount,
    TodoExport,
)
from ..models.recurrence import RecurrenceMode
from ..services import hiding
from ..services.accounts import inbox_address
from .files import current_ref, original_ref

SHRINK_STATES = ('pending', 'shrunk', 'kept', 'refused', 'failed', 'undone')


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _unsaved_drafts() -> Q:
    """The files of a comment form that was never saved: not in the site, so not in the export."""
    return Q(for_comment=True) & Q(comment__isnull=True)


def _shrink(attachment: Attachment) -> dict[str, Any] | None:
    """An attachment's `shrink`, as the API's `AttachmentShrinkSchema` says it (`null`: never)."""
    report = attachment.shrink or {}
    state = report.get('state')
    if state not in SHRINK_STATES:
        return None
    reason = report.get('reason')
    return {
        'state': state,
        'reason': str(reason) if state == 'refused' and reason else None,
        'from_bytes': report.get('from_bytes'),
        'to_bytes': report.get('to_bytes'),
        'at': report.get('at') or None,
    }


def _recurrence(task: Task) -> dict[str, Any] | None:
    recurrence = task.recurrence
    if recurrence is None:
        return None
    return {
        'id': str(recurrence.pk),
        'rrule': recurrence.rrule,
        'mode': recurrence.mode,
        'anchor_date': iso(recurrence.anchor_date),
        'anchor_day': recurrence.anchor_day,
        'ended_at': iso(recurrence.ended_at),
        'occurrences_created': recurrence.occurrences_created,
    }


def _hide(task: Task) -> dict[str, Any] | None:
    rule = hiding.as_dict(hiding.rule_of(task))
    return {**rule, 'until': iso(rule['until'])} if rule is not None else None


def _tasks(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Task.objects.filter(user=context.user)
        .select_related('project', 'section', 'recurrence')
        .annotate(parent_number=F('parent__number'))
        .prefetch_related(
            'labels',
            Prefetch(
                'blocked_by_links',
                queryset=TaskBlocker.objects.select_related('blocker').only(
                    'blocked', 'blocker', 'blocker__number'
                ),
            ),
        )
        .order_by('number')
        .iterator(chunk_size=500)
    )
    for task in queryset:
        closed = task.completed_at is not None
        labels = sorted(task.labels.all(), key=lambda label: (label.position, label.name))
        yield {
            'id': str(task.pk),
            'number': task.number,
            'title': task.title,
            'description': task.description,
            'priority': task.priority,
            'due_date': iso(task.due_date),
            'due_time': iso(task.due_time),
            'hide': _hide(task),
            'closed_at': iso(task.completed_at),
            # The API's reading: no state while closed; a closed task with no resolution recorded
            # was closed as done.
            'state': None if closed else task.state,
            'resolution': (task.resolution or Resolution.DONE.value) if closed else None,
            'deleted_at': iso(task.deleted_at),
            'source': task.source,
            'email_from': task.email_from if task.source == TaskSource.EMAIL else None,
            'email_from_authenticated': (
                task.email_from_authenticated if task.source == TaskSource.EMAIL else None
            ),
            'parent': task.parent_number,
            'labels': [label.name for label in labels],
            'label_ids': [str(label.pk) for label in labels],
            'project_id': text(task.project_id),
            'project': task.project.name if task.project is not None else None,
            'section_id': text(task.section_id),
            'section': task.section.name if task.section is not None else None,
            'recurrence': _recurrence(task),
            'recurrence_anchor': iso(task.recurrence_anchor),
            'blocked_by': sorted(link.blocker.number for link in task.blocked_by_links.all()),
            'position': task.position,
            'today_position': task.today_position,
            'all_position': task.all_position,
            'project_position': task.project_position,
            'charged_credits': task.charged_credits,
            'unpaid': task.unpaid_at is not None,
            'created_at': iso(task.created_at),
            'updated_at': iso(task.updated_at),
        }


def _comments(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Comment.objects.filter(user=context.user)
        .annotate(task_number=F('task__number'))
        .prefetch_related(
            'revisions',
            Prefetch(
                'attachments',
                queryset=Attachment.objects.filter(uploaded=True).only('id', 'comment'),
            ),
        )
        .order_by('task__number', 'created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for comment in queryset:
        yield {
            'id': str(comment.pk),
            'task': comment.task_number,
            'body': comment.body,
            'created_at': iso(comment.created_at),
            'edited_at': iso(comment.edited_at),
            'deleted_at': iso(comment.deleted_at),
            'revision_count': comment.revision_count,
            'revisions': [
                {'body': revision.body, 'replaced_at': iso(revision.replaced_at)}
                for revision in sorted(
                    comment.revisions.all(), key=lambda r: (r.replaced_at, str(r.pk))
                )
            ],
            'attachment_ids': sorted(str(file.pk) for file in comment.attachments.all()),
        }


def _attachments(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Attachment.objects.filter(user=context.user, uploaded=True)
        .exclude(_unsaved_drafts())
        .annotate(task_number=F('task__number'))
        .order_by('task__number', 'created_at', 'pk')
        .iterator(chunk_size=1000)
    )
    for attachment in queryset:
        kept = bool(attachment.kept_file_key)
        yield {
            'id': str(attachment.pk),
            'task': attachment.task_number,
            'comment_id': text(attachment.comment_id),
            'filename': attachment.filename,
            'size_bytes': attachment.size_bytes,
            'declared_type': attachment.declared_type,
            'inline_type': attachment.inline_type,
            'shrink': _shrink(attachment),
            'file': context.paths.get(current_ref(attachment.pk)),
            'original': (
                {
                    'filename': attachment.kept_filename,
                    'content_type': attachment.kept_declared_type,
                    'size_bytes': attachment.kept_size_bytes,
                    'kept_until': iso(attachment.kept_until),
                    'file': context.paths.get(original_ref(attachment.pk)),
                }
                if kept
                else None
            ),
            'created_at': iso(attachment.created_at),
        }


def _labels(context: registry.ExportContext) -> Iterator[registry.Record]:
    for label in Label.objects.filter(user=context.user):
        yield {
            'id': str(label.pk),
            'name': label.name,
            'color': label.color,
            'description': label.description,
            'position': label.position,
            'created_at': iso(label.created_at),
        }


def _projects(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Project.objects.filter(user=context.user)
        .prefetch_related('sections')
        .iterator(chunk_size=200)
    )
    for project in queryset:
        yield {
            'id': str(project.pk),
            'name': project.name,
            'color': project.color,
            'description': project.description,
            'position': project.position,
            'archived_at': iso(project.archived_at),
            'sections': [
                {'id': str(section.pk), 'name': section.name, 'position': section.position}
                for section in sorted(
                    project.sections.all(), key=lambda s_: (s_.position, s_.created_at)
                )
            ],
            'created_at': iso(project.created_at),
        }


def _reminders(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Reminder.objects.filter(task__user=context.user)
        .annotate(task_number=F('task__number'))
        .order_by('task__number', 'minutes_before')
        .iterator(chunk_size=1000)
    )
    for reminder in queryset:
        yield {
            'id': str(reminder.pk),
            'task': reminder.task_number,
            'minutes_before': reminder.minutes_before,
            'channel': reminder.channel,
            'fire_at': iso(reminder.fire_at),
            'sent_at': iso(reminder.sent_at),
            'snoozed_until': iso(reminder.snoozed_until),
            'skipped': reminder.skipped,
        }


def _reminder_history(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        ReminderDelivery.objects.filter(user=context.user)
        .order_by('sent_at', 'pk')
        .iterator(chunk_size=1000)
    )
    for delivery in queryset:
        yield {
            'id': str(delivery.pk),
            'task': delivery.task_number,
            'task_title': delivery.task_title,
            'channel': delivery.channel,
            'note': delivery.note,
            'fire_at': iso(delivery.fire_at),
            'sent_at': iso(delivery.sent_at),
        }


def _activity(context: registry.ExportContext) -> Iterator[registry.Record]:
    rows = (
        TaskEvent.objects.filter(user=context.user)
        .order_by('task__number', 'created_at', 'id')
        .values_list('id', 'task__number', 'kind', 'data', 'automatic', 'channel', 'created_at')
        .iterator(chunk_size=2000)
    )
    for event_id, number, kind, data, automatic, channel, created_at in rows:
        yield {
            'id': str(event_id),
            'task': number,
            'kind': kind,
            'data': data or {},
            'automatic': automatic,
            'channel': channel,
            'created_at': iso(created_at),
        }


def _references(context: registry.ExportContext) -> Iterator[registry.Record]:
    rows = (
        TaskReference.objects.filter(from_task__user=context.user)
        .order_by('from_task__number', 'to_task__number', 'pk')
        .values_list('from_task__number', 'to_task__number', 'comment_id')
        .iterator(chunk_size=2000)
    )
    for source, target, comment_id in rows:
        yield {'from_task': source, 'to_task': target, 'comment_id': text(comment_id)}


def _filter_params(params: dict | None) -> dict[str, Any]:
    """A saved filter's parameters with the API's name for the one it renames
    (`include_completed` is `include_closed` there)."""
    return {
        ('include_closed' if key == 'include_completed' else key): value
        for key, value in (params or {}).items()
    }


def _saved_filters(context: registry.ExportContext) -> Iterator[registry.Record]:
    for saved in SavedFilter.objects.filter(user=context.user):
        yield {
            'id': str(saved.pk),
            'name': saved.name,
            'position': saved.position,
            'params': _filter_params(saved.params),
            'created_at': iso(saved.created_at),
        }


def _settings(context: registry.ExportContext) -> Iterator[registry.Record]:
    # Read, never created: exporting must not make a To-do account.
    account = TodoAccount.objects.filter(user=context.user).first()
    if account is None:
        return
    code = InboxCode.objects.filter(account=account, active=True).first()
    yield {
        'default_due_time': iso(account.default_due_time),
        'default_reminder_minutes': account.default_reminder_minutes,
        'default_reminder_channel': account.default_reminder_channel,
        'snooze_minutes': account.snooze_minutes,
        'muted_overdue': account.muted_overdue,
        'default_view': account.default_view,
        'shrink_new_images': account.shrink_new_images,
        'inbox_address': inbox_address(code.code) if code is not None else None,
        'sender_allowlist': list(account.sender_allowlist or []),
        'storage_paused': account.is_frozen,
        'created_at': iso(account.created_at),
    }


def _inbound_emails(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        InboundEmail.objects.filter(user=context.user)
        .annotate(task_number=F('task__number'))
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for email in queryset:
        yield {
            'id': str(email.pk),
            'from_address': email.from_address,
            'envelope_sender': email.envelope_sender,
            'sender_authenticated': email.sender_authenticated,
            'subject': email.subject,
            'received_at': iso(email.received_at),
            'status': email.status,
            'note': email.note,
            'task': email.task_number,
            'created_at': iso(email.created_at),
        }


def _exports(context: registry.ExportContext) -> Iterator[registry.Record]:
    for export in TodoExport.objects.filter(user=context.user).order_by('created_at', 'pk'):
        yield file_export_record(export)


TASK_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'number': s.integer(description='Yours, from 1: what `#1234` and the task page name.'),
        'title': s.string(description='Inline Markdown, as you typed it.'),
        'description': s.string(description='Markdown.'),
        'priority': s.integer(description='0 none, 1 highest to 3.'),
        'due_date': s.date(nullable=True),
        'due_time': s.string(nullable=True, description='Your local wall-clock time, HH:MM:SS.'),
        'hide': s.obj(
            {
                'amount': s.integer(nullable=True),
                'unit': s.string(nullable=True, enum=_choices(HideUnit)),
                'until': s.date(nullable=True),
                'indefinitely': s.boolean(),
            },
            nullable=True,
            description='How it is kept out of the lists: `amount` `unit`s before it is due, '
            'until a day, or indefinitely. It shows from its due date on in every case.',
        ),
        'closed_at': s.datetime(
            nullable=True, description="When it was closed (as Done or as Won't do)."
        ),
        'state': s.string(
            nullable=True,
            enum=_choices(TaskState),
            description='What an open task is doing; null while it is closed.',
        ),
        'resolution': s.string(
            nullable=True,
            enum=_choices(Resolution),
            description='How a closed task was closed; null while it is open.',
        ),
        'deleted_at': s.datetime(nullable=True, description='When it went to the Trash.'),
        'source': s.string(enum=_choices(TaskSource)),
        'email_from': s.string(
            nullable=True, description='For a task made from an email: its From address.'
        ),
        'email_from_authenticated': s.boolean(nullable=True),
        'parent': s.integer(nullable=True, description="A subtask's parent task number."),
        'labels': s.array(s.string(), description='Label names.'),
        'label_ids': s.array(s.uuid()),
        'project_id': s.uuid(nullable=True),
        'project': s.string(nullable=True),
        'section_id': s.uuid(nullable=True),
        'section': s.string(nullable=True),
        'recurrence': s.obj(
            {
                'id': s.uuid(),
                'rrule': s.string(description='An RFC 5545 RRULE value.'),
                'mode': s.string(enum=_choices(RecurrenceMode)),
                'anchor_date': s.date(),
                'anchor_day': s.integer(nullable=True),
                'ended_at': s.datetime(nullable=True),
                'occurrences_created': s.integer(),
            },
            nullable=True,
            description='The repeat rule shared by the occurrences of a repeating task.',
        ),
        'recurrence_anchor': s.date(nullable=True),
        'blocked_by': s.array(
            s.integer(), description='The numbers of the tasks that block this one.'
        ),
        'position': s.integer(description="Your manual order among a parent's subtasks."),
        'today_position': s.integer(description='Your manual order of Today.'),
        'all_position': s.integer(description='Your manual order of All.'),
        'project_position': s.integer(description='Your manual order in its project.'),
        'charged_credits': s.integer(),
        'unpaid': s.boolean(),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
    }
)

COMMENT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'task': s.integer(description='The task number.'),
        'body': s.string(description='Markdown. A deleted comment keeps its text.'),
        'created_at': s.datetime(),
        'edited_at': s.datetime(nullable=True),
        'deleted_at': s.datetime(nullable=True),
        'revision_count': s.integer(),
        'revisions': s.array(
            s.obj({'body': s.string(), 'replaced_at': s.datetime()}),
            description='The earlier texts, oldest first: what the comment said before each edit.',
        ),
        'attachment_ids': s.array(s.uuid(), description='The files attached to the comment.'),
    }
)

ATTACHMENT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'task': s.integer(),
        'comment_id': s.uuid(nullable=True, description='Set for a file of a comment.'),
        'filename': s.string(),
        'size_bytes': s.integer(description='The stored file, which may have been shrunk.'),
        'declared_type': s.string(),
        'inline_type': s.string(),
        'shrink': s.obj(
            {
                'state': s.string(enum=list(SHRINK_STATES)),
                'reason': s.string(nullable=True),
                'from_bytes': s.integer(nullable=True),
                'to_bytes': s.integer(nullable=True),
                'at': s.string(nullable=True),
            },
            nullable=True,
            description='What shrinking the image came to; null when it never was.',
        ),
        'file': s.string(
            nullable=True,
            description='Where the file is in this export (relative to this folder); null when '
            'files were not downloaded or the current files were not ticked.',
        ),
        'original': s.obj(
            {
                'filename': s.string(),
                'content_type': s.string(),
                'size_bytes': s.integer(),
                'kept_until': s.datetime(nullable=True),
                'file': s.string(nullable=True),
            },
            nullable=True,
            description='The kept original of a shrunk image, while it is kept.',
        ),
        'created_at': s.datetime(),
    }
)

LABEL_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'color': s.string(),
        'description': s.string(),
        'position': s.integer(),
        'created_at': s.datetime(),
    }
)

PROJECT_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'color': s.string(),
        'description': s.string(description='Markdown.'),
        'position': s.integer(),
        'archived_at': s.datetime(nullable=True),
        'sections': s.array(s.obj({'id': s.uuid(), 'name': s.string(), 'position': s.integer()})),
        'created_at': s.datetime(),
    }
)

REMINDER_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'task': s.integer(),
        'minutes_before': s.integer(),
        'channel': s.string(enum=_choices(ReminderChannel)),
        'fire_at': s.datetime(),
        'sent_at': s.datetime(nullable=True),
        'snoozed_until': s.datetime(nullable=True),
        'skipped': s.boolean(),
    }
)

REMINDER_HISTORY_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'task': s.integer(description='The task number, as it was then.'),
        'task_title': s.string(),
        'channel': s.string(enum=['in_app', 'email', 'push']),
        'note': s.string(),
        'fire_at': s.datetime(),
        'sent_at': s.datetime(),
    }
)

ACTIVITY_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'task': s.integer(),
        'kind': s.string(enum=_choices(EventKind)),
        'data': s.free_object(
            description='The values the entry is about; the keys depend on kind.'
        ),
        'automatic': s.boolean(description='Nobody asked for the change in that moment.'),
        'channel': s.string(enum=_choices(EventChannel)),
        'created_at': s.datetime(),
    }
)

REFERENCE_SCHEMA = s.obj(
    {
        'from_task': s.integer(description='The task that mentions the other.'),
        'to_task': s.integer(),
        'comment_id': s.uuid(nullable=True, description='Null: in the description.'),
    }
)

SAVED_FILTER_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'position': s.integer(),
        'params': s.free_object(description='The search and filters, as To-do stores them.'),
        'created_at': s.datetime(),
    }
)

SETTINGS_SCHEMA = s.obj(
    {
        'default_due_time': s.string(),
        'default_reminder_minutes': s.integer(nullable=True),
        'default_reminder_channel': s.string(enum=_choices(ReminderChannel)),
        'snooze_minutes': s.integer(),
        'muted_overdue': s.string(enum=_choices(MutedOverdue)),
        'default_view': s.string(enum=_choices(DefaultView)),
        'shrink_new_images': s.boolean(),
        'inbox_address': s.string(
            nullable=True,
            description='The address tasks are emailed to. Anyone who has it can add tasks to '
            'your account: regenerate it if it leaked.',
        ),
        'sender_allowlist': s.array(
            s.string(), description='Accepted senders; empty accepts anyone.'
        ),
        'storage_paused': s.boolean(),
        'created_at': s.datetime(),
    }
)

INBOUND_EMAIL_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'from_address': s.string(),
        'envelope_sender': s.string(),
        'sender_authenticated': s.boolean(),
        'subject': s.string(),
        'received_at': s.datetime(nullable=True),
        'status': s.string(enum=_choices(InboundEmailStatus)),
        'note': s.string(),
        'task': s.integer(nullable=True, description='The task it made.'),
        'created_at': s.datetime(nullable=True),
    }
)

EXPORT_SCHEMA = s.obj(dict(FILE_EXPORT_PROPERTIES))

RECORD_TYPES = (
    registry.RecordType(
        name='tasks',
        schema=TASK_SCHEMA,
        records=_tasks,
        description='Every task and subtask, the Trash included (deleted_at).',
    ),
    registry.RecordType(
        name='comments',
        schema=COMMENT_SCHEMA,
        records=_comments,
        description='Every comment with its edit history; deleted comments are flagged.',
    ),
    registry.RecordType(
        name='attachments',
        schema=ATTACHMENT_SCHEMA,
        records=_attachments,
        description='The files attached to tasks and comments.',
    ),
    registry.RecordType(
        name='labels', schema=LABEL_SCHEMA, records=_labels, description='Your labels.'
    ),
    registry.RecordType(
        name='projects',
        schema=PROJECT_SCHEMA,
        records=_projects,
        description='Your projects and their sections.',
    ),
    registry.RecordType(
        name='reminders',
        schema=REMINDER_SCHEMA,
        records=_reminders,
        description='The reminders set on your tasks.',
    ),
    registry.RecordType(
        name='reminder_history',
        schema=REMINDER_HISTORY_SCHEMA,
        records=_reminder_history,
        description='Every reminder that was delivered, oldest first.',
    ),
    registry.RecordType(
        name='activity',
        schema=ACTIVITY_SCHEMA,
        records=_activity,
        description='The activity log of every task.',
    ),
    registry.RecordType(
        name='references',
        schema=REFERENCE_SCHEMA,
        records=_references,
        description='Which task mentions which (#1234), in a description or a comment.',
    ),
    registry.RecordType(
        name='saved_filters',
        schema=SAVED_FILTER_SCHEMA,
        records=_saved_filters,
        description='Your saved filters.',
    ),
    registry.RecordType(
        name='settings',
        schema=SETTINGS_SCHEMA,
        records=_settings,
        single=True,
        description='Your To-do settings and the address tasks are emailed to.',
    ),
    registry.RecordType(
        name='inbound_emails',
        schema=INBOUND_EMAIL_SCHEMA,
        records=_inbound_emails,
        description='The emails sent to your To-do address, and what became of each.',
    ),
    registry.RecordType(
        name='exports',
        schema=EXPORT_SCHEMA,
        records=_exports,
        description='Your past "Download files" exports of To-do (the zip files are not here).',
    ),
)
