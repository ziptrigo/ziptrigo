"""`POST /api/notes/shared/{code}/duplicate`: copy a note someone shared with a link into the
caller's own notes."""

from typing import Annotated

from django.http import Http404
from ninja import Body, Query
from ninja.errors import HttpError

from apps.core import ratelimit

from .. import services
from ..schemas import NoteSchema, NoteSharedDuplicateSchema
from ..services import LinkPasswordChangedError, LinkUnavailableError, links, passwords
from .common import charge, mapped_errors, note_response
from .router import router

NOT_FOUND = 'Shared note not found'
PASSWORD_NEEDED = 'This note is protected: send its password as `password`.'
WRONG_PASSWORD = 'password: Incorrect password.'


@router.post('/shared/{code}/duplicate', response={201: NoteSchema})
def duplicate_shared_note(
    request,
    code: str,
    payload: NoteSharedDuplicateSchema | None = Body(None),  # ty: ignore[not-callable]
    expected_cost: Annotated[int | None, Query(ge=0)] = None,  # ty: ignore[not-callable]
):
    """Copy the note a share link (`<site>/n/<code>`) points to into your own notes: its title,
    content and the images the content shows, no tags, links or history. A normal new note: free
    while a free slot is open, else the creation price; `expected_cost` guards it (a 409 if it
    differs). The images count toward your storage; a 402 while your image storage is paused. A 404
    for a code that doesn't work (revoked, expired, unknown, or its note is in the Trash, locked or
    taken down: the same answer for all, also when that changes while the copy is being made).

    A link that asks for a password needs it in the body (`{"password": "..."}`): a 403 without it or
    with a wrong one. Attempts share the website's limits (a 429 over them). No body is needed
    otherwise."""
    link = links.get_available(code)
    if link is None:
        raise Http404(NOT_FOUND)
    if link.is_password_protected:
        password = payload.password if payload is not None else None
        if not password:
            raise HttpError(403, PASSWORD_NEEDED)
        right, refused = passwords.try_password(request, link, password)
        if refused is not None:
            ratelimit.enforce(refused)
        if not right:
            raise HttpError(403, WRONG_PASSWORD)
    note = link.note
    with mapped_errors():
        services.check_can_create(request.auth, title=note.title, content=note.content)
        services.check_copy_images(note, request.auth)
        services.check_can_afford(request.auth, services.quote_create(request.auth))
        charge(request, 'NOTES_CREATE_USER')
        try:
            # Whether the link still works is decided again inside, on a fresh read.
            copy = services.duplicate_shared(link, request.auth, expected_cost=expected_cost)
        except LinkPasswordChangedError:
            raise HttpError(403, PASSWORD_NEEDED) from None
        except LinkUnavailableError:
            raise Http404(NOT_FOUND) from None
    return 201, note_response(request, copy)
