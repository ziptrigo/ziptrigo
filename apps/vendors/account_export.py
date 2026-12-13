"""The vendors' part of "Download your data" (issue #416): the user's shared vendor list, as the
Vendors pages show it. Registered with `apps.core.account_export` from `VendorsConfig.ready()`
(vendors is not a product, but it registers like one).

**What is in it:** each vendor with its name, whether and when it was vetted, the other names it is
known by (and where each came from) and when it was made. Field names are `GET /api/vendors/`'s.
What each app filed under a vendor is that app's own data (a receipt's `vendor_id`, a W-9's): this
holds only the list itself.
"""

from collections.abc import Iterator

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.account_export_values import iso

from .models import Vendor, VendorAliasSource
from .services import normalize_key

VENDOR_SCHEMA = s.obj(
    {
        'id': s.integer(description='The id the other apps refer to (`vendor_id`).'),
        'name': s.string(),
        'vetted': s.boolean(description='You confirmed it; otherwise it is only what an app read.'),
        'vetted_at': s.datetime(nullable=True),
        'aliases': s.array(
            s.obj(
                {
                    'id': s.integer(),
                    'name': s.string(),
                    'source': s.string(enum=[value for value, _ in VendorAliasSource.choices]),
                }
            ),
            description='The other names it is known by, oldest first: anything read under one of '
            'them is filed under this vendor.',
        ),
        'created_at': s.datetime(),
        'updated_at': s.datetime(),
    }
)


def _vendors(context: registry.ExportContext) -> Iterator[registry.Record]:
    queryset = (
        Vendor.objects.filter(user=context.user)
        .prefetch_related('aliases')
        .order_by('name', 'pk')
        .iterator(chunk_size=500)
    )
    for vendor in queryset:
        own_key = normalize_key(vendor.name)
        aliases = sorted(vendor.aliases.all(), key=lambda alias: (alias.created_at, alias.pk))
        yield {
            'id': vendor.pk,
            'name': vendor.name,
            'vetted': vendor.vetted,
            'vetted_at': iso(vendor.vetted_at),
            'aliases': [
                {'id': alias.pk, 'name': alias.name, 'source': alias.source}
                for alias in aliases
                if alias.key != own_key
            ],
            'created_at': iso(vendor.created_at),
            'updated_at': iso(vendor.updated_at),
        }


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='vendors',
            name='Vendors',
            record_types=(
                registry.RecordType(
                    name='vendors',
                    schema=VENDOR_SCHEMA,
                    records=_vendors,
                    description='Your vendors, shared by Receipts and W-9 Tracker.',
                ),
            ),
        )
    )
