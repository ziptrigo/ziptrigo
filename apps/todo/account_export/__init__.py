"""To-do's part of "Download your data" (issue #416). Registered with `apps.core.account_export`
from `TodoConfig.ready()`; the long version is CLAUDE.md, "Download your data" and "To-do".

**The rule: the export holds what the user can already see in To-do, and nothing more.**

*Records* (`records.py`; field names follow `/api/todo/` wherever it has the field): `tasks` (every
field, subtasks by their `parent` number, labels, blockers, the repeat rule, project and section,
manual order; the Trash included, flagged by `deleted_at`), `comments` (**with every revision**,
and the soft-deleted ones, flagged), `attachments` (the files' metadata, the kept original of a
shrunk image and where each file is in the export), `labels`, `projects` (with their sections),
`reminders`, `reminder_history`, `activity` (the whole log of every task), `references` (which
task mentions which), `saved_filters`, `settings` (your To-do settings and the address tasks are
emailed to), `inbound_emails` and `exports`.

*Files* (`files.py`): every uploaded attachment (a task's own and a comment's, the Trash's too; not
the drafts of a comment form nobody saved), as the site shows it now (a shrunk image is the smaller
one) and, ticked separately, the kept originals. Each file costs
`TodoSettings.export_price_per_file`. A frozen (unpaid) account still exports.

*Held back* (README): the zip files of past exports, storage locations and checksums, the text
copies kept for searching, and what the billing of tasks keeps (the month's count).
"""

from apps.billing.account_export import file_charging
from apps.core import account_export as registry

from .files import plan_files, storage
from .records import RECORD_TYPES


def register() -> None:
    charge, refund = file_charging('todo')
    registry.register(
        registry.AccountExporter(
            label='todo',
            name='To-do',
            record_types=RECORD_TYPES,
            plan_files=plan_files,
            storage=storage,
            charge=charge,
            refund=refund,
            held_back=(
                'storage locations and checksums of attached files, the plain-text copies kept '
                'for searching, and the zip files of your past "Download files" exports (they '
                'are listed).',
                'the files themselves, unless you ticked "Also download files": an attachment '
                'record then says where its file is.',
            ),
        )
    )
