"""The show / hide button of the password fields (`core/components/password_toggle.html`), clicked
on each account page, also in a form htmx has swapped in after refusing it."""

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer


def _show_and_hide(page: Page, input_id: str, name: str) -> None:
    box = page.locator(f'#{input_id}')
    expect(box).to_have_attribute('type', 'password')

    page.get_by_role('button', name=f'Show {name}', exact=True).click()
    expect(box).to_have_attribute('type', 'text')
    # A revealed password is kept from the spellchecker and the phone keyboard.
    expect(box).to_have_attribute('spellcheck', 'false')
    expect(box).to_have_attribute('autocapitalize', 'none')
    expect(box).to_have_attribute('autocorrect', 'off')

    page.get_by_role('button', name=f'Hide {name}', exact=True).click()
    expect(box).to_have_attribute('type', 'password')


def test_sign_in_after_a_refusal(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/account/login/')
    _show_and_hide(page, 'password-input', 'password')

    page.fill('input[name="email"]', 'nobody@example.com')
    page.fill('input[name="password"]', 'wrong-0000')
    page.click('button[type="submit"]')
    expect(page.get_by_role('alert')).to_be_visible()

    _show_and_hide(page, 'password-input', 'password')


def test_sign_up_after_a_refusal(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/account/register/')
    _show_and_hide(page, 'register-password-input', 'password')

    page.fill('input[name="name"]', '   ')  # passes the browser's "required", not the server's
    page.fill('input[name="email"]', 'toggle@example.com')
    page.fill('input[name="password"]', 'abcdefg1')
    page.check('input[name="accept_terms"]')
    page.click('button[type="submit"]')
    expect(page.get_by_role('alert')).to_be_visible()

    _show_and_hide(page, 'register-password-input', 'password')


def test_reset_password_after_a_refusal(page: Page, receipts_server: ReceiptsServer):
    path = receipts_server.shell(
        'from django.urls import reverse\n'
        'from apps.accounts.models import User\n'
        'from apps.accounts.tokens import PasswordResetToken\n'
        f"user = User.objects.get(email='{receipts_server.email}')\n"
        "print(reverse('accounts:reset-password', args=[str(PasswordResetToken.for_user(user))]))\n"
    ).split()[-1]
    fields = (
        ('reset-password-input', 'new password'),
        ('reset-password-confirm-input', 'password confirmation'),
    )
    page.goto(f'{receipts_server.url}{path}')
    for input_id, name in fields:
        _show_and_hide(page, input_id, name)

    # A mismatch: refused, so the account other tests sign in with keeps its password.
    page.fill('input[name="password"]', 'abcdefg1')
    page.fill('input[name="password_confirm"]', 'abcdefg2')
    page.click('button[type="submit"]')
    expect(page.get_by_role('alert')).to_be_visible()

    for input_id, name in fields:
        _show_and_hide(page, input_id, name)


def test_change_password_after_a_refusal(page: Page, receipts_server: ReceiptsServer):
    fields = (
        ('current-password-input', 'current password'),
        ('new-password-input', 'new password'),
        ('confirm-password-input', 'password confirmation'),
    )
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/account/')
    for input_id, name in fields:
        _show_and_hide(page, input_id, name)

    page.fill('#current-password-input', 'wrong-0000')
    page.fill('#new-password-input', 'abcdefg1')
    page.fill('#confirm-password-input', 'abcdefg1')
    page.click('#password-form button[type="submit"]')
    expect(page.locator('#password-form [role="alert"]')).to_be_visible()

    for input_id, name in fields:
        _show_and_hide(page, input_id, name)
