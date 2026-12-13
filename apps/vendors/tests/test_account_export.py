"""The vendors' part of "Download your data" (issue #416)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core.tests.account_export.app_support import (  # noqa: F401
    assert_matches_schemas,
    bucket,
    built,
    export_bucket,
)

from ..models import VendorAlias, VendorAliasSource
from ..services import add_alias, normalize_key
from .support import make_vendor

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def acme(user):
    vendor = make_vendor(user, 'ACME, LLC', vetted=True)
    VendorAlias.objects.get_or_create(
        user=user,
        vendor=vendor,
        key=normalize_key(vendor.name),
        defaults={'name': vendor.name, 'source': VendorAliasSource.USER},
    )
    add_alias(vendor, 'Acme Industries')
    return vendor


def test_a_vendor_holds_what_the_vendors_page_shows(user, bucket, acme):
    make_vendor(user, 'Unvetted Co')
    rows = built(user, bucket, 'vendors').json('vendors/vendors.json')
    assert [row['name'] for row in rows] == ['ACME, LLC', 'Unvetted Co']
    first, second = rows
    assert first['id'] == acme.pk and first['vetted'] is True and first['vetted_at']
    # The alias for the vendor's own name is not listed (the API's rule); the other one is.
    assert [(a['name'], a['source']) for a in first['aliases']] == [('Acme Industries', 'user')]
    assert second['vetted'] is False and second['vetted_at'] is None


def test_other_users_vendors_are_not_in_it(user, bucket, acme, other_user):
    make_vendor(other_user, 'THEIRS')
    assert 'THEIRS' not in built(user, bucket, 'vendors').text('vendors/vendors.json')


def test_it_matches_its_schema_and_has_a_sheet(user, bucket, acme):
    zipped = built(user, bucket, 'vendors', json=True, xlsx=True)
    assert assert_matches_schemas(zipped, 'vendors') == 1
    assert 'vendors/vendors.xlsx' in zipped.names
    assert zipped.manifest['apps']['vendors']['status'] == 'ok'
    assert 'vendors/files' not in ' '.join(zipped.names)


def test_the_number_of_queries_does_not_grow_with_the_vendors(user, bucket, acme):
    from apps.core import account_export as registry

    (exporter,) = [e for e in registry.get_exporters() if e.label == 'vendors']
    record_type = exporter.record_types[0]
    context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now(), paths={})
    with CaptureQueriesContext(connection) as few:
        list(record_type.records(context))
    for number in range(30):
        make_vendor(user, f'Vendor {number}')
    with CaptureQueriesContext(connection) as many:
        assert len(list(record_type.records(context))) == 31
    assert len(many) == len(few)
