"""System checks for the single-host settings (issue #430), run by `manage.py check`, `migrate`
and `runserver`.

Every one is a Warning, never an Error: `migrate` runs the checks and the entrypoint has `set -e`,
and each of these settings only switches a convenience (the old host's links, the notice, the
website at `/`) on or off.
"""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Warning, register


def _authority(url: str) -> str:
    try:
        return urlsplit(url).netloc.lower()
    except ValueError:
        return ''


@register()
def check_host_settings(*args, **kwargs):
    problems = []

    legacy = list(getattr(settings, 'LEGACY_BASE_URLS', None) or ())
    base = _authority(getattr(settings, 'BASE_URL', ''))
    for entry in legacy:
        try:
            parts = urlsplit(entry)
        except ValueError:
            parts = None
        if (
            parts is None
            or parts.scheme not in ('http', 'https')
            or not parts.netloc
            or (parts.path.strip('/') or parts.query or parts.fragment)
        ):
            problems.append(
                Warning(
                    f'LEGACY_BASE_URLS entry {entry!r} is not http(s)://host, so it is ignored.',
                    hint='Write each old host as a scheme and host only, e.g. '
                    'LEGACY_BASE_URLS=https://app.ziptrigo.com (comma-separated for several).',
                    id='core.W025',
                )
            )
        elif base and parts.netloc.lower() == base:
            problems.append(
                Warning(
                    f'LEGACY_BASE_URLS entry {entry!r} is the same host as BASE_URL.',
                    hint='The old hosts are the ones the site moved away from; remove it.',
                    id='core.W026',
                )
            )

    moved_on = getattr(settings, 'HOST_MOVED_ON', None)
    until = getattr(settings, 'LEGACY_HOST_UNTIL', None)
    if (moved_on is None) != (until is None):
        which = 'HOST_MOVED_ON' if moved_on is None else 'LEGACY_HOST_UNTIL'
        problems.append(
            Warning(
                f'The host move notice is off: {which} is not set.',
                hint='Set both HOST_MOVED_ON and LEGACY_HOST_UNTIL (ISO dates), or neither.',
                id='core.W027',
            )
        )
    elif moved_on is not None and until is not None and moved_on > until:
        problems.append(
            Warning(
                f'HOST_MOVED_ON ({moved_on}) is after LEGACY_HOST_UNTIL ({until}).',
                hint='The site moves first and the old host stops forwarding later.',
                id='core.W028',
            )
        )

    accel = getattr(settings, 'WEBSITE_ROOT_ACCEL_PATH', '')
    if accel and not accel.startswith('/'):
        problems.append(
            Warning(
                f'WEBSITE_ROOT_ACCEL_PATH {accel!r} does not start with "/".',
                hint='It names an internal nginx location, e.g. WEBSITE_ROOT_ACCEL_PATH=/_website/.',
                id='core.W029',
            )
        )
    return problems
