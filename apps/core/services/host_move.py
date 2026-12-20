"""The notice about the site's move from `app.ziptrigo.com` to `ziptrigo.com` (issue #430).

QR codes printed and short links shared before a host move name the old host. During a move with a
forwarding period (`settings.LEGACY_HOST_UNTIL`), the QR codes and Short URLs pages tell their
owners to reprint or share again what predates the move. The notice has been off since #435 (the
forward was removed and the dates are empty); the code is kept for a future move.
Core only decides *whether* the notice is on and from when; each product asks its own tables
whether the user has anything older (`created_before`) and writes its own sentence.

The notice is off (None) unless `LEGACY_BASE_URLS`, `HOST_MOVED_ON` and `LEGACY_HOST_UNTIL` are all
set, and after `LEGACY_HOST_UNTIL` (the last day the old host works) has passed in the active zone.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone


@dataclass(frozen=True)
class HostMove:
    host: str  #: the old host, e.g. `app.ziptrigo.com`
    moved_on: date  #: the day the site moved
    until: date  #: the last day the old host works (the end of the forwarding period)

    @property
    def created_before(self) -> datetime:
        """The instant anything created before is "from before the move": the end of `moved_on`
        anywhere on Earth, i.e. midnight starting the next day in UTC-12.

        It is the same instant for every viewer (not the viewer's own midnight), and it errs on the
        side of counting: a code or link made on the day of the move, before the cutover, still
        names the old host, and telling an owner about one made just after it costs nothing, while
        missing one would leave a printed code to break silently.
        """
        tz = dt_timezone(timedelta(hours=-12))
        return datetime.combine(self.moved_on + timedelta(days=1), time.min, tzinfo=tz)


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
