"""Notes' records for "Download your data" (issue #416): what each record type holds, its schema
and the streams that produce it. See the package docstring for the rule they follow."""

from collections.abc import Iterator
from typing import Any

from django.db.models import F

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso, text

from ..models import (
    EditorKind,
    LinkMode,
    Note,
    NoteImage,
    NotesAccount,
    NoteVersion,
    SavedFilter,
    ShareLink,
    Tag,
)
from ..services.links import link_url
from .files import current_ref, original_ref

SHRINK_STATES = ('pending', 'shrunk', 'kept', 'refused', 'failed', 'undone')
SOMEONE = 'Someone'


def _choices(enum) -> list[str]:
    return [value for value, _label in enum.choices]


def _notes(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Note.objects.filter(user=context.user)
        .defer('title_text', 'content_text')
        .prefetch_related('tags')
        .order_by('position', '-created_at', 'pk')
        .iterator(chunk_size=200)
    )
    for note in queryset:
        tags = sorted(note.tags.all(), key=lambda tag: (tag.position, tag.name))
        taken_down = note.taken_down_at is not None
        yield {
            'id': str(note.pk),
            'title': note.title,
            'content': note.content,
            'encrypted': note.is_encrypted,
            'encrypted_content': note.encrypted_content,
            'wrapped_key': note.wrapped_key,
            'version': note.version,
            'tags': [tag.name for tag in tags],
            'tag_ids': [str(tag.pk) for tag in tags],
            'position': note.position,
            'archived_at': iso(note.archived_at),
            'deleted_at': iso(note.deleted_at),
            'is_free': note.is_free,
            'paid_through': iso(note.paid_through),
            'locked': note.locked_at is not None,
            'locked_at': iso(note.locked_at),
            'taken_down': taken_down,
            'taken_down_at': iso(note.taken_down_at),
            'takedown_reason': note.takedown_reason if taken_down else None,
            'charged_credits': note.charged_credits,
            'created_at': iso(note.created_at),
            'updated_at': iso(note.updated_at),
        }


def _editor_name(version: Any) -> str:
    if version.editor_kind == EditorKind.ANONYMOUS or version.editor_id is None:
        return SOMEONE
    return version.editor_account_name or SOMEONE


def _versions(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        NoteVersion.objects.filter(note__user=context.user)
        .annotate(editor_account_name=F('editor__name'))
        .order_by('note__created_at', 'note_id', 'number')
        .iterator(chunk_size=200)
    )
    for version in queryset:
        yield {
            'id': str(version.pk),
            'note_id': str(version.note_id),
            'number': version.number,
            'title': version.title,
            'content': version.content,
            'encrypted_content': version.encrypted_content,
            'editor_kind': version.editor_kind,
            'editor_name': _editor_name(version),
            'via_link': version.link_id is not None,
            'link_id': text(version.link_id),
            'created_at': iso(version.created_at),
            'updated_at': iso(version.updated_at),
        }


def _tags(context: registry.ExportContext) -> Iterator[registry.Record]:
    for tag in Tag.objects.filter(user=context.user).order_by('position', 'name'):
        yield {
            'id': str(tag.pk),
            'name': tag.name,
            'color': tag.color,
            'description': tag.description,
            'position': tag.position,
            'created_at': iso(tag.created_at),
        }


def _links(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        ShareLink.objects.filter(note__user=context.user)
        .order_by('note__created_at', 'note_id', 'created_at', 'pk')
        .iterator(chunk_size=500)
    )
    for link in queryset:
        yield {
            'id': str(link.pk),
            'note_id': str(link.note_id),
            'url': link_url(link),
            'code': link.code,
            'mode': link.mode,
            'label': link.label,
            'password_protected': link.is_password_protected,
            'expires_at': iso(link.expires_at),
            'revoked_at': iso(link.revoked_at),
            'active': link.is_active(),
            'max_views': link.max_views,
            'view_count': link.view_count,
            'last_viewed_at': iso(link.last_viewed_at),
            'deletes_note': link.deletes_note,
            'created_at': iso(link.created_at),
            'last_edited_at': iso(link.last_edited_at),
        }


def _saved_filters(context: registry.ExportContext) -> Iterator[registry.Record]:
    for saved in SavedFilter.objects.filter(user=context.user):
        yield {
            'id': str(saved.pk),
            'name': saved.name,
            'position': saved.position,
            'params': saved.params or {},
            'created_at': iso(saved.created_at),
        }


def _shrink(image: NoteImage) -> dict[str, Any] | None:
    """What shrinking an image came to (`NoteImageShrinkSchema`'s fields), `null`: never tried."""
    report = image.shrink or {}
    state = report.get('state')
    if state not in SHRINK_STATES:
        return None
    reason = report.get('reason')
    return {
        'state': state,
        'reason': str(reason) if state == 'refused' and reason else None,
        'converted': bool(report.get('converted')),
        'from_bytes': report.get('from_bytes'),
        'to_bytes': report.get('to_bytes'),
        'at': report.get('at') or None,
    }


def _images(context: registry.ExportContext) -> Iterator[registry.Record]:
    from ..services.images import reference_for

    queryset = (
        NoteImage.objects.filter(user=context.user, uploaded=True)
        .order_by('note__created_at', 'note_id', 'created_at', 'pk')
        .iterator(chunk_size=1000)
    )
    for image in queryset:
        yield {
            'id': str(image.pk),
            'note_id': str(image.note_id),
            'filename': image.filename,
            'size_bytes': image.size_bytes,
            'content_type': image.content_type,
            'width': image.width,
            'height': image.height,
            'reference': reference_for(image),
            'shrink': _shrink(image),
            'file': context.paths.get(current_ref(image.pk)),
            'original': (
                {
                    'filename': image.kept_filename,
                    'content_type': image.kept_content_type,
                    'size_bytes': image.kept_size_bytes,
                    'kept_until': iso(image.kept_until),
                    'file': context.paths.get(original_ref(image.pk)),
                }
                if image.kept_file_key
                else None
            ),
            'created_at': iso(image.created_at),
        }


def _settings(context: registry.ExportContext) -> Iterator[registry.Record]:
    # Read, never created: exporting must not make a Notes account.
    account = NotesAccount.objects.filter(user=context.user).first()
    if account is None:
        return
    yield {
        'shrink_new_images': account.shrink_new_images,
        'storage_paused': account.is_frozen,
        'created_at': iso(account.created_at),
    }


NOTE_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'title': s.string(),
        'content': s.string(
            description='Markdown, as stored. An image is `![name](image:<id>)`; see images.json '
            'for where each is in this export. The same text is in markdown/<title>.md.'
        ),
        'encrypted': s.boolean(
            description='An encrypted note: `content` is empty and the text is `encrypted_content`.'
        ),
        'encrypted_content': s.free_object(
            nullable=True,
            description='The text, encrypted in your browser (AES-256-GCM, base64url values). Only '
            'your password for the note opens it.',
        ),
        'wrapped_key': s.free_object(
            nullable=True,
            description='The key of the text, encrypted with a key made from your password '
            '(PBKDF2-HMAC-SHA256 with this salt and number of rounds, then HKDF). '
            'ENCRYPTED_NOTES.txt explains how to open it.',
        ),
        'version': s.integer(description='Counts the saves of the title or content.'),
        'tags': s.array(s.string(), description='Tag names.'),
        'tag_ids': s.array(s.uuid()),
        'position': s.integer(description='Your manual order.'),
        'archived_at': s.datetime(nullable=True),
        'deleted_at': s.datetime(nullable=True, description='When it went to the Trash.'),
        'is_free': s.boolean(description='Made in a free slot: it never renews.'),
        'paid_through': s.datetime(nullable=True, description='The date a paid note renews on.'),
        'locked': s.boolean(description='Its renewal could not be paid: read-only until it is.'),
        'locked_at': s.datetime(nullable=True),
        'taken_down': s.boolean(),
        'taken_down_at': s.datetime(nullable=True),
        'takedown_reason': s.string(
            nullable=True, description='Why staff took it down, as the site tells you.'
        ),
        'charged_credits': s.integer(),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
    }
)

VERSION_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'note_id': s.uuid(),
        'number': s.integer(),
        'title': s.string(),
        'content': s.string(description='The note as that save left it.'),
        'encrypted_content': s.free_object(
            nullable=True, description='The same for an encrypted note, encrypted with its key.'
        ),
        'editor_kind': s.string(enum=_choices(EditorKind)),
        'editor_name': s.string(description='"Someone" for anyone who was not signed in.'),
        'via_link': s.boolean(description='Saved through a shared link.'),
        'link_id': s.uuid(nullable=True),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
    }
)

TAG_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'color': s.string(),
        'description': s.string(),
        'position': s.integer(),
        'created_at': s.datetime(),
    }
)

LINK_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'note_id': s.uuid(),
        'url': s.string(
            description='The address to hand out, in full. Anyone who has it can open the note '
            '(and change it, for an editable link): revoke the links you no longer need.'
        ),
        'code': s.string(),
        'mode': s.string(enum=_choices(LinkMode)),
        'label': s.string(),
        'password_protected': s.boolean(
            description='Visitors have to enter a password first. Only its hash is kept, which is '
            'not exported.'
        ),
        'expires_at': s.datetime(nullable=True),
        'revoked_at': s.datetime(nullable=True),
        'active': s.boolean(description='Not revoked, not expired and not used up.'),
        'max_views': s.integer(
            nullable=True, description='How often a link of an encrypted note can be opened.'
        ),
        'view_count': s.integer(description='How often it was, for an encrypted note.'),
        'last_viewed_at': s.datetime(nullable=True),
        'deletes_note': s.boolean(
            description='The last opening of the link deletes the encrypted note too.'
        ),
        'created_at': s.datetime(),
        'last_edited_at': s.datetime(nullable=True),
    }
)

SAVED_FILTER_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'name': s.string(),
        'position': s.integer(),
        'params': s.free_object(description='The search and filters, as Notes stores them.'),
        'created_at': s.datetime(),
    }
)

IMAGE_SCHEMA = s.obj(
    {
        'id': s.uuid(),
        'note_id': s.uuid(),
        'filename': s.string(),
        'size_bytes': s.integer(description='The stored file, which may have been shrunk.'),
        'content_type': s.string(),
        'width': s.integer(nullable=True),
        'height': s.integer(nullable=True),
        'reference': s.string(description='The Markdown that shows the image in a note.'),
        'shrink': s.obj(
            {
                'state': s.string(enum=list(SHRINK_STATES)),
                'reason': s.string(nullable=True),
                'converted': s.boolean(),
                'from_bytes': s.integer(nullable=True),
                'to_bytes': s.integer(nullable=True),
                'at': s.string(nullable=True),
            },
            nullable=True,
            description='What shrinking the image came to; null when it never was.',
        ),
        'file': s.string(
            nullable=True,
            description='Where the image is in this export (relative to this folder); null when '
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

SETTINGS_SCHEMA = s.obj(
    {
        'shrink_new_images': s.boolean(),
        'storage_paused': s.boolean(description='Your image storage was unpaid.'),
        'created_at': s.datetime(),
    }
)

RECORD_TYPES = (
    registry.RecordType(
        name='notes',
        schema=NOTE_SCHEMA,
        records=_notes,
        description='Every note, archived and in the Trash too (deleted_at).',
    ),
    registry.RecordType(
        name='versions',
        schema=VERSION_SCHEMA,
        records=_versions,
        description='The history of every note: each saved title and text.',
    ),
    registry.RecordType(name='tags', schema=TAG_SCHEMA, records=_tags, description='Your tags.'),
    registry.RecordType(
        name='links',
        schema=LINK_SCHEMA,
        records=_links,
        description='The share links of your notes, revoked and expired ones too.',
    ),
    registry.RecordType(
        name='saved_filters',
        schema=SAVED_FILTER_SCHEMA,
        records=_saved_filters,
        description='Your saved filters.',
    ),
    registry.RecordType(
        name='images',
        schema=IMAGE_SCHEMA,
        records=_images,
        description='The images added to your notes.',
    ),
    registry.RecordType(
        name='settings',
        schema=SETTINGS_SCHEMA,
        records=_settings,
        single=True,
        description='Your Notes settings.',
    ),
)
