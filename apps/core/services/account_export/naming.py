"""What the zips of an account export are called and where the owner's day is (issue #416)."""

from datetime import tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from django.utils import timezone

from apps.core.services.export_names import part_file_name

#: `ziptrigo-data-2026-12-13-part-01-of-02.zip` (no suffix for one zip).
DOWNLOAD_PREFIX = 'ziptrigo-data'


def user_zone(user: Any) -> tzinfo:
    """The zone the export's owner lives in (`User.timezone`, `''` = unset = UTC). `core` can't
    import `accounts`, so it reads the attribute the way `base.html` reads `user.theme`; an unknown
    name is UTC, never an error."""
    name = getattr(user, 'timezone', '') or ''
    try:
        return ZoneInfo(name) if name else ZoneInfo('UTC')
    except Exception:
        return ZoneInfo('UTC')


def part_names(export: Any) -> list[str]:
    """The download name of each zip, in order, dated the day the owner asked for it (in their
    zone)."""
    created = timezone.localdate(export.created_at, user_zone(export.user))
    return [
        part_file_name(DOWNLOAD_PREFIX, created, number, export.part_count)
        for number in range(1, export.part_count + 1)
    ]
