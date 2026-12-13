"""Where the account export's zip files are kept (issue #416): the bucket of whichever app
registers it. `core` has no bucket and can't import a product, so file transfer (which already
holds the site's largest objects and its CORS and lifecycle) registers a factory from its
`AppConfig.ready()`, with the key prefix its IAM scope covers
(`transfers/account-exports/`): the parts are
`<prefix>/<user id>/<export id>/part-NN.zip`.

With no factory registered, or one that answers `None` (the bucket is not set up in this
environment), the feature is off: the page says so, starting an export is refused and the jobs
do nothing. The zips are never billed and are not part of any account's `stored_bytes`; they are
kept `CoreSettings.account_export_retention_days` and then deleted.

**The prefix is not under the user's own prefix** (`transfers/<transfer id>/...` and the other
apps' `<app>/users/<user>/...` are where each app keeps its own): deleting an account must delete
`export_prefix(user_id)` explicitly (issue #417).
"""

from collections.abc import Callable
from typing import Any

#: `S3Storage`, typed loosely: `core` doesn't depend on a product's storage module.
type Storage = Any

_factory: Callable[[], Storage | None] | None = None
_prefix = 'account-exports'


def set_storage(factory: Callable[[], Storage | None] | None, *, prefix: str | None = None) -> None:
    """Register the storage the zips are written to. `factory()` returns the `S3Storage`, or
    `None` when it is not set up. `prefix` is the key prefix (no slashes at the ends)."""
    global _factory, _prefix
    _factory = factory
    if prefix is not None:
        _prefix = prefix.strip('/')


def get_storage() -> Storage | None:
    """The storage, or `None` when the feature is off."""
    return _factory() if _factory is not None else None


def is_available() -> bool:
    return get_storage() is not None


def require_storage() -> Storage:
    storage = get_storage()
    if storage is None:
        raise RuntimeError('The account export has no storage')
    return storage


def user_prefix(user_id: object) -> str:
    """Every export of a user, with the trailing slash: what deleting the account deletes."""
    return f'{_prefix}/{user_id}/'


def export_prefix(user_id: object, export_id: object) -> str:
    """Every object of one export, with the trailing slash."""
    return f'{user_prefix(user_id)}{export_id}/'


def part_key(user_id: object, export_id: object, number: int) -> str:
    return f'{export_prefix(user_id, export_id)}part-{number:02d}.zip'
