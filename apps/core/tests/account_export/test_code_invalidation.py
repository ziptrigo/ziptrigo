"""A pending data-export code dies with a security change, as the sign-in codes do (issue #416)."""

import pytest

from apps.core.services.account_export import code as export_code

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def pending(user, sent):
    export_code.send_code(user)
    return sent.code


def test_a_password_change_retires_it(user, pending):
    from apps.accounts.services.password_change import change_password

    change_password(user, 'brandnewpass123')
    assert export_code.check_code(user, pending) is False


def test_a_password_reset_retires_it(user, pending):
    from apps.accounts.services.password_reset import PasswordResetService
    from apps.accounts.tokens import PasswordResetToken

    PasswordResetService.reset_password(
        user, 'brandnewpass123', token=str(PasswordResetToken.for_user(user))
    )
    assert export_code.check_code(user, pending) is False


def test_an_email_change_retires_the_code_for_the_address_left(client, user, pending, monkeypatch):
    from apps.accounts.tokens import CustomAccessToken

    monkeypatch.setattr(
        'apps.accounts.services.email_confirmation.EmailConfirmationService.send_confirmation_email',
        lambda self, user: None,
    )
    user.set_password('testpass123')
    user.save()
    old_email = user.email
    response = client.put(
        '/api/account',
        {'email': 'new@example.com', 'current_password': 'testpass123'},
        content_type='application/json',
        HTTP_AUTHORIZATION=f'Bearer {CustomAccessToken.for_user(user)}',
    )
    assert response.status_code == 200
    user.email = old_email  # the code was for the old address: it is dead for it
    assert export_code.check_code(user, pending) is False
