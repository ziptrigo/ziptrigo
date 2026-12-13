"""The files To-do puts in "Download your data" (issue #416): what `plan_files` offers.

One entry per uploaded attachment: a task's own file and a comment's file, the Trash's included;
**never an upload still in flight** (`uploaded=False`) nor a draft nobody saved (a file uploaded
for a comment form that was never submitted: invisible in the site). `kind='current'` is the file
the site shows now (a shrunk image is the smaller WebP); `kind='original'` is the kept original of a
shrunk image, while it is kept. Each costs `TodoSettings.export_price_per_file`.

Paths (under `todo/files/` in the zip): `<number> - <title>/<name>`, `<number> - <title>/comments/
<name>` for a comment's file, under `_Trash/` for a task in the Trash and `_Originals/` for kept
originals; the title is the plain text of the title (its Markdown marks dropped, a `/` in it turned
into `_`, so the task is always one folder). `ref` is
`attachment:<id>` / `attachment:<id>:original`.
"""

from django.db.models import Q

from apps.accounts.models import User
from apps.core import account_export as registry
from apps.core.markdown import inline_plain_text

from ..models import Attachment, TodoSettings
from ..services import storage as todo_storage


def storage():
    return todo_storage.get_storage()


def current_ref(attachment_id) -> str:
    return f'attachment:{attachment_id}'


def original_ref(attachment_id) -> str:
    return f'attachment:{attachment_id}:original'


def _folder(number: int, title: str, *, comment: bool, trashed: bool, original: bool) -> str:
    plain = inline_plain_text(title).strip() or 'task'
    parts = registry.special_folders(trashed=trashed, original=original)
    parts.append(registry.folder_text(f'{number} - {plain}', f'{number}'))
    if comment:
        parts.append('comments')
    return '/'.join(parts)


def plan_files(user: User, choices: registry.FileChoices) -> registry.FilesPlan:
    config = TodoSettings.load()
    entries: list[registry.FileEntry] = []
    queryset = (
        Attachment.objects.filter(user=user, uploaded=True)
        # A draft of a comment form that was never saved is not in the site.
        .exclude(Q(for_comment=True) & Q(comment__isnull=True))
        .order_by()
        .values_list(
            'id',
            'task__number',
            'task__title',
            'task__deleted_at',
            'comment_id',
            'filename',
            'size_bytes',
            'file_key',
            'kept_file_key',
            'kept_filename',
            'kept_size_bytes',
        )
    )
    for (
        attachment_id,
        number,
        title,
        trashed_at,
        comment_id,
        filename,
        size_bytes,
        _file_key,
        kept_file_key,
        kept_filename,
        kept_size_bytes,
    ) in queryset.iterator(chunk_size=1000):
        common = {
            'number': number,
            'title': title,
            'comment': comment_id is not None,
            'trashed': trashed_at is not None,
        }
        if choices.current:
            entries.append(
                registry.FileEntry(
                    ref=current_ref(attachment_id),
                    key=_key_of(user, attachment_id, _file_key),
                    path=f'{_folder(original=False, **common)}/{filename or "file"}',
                    size_bytes=size_bytes,
                    kind=registry.KIND_CURRENT,
                )
            )
        if choices.originals and kept_file_key:
            entries.append(
                registry.FileEntry(
                    ref=original_ref(attachment_id),
                    key=kept_file_key,
                    path=f'{_folder(original=True, **common)}/{kept_filename or filename or "file"}',
                    size_bytes=kept_size_bytes,
                    kind=registry.KIND_ORIGINAL,
                )
            )
    return registry.FilesPlan(entries=entries, price_per_file=config.export_price_per_file)


def _key_of(user: User, attachment_id, file_key: str) -> str:
    """The object the row's file is at: its own key, else the default made from the ids (what
    `Attachment.object_key` says, without loading the row)."""
    return file_key or todo_storage.attachment_key(user.pk, attachment_id)
