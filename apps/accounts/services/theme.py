"""The colour theme a user picked on the account page (issue #166).

It is stored on `User.theme` rather than in the browser, so it follows the account across devices.
`core/base.html` renders it on every page for a signed-in user; a visitor without a session
follows the system.

The colour scheme (`User.color_scheme`, one of `apps.core.color_schemes`) is chosen next to it and
is independent of it: every scheme has a light and a dark side.
"""

from django.utils import timezone

from apps.core import color_schemes

from ..models import User

THEMES = frozenset(value for value, _label in User.THEME_CHOICES)


def _write(user: User, field: str, value: object) -> bool:
    """Write `value` to `user`'s `field` only if the **row** holds something else.

    A conditional `UPDATE ... WHERE field <> value` (not a comparison with the possibly stale
    instance, which may have been loaded before another tab or request changed the column), so
    the answer is right whatever `user` held, and a value already stored writes nothing and does
    not move `updated_at`. The instance is brought up to date either way. Returns whether the
    row changed.
    """
    now = timezone.now()
    changed = (
        User.objects.filter(pk=user.pk)
        .exclude(**{field: value})
        .update(**{field: value, 'updated_at': now})
    )
    setattr(user, field, value)
    if changed:
        user.updated_at = now
    return bool(changed)


def set_theme(user: User, theme: str) -> bool:
    """Save `theme` (`system`, `light` or `dark`) as `user`'s theme.

    Returns whether the stored value changed (one already stored writes nothing). The caller has
    validated it (`apps.accounts.forms.ThemeForm`); anything else is a bug and raises
    `ValueError` rather than being stored, since a bad value would only be caught at render time.
    """
    if theme not in THEMES:
        raise ValueError(f'Unknown theme: {theme!r}')
    return _write(user, 'theme', theme)


def set_color_scheme(user: User, scheme: str) -> bool:
    """Save `scheme` (an id of `apps.core.color_schemes`) as `user`'s colour scheme.

    Like `set_theme`, an unknown value is a bug in the caller and raises `ValueError`; returns
    whether the stored value changed.
    """
    if scheme not in color_schemes.SCHEMES:
        raise ValueError(f'Unknown color scheme: {scheme!r}')
    return _write(user, 'color_scheme', scheme)


def set_high_contrast(user: User, enabled: bool) -> bool:
    """Turn high contrast on or off for `user`; returns whether the stored value changed."""
    return _write(user, 'high_contrast', bool(enabled))
