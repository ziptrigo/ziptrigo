"""Every note as a Markdown file in "Download your data" (issue #416): `notes/markdown/<title>.md`,
under `_Trash/` for a note in the Trash. They are written whatever formats the user ticked: the
note, as plain text anyone can open, is what a person who downloads their notes wants most.

The file is the note's Markdown as stored, except that **an image the export holds** is linked by
its relative path (`![photo](../files/My%20note/photo.webp)`) instead of `image:<id>`, which only
the site understands, so the file shows its pictures wherever it is opened. An image that was not
downloaded (not ticked, gone, storage off) keeps its `image:<id>` reference. The JSON keeps the
Markdown exactly as stored. A `/` or `\\` in a title becomes `_`, so a note is always one file at the
depth its links count; `core` makes each name unique and safe (`name (1).md` for a second note of the
same title). **An image only kept as an original** (the user ticked "Kept originals" and not "Current
files") is linked to that original, so the file still shows its pictures.

**An encrypted note** has no text to write: its `.md` says so, and next to it `<title>.encrypted.json`
holds the encrypted text and its key, whatever formats were ticked (a spreadsheet cell would cut a
long one). `ENCRYPTED_NOTES.txt` (`encrypted_notes.txt` here) explains the format and has a program
that opens these files without the site; it is only there for someone who has such a note.
"""

import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from urllib.parse import quote

from apps.core import account_export as registry

from ..models import Note
from .files import NO_TITLE, current_ref, original_ref

FOLDER = 'markdown'
_SEPARATORS = str.maketrans({'/': '_', '\\': '_'})

#: A Markdown image's target, `](image:<id>)`, with the optional title Markdown allows after it
#: (`](image:<id> "title")`): not the same text in a code span or a plain parenthesis.
_REFERENCE = re.compile(
    r'(\]\()image:([A-Za-z0-9-]{1,64})((?:[ \t]+(?:"[^"\n]*"|\'[^\'\n]*\'))?\))', re.IGNORECASE
)


def link_images(content: str, paths: Mapping[str, str], depth: int) -> str:
    """`content` with each `image:<id>` the export holds replaced by its path, `depth` folders
    below the app's folder (`../` that many times, then `files/...`)."""

    def replace(match: re.Match) -> str:
        image_id = match.group(2).lower()
        path = paths.get(current_ref(image_id)) or paths.get(original_ref(image_id))
        if not path:
            return match.group(0)
        return f'{match.group(1)}{"../" * depth}{quote(path, safe="/")}{match.group(3)}'

    return _REFERENCE.sub(replace, content)


#: What the .md file of an encrypted note says: the site can't write its text.
ENCRYPTED_TEXT = (
    'This note is encrypted, so its text is not here. The .encrypted.json file with the same name '
    'holds it: ENCRYPTED_NOTES.txt says how to open that with the password of the note. You can '
    'also read the note on the website.\n'
)
EXPLANATION = Path(__file__).with_name('encrypted_notes.txt')


def extra_files(context: registry.ExportContext) -> Iterator[registry.ExtraFile]:
    queryset = (
        Note.objects.filter(user=context.user)
        .only(
            'id',
            'title',
            'content',
            'is_encrypted',
            'encrypted_content',
            'wrapped_key',
            'deleted_at',
        )
        .order_by('created_at', 'pk')
        .iterator(chunk_size=200)
    )
    explained = False
    for note in queryset:
        trashed = note.deleted_at is not None
        folder = '/'.join([FOLDER, *registry.special_folders(trashed=trashed, original=False)])
        title = (note.title or '').replace('\n', ' ').strip() or NO_TITLE
        # One file in `folder`: a `/` in a title must not make folders, or the links' depth is off.
        name = f'{folder}/{title.translate(_SEPARATORS)}'
        path = f'{name}.md'
        if note.is_encrypted:
            text = ENCRYPTED_TEXT
            if not explained:
                explained = True
                yield registry.ExtraFile(
                    path='ENCRYPTED_NOTES.txt', chunks=EXPLANATION.read_bytes()
                )
            data = {
                'id': str(note.pk),
                'title': note.title,
                'encrypted_content': note.encrypted_content,
                'wrapped_key': note.wrapped_key,
            }
            yield registry.ExtraFile(
                path=f'{name}.encrypted.json',
                chunks=json.dumps(data, ensure_ascii=False, indent=2).encode(),
            )
        else:
            text = link_images(note.content, context.paths, path.count('/'))
        yield registry.ExtraFile(path=path, chunks=text.encode())
