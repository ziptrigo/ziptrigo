"""Short URLs' part of "Download your data" (issue #416). Registered with
`apps.core.account_export` from `ShortUrlConfig.ready()`; the long version is CLAUDE.md,
"Download your data" and "Short URLs".

**The rule: the export holds what the user can already see in Short URLs, and nothing more.**

*Records* (`records.py`; field names follow `/api/s/` wherever it has the field): `links` (every
link, the deleted ones included (`status`, `deleted_at`): its code and address in full, the
destination, title, tags, state, expiry, click cap, whether it has a password (never the password
or its hash), the click counters, which one-off extras were paid and when, the reason staff gave
when one was taken down, and whether it is on hold) and, **for the links whose detailed analytics
are open** (paid for, or free: what the statistics page shows), the click statistics:
`daily_stats` (clicks and unique visitors per link per UTC day, kept forever), `daily_breakdown`
(per day: referrers, countries, devices, browsers) and `clicks` (the raw events the site still
holds, 90 days by default: when, referrer host, country, device, browser, system, bot flag; **never
the daily visitor hash**).

No files, no price.

*Held back* (README): reports about your links and who made them, what staff wrote, the
reputation checks, the retired codes, the password hashes, the visitor hashes of the events, and
the statistics of links whose detailed analytics you have not opened.
"""

from apps.core import account_export as registry

from .records import RECORD_TYPES


def register() -> None:
    registry.register(
        registry.AccountExporter(
            label='short_url',
            name='Short URLs',
            record_types=RECORD_TYPES,
            held_back=(
                'reports other people made about a link, who made them and what staff wrote '
                'about them (the reason a link was taken down, if one was, is in the link), and '
                "the site's safety checks of destinations.",
                'link passwords (only the fact that a link has one is exported), the daily '
                'visitor hash of each click (the site keeps no address, only a hash that changes '
                'every day) and the codes the site keeps so that a deleted code is never issued '
                'again.',
                'the click statistics of a link whose detailed analytics you have not opened '
                '(the paid extra): the site does not show them either. Open them on the '
                "link's statistics page and export again; they cover every click since the "
                'first.',
            ),
        )
    )
