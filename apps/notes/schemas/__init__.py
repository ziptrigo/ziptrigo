"""Pydantic/ninja schemas for the Notes JWT API (`/api/notes/`)."""

from .filter import (
    NoteFilterCreateSchema,
    NoteFilterOrderSchema,
    NoteFilterParamsSchema,
    NoteFilterSchema,
    NoteFilterUpdateSchema,
)
from .image import (
    NoteImageListSchema,
    NoteImageSchema,
    NoteImageShrinkSchema,
    NoteImageUploadStartSchema,
    NoteImageUploadTicketSchema,
    NoteImageUrlSchema,
)
from .link import (
    NoteLinkCreateSchema,
    NoteLinkSchema,
    NoteLinkUpdateSchema,
    NoteSharedDuplicateSchema,
)
from .note import (
    NoteChecklistSchema,
    NoteConflictSchema,
    NoteCountSchema,
    NoteCreateSchema,
    NoteEncryptedTextSchema,
    NoteKdfSchema,
    NoteListItemSchema,
    NoteListSchema,
    NoteReorderSchema,
    NoteSchema,
    NoteUpdateSchema,
    NoteWrappedKeySchema,
)
from .settings import NoteSettingsSchema, NoteSettingsUpdateSchema
from .tag import (
    NoteTagCreateSchema,
    NoteTagOrderSchema,
    NoteTagRefSchema,
    NoteTagSchema,
    NoteTagUpdateSchema,
)
from .version import NoteVersionListItemSchema, NoteVersionSchema

__all__ = [
    'NoteChecklistSchema',
    'NoteConflictSchema',
    'NoteCountSchema',
    'NoteEncryptedTextSchema',
    'NoteFilterCreateSchema',
    'NoteFilterOrderSchema',
    'NoteFilterParamsSchema',
    'NoteFilterSchema',
    'NoteFilterUpdateSchema',
    'NoteImageListSchema',
    'NoteImageSchema',
    'NoteImageShrinkSchema',
    'NoteImageUploadStartSchema',
    'NoteImageUploadTicketSchema',
    'NoteImageUrlSchema',
    'NoteKdfSchema',
    'NoteLinkCreateSchema',
    'NoteLinkSchema',
    'NoteLinkUpdateSchema',
    'NoteCreateSchema',
    'NoteListItemSchema',
    'NoteListSchema',
    'NoteSchema',
    'NoteUpdateSchema',
    'NoteReorderSchema',
    'NoteSettingsSchema',
    'NoteSharedDuplicateSchema',
    'NoteSettingsUpdateSchema',
    'NoteTagCreateSchema',
    'NoteTagOrderSchema',
    'NoteTagRefSchema',
    'NoteTagSchema',
    'NoteTagUpdateSchema',
    'NoteVersionListItemSchema',
    'NoteVersionSchema',
    'NoteWrappedKeySchema',
]
