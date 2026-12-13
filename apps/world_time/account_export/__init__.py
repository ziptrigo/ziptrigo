"""World Time's part of "Download your data" (issue #416). Registered with
`apps.core.account_export` from `WorldTimeConfig.ready()`; the long version is CLAUDE.md,
"Download your data" and "World Time".

**The rule: the export holds what the user can already see in World Time, and nothing more.**

*Records* (`records.py`; field names follow `/api/time/` wherever it has the field): `tabs` (your
tabs, in your order), `locations` (the rows of every tab: the place as it was when you added it,
your own label, the time zone, which one is the home row) and `events` (the time ranges you
shared: title, start and end, the places shown **under the names you gave them**, and the address
`/w/<code>` **in full**: anyone who has it sees all of that).

World Time is free and keeps no files, so there is no price and no "Also download files". It
keeps no per-account settings. A user who never opened World Time has no tabs: the site makes a
first tab on a first visit and an export never does.

*Held back* (README): the list of cities the site searches (shared reference data, not yours).
"""

from apps.core import account_export as registry

from .records import RECORD_TYPES


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='world_time',
            name='World Time',
            record_types=RECORD_TYPES,
            held_back=(
                'the list of cities the location search offers: it is shared reference data. '
                'Each of your locations keeps its own copy of the place it shows.',
            ),
        )
    )
