"""Managing a sent transfer on the dashboard: the password box's show / hide toggle, and editing
the title and message, which the download page then shows.

Runs on the shared e2e server (`receipts_server`). The transfer is made straight in the database
(no upload needed) with a title starting `E2E edit`, and removed afterwards.
"""

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

CLEANUP = (
    'import os\n'
    'from apps.file_transfer.models import Transfer\n'
    "Transfer.objects.filter(owner__email=os.environ['E2E_EMAIL'], title__startswith='E2E edit')"
    '.delete()\n'
)

SETUP = (
    'import os\n'
    'from django.utils import timezone\n'
    'from apps.accounts.models import User\n'
    'from apps.file_transfer.models import Transfer\n'
    "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
    "t = Transfer.objects.create(owner=user, status='active', title='E2E edit before',"
    " message='Old message', completed_at=timezone.now(), last_billed_at=timezone.now())\n"
    'print(t.id, t.slug)\n'
)


def test_password_toggle_and_editing_title_and_message(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(CLEANUP)
    try:
        transfer_id, slug = receipts_server.shell(SETUP).split()[-2:]
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/transfer/')
        row = page.locator(f'#transfer-row-{transfer_id}')
        row.get_by_role('button', name='Manage').click()

        password = row.locator('input[name="password"]')
        password.fill('s3cret')
        expect(password).to_have_attribute('type', 'password')
        row.get_by_role('button', name='Show password').click()
        expect(password).to_have_attribute('type', 'text')
        row.get_by_role('button', name='Hide password').click()
        expect(password).to_have_attribute('type', 'password')

        # Cancel throws the typing away.
        edit = row.get_by_role('button', name='Edit title & message')
        title = row.locator('input[name="title"]')
        message = row.locator('textarea[name="message"]')
        edit.click()
        expect(title).to_be_focused()
        title.fill('E2E edit discarded')
        row.get_by_role('button', name='Cancel').click()
        expect(title).to_be_hidden()
        edit.click()
        expect(title).to_have_value('E2E edit before')

        # A refusal shows inside the form and keeps what was typed (the box's `maxlength` removed).
        title.evaluate('el => el.removeAttribute("maxlength")')
        title.fill('x' * 101)
        message.fill('Typed and kept')
        row.get_by_role('button', name='Save changes').click()
        expect(row.get_by_role('alert')).to_contain_text('Keep the title to 100 characters')
        expect(title).to_have_attribute('aria-invalid', 'true')
        expect(message).to_have_value('Typed and kept')
        row.get_by_role('button', name='Cancel').click()
        edit.click()
        expect(row.get_by_role('alert')).to_have_count(0)
        expect(message).to_have_value('Old message')

        title.fill('E2E edit after')
        message.fill('New **message**\nsecond line')
        row.get_by_role('button', name='Preview').click()
        expect(row.get_by_label('Message preview').locator('strong')).to_have_text('message')
        with page.expect_request('**/details/') as saved:
            row.get_by_role('button', name='Save changes').click()
        assert '%0D' not in (saved.value.post_data or '')

        expect(row.get_by_role('status').first).to_have_text('Title and message saved.')
        expect(row).to_contain_text('E2E edit after')

        # The panel stays open with the focus on the button, and the swapped-in row is wired again.
        expect(edit).to_be_focused()
        row.get_by_role('button', name='Show password').click()
        expect(password).to_have_attribute('type', 'text')
        edit.click()
        expect(message).to_have_value('New **message**\nsecond line')
        page.keyboard.press('Escape')
        expect(title).to_be_hidden()

        page.goto(f'{receipts_server.url}/t/{slug}/')
        expect(page.locator('body')).to_contain_text('E2E edit after')
        expect(page.locator('[data-transfer-message] strong')).to_have_text('message')
    finally:
        receipts_server.shell(CLEANUP)
