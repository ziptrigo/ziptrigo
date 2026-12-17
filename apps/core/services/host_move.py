"""The notice about the site's move from `app.ziptrigo.com` to `ziptrigo.com` (issue #430).

QR codes printed and short links shared before the move name the old host, which nginx forwards
for a while (`settings.LEGACY_HOST_UNTIL`) and then stops forwarding. While that lasts, the QR
codes and Short URLs pages tell their owners to reprint or share again what predates the move.
Core only decides *whether* the notice is on and from when; each product asks its own tables
whether the user has anything older (`created_before`) and writes its own sentence.

The notice is off (None) unless `LEGACY_BASE_URLS`, `HOST_MOVED_ON` and `LEGACY_HOST_UNTIL` are all
set, and after `LEGACY_HOST_UNTIL` (the last day the old host works) has passed in the active zone.
"""

from dataclasses import dataclass
from datetime import date, datetime, time
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone


@dataclass(frozen=True)
class HostMove:
    host: str  #: the old host, e.g. `app.ziptrigo.com`
    moved_on: date  #: the day the site moved
    until: date  #: the last day the old host still forwards

    @property
    def created_before(self) -> datetime:
        """The instant anything created before is "from before the move": the start of
        `moved_on` in the active zone."""
        return timezone.make_aware(datetime.combine(self.moved_on, time.min))


def legacy_host() -> str | None:
    """The host of the first `LEGACY_BASE_URLS` entry (what a printed code shows), or None."""
    for url in getattr(settings, 'LEGACY_BASE_URLS', None) or ():
        try:
            host = urlsplit(url).hostname
        except ValueError:
            continue
        if host:
            return host.lower()
    return None


def notice() -> HostMove | None:
    """The move to tell owners about, or None while the notice is off or over."""
    host = legacy_host()
    moved_on = getattr(settings, 'HOST_MOVED_ON', None)
    until = getattr(settings, 'LEGACY_HOST_UNTIL', None)
    if host is None or moved_on is None or until is None:
        return None
    if timezone.localdate() > until:
        return None
    return HostMove(host=host, moved_on=moved_on, until=until)
