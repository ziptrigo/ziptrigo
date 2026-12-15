"""The account page's "Apps" section (issue #246): which apps a user sees, and in what order."""

import re

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.services.apps import (
    set_app_preferences,
    stored_app_preferences,
    update_app_preferences,
)
from apps.accounts.tokens import CustomAccessToken
from apps.core.products import get_products, products_for

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

HTMX = {'HTTP_HX_REQUEST': 'true'}
LABELS = ['qr_code', 'file_transfer', 'receipts', 'short_url', 'todo', 'notes', 'world_time', 'w9']


def _except(*hidden: str) -> list[str]:
    """Every label but `hidden`: the `enabled` that switches those off."""
    return [label for label in LABELS if label not in hidden]


def _post(client, order, enabled, **extra):
    return client.post(
        reverse('accounts:apps-update'), {'order': order, 'enabled': enabled}, **extra
    )


def _tiles(content: str) -> list[tuple[str, bool]]:
    """(label, checked) of each tile of the Apps form, in page order."""
    form = re.search(r'<form id="apps-form".*?</form>', content, flags=re.DOTALL)
    assert form is not None
    inputs = re.findall(r'<input type="checkbox"[^>]*>', form.group(0))
    return [(re.search(r'value="(.*?)"', tag).group(1), 'checked' in tag) for tag in inputs]  # ty: ignore[missing-union-attribute]


def _order_inputs(content: str) -> list[str]:
    form = re.search(r'<form id="apps-form".*?</form>', content, flags=re.DOTALL)
    assert form is not None
    return re.findall(r'<input type="hidden" name="order" value="(.*?)"', form.group(0))


# --- the model and the service ---


def test_a_new_user_has_no_preferences(user):
    user.refresh_from_db()
    assert user.app_order == []
    assert user.hidden_apps == []


def test_columns_have_database_defaults():
    """So a container of the previous release, which doesn't know the columns, can still insert
    users while the migration runs."""
    for name in ('app_order', 'hidden_apps'):
        assert User._meta.get_field(name).db_default == []  # ty: ignore[missing-attribute]


def test_set_app_preferences_saves_order_and_hidden_in_order(user):
    set_app_preferences(user, ['todo', 'receipts', 'qr_code'], _except('qr_code', 'todo'))

    user.refresh_from_db()
    # The stored order always lists every product; hidden apps keep their place.
    assert user.app_order == [
        'todo',
        'receipts',
        'qr_code',
        'file_transfer',
        'short_url',
        'notes',
        'world_time',
        'w9',
    ]
    assert user.hidden_apps == ['todo', 'qr_code']


def test_set_app_preferences_drops_repeats(user):
    set_app_preferences(user, ['todo', 'todo', 'qr_code'], LABELS)

    user.refresh_from_db()
    assert user.app_order[:2] == ['todo', 'qr_code']
    assert len(user.app_order) == len(LABELS)


def test_set_app_preferences_bumps_updated_at(user):
    before = User.objects.get(pk=user.pk).updated_at

    set_app_preferences(user, LABELS, LABELS)

    assert User.objects.get(pk=user.pk).updated_at > before


@pytest.mark.parametrize(
    ('order', 'enabled'),
    [(['nope'], LABELS), (LABELS, ['nope']), (['todo', '<script>'], LABELS)],
)
def test_set_app_preferences_rejects_an_unknown_label(user, order, enabled):
    with pytest.raises(ValueError):
        set_app_preferences(user, order, enabled)

    user.refresh_from_db()
    assert user.app_order == []
    assert user.hidden_apps == []


# --- the account page ---


def test_account_page_shows_the_apps_section_with_every_app_on(client, user):
    client.force_login(user)

    response = client.get(reverse('accounts:account'))

    content = response.content.decode()
    assert response.status_code == 200
    assert 'id="apps"' in content
    assert f'hx-post="{reverse("accounts:apps-update")}"' in content
    assert 'Choose the apps you use.' in content
    assert _tiles(content) == [(label, True) for label in LABELS]
    assert _order_inputs(content) == LABELS


def test_account_page_follows_the_saved_order_and_unchecks_hidden_apps(client, user):
    set_app_preferences(user, ['todo', 'qr_code'], _except('qr_code'))
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()

    assert _tiles(content) == [
        ('todo', True),
        ('qr_code', False),
        ('file_transfer', True),
        ('receipts', True),
        ('short_url', True),
        ('notes', True),
        ('world_time', True),
        ('w9', True),
    ]


def test_tiles_show_the_icon_and_name_only(client, user):
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()
    form = re.search(r'<form id="apps-form".*?</form>', content, flags=re.DOTALL)
    assert form is not None

    for product in get_products():
        assert product.icon in form.group(0)
        assert product.name in form.group(0)
        assert product.description not in form.group(0)


def test_form_is_one_request_at_a_time_and_has_a_noscript_save(client, user):
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()
    form = re.search(r'<form id="apps-form".*?>', content, flags=re.DOTALL)

    assert form is not None
    assert 'hx-sync="this:queue last"' in form.group(0)
    assert 'hx-trigger="change"' in form.group(0)
    assert re.search(r'<noscript>\s*<button type="submit"', content)


def test_account_page_loads_the_ordering_script(client, user):
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()

    assert 'accounts/js/apps_order.js' in content
    assert 'Sortable.min.js' in content
    assert 'core/js/sortable_list.js' in content


# --- saving ---


def test_htmx_save_stores_the_choice_and_answers_the_nav_out_of_band(client, user):
    client.force_login(user)

    order = ['todo', 'receipts', 'qr_code', 'file_transfer', 'short_url']
    response = _post(client, order, ['todo', 'qr_code'], **HTMX)

    assert response.status_code == 200
    # The tiles stay where they are, so the keyboard focus isn't lost.
    assert response['HX-Reswap'] == 'none'
    content = response.content.decode()
    assert '<html' not in content
    assert 'id="product-nav"' in content
    assert 'hx-swap-oob="true"' in content
    # Only the apps left on, in their order.
    assert content.index(f'href="{reverse("todo:home")}"') < content.index(
        reverse('qr_code:dashboard')
    )
    assert reverse('receipts:dashboard') not in content
    assert reverse('short_url:dashboard') not in content
    assert reverse('file_transfer:dashboard') not in content
    user.refresh_from_db()
    assert user.hidden_apps == ['receipts', 'file_transfer', 'short_url']
    assert user.app_order == [
        'todo',
        'receipts',
        'qr_code',
        'file_transfer',
        'short_url',
        'notes',
        'world_time',
        'w9',
    ]


def test_without_htmx_saves_and_redirects_to_the_account_page(client, user):
    client.force_login(user)

    response = _post(client, LABELS, ['qr_code'])

    assert response.status_code == 302
    assert response['Location'] == reverse('accounts:account')
    user.refresh_from_db()
    assert user.hidden_apps == [
        'file_transfer',
        'receipts',
        'short_url',
        'todo',
        'notes',
        'world_time',
        'w9',
    ]


def test_unchecking_everything_hides_every_app(client, user):
    client.force_login(user)

    response = client.post(reverse('accounts:apps-update'), {'order': LABELS}, **HTMX)

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.hidden_apps == LABELS
    assert [product.label for product, visible in products_for(user) if visible] == []


def test_switching_an_app_back_on_puts_it_where_it_was(client, user):
    client.force_login(user)
    _post(client, ['todo', 'qr_code'], ['qr_code'])  # todo off, but first in the order

    _post(
        client,
        ['todo', 'qr_code'],
        ['qr_code', 'todo', 'file_transfer', 'receipts', 'short_url', 'notes', 'world_time', 'w9'],
    )

    user.refresh_from_db()
    assert user.hidden_apps == []
    assert user.app_order[:2] == ['todo', 'qr_code']


def test_a_product_the_form_did_not_list_is_not_switched_off(client, user):
    """A page rendered before an app was added must not hide it by leaving it out."""
    client.force_login(user)

    _post(client, ['todo', 'qr_code'], ['todo'])

    user.refresh_from_db()
    assert user.hidden_apps == ['qr_code']
    assert 'receipts' not in user.hidden_apps


@pytest.mark.parametrize('field', ['order', 'enabled'])
def test_unknown_label_is_a_422_and_saves_nothing(client, user, field):
    set_app_preferences(user, ['todo', 'qr_code'], _except('qr_code'))
    client.force_login(user)
    data = {'order': LABELS, 'enabled': LABELS}
    data[field] = LABELS + ['<script>alert(1)</script>']

    response = client.post(reverse('accounts:apps-update'), data, **HTMX)

    assert response.status_code == 422
    # An error is swapped in over the form (no `HX-Reswap`), so the message shows.
    assert 'HX-Reswap' not in response
    content = response.content.decode()
    assert '<html' not in content
    assert 'Unknown app' in content
    assert '<script>alert' not in content
    # The saved state is what the form shows.
    assert _tiles(content)[0] == ('todo', True)
    assert ('qr_code', False) in _tiles(content)
    user.refresh_from_db()
    assert user.app_order[0] == 'todo'
    assert user.hidden_apps == ['qr_code']


def test_unknown_label_without_htmx_renders_the_page_as_422(client, user):
    client.force_login(user)

    response = client.post(reverse('accounts:apps-update'), {'order': ['nope']})

    assert response.status_code == 422
    assert '<html' in response.content.decode()
    user.refresh_from_db()
    assert user.app_order == []


def test_get_is_not_allowed(client, user):
    client.force_login(user)

    assert client.get(reverse('accounts:apps-update')).status_code == 405


def test_anonymous_post_is_sent_to_login_and_saves_nothing(client, user):
    response = _post(client, LABELS, [])

    assert response.status_code == 302
    assert reverse('accounts:login') in response['Location']
    user.refresh_from_db()
    assert user.hidden_apps == []


def test_anonymous_htmx_post_redirects_to_login(client):
    response = _post(client, LABELS, [], **HTMX)

    assert response.status_code == 200
    assert reverse('accounts:login') in response['HX-Redirect']


# --- what the rest of the site shows ---


def test_saved_choice_shapes_the_header_on_another_page(client, user):
    set_app_preferences(user, ['todo', 'qr_code', 'receipts'], _except('qr_code', 'receipts'))
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()
    nav = re.search(r'<div id="product-nav".*?</div>', content, flags=re.DOTALL)

    assert nav is not None
    assert f'href="{reverse("todo:home")}"' in nav.group(0)
    assert reverse('qr_code:dashboard') not in nav.group(0)
    assert reverse('receipts:dashboard') not in nav.group(0)


def test_another_users_choice_does_not_apply(client, user, regular_user):
    set_app_preferences(regular_user, LABELS, [])
    client.force_login(user)

    content = client.get(reverse('core:home')).content.decode()

    assert 'id="no-apps"' not in content
    assert f'href="{reverse("todo:home")}"' in content


# --- the admin ---


def test_admin_shows_the_preferences_read_only(client, admin_user, regular_user):
    set_app_preferences(regular_user, ['todo', 'qr_code'], _except('qr_code'))
    client.force_login(admin_user)

    url = reverse('custom_admin:accounts_user_change', args=[regular_user.pk])
    response = client.get(url)

    content = response.content.decode()
    assert response.status_code == 200
    assert 'name="app_order"' not in content
    assert 'name="hidden_apps"' not in content
    assert 'App order' in content
    assert 'Hidden apps' in content
    assert 'qr_code' in content


# --- the service derives what is hidden ---


def test_set_app_preferences_never_hides_a_product_the_order_does_not_list(user):
    # A page rendered before a product was added lists four of the five; the fifth is not
    # switched off by being missing from `enabled`.
    set_app_preferences(user, ['todo', 'qr_code'], ['todo'])

    user.refresh_from_db()
    assert user.hidden_apps == ['qr_code']


def test_set_app_preferences_with_no_order_hides_everything_not_enabled(user):
    set_app_preferences(user, [], ['todo'])

    user.refresh_from_db()
    assert user.hidden_apps == [label for label in user.app_order if label != 'todo']


# --- the stored form, fetched again after a failed save ---


def test_apps_form_partial_shows_the_stored_state(client, user):
    set_app_preferences(user, ['todo', 'qr_code'], _except('qr_code'))
    client.force_login(user)

    response = client.get(reverse('accounts:apps-form'))
    content = response.content.decode()

    assert response.status_code == 200
    assert '<html' not in content
    assert _tiles(content)[:2] == [('todo', True), ('qr_code', False)]
    assert "Couldn't save your apps" not in content


def test_apps_form_partial_can_carry_the_failed_save_line(client, user):
    client.force_login(user)

    content = client.get(reverse('accounts:apps-form'), {'failed': '1'}).content.decode()

    assert "Couldn't save your apps. Try again." in content
    assert 'role="alert"' in content


def test_apps_form_partial_needs_a_login_and_get(client, user):
    url = reverse('accounts:apps-form')
    assert client.get(url).status_code == 302
    client.force_login(user)
    assert client.post(url).status_code == 405


def test_the_form_names_the_url_the_page_refetches_after_a_failed_save(client, user):
    client.force_login(user)

    content = client.get(reverse('accounts:account')).content.decode()

    assert f'data-form-url="{reverse("accounts:apps-form")}"' in content
    assert 'use the arrow keys to move it earlier or later' in content


# --- the JWT API (issue #425) ---

REGISTRY_ORDER = [product.label for product in get_products()]


def _api_put(client, user, payload):
    return client.put(
        '/api/account',
        payload,
        content_type='application/json',
        HTTP_AUTHORIZATION=f'Bearer {CustomAccessToken.for_user(user)}',
    )


def _api_get(client, user):
    return client.get(
        '/api/account', HTTP_AUTHORIZATION=f'Bearer {CustomAccessToken.for_user(user)}'
    )


def test_get_account_has_empty_lists_for_a_user_who_never_chose(client, user):
    body = _api_get(client, user).json()

    assert body['app_order'] == []
    assert body['hidden_apps'] == []


def test_get_account_returns_what_the_web_form_saved(client, user):
    set_app_preferences(user, ['todo', 'notes'], _except('notes'))

    body = _api_get(client, user).json()

    assert body['app_order'] == [
        'todo',
        'notes',
        *[x for x in LABELS if x not in ('todo', 'notes')],
    ]
    assert body['hidden_apps'] == ['notes']


def test_get_account_normalises_what_is_stored(client, user):
    """Only registered labels, each once: a retired product never reaches the phone."""
    user.app_order = ['todo', 'retired', 'todo', 7, None, 'notes']
    user.hidden_apps = ['gone', 'notes', 'notes']
    user.save()

    body = _api_get(client, user).json()

    # Nothing is added for a product the list lacks: the client counts it as last and on.
    assert body['app_order'] == ['todo', 'notes']
    assert body['hidden_apps'] == ['notes']


def test_get_account_survives_junk_in_the_columns(client, user):
    user.app_order = {'todo': 1}
    user.hidden_apps = 'notes'
    user.save()

    body = _api_get(client, user).json()

    assert body['app_order'] == []
    assert body['hidden_apps'] == []


def test_put_account_saves_the_order_without_a_password(client, user):
    response = _api_put(client, user, {'app_order': ['todo', 'notes', 'qr_code']})

    assert response.status_code == 200
    user.refresh_from_db()
    # The stored order always lists every product, the rest in registry order.
    assert user.app_order[:3] == ['todo', 'notes', 'qr_code']
    assert sorted(user.app_order) == sorted(REGISTRY_ORDER)
    assert user.hidden_apps == []
    assert [p.label for p, _ in products_for(user)][:3] == ['todo', 'notes', 'qr_code']


def test_put_account_saves_the_hidden_apps_and_keeps_the_order(client, user):
    set_app_preferences(user, ['todo', 'notes'], LABELS)
    order_before = list(User.objects.get(pk=user.pk).app_order)

    response = _api_put(client, user, {'hidden_apps': ['notes', 'receipts']})

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.app_order == order_before
    assert user.hidden_apps == [label for label in order_before if label in ('notes', 'receipts')]


def test_put_account_hidden_alone_on_a_user_who_never_chose_uses_registry_order(client, user):
    _api_put(client, user, {'hidden_apps': ['w9']})

    user.refresh_from_db()
    assert user.app_order == REGISTRY_ORDER
    assert user.hidden_apps == ['w9']


def test_put_account_saves_both_and_echoes_them(client, user):
    response = _api_put(
        client, user, {'app_order': ['notes', 'todo'], 'hidden_apps': ['todo', 'qr_code']}
    )

    assert response.status_code == 200
    user.refresh_from_db()
    echoed = response.json()['user']
    assert echoed['app_order'] == user.app_order
    assert echoed['hidden_apps'] == user.hidden_apps == ['todo', 'qr_code']
    assert echoed['app_order'][:2] == ['notes', 'todo']
    # What GET says right after is the same.
    body = _api_get(client, user).json()
    assert (body['app_order'], body['hidden_apps']) == (echoed['app_order'], echoed['hidden_apps'])


def test_put_account_order_alone_keeps_the_apps_switched_off(client, user):
    set_app_preferences(user, LABELS, _except('w9', 'notes'))

    _api_put(client, user, {'app_order': ['w9', 'todo']})

    user.refresh_from_db()
    assert user.app_order[:2] == ['w9', 'todo']
    # `notes` was not in the new order: it goes last, still switched off.
    assert set(user.hidden_apps) == {'w9', 'notes'}
    assert user.hidden_apps[0] == 'w9'


def test_put_account_hides_an_app_the_order_does_not_list(client, user):
    """`hidden_apps` is exactly what is off, listed in `app_order` or not (unlike the web form)."""
    _api_put(client, user, {'app_order': ['todo'], 'hidden_apps': ['notes']})

    user.refresh_from_db()
    assert user.hidden_apps == ['notes']
    assert [p.label for p, visible in products_for(user) if not visible] == ['notes']


def test_put_account_a_product_in_neither_list_is_shown(client, user):
    _api_put(client, user, {'app_order': ['todo'], 'hidden_apps': ['notes']})

    user.refresh_from_db()
    visible = [product.label for product, shown in products_for(user) if shown]
    assert 'receipts' in visible
    assert 'notes' not in visible


def test_put_account_ignores_unknown_labels(client, user):
    response = _api_put(
        client,
        user,
        {'app_order': ['retired', 'todo', '<script>', 'notes'], 'hidden_apps': ['gone', 'notes']},
    )

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.app_order[:2] == ['todo', 'notes']
    assert set(user.app_order) == set(REGISTRY_ORDER)
    assert user.hidden_apps == ['notes']
    assert response.json()['user']['hidden_apps'] == ['notes']


def test_put_account_with_only_unknown_labels_is_not_an_error(client, user):
    response = _api_put(client, user, {'app_order': ['retired'], 'hidden_apps': ['gone']})

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.app_order == REGISTRY_ORDER
    assert user.hidden_apps == []


def test_put_account_counts_a_repeat_once(client, user):
    _api_put(
        client,
        user,
        {'app_order': ['todo', 'notes', 'todo', 'notes'], 'hidden_apps': ['notes', 'notes']},
    )

    user.refresh_from_db()
    assert user.app_order.count('todo') == user.app_order.count('notes') == 1
    assert user.app_order[:2] == ['todo', 'notes']
    assert user.hidden_apps == ['notes']


def test_put_account_an_empty_order_means_the_registry_order(client, user):
    set_app_preferences(user, ['w9', 'todo'], LABELS)

    response = _api_put(client, user, {'app_order': []})

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.app_order == REGISTRY_ORDER


def test_put_account_empty_hidden_apps_switches_everything_on(client, user):
    set_app_preferences(user, LABELS, _except('notes', 'w9'))
    order_before = list(User.objects.get(pk=user.pk).app_order)

    _api_put(client, user, {'hidden_apps': []})

    user.refresh_from_db()
    assert user.hidden_apps == []
    assert user.app_order == order_before


def test_put_account_null_leaves_the_lists_alone(client, user):
    set_app_preferences(user, ['todo', 'notes'], _except('notes'))
    before = User.objects.get(pk=user.pk)

    response = _api_put(client, user, {'app_order': None, 'hidden_apps': None})

    assert response.status_code == 200
    user.refresh_from_db()
    assert (user.app_order, user.hidden_apps) == (before.app_order, before.hidden_apps)
    assert response.json()['user']['hidden_apps'] == ['notes']


def test_put_account_without_the_lists_leaves_them_alone_and_echoes_them(client, user):
    set_app_preferences(user, ['todo', 'notes'], _except('notes'))

    response = _api_put(client, user, {'name': 'Renamed'})

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.name == 'Renamed'
    assert user.hidden_apps == ['notes']
    assert response.json()['user']['app_order'][:2] == ['todo', 'notes']
    assert response.json()['user']['hidden_apps'] == ['notes']


def test_update_app_preferences_writes_only_a_change(user):
    assert update_app_preferences(user, order=['todo', 'notes'], hidden=['notes']) is True
    saved = User.objects.get(pk=user.pk)

    assert update_app_preferences(saved, order=['todo', 'notes'], hidden=['notes']) is False
    assert update_app_preferences(saved, hidden=['notes']) is False
    assert update_app_preferences(saved) is False
    assert update_app_preferences(saved, hidden=[]) is True
    assert stored_app_preferences(saved)[1] == []


def test_a_one_list_update_merges_with_what_is_stored_not_a_stale_snapshot(user):
    stale = User.objects.get(pk=user.pk)  # loaded at "request start", before the change below
    set_app_preferences(user, ['notes', 'todo'], _except('notes'))

    assert update_app_preferences(stale, hidden=['todo']) is True

    saved = User.objects.get(pk=user.pk)
    assert saved.app_order[:2] == ['notes', 'todo']  # the order stored meanwhile is kept
    assert saved.hidden_apps == ['todo']
    assert (stale.app_order, stale.hidden_apps) == (saved.app_order, saved.hidden_apps)


def test_a_one_list_update_that_changes_nothing_still_syncs_the_instance(user):
    stale = User.objects.get(pk=user.pk)
    set_app_preferences(user, ['notes', 'todo'], _except('notes'))

    assert update_app_preferences(stale, hidden=['notes']) is False

    assert stale.hidden_apps == ['notes']
    assert stale.app_order[:2] == ['notes', 'todo']


def test_put_account_still_applies_the_other_fields_with_the_lists(client, user):
    response = _api_put(
        client,
        user,
        {
            'name': 'Both',
            'timezone': 'Asia/Tokyo',
            'date_format': 'dmy',
            'time_format': '24h',
            'app_order': ['notes'],
            'hidden_apps': ['todo'],
        },
    )

    assert response.status_code == 200
    user.refresh_from_db()
    assert (user.name, user.timezone) == ('Both', 'Asia/Tokyo')
    assert (user.date_format, user.time_format) == ('dmy', '24h')
    assert user.app_order[0] == 'notes'
    assert user.hidden_apps == ['todo']


@pytest.mark.parametrize(
    'payload',
    [
        {'app_order': 'todo'},
        {'hidden_apps': 'todo'},
        {'app_order': [1, 2]},
        {'app_order': {'todo': True}},
        {'app_order': ['x' * 65]},
        {'hidden_apps': ['todo'] * 101},
    ],
)
def test_put_account_refuses_a_malformed_list_with_a_422(client, user, payload):
    response = _api_put(client, user, payload)

    assert response.status_code == 422
    user.refresh_from_db()
    assert (user.app_order, user.hidden_apps) == ([], [])


def test_put_account_apps_need_a_token(client):
    response = client.put('/api/account', {'app_order': ['todo']}, content_type='application/json')

    assert response.status_code == 401


def test_put_account_does_not_touch_another_users_apps(client, user, regular_user):
    _api_put(client, user, {'app_order': ['notes'], 'hidden_apps': ['todo']})

    regular_user.refresh_from_db()
    assert (regular_user.app_order, regular_user.hidden_apps) == ([], [])


def test_api_and_web_agree_on_what_they_store(client, user):
    """The same choice, made either way, is stored the same."""
    _api_put(client, user, {'app_order': ['todo', 'qr_code'], 'hidden_apps': ['qr_code']})
    via_api = User.objects.get(pk=user.pk)
    set_app_preferences(user, ['todo', 'qr_code'], _except('qr_code'))
    via_web = User.objects.get(pk=user.pk)

    assert (via_api.app_order, via_api.hidden_apps) == (via_web.app_order, via_web.hidden_apps)
