"""The registry behind "Download your data" (issue #416): one zip with everything the site holds
about an account, built in the background by the shared export engine
(`apps.core.services.exports`, the `AccountExport` kind in `apps.core.services.account_export`).

`core` can't import a product, so what an app puts in the zip is given to it the way products
register themselves (`apps.core.products`), their cost sections (`costs`) and the documents they can
take (`document_targets`): an app registers one frozen `AccountExporter` from its `AppConfig.ready()`,
keyed by its label. **Products and non-products alike register** (account, billing, notifications
and feedback are not products), and **every product must** (a test fails for one that doesn't: see
`apps/core/tests/test_account_export_registry.py`, `PENDING_PRODUCTS`).

**The rule an exporter follows: the export holds what the user can already see in the app, and
nothing more.** No secrets (password hashes, tokens, push endpoints, link password hashes), no
other people's IP addresses, nothing staff wrote about the user's content; other people's names and
emails that the app shows (recipients, invitees, contacts) are kept; share-link codes and inbox
addresses are kept in full (the README warns about them). Use the JWT API's field names wherever
the API has the field; own fuller format otherwise; stable ids (UUIDs, numbers); file paths
relative to the app's folder.

**What an exporter provides** (all hooks are called with `core`'s transaction rules in mind: see
each one):

- `record_types` -- the JSON. One `RecordType` per file: `<label>/<name>.json`, an array of
  records (or one object with `single=True`), each record a plain `dict` of JSON-ready values
  (strings for dates and UUIDs, numbers, booleans, `None`, lists, dicts), **streamed** (any iterable:
  a generator over a `.iterator()`), so memory stays bounded (with `.iterator(chunk_size=N)` plus
  `prefetch_related`, Django runs the prefetches once for every chunk: the query count is constant
  *per chunk*, a few more past every `N` rows, never per row). `schema` is the JSON Schema of **one
  record** (`type: object`, `properties`, ...); core wraps it into the file's schema
  (`<label>/schemas/<name>.schema.json`) and, for the XLSX, uses its `properties` as the columns
  (a nested value is flattened into text). Trashed things are included and carry their
  `deleted_at`. A hook that raises is logged and reported "not available" in `manifest.json`; the
  other apps still export.
- `extra_files` -- other files for the app's folder that are generated, not stored (Notes' `.md`).
  Called when part 1 is built; `ExtraFile(path, chunks)`, `path` relative to the app's folder
  (not under `files/`, which is for stored files; a name already taken in the zip is
  de-duplicated).
- `plan_files` + `storage` -- the stored files (receipts, attachments, images ...). `plan_files(user,
  choices)` returns a `FilesPlan`: one `FileEntry(ref, key, path, size_bytes, kind)` per file that
  would be written, `kind` being `'current'` (what the app shows now) or `'original'` (the kept
  original of a shrunk file); only the kinds in `choices` (`FileChoices`). **Every entry costs
  `price_per_file`**, so a shrunk file plus its original is two. `ref` is the app's own id for the
  file (`'attachment:<uuid>'`); the `records` hooks find where it ended up with
  `ctx.paths.get(ref)` (relative to the app's folder: `files/Acme/x.pdf`, `None` when it was not
  written). `path` is relative to the app's **`files/` folder** (`Acme/x.pdf`, not `files/Acme/x.pdf`):
  **core always puts stored files under `<label>/files/` itself** (so they can't share a name with a
  generated file) and cleans every component, keeps paths unique (ignoring case) and prefixes the
  folder. An `ExtraFile` path (generated, relative to the app's folder) is made unique against
  everything else in the zip by core, `name (1).md` on a clash. `storage()` returns the `S3Storage` the files
  are read from, `None` while that app's storage is not set up (the app's files are then skipped
  and the README says so). **Which files go in is fixed (by key) when the export is requested.**
  Paused (unpaid) storage still exports: `plan_files` must not refuse for it.
- `charge(user, credits, description)` / `refund(user, credits, description)` -- the app's files
  are charged to the app (`billing.spend_credits(source='<label>')`, `add_credits(tx_type=REFUND)`).
  **They run inside the one transaction core opens** (all-or-nothing across apps): they must not
  call S3, open a transaction of their own that commits separately or queue work that can't be
  undone. `charge` raises the exception `register_credits` was given as `insufficient` when the
  balance can't cover it.
- `warning` -- text the dialog shows when this app's files are ticked, and the README repeats
  (W-9 files hold full taxpayer IDs).
- `held_back` -- lines for the README's "held but not exported" list (what the app keeps and does
  not export, and why).

`register_credits` (billing) and `set_email_confirmer` (accounts) are the two other hooks `core`
needs from above it: the balance and its "not enough" exception, and confirming an address.
"""

import re
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

#: Version of the export's file formats, written to `manifest.json`. Raised when a file's layout
#: changes in a way an importer would care about.
SCHEMA_VERSION = 1

#: A record: a plain dict of JSON-ready values.
type Record = dict[str, Any]

#: File names inside an app's folder: `tasks` -> `tasks.json`, the sheet `tasks`.
_NAME = re.compile(r'^[a-z][a-z0-9_]{0,63}$')

KIND_CURRENT = 'current'
KIND_ORIGINAL = 'original'
FILE_KINDS = (KIND_CURRENT, KIND_ORIGINAL)

#: The two special folders an app's stored files may sit in (`<label>/files/_Trash/...` for
#: something in the Trash, `_Originals/...` for kept originals). They start with an underscore and
#: **no user text can be one of them**: `folder_text` turns a name equal to either (ignoring case)
#: into `name (1)`, so a live vendor, note or task called `_Trash` is never mistaken for the Trash.
TRASH_FOLDER = '_Trash'
ORIGINALS_FOLDER = '_Originals'
RESERVED_FOLDERS = frozenset({TRASH_FOLDER.casefold(), ORIGINALS_FOLDER.casefold()})


def unreserved(name: str) -> str:
    """`name` unchanged unless it is one of the special folders' names (ignoring case)."""
    return f'{name} (1)' if name.casefold() in RESERVED_FOLDERS else name


def folder_text(text: str, fallback: str) -> str:
    """Free text (a vendor, a note or task title) as **one** folder name: `/` and `\\` become `_`
    (so it never splits into folders), control characters and what Windows refuses are cleaned,
    it is cut to a sensible length (`fallback` when nothing is left) and it can never be the name
    of the Trash or Originals folder."""
    from apps.core.services.export_names import clean_folder_name  # not at import: see `core`

    return unreserved(clean_folder_name(text, fallback))


def special_folders(*, trashed: bool, original: bool) -> list[str]:
    """The special folders a file sits in, outermost first: the Trash's, then the originals'."""
    return [name for name, on in ((TRASH_FOLDER, trashed), (ORIGINALS_FOLDER, original)) if on]


@dataclass(frozen=True, slots=True)
class FileChoices:
    """Which files the user ticked: what the apps show now, and/or the kept originals."""

    current: bool = True
    originals: bool = False

    def wants(self, kind: str) -> bool:
        return self.current if kind == KIND_CURRENT else self.originals


@dataclass(frozen=True, slots=True)
class ExportContext:
    """What the record and file hooks are given when part 1 is built."""

    user: Any
    export_id: str
    as_of: datetime
    """When this app's data is read (each app's own "as of" is in `manifest.json`)."""

    paths: Mapping[str, str] = field(default_factory=dict)
    """`FileEntry.ref` -> the path inside the app's folder it was written at (`files/Acme/x.pdf`:
    core puts every stored file under `files/`). A file that was not written (not ticked,
    skipped, gone) is absent."""


@dataclass(frozen=True, slots=True)
class RecordType:
    """One JSON file of an app: `<label>/<name>.json` (and one sheet of its workbook)."""

    name: str
    schema: Mapping[str, Any]
    """JSON Schema of one record: `{'type': 'object', 'properties': {...}, 'required': [...]}`.
    Its `properties` (in order) are the XLSX columns; a record may not have keys it doesn't name."""

    records: Callable[[ExportContext], Iterable[Record]]

    single: bool = False
    """The file is one object, not an array (the profile)."""

    description: str = ''


@dataclass(frozen=True, slots=True)
class ExtraFile:
    """A generated file in the app's folder (Notes' `.md`), written when part 1 is built."""

    path: str
    chunks: Iterable[bytes] | bytes


@dataclass(frozen=True, slots=True)
class FileEntry:
    """One stored file an app would put in the zip. `path` is relative to the app's `files/`
    folder in the zip (`Acme/x.pdf`): core adds `<label>/files/`."""

    ref: str
    key: str
    path: str
    size_bytes: int
    kind: str = KIND_CURRENT


@dataclass(frozen=True, slots=True)
class FilesPlan:
    entries: Sequence[FileEntry]
    price_per_file: int
    """Credits per file written (`0` = free); read live from the app's settings."""


@dataclass(frozen=True, slots=True)
class AccountExporter:
    """What one app contributes to the account export (see the module docstring)."""

    label: str
    """The Django app label: the folder in the zip and the registry key."""

    name: str
    """Display name for the dialog and the README."""

    record_types: tuple[RecordType, ...] = ()
    extra_files: Callable[[ExportContext], Iterable[ExtraFile]] | None = None
    plan_files: Callable[[Any, FileChoices], FilesPlan] | None = None
    storage: Callable[[], Any | None] | None = None
    charge: Callable[[Any, int, str], None] | None = None
    refund: Callable[[Any, int, str], None] | None = None
    warning: str = ''
    held_back: tuple[str, ...] = ()

    @property
    def has_files(self) -> bool:
        return self.plan_files is not None


@dataclass(frozen=True, slots=True)
class Credits:
    """What `core` needs from billing, which it can't import."""

    balance: Callable[[Any], int]
    insufficient: type[Exception]
    """What an exporter's `charge` raises when the balance can't cover it."""
    refund: Callable[[Any, int, str, str], None] | None = None
    """`refund(user, credits, description, source)`: give credits back with `source=<app label>`.
    The fallback when the exporter that charged is no longer registered (an app removed or
    renamed while an export was still being built): credits are never lost with it."""


_exporters: dict[str, AccountExporter] = {}
_credits: Credits | None = None
_email_confirmer: Callable[[Any], bool] | None = None


def _validate(exporter: AccountExporter) -> None:
    if not _NAME.match(exporter.label):
        raise ValueError(f'Bad exporter label: {exporter.label!r}')
    names = [record_type.name for record_type in exporter.record_types]
    for name in names:
        if not _NAME.match(name):
            raise ValueError(f'{exporter.label}: bad record type name {name!r}')
    if len(set(names)) != len(names):
        raise ValueError(f'{exporter.label}: record type names must be unique')
    if exporter.plan_files is not None and exporter.storage is None:
        raise ValueError(f'{exporter.label}: plan_files needs storage')
    if (exporter.charge is None) != (exporter.refund is None):
        raise ValueError(f'{exporter.label}: charge and refund come together')
    if exporter.plan_files is not None and exporter.charge is None:
        raise ValueError(f'{exporter.label}: files are charged, so charge and refund are needed')


def register(exporter: AccountExporter) -> None:
    """Register an app's exporter. The label is the key: registering it again replaces it."""
    _validate(exporter)
    _exporters[exporter.label] = exporter


def get_exporters() -> list[AccountExporter]:
    """The registered exporters, in registration (`INSTALLED_APPS`) order."""
    return list(_exporters.values())


def get_exporter(label: str) -> AccountExporter | None:
    return _exporters.get(label)


def exporters_with_files() -> list[AccountExporter]:
    return [exporter for exporter in _exporters.values() if exporter.has_files]


@contextmanager
def registered(*exporters: AccountExporter) -> Generator[None]:
    """Tests: replace the registry with `exporters` for the duration of the block."""
    global _exporters
    saved = _exporters
    _exporters = {}
    try:
        for exporter in exporters:
            register(exporter)
        yield
    finally:
        _exporters = saved


# -- The two hooks from above ----------------------------------------------------------------------


def register_credits(credits: Credits) -> None:
    """Billing registers how to read a balance and the "not enough credits" exception."""
    global _credits
    _credits = credits


def get_credits() -> Credits | None:
    return _credits


def get_balance(user: Any) -> int:
    return _credits.balance(user) if _credits else 0


def insufficient_credits_error() -> type[Exception] | None:
    return _credits.insufficient if _credits else None


def set_email_confirmer(confirmer: Callable[[Any], bool] | None) -> None:
    """Accounts registers the function that confirms a user's email address (the one the emailed
    link uses; it returns whether anything changed): a correct export code proves the address."""
    global _email_confirmer
    _email_confirmer = confirmer


def confirm_email(user: Any) -> bool:
    """Confirm `user`'s email address, if it is not confirmed yet and a confirmer is registered.
    Returns whether anything changed."""
    if _email_confirmer is None or getattr(user, 'email_confirmed', True):
        return False
    return bool(_email_confirmer(user))
