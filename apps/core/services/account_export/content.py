"""What is generated into part 1 of an account export (issue #416): every app's data (JSON, XLSX,
the generated extra files), the JSON Schemas, `manifest.json` and `README.txt`. The stored files
are the engine's (`apps.core.services.exports.write_part` copies them); this is its
`ExportKind.write_index`, called last, once every other part is built, so the manifest can list
the SHA-256 and the zip of every file that really went in.

**Layout.** `manifest.json` and `README.txt` at the root, then one folder per registered app
(`account/`, `billing/`, `notifications/`, `feedback/`, ...): `<name>.json` per record type, the
app's workbook `<label>.xlsx` (one sheet per record type, the same columns as the JSON, a nested
value flattened into text), `schemas/<name>.schema.json` (a JSON Schema of the file), the app's
generated extra files, and its stored files, which core always puts under `<label>/files/`
(`planning`), written by the engine.

**No two entries have one name.** Stored files live under `files/` and are unique among
themselves (`planning`); the generated names of an app (`<name>.json`, `<label>.xlsx`,
`schemas/...`) are unique by construction (record type names are unique, `files` is no
extension); an app's `ExtraFile` paths are the only names an app chooses, so each is run through
`unique_path` against everything already in the zip (`used`: every stored file, every generated
file written before it, ignoring case), `name (1).md` on a clash. Extractors silently overwrite a
second entry of one name, which would lose a file without a sound.

**Each app is isolated.** A record type that raises is logged, left out of the zip and reported in
the manifest and README; the others export. An app's records are read when part 1 is built, and
`manifest.json` gives each app's own "as of" time; the files that go in were fixed (by key) when
the export was asked for.

**Memory.** A record type is streamed into a temporary file (spilling to disk past 16 MB), which
is then copied into the zip while it is hashed; a failure in the middle discards that file only.
"""

import hashlib
import json
import logging
import tempfile
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

from apps.core import account_export as registry
from apps.core.services import exports as engine
from apps.core.services.export_names import (
    clean_file_name,
    clean_folder_name,
    looks_like_formula,
    unique_path,
)

from .naming import part_names
from .options import ExportOptions

logger = logging.getLogger(__name__)

JSON_SCHEMA_DIALECT = 'https://json-schema.org/draft/2020-12/schema'

#: A sheet holds at most this many data rows (one more than a million is the format's limit, less
#: the header); more is cut and said so in the manifest.
XLSX_MAX_ROWS = 1_048_575
#: What one spreadsheet cell holds.
CELL_MAX = 32_000

_SPOOL_BYTES = 16 * 1024 * 1024
_CHUNK = 1024 * 1024

#: What every export leaves out, and why, for the README. Each app adds its own (`held_back`).
NOT_EXPORTED = (
    'Your password. Only a one-way hash is kept, so there is nothing to give back; sign-in '
    'sessions and API tokens, which are secrets.',
    "Your browsers' push-notification addresses: they let anyone who holds them send to a device, "
    'so they are secrets too.',
    'Records of background tasks (kept up to 14 days: they hold copies of what a task was working '
    'on, and are not yours to use) and the counters kept to limit abuse (hashed; they say nothing '
    'about you that you could use).',
    'A fingerprint (a hash) of each email address once confirmed on an account, kept so that '
    'welcome credits are given once per address. It cannot be read back into an address.',
    "Other people's IP addresses, abuse reports about what you shared, and what staff wrote "
    'about it. The export holds what you can already see in the site, and nothing more.',
)


def json_default(value: Any) -> Any:
    """What a record may hold besides JSON types: dates, ids and decimals as text."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        return str(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    raise TypeError(f'{type(value).__name__} is not JSON serializable')


def dumps(value: Any, *, indent: int | None = 2) -> str:
    return json.dumps(value, ensure_ascii=False, indent=indent, default=json_default)


def file_schema(
    exporter: registry.AccountExporter, record_type: registry.RecordType
) -> dict[str, Any]:
    """The JSON Schema of one file: an array of the record schema (an object for a `single` one)."""
    base: dict[str, Any] = {
        '$schema': JSON_SCHEMA_DIALECT,
        'title': f'{exporter.name}: {record_type.name}',
    }
    if record_type.description:
        base['description'] = record_type.description
    if record_type.single:
        return {**base, **record_type.schema}
    return {**base, 'type': 'array', 'items': dict(record_type.schema)}


# -- Writing a buffer into the zip -----------------------------------------------------------------


def _write_entry(zf: zipfile.ZipFile, export: Any, name: str, source: Any) -> tuple[str, int]:
    """Copy `source` into the zip as `name`; its SHA-256 and size."""
    digest = hashlib.sha256()
    size = 0

    def chunks() -> Iterator[bytes]:
        nonlocal size
        while chunk := source.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
            yield chunk

    engine.write_zip_entry(zf, export, name, chunks())
    return digest.hexdigest(), size


def _write_bytes(zf: zipfile.ZipFile, export: Any, name: str, data: bytes) -> tuple[str, int]:
    engine.write_zip_entry(zf, export, name, iter([data]))
    return hashlib.sha256(data).hexdigest(), len(data)


# -- Spreadsheet cells -----------------------------------------------------------------------------


def _text_cell(sheet: WriteOnlyWorksheet, value: object) -> Cell:
    """A text cell. Characters a spreadsheet can't hold are stripped *first* (a leading control
    character would otherwise hide a formula from the guard), a text that `looks_like_formula` gets
    the `quotePrefix` style (read as text, nothing visible added) and it is cut to what a cell
    holds. Notes, titles and names come from emails and other people: `=HYPERLINK(...)` in an
    exported file is a real attack."""
    text = ILLEGAL_CHARACTERS_RE.sub('', str(value))
    cell = WriteOnlyCell(sheet, value=text[:CELL_MAX] or None)
    cell.data_type = 's'
    if text and looks_like_formula(text):
        cell.quotePrefix = True
    return cell


def flatten(value: Any) -> Any:
    """A record's value as one cell: scalars stay, a list of scalars is joined, anything nested is
    its JSON text."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)) and all(
        item is None or isinstance(item, (str, int, float, bool)) for item in value
    ):
        return ', '.join('' if item is None else str(item) for item in value)
    return dumps(value, indent=None)


def _cell(sheet: WriteOnlyWorksheet, value: Any) -> Any:
    value = flatten(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _text_cell(sheet, value)


# -- One app ---------------------------------------------------------------------------------------


class _Manifest:
    """What the manifest collects while the apps are written."""

    def __init__(self) -> None:
        self.files: list[dict[str, Any]] = []
        self.apps: dict[str, dict[str, Any]] = {}
        self.failed: list[str] = []
        """README lines about what could not be exported."""

    def add_file(self, path: str, sha256: str, size: int, app: str, kind: str, part: int) -> None:
        self.files.append(
            {
                'path': path,
                'sha256': sha256,
                'size_bytes': size,
                'app': app,
                'kind': kind,
                'part': part,
            }
        )


def _write_record_type(
    zf: zipfile.ZipFile,
    export: Any,
    exporter: registry.AccountExporter,
    record_type: registry.RecordType,
    context: registry.ExportContext,
    options: ExportOptions,
    sheet: WriteOnlyWorksheet | None,
    manifest: _Manifest,
) -> dict[str, Any]:
    """Write one record type's JSON (and sheet rows); returns its manifest entry. Raises on a
    failure, with nothing of it in the zip."""
    columns = list(record_type.schema.get('properties', {}))
    buffer = tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES)
    try:
        count = 0
        truncated = False
        if sheet is not None:
            sheet.append(
                [_text_cell(sheet, name) for name in columns]
                if columns
                else [_text_cell(sheet, '')]
            )
        wrote_any = False
        if options.json and not record_type.single:
            buffer.write(b'[')
        for record in record_type.records(context):
            if record_type.single and count:
                raise ValueError(f'{exporter.label}/{record_type.name} is single but has more')
            if options.json:
                text = dumps(record)
                if record_type.single:
                    buffer.write(text.encode() + b'\n')
                else:
                    indented = '\n'.join(f'  {line}' for line in text.split('\n'))
                    sep = ',\n' if wrote_any else '\n'
                    buffer.write(f'{sep}{indented}'.encode())
                wrote_any = True
            if sheet is not None:
                if count < XLSX_MAX_ROWS:
                    sheet.append([_cell(sheet, record.get(name)) for name in columns])
                else:
                    truncated = True
            count += 1
        entry: dict[str, Any] = {'count': count}
        if sheet is not None:
            entry['sheet'] = record_type.name
            if truncated:
                entry['xlsx_truncated'] = True
        if options.json:
            if record_type.single:
                if not count:
                    buffer.write(b'null\n')
            else:
                buffer.write(b'\n]\n' if wrote_any else b']\n')
            buffer.seek(0)
            path = f'{exporter.label}/{record_type.name}.json'
            sha, size = _write_entry(zf, export, path, buffer)
            manifest.add_file(path, sha, size, exporter.label, 'data', 1)
            entry['file'] = path
        # The schema, which also describes the XLSX columns.
        schema_path = f'{exporter.label}/schemas/{record_type.name}.schema.json'
        sha, size = _write_bytes(
            zf, export, schema_path, (dumps(file_schema(exporter, record_type)) + '\n').encode()
        )
        manifest.add_file(schema_path, sha, size, exporter.label, 'schema', 1)
        entry['schema'] = schema_path
        return entry
    finally:
        buffer.close()


def _write_app(
    zf: zipfile.ZipFile,
    export: Any,
    exporter: registry.AccountExporter,
    options: ExportOptions,
    paths: dict[str, str],
    manifest: _Manifest,
    used: set[str],
) -> None:
    as_of = timezone.now()
    context = registry.ExportContext(
        user=export.user, export_id=str(export.pk), as_of=as_of, paths=paths
    )
    report: dict[str, Any] = {
        'name': exporter.name,
        'as_of': as_of.isoformat(),
        'status': 'ok',
        'records': {},
    }
    manifest.apps[exporter.label] = report
    workbook: Workbook | None = (
        Workbook(write_only=True) if options.xlsx and exporter.record_types else None
    )
    sheets = 0
    for record_type in exporter.record_types:
        sheet = workbook.create_sheet(record_type.name) if workbook is not None else None
        try:
            report['records'][record_type.name] = _write_record_type(
                zf, export, exporter, record_type, context, options, sheet, manifest
            )
            sheets += 1 if sheet is not None else 0
            for written in ('file', 'schema'):
                if written in report['records'][record_type.name]:
                    used.add(report['records'][record_type.name][written].casefold())
        except Exception:
            logger.exception(
                'Data export %s: %s/%s could not be written',
                export.pk,
                exporter.label,
                record_type.name,
            )
            report['records'][record_type.name] = {'status': 'failed'}
            report['status'] = 'partial'
            manifest.failed.append(
                f'{exporter.name}: "{record_type.name}" could not be exported this time and is '
                'missing. Ask for a new export later.'
            )
            if workbook is not None and sheet is not None:
                _discard_sheet(workbook, sheet)

    if workbook is not None:
        try:
            if sheets:
                buffer = tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES)
                try:
                    workbook.save(buffer)
                    buffer.seek(0)
                    path = f'{exporter.label}/{exporter.label}.xlsx'
                    sha, size = _write_entry(zf, export, path, buffer)
                    manifest.add_file(path, sha, size, exporter.label, 'data', 1)
                    used.add(path.casefold())
                    report['xlsx'] = path
                finally:
                    buffer.close()
        finally:
            for sheet in list(workbook.worksheets):
                _close_sheet(sheet)
            workbook.close()
    if exporter.extra_files is not None:
        try:
            extras = []
            for extra in exporter.extra_files(context):
                directory, name = _extra_path(extra.path)
                folder = f'{exporter.label}/{directory}' if directory else exporter.label
                path = unique_path(folder, name, used)
                if isinstance(extra.chunks, (bytes, bytearray)):
                    chunks = iter([bytes(extra.chunks)])
                else:
                    chunks = iter(extra.chunks)
                digest = hashlib.sha256()
                size = 0

                def counted(source: Iterator[bytes] = chunks) -> Iterator[bytes]:
                    nonlocal size
                    for chunk in source:
                        digest.update(chunk)
                        size += len(chunk)
                        yield chunk

                engine.write_zip_entry(zf, export, path, counted())
                manifest.add_file(path, digest.hexdigest(), size, exporter.label, 'data', 1)
                extras.append(path)
            if extras:
                report['extra_files'] = len(extras)
        except Exception:
            logger.exception('Data export %s: %s extra files failed', export.pk, exporter.label)
            report['status'] = 'partial'
            manifest.failed.append(
                f'{exporter.name}: some generated files could not be written this time.'
            )


def _close_sheet(sheet: Any) -> None:
    """A write-only sheet starts writing to temporary files with its first row: one that is
    dropped without being saved must be closed, or its files fail noisily when it is collected."""
    try:
        if not sheet.closed:
            sheet.close()
    except Exception:  # pragma: no cover - a defensive no-op
        logger.exception('Could not close a spreadsheet sheet')


def _discard_sheet(workbook: Workbook, sheet: WriteOnlyWorksheet) -> None:
    _close_sheet(sheet)
    try:
        workbook.remove(sheet)
    except Exception:  # pragma: no cover - a defensive no-op
        logger.exception('Could not drop the sheet of a failed record type')


def _extra_path(path: str) -> tuple[str, str]:
    """`(directory, file name)` of an extra file's path, every component cleaned so nothing can
    climb out of the app's folder or break an extractor."""
    parts = [part for part in path.replace('\\', '/').split('/') if part not in ('', '.', '..')]
    if not parts:
        return '', 'file'
    *folders, name = parts
    return '/'.join(clean_folder_name(folder, '_') for folder in folders), clean_file_name(name)


# -- The README and the manifest -------------------------------------------------------------------


def readme(
    export: Any,
    options: ExportOptions,
    manifest: _Manifest,
    names: list[str],
    exporters: list[registry.AccountExporter],
) -> str:
    exported = export.created_at.strftime('%Y-%m-%d %H:%M UTC')
    lines = [
        'ZIPTRIGO DATA EXPORT',
        '====================',
        '',
        f'Made {exported} for {export.user.email}.',
        'It holds what ZipTrigo keeps about your account that you can see in the site.',
        '',
        'WHAT IS IN IT',
        '-------------',
        '- manifest.json: when it was made, which apps and files it holds, and the SHA-256 of every',
        '  file, so you can check that nothing was damaged. "schema_version" is the version of the',
        '  formats below.',
        '- One folder per app (the folder is the same as the name in the manifest).',
        '- <app>/<name>.json: one file of records. Ids (UUIDs and numbers) are the same ones the',
        '  site and its API use; names follow the API wherever the API has the field. Things in',
        '  the Trash are included and say when they were deleted (deleted_at).',
        '- <app>/schemas/<name>.schema.json: a JSON Schema describing each file.',
    ]
    if options.xlsx:
        lines += [
            '- <app>/<app>.xlsx: the same data for a spreadsheet, one sheet per file, the same',
            '  columns. A nested value is written as text.',
        ]
    if options.files:
        lines += [
            '- <app>/files/...: the stored files. A record that refers to a file gives its path',
            '  relative to the app folder.',
        ]
    if export.part_count > 1:
        lines += [
            '',
            f'This export came in {export.part_count} zip files. Unzip them all into the same '
            'folder: the files of one app can be in any of them.',
        ]
    lines += ['', 'KEEP IT SAFE', '------------']
    lines += [
        'Treat this export like a password. Some files hold the full addresses (with their secret',
        'codes) of links you shared, and the addresses where you receive things by email. Anyone',
        'who has them can use them: revoke the links you no longer need, and delete this export',
        'when you are done with it.',
    ]
    for exporter in exporters:
        if options.files and exporter.warning and exporter.label in options.apps:
            lines += ['', f'{exporter.name}: {exporter.warning}']
    if manifest.failed or options.unavailable:
        lines += ['', 'NOT INCLUDED THIS TIME', '----------------------']
        names_by_label = {exporter.label: exporter.name for exporter in exporters}
        for label in options.unavailable:
            lines.append(
                f"- The files of {names_by_label.get(label, label)} (storage isn't set up on this "
                'site, or could not be read when you asked).'
            )
        lines += [f'- {line}' for line in manifest.failed]
    lines += ['', 'HELD BUT NOT EXPORTED', '---------------------']
    lines += [f'- {line}' for line in NOT_EXPORTED]
    for exporter in exporters:
        lines += [f'- {exporter.name}: {line}' for line in exporter.held_back]
    lines += ['', 'THE ZIP FILES', '-------------', *(f'- {name}' for name in names), '']
    return '\n'.join(lines)


def write_content(export: Any, zf: zipfile.ZipFile) -> None:
    """Part 1's extra content (the engine's `write_index`)."""
    options = ExportOptions.from_dict(export.options)
    manifest = _Manifest()
    app_paths: dict[str, dict[str, str]] = defaultdict(dict)
    skipped: dict[str, int] = defaultdict(int)
    written: dict[str, int] = defaultdict(int)
    for item in export.items.order_by('part_number', 'path').iterator(chunk_size=1000):
        if item.skipped:
            skipped[item.app] += 1
            continue
        relative = item.path.partition('/')[2]
        if item.ref:
            app_paths[item.app][item.ref] = relative
        written[item.app] += 1
        manifest.add_file(
            item.path, item.sha256, item.size_bytes, item.app, item.kind, item.part_number
        )

    exporters = registry.get_exporters()
    #: Every name in the zip so far, ignoring case: the stored files (fixed by the plan) and the
    #: two root files; `_write_app` adds what it writes.
    used = {entry['path'].casefold() for entry in manifest.files}
    used |= {'manifest.json', 'readme.txt'}
    for exporter in exporters:
        _write_app(zf, export, exporter, options, app_paths.get(exporter.label, {}), manifest, used)
        if exporter.label in options.apps and options.files:
            report = manifest.apps[exporter.label]
            report['files'] = {
                'count': written[exporter.label],
                'skipped': skipped[exporter.label],
            }
        if exporter.label in options.unavailable:
            manifest.apps[exporter.label]['files'] = {'status': 'unavailable'}

    names = part_names(export)
    document = {
        'schema_version': registry.SCHEMA_VERSION,
        'generator': 'ziptrigo',
        'exported_at': export.created_at.isoformat(),
        'user': {'id': str(export.user.pk), 'email': export.user.email},
        'options': {
            'formats': [
                name for name, on in (('json', options.json), ('xlsx', options.xlsx)) if on
            ],
            'files': (
                {
                    'current': options.current,
                    'originals': options.originals,
                    'apps': list(options.apps),
                }
                if options.files
                else None
            ),
        },
        'parts': [{'number': number, 'name': name} for number, name in enumerate(names, start=1)],
        'apps': manifest.apps,
        'file_count': len(manifest.files),
        'files': manifest.files,
    }
    _write_bytes(zf, export, 'manifest.json', (dumps(document) + '\n').encode())
    _write_bytes(
        zf, export, 'README.txt', readme(export, options, manifest, names, exporters).encode()
    )
