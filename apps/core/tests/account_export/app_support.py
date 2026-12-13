"""What the tests of the products' exporters share (issue #416, PR 2): build a real export
through the engine with the real exporters of some apps, and check what it wrote against the
schemas it shipped. Imported by `apps/<app>/tests/test_account_export.py` (tests are exempt from
the import contract).

An app's tests import the three fixtures below by name (`from apps.core.tests.account_export.
app_support import bucket, export_bucket`): `export_bucket` is autouse, so where it is imported
the export's own zips go to an in-memory bucket and the feature is on.
"""

from collections.abc import Generator

import pytest

from apps.core import account_export as registry
from apps.core.services.account_export import storage as export_storage

from .schema_check import check_schema, validate
from .support import BuiltZip, FakeBucket, build_all, read_export, start


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


@pytest.fixture(autouse=True)
def export_bucket(bucket) -> Generator[FakeBucket]:
    previous = (export_storage._factory, export_storage._prefix)
    export_storage.set_storage(lambda: bucket, prefix='transfers/account-exports')
    yield bucket
    export_storage._factory, export_storage._prefix = previous


def exporters(*labels: str) -> list[registry.AccountExporter]:
    """The registered (real) exporters with these labels."""
    found = [e for e in registry.get_exporters() if e.label in labels]
    assert {e.label for e in found} == set(labels), labels
    return found


def build_export(user, bucket: FakeBucket, *labels: str, **options):
    """Create an export of `options` with only the exporters of `labels` registered, build every
    part, and read it back. Returns `(export, BuiltZip)`."""
    with registry.registered(*exporters(*labels)):
        export = start(user, **options)
        build_all(export)
    export.refresh_from_db()
    return export, read_export(bucket, export)


def built(user, bucket: FakeBucket, *labels: str, **options) -> BuiltZip:
    return build_export(user, bucket, *labels, **options)[1]


def plan(user, label: str, *, current: bool = True, originals: bool = False):
    """What an app offers as files for the choices (its `plan_files`)."""
    (exporter,) = exporters(label)
    assert exporter.plan_files is not None
    return exporter.plan_files(user, registry.FileChoices(current=current, originals=originals))


def assert_matches_schemas(zipped: BuiltZip, label: str) -> int:
    """Every JSON file of the app's folder validates against the schema written next to it;
    returns how many were checked."""
    checked = 0
    for name in zipped.paths():
        if not (name.startswith(f'{label}/schemas/') and name.endswith('.schema.json')):
            continue
        schema = zipped.json(name)
        assert not check_schema(schema, name), name
        data_name = name.replace('/schemas/', '/').replace('.schema.json', '.json')
        problems = validate(zipped.json(data_name), schema)
        assert problems == [], (data_name, problems)
        checked += 1
    return checked


def all_text(zipped: BuiltZip, label: str) -> str:
    """Every JSON file of the app's folder as one text (to look for what must not be there)."""
    return '\n'.join(
        zipped.text(name)
        for name in zipped.paths()
        if name.startswith(f'{label}/') and name.endswith('.json') and '/schemas/' not in name
    )
