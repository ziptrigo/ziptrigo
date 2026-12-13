"""Feedback's part of "Download your data" (issue #416): what the user sent through the footer's
Feedback page, with where staff have got to with it (its status). Registered with
`apps.core.account_export` from `FeedbackConfig.ready()`. Staff do not write notes on feedback, so
nothing else is held."""

from collections.abc import Iterator

from apps.core import account_export as registry
from apps.core import account_export_schema as s

from .models import Feedback, FeedbackStatus


def _feedback(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Feedback.objects.filter(created_by=context.user)
        .order_by('created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for item in queryset:
        yield {
            'id': str(item.pk),
            'description': item.description,
            'status': item.status,
            'created_at': item.created_at.isoformat(),
            'status_changed_at': item.updated_at.isoformat(),
        }


FEEDBACK_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'description': s.string(description='What you wrote.'),
        'status': s.string(enum=[value for value, _ in FeedbackStatus.choices]),
        'created_at': s.datetime(),
        'status_changed_at': s.datetime(description='When the status last changed.'),
    }
)


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='feedback',
            name='Feedback',
            record_types=(
                registry.RecordType(
                    name='feedback',
                    schema=FEEDBACK_SCHEMA,
                    records=_feedback,
                    description='The feedback you sent.',
                ),
            ),
        )
    )
