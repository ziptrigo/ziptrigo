"""The delegate's side of acting as another account through the JWT API (issue #422).

Acting itself needs no endpoint: the client sends `X-Act-As: <grant id>` with any request to a
granted app's API (`apps.accounts.auth`). These two endpoints are the caller's own, so they are
called **without** that header (with it they answer 403, like every path a grant doesn't open):

- `GET /api/delegations/received`: the accounts the caller can act as (what an app offers as "Act
  as"), with the grant id to send and the API paths each opens.
- `POST /api/delegations/{id}/stop`: the app's "Stop acting": closes the log row the grantor reads.
  Optional (a row closes by itself after `delegation.API_IDLE` without a request) and idempotent.

Inviting, accepting, declining and leaving are on the website's account page. No rate limit: one
read of the caller's own grants, one conditional update.
"""

from uuid import UUID

from ninja import Router
from ninja.errors import HttpError

from apps.core.products import get_products

from ..auth import JWTAuth
from ..models import AccountDelegation, User
from ..schemas import DelegationReceivedSchema
from ..services import delegation

router = Router()
jwt_auth = JWTAuth()


def _prefixes(apps: list[str]) -> list[str]:
    wanted = set(apps)
    found = [
        product.api_prefix
        for product in get_products()
        if product.label in wanted and product.api_prefix
    ]
    if wanted & delegation.VENDOR_APPS:
        found.append(delegation.VENDORS_API_PREFIX)
    return found


@router.get('/received', response=list[DelegationReceivedSchema], auth=jwt_auth)
def received(request):
    """The accounts you can act as: accepted grants that are not revoked, whose owner can still
    share (an active account with a confirmed email). Empty while your own email is not confirmed.
    Send a grant's `id` as the `X-Act-As` header to use its apps as that account: every request is
    then answered as them (their data, credits, settings and rate limits), and only the paths in
    `api_prefixes` open. Call this endpoint without the header."""
    user: User = request.auth
    if not delegation.can_take_part(user):
        return []
    names = dict(delegation.product_choices())
    return [
        {
            'id': str(grant.pk),
            'grantor': grant.grantor.name.strip() or grant.grantor.email,
            'apps': [{'label': label, 'name': names.get(label, label)} for label in grant.apps],
            'api_prefixes': _prefixes(grant.apps),
            'accepted_at': grant.accepted_at,
        }
        for grant in delegation.accepted_for(user)
    ]


@router.post('/{uuid:grant_id}/stop', response={204: None}, auth=jwt_auth)
def stop(request, grant_id: UUID):
    """Stop acting under a grant: closes the open log row the account's owner reads ("you used
    their apps from ... to ..."). Idempotent, also for a grant that has since ended. 404 for a grant
    you are not the delegate of. Call it without the `X-Act-As` header; a later request with the
    header simply opens a new row."""
    user: User = request.auth
    grant = AccountDelegation.objects.filter(pk=grant_id, delegate=user).first()
    if grant is None:
        raise HttpError(404, 'Not found.')
    delegation.stop_api(grant)
    return 204, None
