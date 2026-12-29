"""Every password field of the account pages has its show / hide button, and the page loads the
script behind it. What a click does is `tests_e2e/test_password_toggle.py`."""

import pytest
from django.urls import reverse

from apps.accounts.tokens import PasswordResetToken

pytestmark = [pytest.mark.django_db, pytest.mark.unit]

#: URL name -> the id of each password input, with the name its button gives it.
PAGES = {
    'accounts:login': {'password-input': 'password'},
    'accounts:register': {'register-password-input': 'password'},
    'accounts:reset-password': {
        'reset-password-input': 'new password',
        'reset-password-confirm-input': 'password confirmation',
    },
    'accounts:account': {
        'current-password-input': 'current password',
        'new-password-input': 'new password',
        'confirm-password-input': 'password confirmation',
    },
}


@pytest.mark.parametrize('url_name', PAGES)
def test_each_password_field_has_a_show_hide_button(client, user, url_name):
    args = [str(PasswordResetToken.for_user(user))] if url_name == 'accounts:reset-password' else []
    if url_name == 'accounts:account':
        client.force_login(user)

    content = client.get(reverse(url_name, args=args)).content.decode()

    assert content.count('type="password"') == len(PAGES[url_name])
    for input_id, name in PAGES[url_name].items():
        assert f'id="{input_id}"' in content
        assert f'data-password-toggle="{name}" aria-controls="{input_id}"' in content
    assert 'core/js/password_toggle.js' in content
