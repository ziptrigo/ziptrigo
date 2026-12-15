from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from apps.core import acting as core_acting

from .services import delegation as delegation_service


def delegation(request: HttpRequest) -> dict[str, object]:
    """`delegation_choices`: the accounts the signed-in person may act as (issue #422), for the
    account menu's "Act as" (or, while acting, "Switch to") entries, as `[{id, label}]`: the one
    being acted as is left out.

    Empty, with **no query**, unless the session says the person has grants (`HAS_GRANTS_KEY`, set
    at sign-in and refreshed on the account page) or is acting now: the menu is on every page. Lazy
    besides, so a page that doesn't draw the menu pays nothing. Always the *real* user's
    grants (`request.real_user`)."""
    real = getattr(request, 'real_user', None)
    session = getattr(request, 'session', None)
    if real is None or session is None:
        return {'delegation_choices': []}
    acting = core_acting.for_request(request)
    if acting is None and not session.get(delegation_service.HAS_GRANTS_KEY):
        return {'delegation_choices': []}
    current = acting.grant_id if acting is not None else ''

    def choices() -> list[dict[str, object]]:
        if not real.is_authenticated:
            return []
        return [
            {
                'id': str(grant.pk),
                'label': grant.grantor.name.strip() or grant.grantor.email,
            }
            for grant in delegation_service.accepted_for(real)
            if str(grant.pk) != current
        ]

    return {'delegation_choices': SimpleLazyObject(choices)}
