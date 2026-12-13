"""The files Notes puts in "Download your data" (issue #416): the images of the notes.

One entry per uploaded image (the Trash's notes too; **never an upload in flight**).
`kind='current'` is the file the site shows now (a shrunk image is the smaller WebP, a HEIC the
converted one); `kind='original'` is the kept original of a shrunk image, while it is kept. Each
costs `NotesSettings.export_price_per_file`. Paths (under `notes/files/` in the zip):
`<note title>/<name>`, under `_Trash/` for a note in the Trash and `_Originals/` for kept originals (a title is one
folder, with a `/` in it turned into `_`, and can never be one of those two).
`ref` is `image:<id>` / `image:<id>:original`.

**A frozen account still plans.** Storage that is not set up (`storage()` answers `None`) has
no images to offer.
"""

from apps.accounts.models import User
from apps.core import account_export as registry
from apps.core.markdown import inline_plain_text

from ..models import NoteImage, NotesSettings
from ..services import storage as notes_storage

NO_TITLE = 'Untitled note'


def storage():
    return notes_storage.get_storage() if notes_storage.is_configured() else None


def current_ref(image_id) -> str:
    return f'image:{image_id}'


def original_ref(image_id) -> str:
    return f'image:{image_id}:original'


def _folder(title: str, *, trashed: bool, original: bool) -> str:
    parts = registry.special_folders(trashed=trashed, original=original)
    parts.append(registry.folder_text(inline_plain_text(title).strip(), NO_TITLE))
    return '/'.join(parts)


def plan_files(user: User, choices: registry.FileChoices) -> registry.FilesPlan:
    config = NotesSettings.load()
    entries: list[registry.FileEntry] = []
    queryset = (
        NoteImage.objects.filter(user=user, uploaded=True)
        .order_by()
        .values_list(
            'id',
            'note__title',
            'note__deleted_at',
            'filename',
            'size_bytes',
            'file_key',
            'kept_file_key',
            'kept_filename',
            'kept_size_bytes',
        )
    )
    for (
        image_id,
        title,
        trashed_at,
        filename,
        size_bytes,
        file_key,
        kept_file_key,
        kept_filename,
        kept_size_bytes,
    ) in queryset.iterator(chunk_size=1000):
        trashed = trashed_at is not None
        if choices.current:
            entries.append(
                registry.FileEntry(
                    ref=current_ref(image_id),
                    key=file_key or notes_storage.image_key(user.pk, image_id),
                    path=f'{_folder(title, trashed=trashed, original=False)}/{filename or "image"}',
                    size_bytes=size_bytes,
                    kind=registry.KIND_CURRENT,
                )
            )
        if choices.originals and kept_file_key:
            entries.append(
                registry.FileEntry(
                    ref=original_ref(image_id),
                    key=kept_file_key,
                    path=f'{_folder(title, trashed=trashed, original=True)}/'
                    f'{kept_filename or filename or "image"}',
                    size_bytes=kept_size_bytes,
                    kind=registry.KIND_ORIGINAL,
                )
            )
    return registry.FilesPlan(entries=entries, price_per_file=config.export_price_per_file)
