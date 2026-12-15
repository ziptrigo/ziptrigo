"""Schemas of the delegate's endpoints of the JWT API (issue #422): the accounts the caller can act
as. Acting itself is the `X-Act-As` header (see `apps.accounts.auth`)."""

from datetime import datetime

from ninja import Schema


class DelegationAppSchema(Schema):
    label: str
    """The product's label, as the grant stores it (`todo`, `receipts`, ...)."""
    name: str
    """Its display name."""


class DelegationReceivedSchema(Schema):
    id: str
    """The grant's id: what to send as `X-Act-As` to act as this account."""
    grantor: str
    """Who let you use their apps: their account name, else their email address."""
    apps: list[DelegationAppSchema]
    """The apps you may use as them, in the site's order."""
    api_prefixes: list[str]
    """The API paths open while acting under this grant (`/api/todo`, ...; `/api/vendors` while
    Receipts or W-9 Tracker is one of the apps). Anything else answers 403."""
    accepted_at: datetime
