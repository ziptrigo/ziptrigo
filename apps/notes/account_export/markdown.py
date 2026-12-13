"""Every note as a Markdown file in "Download your data" (issue #416): `notes/markdown/<title>.md`,
under `Trash/` for a note in the Trash. They are written whatever formats the user ticked: the
note, as plain text anyone can open, is what a person who downloads their notes wants most.

The file is the note's Markdown as stored, except that **an image the export holds** is linked by
its relative path (`![photo](../files/My%20note/photo.webp)`) instead of `image:<id>`, which only
the site understands, so the file shows its pictures wherever it is opened. An image that was not
downloaded (not ticked, gone, storage off) keeps its `image:<id>` reference. The JSON keeps the
Markdown exactly as stored. `core` makes each name unique and safe (`name (1).md` for a second note
of the same title).
"""

import re
from collections.abc import Iterator
from urllib.parse import quote

from apps.core import account_export as registry

from ..models import Note
from .files import NO_TITLE, current_ref

FOLDER = 'markdown'
TRASH = 'Trash'

_REFERENCE = re.compile(r'\(image:([A-Za-z0-9-]{1,64})\)', re.IGNORECASE)


def link_images(content: str, paths: dict[str, str] | object, depth: int) -> str:
    """`content` with each `image:<id>` the export holds replaced by its path, `depth` folders
    below the app's folder (`../` that many times, then `files/...`)."""

    def replace(match: re.Match) -> str:
        path = paths.get(current_ref(match.group(1).lower()))  # ty: ignore[unresolved-attribute]
        if not path:
            return match.group(0)
        return f'({"../" * depth}{quote(path, safe="/")})'

    return _REFERENCE.sub(replace, content)


def extra_files(context: registry.ExportContext) -> Iterator[registry.ExtraFile]:
    queryset = (
        Note.objects.filter(user=context.user)
        .only('id', 'title', 'content', 'deleted_at')
        .order_by('created_at', 'pk')
        .iterator(chunk_size=200)
    )
    for note in queryset:
        trashed = note.deleted_at is not None
        folder = f'{FOLDER}/{TRASH}' if trashed else FOLDER
        name = (note.title or '').replace('\n', ' ').strip() or NO_TITLE
        text = link_images(note.content, context.paths, 2 if trashed else 1)
        yield registry.ExtraFile(path=f'{folder}/{name}.md', chunks=text.encode())
