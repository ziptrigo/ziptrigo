"""Helpers for the account export tests (issue #416): an in-memory bucket, a fake app with files
(prices, a storage of its own, a charge and a refund through billing) and readers for a built zip.
No test reaches S3."""

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from botocore.exceptions import ClientError

from apps.billing.models import CreditTransactionType
from apps.billing.services import add_credits, spend_credits
from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.services.storage import GET_URL_EXPIRES_SECONDS


class _Body:
    def __init__(self, data: bytes) -> None:
        self._data = io.BytesIO(data)

    def read(self, amt: int | None = None) -> bytes:
        return self._data.read(amt)

    def close(self) -> None:
        self._data.close()


@dataclass
class FakeBucket:
    """The subset of `S3Storage` the export engine and the exporters call."""

    objects: dict[str, bytes] = field(default_factory=dict)
    uploads: dict[str, str] = field(default_factory=dict)
    upload_parts: dict[str, dict[int, bytes]] = field(default_factory=dict)
    aborted: list[str] = field(default_factory=list)
    get_urls: list[dict] = field(default_factory=list)
    deleted_prefixes: list[str] = field(default_factory=list)
    failing_reads: set[str] = field(default_factory=set)
    failing_prefix_delete: bool = False
    failing_uploads: bool = False

    def put(self, key: str, data: bytes) -> None:
        self.objects[key] = data

    def get_object_stream(self, key: str) -> _Body:
        if key in self.failing_reads:
            raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'GetObject')
        if key not in self.objects:
            raise ClientError({'Error': {'Code': 'NoSuchKey', 'Message': 'gone'}}, 'GetObject')
        return _Body(self.objects[key])

    def create_multipart_upload(self, key: str, *, checksum_algorithm: str | None = None) -> str:
        if self.failing_uploads:
            raise ClientError({'Error': {'Code': 'InternalError', 'Message': 'x'}}, 'Create')
        upload_id = f'upload-{len(self.uploads) + len(self.aborted)}'
        self.uploads[upload_id] = key
        self.upload_parts[upload_id] = {}
        return upload_id

    def upload_part(self, key: str, upload_id: str, number: int, body: bytes) -> str:
        self.upload_parts[upload_id][number] = bytes(body)
        return f'etag-{upload_id}-{number}'

    def complete_multipart_upload(self, key: str, upload_id: str, parts: list[dict]) -> None:
        recorded = self.upload_parts.pop(upload_id)
        self.uploads.pop(upload_id, None)
        self.objects[key] = b''.join(recorded[number] for number in sorted(recorded))

    def abort_multipart_upload(self, key: str, upload_id: str) -> None:
        self.uploads.pop(upload_id, None)
        self.upload_parts.pop(upload_id, None)
        self.aborted.append(upload_id)

    def presigned_get_url(
        self,
        key: str,
        filename: str,
        expires_in: int = GET_URL_EXPIRES_SECONDS,
        *,
        disposition: str = 'attachment',
        content_type: str | None = None,
        cache_control: str | None = None,
    ) -> str:
        self.get_urls.append({'key': key, 'filename': filename, 'disposition': disposition})
        return f'https://fake-s3.test/{key}?get'

    def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)

    def delete_prefix(self, prefix: str) -> int:
        if self.failing_prefix_delete:
            raise RuntimeError('S3 could not delete the prefix')
        self.deleted_prefixes.append(prefix)
        keys = [key for key in self.objects if key.startswith(prefix)]
        for key in keys:
            del self.objects[key]
        return len(keys)

    def keys(self, prefix: str = '') -> list[str]:
        return sorted(key for key in self.objects if key.startswith(prefix))


@dataclass
class FakeFile:
    ref: str
    path: str
    data: bytes
    kind: str = 'current'
    key: str = ''


def make_files_exporter(
    label: str,
    bucket: FakeBucket,
    files: list[FakeFile],
    *,
    price: int = 2,
    warning: str = '',
    records: list[dict] | None = None,
    available: bool = True,
    name: str | None = None,
) -> registry.AccountExporter:
    """An app with stored `files` (put in `bucket` under `<label>/<ref>`), each costing `price`,
    charged and refunded through billing as `source=<label>`, and one record type of `records`
    that names each written file's path."""
    for file in files:
        file.key = file.key or f'{label}/{file.ref}'
        bucket.put(file.key, file.data)

    def plan(user, choices: registry.FileChoices) -> registry.FilesPlan:
        return registry.FilesPlan(
            entries=[
                registry.FileEntry(
                    ref=file.ref,
                    key=file.key,
                    path=file.path,
                    size_bytes=len(file.data),
                    kind=file.kind,
                )
                for file in files
                if choices.wants(file.kind)
            ],
            price_per_file=price,
        )

    def listing(context: registry.ExportContext):
        for file in files:
            yield {'ref': file.ref, 'path': context.paths.get(file.ref)}

    def charge(user, credits: int, description: str) -> None:
        spend_credits(user, credits, description=description, source=label)

    def refund(user, credits: int, description: str) -> None:
        add_credits(
            user,
            credits,
            tx_type=CreditTransactionType.REFUND,
            description=description,
            source=label,
        )

    return registry.AccountExporter(
        label=label,
        name=name or label.title(),
        record_types=(
            registry.RecordType(
                name='files',
                schema=s.obj({'ref': s.string(), 'path': s.string(nullable=True)}),
                records=listing,
            ),
        ),
        plan_files=plan,
        storage=lambda: bucket if available else None,
        charge=charge,
        refund=refund,
        warning=warning,
    )


@dataclass
class BuiltZip:
    """All the zips of a finished export opened together, as one folder."""

    names: dict[str, bytes]

    def text(self, name: str) -> str:
        return self.names[name].decode()

    def json(self, name: str):
        return json.loads(self.names[name])

    @property
    def manifest(self) -> dict:
        return self.json('manifest.json')

    def paths(self) -> list[str]:
        return sorted(self.names)


def read_export(bucket: FakeBucket, export) -> BuiltZip:
    """Open every built part of `export` from `bucket`."""
    names: dict[str, bytes] = {}
    for part in export.parts.order_by('number'):
        assert part.built_at is not None, f'part {part.number} is not built'
        with zipfile.ZipFile(io.BytesIO(bucket.objects[part.key])) as archive:
            for info in archive.infolist():
                assert info.filename not in names, f'{info.filename} is in two parts'
                names[info.filename] = archive.read(info)
    return BuiltZip(names)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def when(year: int = 2026, month: int = 12, day: int = 13, hour: int = 9) -> datetime:
    from datetime import UTC

    return datetime(year, month, day, hour, tzinfo=UTC)


def build_all(export) -> None:
    """Run every part, in the order the engine chooses (what the chain of tasks does)."""
    from apps.core.models import AccountExport
    from apps.core.models.exports import ExportStatus
    from apps.core.services.account_export import lifecycle

    while (number := lifecycle.next_part_to_build(export)) is not None:
        AccountExport.objects.filter(pk=export.pk).update(lease_until=None)
        lifecycle.build_part.call(str(export.pk), number)
        export.refresh_from_db()
        if export.status != ExportStatus.BUILDING:
            break


def start(user, **options):
    """Create an export with these options (the defaults: JSON only), without queueing its build."""
    from apps.core.services.account_export.options import ExportOptions
    from apps.core.services.account_export.planning import create_export

    return create_export(user, ExportOptions(**options))


_users = iter(range(1, 10**6))


def make_user(email: str | None = None, *, confirmed: bool = True, **fields):
    """A user (a real `User`, with a password), by default with a confirmed address."""
    from datetime import UTC
    from datetime import datetime as _datetime

    from apps.accounts.models import User

    fields.setdefault('name', 'Some One')
    return User.objects.create_user(
        email=email or f'person{next(_users)}@example.com',
        password='testpass123',
        email_confirmed=confirmed,
        email_confirmed_at=_datetime.now(UTC) if confirmed else None,
        **fields,
    )
