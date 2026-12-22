"""Notes' part of "Download your data" (issue #416). Registered with `apps.core.account_export`
from `NotesConfig.ready()`; the long version is CLAUDE.md, "Download your data" and "Notes".

**The rule: the export holds what the user can already see in Notes, and nothing more.**

*Records* (`records.py`; field names follow `/api/notes/` wherever it has the field): `notes` (the
title and the Markdown, the tags, whether it is archived, in the Trash, locked or taken down and
the reason staff gave **the owner sees**, what it cost and when it renews), `versions` (the whole
history: every saved title and text, who saved it and whether through a share link), `tags`, `links`
(every share link **with its code in full**: anyone who has it can read the note, or change it
when it is an editable one), `saved_filters`, `images` (the images of the notes, where each one is
in the export) and `settings`.

*Generated files* (`markdown.py`): every note as a Markdown file, always, whatever formats were
ticked: `notes/markdown/<title>.md` (`_Trash/` for a note in the Trash). An image the export holds
is linked by its relative path in these files, so they open as they look in the site. An encrypted
note also gets a `.encrypted.json` with what its password opens, explained in `ENCRYPTED_NOTES.txt`.

*Files* (`files.py`): the images of the notes (current, and the kept originals of shrunk ones,
ticked separately), the Trash's too, never an upload in flight. Each costs
`NotesSettings.export_price_per_file`. A frozen (unpaid) account still exports. The images' storage
is optional: while it is not set up there are no files to offer.

*Held back* (README): reports made about shared notes and what staff wrote about them, the IP
addresses of whoever reported, and the plain-text copies kept for searching.
"""

from apps.billing.account_export import file_charging
from apps.core import account_export as registry

from .files import plan_files, storage
from .markdown import extra_files
from .records import RECORD_TYPES


def register() -> None:
    charge, refund = file_charging('notes')
    registry.register(
        registry.AccountExporter(
            label='notes',
            name='Notes',
            record_types=RECORD_TYPES,
            extra_files=extra_files,
            plan_files=plan_files,
            storage=storage,
            charge=charge,
            refund=refund,
            held_back=(
                'reports other people made about a note you shared, who made them and what staff '
                'wrote about them (the reason a note was taken down, if one was, is in the note).',
                'the readable text of encrypted notes, which we do not have: they are in '
                'notes/markdown as .encrypted.json files, and notes/ENCRYPTED_NOTES.txt says how to '
                'open those with the password of the note.',
                'the encrypted keys of the share links of encrypted notes.',
                'storage locations and checksums of images, and the plain-text copies kept for '
                'searching.',
                'the images themselves, unless you ticked "Also download files": an image record '
                'then says where its file is. Every note is in notes/markdown as a .md file '
                'whatever you ticked.',
            ),
        )
    )
