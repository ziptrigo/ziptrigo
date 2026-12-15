"""The appearance settings through the JWT API (issue #424): `theme`, `color_scheme` and
`high_contrast` on `GET` and `PUT /api/account`, the same columns the account page's Appearance
section saves."""

import json

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.services.theme import set_color_scheme, set_high_contrast, set_theme
from apps.accounts.tokens import CustomAccessToken
from apps.core import color_schemes

pytestmark = [pytest.mark.django_db, pytest.mark.unit]


def _bearer(user) -> str:
    return f'Bearer {CustomAccessToken.for_user(user)}'


def _put(client, user, payload):
    return client.put(
        '/api/account',
        payload,
        content_type='application/json',
        HTTP_AUTHORIZATION=_bearer(user),
    )


def _appearance(source) -> tuple:
    return source['theme'], source['color_scheme'], source['high_contrast']


# --- the schema ---


def test_the_schema_lists_exactly_the_themes_and_schemes_the_site_offers():
    from typing import get_args

    from apps.accounts.schemas.account import ColorScheme, Theme

    assert list(get_args(ColorScheme)) == [value for value, _label in color_schemes.CHOICES]
    assert list(get_args(Theme)) == [value for value, _label in User.THEME_CHOICES]


# --- GET ---


def test_get_account_returns_the_defaults(client, user):
    body = client.get('/api/account', HTTP_AUTHORIZATION=_bearer(user)).json()

    assert _appearance(body) == ('system', 'sage', False)


def test_get_account_returns_what_is_saved(client, user):
    set_theme(user, 'dark')
    set_color_scheme(user, 'ember')
    set_high_contrast(user, True)

    body = client.get('/api/account', HTTP_AUTHORIZATION=_bearer(user)).json()

    assert _appearance(body) == ('dark', 'ember', True)


def test_get_account_reads_a_stale_value_as_the_default(client, user):
    """A scheme that is no longer offered renders as Sage on the web, so it reads as Sage here
    instead of failing the response's own schema."""
    User.objects.filter(pk=user.pk).update(color_scheme='retired', theme='sepia')

    response = client.get('/api/account', HTTP_AUTHORIZATION=_bearer(user))

    assert response.status_code == 200
    assert _appearance(response.json()) == ('system', 'sage', False)


def test_put_account_with_a_stale_value_stored_still_answers(client, user):
    User.objects.filter(pk=user.pk).update(color_scheme='retired')
    user.refresh_from_db()

    response = _put(client, user, {'name': 'New Name'})

    assert response.status_code == 200
    assert response.json()['user']['color_scheme'] == 'sage'


# --- PUT ---


def test_put_account_saves_and_returns_all_three(client, user):
    response = _put(client, user, {'theme': 'dark', 'color_scheme': 'plum', 'high_contrast': True})

    assert response.status_code == 200
    assert response.json()['message'] == 'Profile updated successfully'
    assert _appearance(response.json()['user']) == ('dark', 'plum', True)
    user.refresh_from_db()
    assert (user.theme, user.color_scheme, user.high_contrast) == ('dark', 'plum', True)
    body = client.get('/api/account', HTTP_AUTHORIZATION=_bearer(user)).json()
    assert _appearance(body) == ('dark', 'plum', True)


@pytest.mark.parametrize('scheme', [value for value, _label in color_schemes.CHOICES])
def test_put_account_takes_every_scheme(client, user, scheme):
    response = _put(client, user, {'color_scheme': scheme})

    assert response.status_code == 200
    assert response.json()['user']['color_scheme'] == scheme
    user.refresh_from_db()
    assert user.color_scheme == scheme


@pytest.mark.parametrize('theme', ['system', 'light', 'dark'])
def test_put_account_takes_every_theme(client, user, theme):
    assert _put(client, user, {'theme': theme}).json()['user']['theme'] == theme
    user.refresh_from_db()
    assert user.theme == theme


def test_each_field_alone_leaves_the_others_and_needs_no_password(client, user):
    set_theme(user, 'light')
    set_color_scheme(user, 'sky')
    set_high_contrast(user, True)

    assert _put(client, user, {'theme': 'dark'}).status_code == 200
    assert _put(client, user, {'color_scheme': 'honey'}).status_code == 200
    user.refresh_from_db()
    assert (user.theme, user.color_scheme, user.high_contrast) == ('dark', 'honey', True)

    response = _put(client, user, {'high_contrast': False})

    assert response.status_code == 200
    assert _appearance(response.json()['user']) == ('dark', 'honey', False)
    user.refresh_from_db()
    assert (user.theme, user.color_scheme, user.high_contrast) == ('dark', 'honey', False)


@pytest.mark.parametrize(
    'payload',
    [
        {'color_scheme': 'neon'},
        {'color_scheme': 'Sage'},
        {'color_scheme': ''},
        {'theme': 'sepia'},
        {'theme': ''},
        {'high_contrast': 'maybe'},
        {'high_contrast': 'yes'},
        {'high_contrast': 'true'},
        {'high_contrast': 1},
        {'high_contrast': 0},
        {'color_scheme': 5},
    ],
)
def test_put_account_refuses_an_unknown_value(client, user, payload):
    set_color_scheme(user, 'sky')

    response = _put(client, user, payload)

    assert response.status_code == 422
    user.refresh_from_db()
    assert (user.theme, user.color_scheme, user.high_contrast) == ('system', 'sky', False)


def test_a_refused_value_changes_nothing_else_in_the_same_request(client, user):
    response = _put(client, user, {'name': 'Renamed', 'theme': 'dark', 'color_scheme': 'neon'})

    assert response.status_code == 422
    user.refresh_from_db()
    assert user.name != 'Renamed'
    assert user.theme == 'system'


def test_left_out_or_null_is_unchanged(client, user):
    set_theme(user, 'dark')
    set_color_scheme(user, 'ember')
    set_high_contrast(user, True)

    for payload in (
        {'name': 'Someone Else'},
        {'theme': None, 'color_scheme': None, 'high_contrast': None},
        {},
    ):
        response = _put(client, user, payload)

        assert response.status_code == 200
        assert _appearance(response.json()['user']) == ('dark', 'ember', True)
    user.refresh_from_db()
    assert (user.theme, user.color_scheme, user.high_contrast) == ('dark', 'ember', True)


def test_appearance_alone_does_not_touch_the_email_or_its_confirmation(client, user, mailoutbox):
    user.refresh_from_db()
    email, confirmed = user.email, user.email_confirmed

    response = _put(client, user, {'color_scheme': 'lagoon', 'theme': 'light'})

    assert response.status_code == 200
    assert response.json()['message'] == 'Profile updated successfully'
    user.refresh_from_db()
    assert (user.email, user.email_confirmed) == (email, confirmed)
    assert mailoutbox == []


def test_put_account_needs_a_token(client):
    response = client.put(
        '/api/account',
        json.dumps({'color_scheme': 'ember'}),
        content_type='application/json',
    )

    assert response.status_code == 401


# --- the web and the API read and write the same columns ---


def test_a_change_through_the_api_shows_on_the_web(client, user):
    _put(client, user, {'theme': 'dark', 'color_scheme': 'ember', 'high_contrast': True})
    client.force_login(user)

    html = client.get(reverse('accounts:account')).content.decode()

    assert 'data-scheme="ember"' in html
    assert 'data-theme="dark"' in html
    assert 'data-contrast="high"' in html


def test_a_change_through_the_web_shows_in_the_api(client, user):
    client.force_login(user)
    response = client.post(
        reverse('accounts:theme-update'),
        {
            'theme': 'light',
            'color_scheme': 'midnight',
            'contrast_posted': '1',
            'high_contrast': 'on',
        },
    )
    assert response.status_code in (200, 302)

    body = client.get('/api/account', HTTP_AUTHORIZATION=_bearer(user)).json()

    assert _appearance(body) == ('light', 'midnight', True)


def test_a_value_changed_since_the_request_began_is_still_written(client, user, monkeypatch):
    """The setters compare with the row, not with the copy of the user loaded at the start of the
    request: a PUT that names the value that copy holds still sets it when another request
    changed the column meanwhile."""
    from apps.accounts.models import User
    from apps.accounts.routers import account as account_router

    real = account_router.set_theme

    def changed_meanwhile(u, theme):
        User.objects.filter(pk=u.pk).update(theme='light')
        return real(u, theme)

    monkeypatch.setattr(account_router, 'set_theme', changed_meanwhile)

    assert _put(client, user, {'theme': 'system'}).status_code == 200
    user.refresh_from_db()
    assert user.theme == 'system'


def test_a_value_already_stored_writes_nothing(user):
    assert set_theme(user, 'dark') is True
    assert set_color_scheme(user, 'ember') is True
    assert set_high_contrast(user, True) is True
    user.refresh_from_db()
    before = user.updated_at

    assert set_theme(user, 'dark') is False
    assert set_color_scheme(user, 'ember') is False
    assert set_high_contrast(user, True) is False

    user.refresh_from_db()
    assert user.updated_at == before
