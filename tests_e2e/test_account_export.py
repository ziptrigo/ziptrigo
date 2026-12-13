"""Download your data (issue #416), end to end in a real browser: the account page's "Your data"
section, the dialog (a refusal with nothing ticked, then the options), the emailed code (a wrong
one refused, the right one starting the export), the export's page (the zip is built by the inline
task backend during the request), the download and a look inside the zip (`manifest.json`,
`README.txt`, the JSON of the account, billing, notifications and feedback and its schemas), then
the same with XLSX, and deleting the export.

Runs on `receipts_server`: file transfer's fake bucket (`site_fakes.FileTransferE2EStorage`) holds
the zips and serves them like S3 would. The second test ticks "Also download files" for Receipts
(an uploaded photo) and W-9 Tracker (its warning), and looks at the receipts' records and file. Rate limiting is off there; the quota (a count of the
user's export rows, so it works regardless) is unit-tested and in AI case ACC-60.
"""

import json
import re
import zipfile

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer


def _code_from_mailbox(page: Page, server: ReceiptsServer) -> str:
    """The newest data export code, read from the mailbox page in another tab."""
    mailbox = page.context.new_page()
    try:
        mailbox.goto(f'{server.url}/__e2e__/mail/?to={server.email}')
        mail = mailbox.locator('article.email', has_text='Your ZipTrigo data export code').first
        expect(mail).to_be_visible()
        body = mail.locator('.text-body').inner_text()
        match = re.search(r'\n(\d{6,10})\n', body)
        assert match is not None
        return match.group(1)
    finally:
        mailbox.close()


def _open_dialog(page: Page, server: ReceiptsServer) -> None:
    page.goto(f'{server.url}/account/')
    page.locator('#your-data').scroll_into_view_if_needed()
    page.click('#account-export-open')
    expect(page.locator('#account-export-modal [role=dialog]')).to_be_visible()


def _start(page: Page, server: ReceiptsServer, *, xlsx: bool) -> None:
    _open_dialog(page, server)
    dialog = page.locator('#account-export-modal [role=dialog]')
    if xlsx:
        dialog.locator('#account-export-xlsx').check()
    dialog.locator('#account-export-send-code').click()
    expect(dialog).to_contain_text('Enter your code')

    # A wrong code is refused and the dialog stays.
    dialog.locator('#account-export-code').fill('000000')
    dialog.locator('#account-export-start').click()
    expect(dialog).to_contain_text('That code is not valid or has expired.')
    expect(dialog.locator('#account-export-code-error')).to_be_visible()

    code = _code_from_mailbox(page, server)
    dialog.locator('#account-export-code').fill(code)
    dialog.locator('#account-export-start').click()
    page.wait_for_url(re.compile(r'/account/export/[0-9a-f-]{36}/$'))


def _zip_from(page: Page, tmp_path, name: str) -> zipfile.ZipFile:
    with page.expect_download() as download_info:
        page.locator('#account-export-panel a:has-text("Download")').first.click()
    download = download_info.value
    assert download.suggested_filename.startswith('ziptrigo-data-')
    assert download.suggested_filename.endswith('.zip')
    saved = tmp_path / name
    download.save_as(saved)
    archive = zipfile.ZipFile(saved)
    assert archive.testzip() is None
    return archive


def test_download_your_data(page: Page, receipts_server: ReceiptsServer, tmp_path):
    url = receipts_server.url
    receipts_server.login(page)

    # Something to find in the export: a feedback message.
    page.goto(f'{url}/feedback/')
    page.fill('textarea[name=description]', 'Please add an export')
    page.click('#feedback-form button[type=submit]')
    page.wait_for_url(re.compile(r'/feedback/thanks/'))

    # One thing of each of the apps of PR 3, so every app's folder has something in it.
    receipts_server.shell(
        'from datetime import timedelta\n'
        'from django.utils import timezone\n'
        'from apps.accounts.models import User\n'
        'from apps.file_transfer.models import Transfer\n'
        'from apps.qr_code.models import QRCode\n'
        'from apps.short_url.models import ShortLink\n'
        'from apps.world_time.models import Location, Tab\n'
        f'user = User.objects.get(email={receipts_server.email!r})\n'
        'QRCode.objects.create(created_by=user, name="E2E door", content="https://example.com/qr",'
        ' qr_type="url", image_file="x.png")\n'
        'Transfer.objects.create(owner=user, status="active", completed_at=timezone.now(),'
        ' title="E2E transfer")\n'
        'ShortLink.objects.create(owner=user, code="e2e-link", code_key="e2e-link",'
        ' destination="https://example.com/long")\n'
        'tab = Tab.objects.create(user=user, name="E2E tab")\n'
        'Location.objects.create(tab=tab, name="Lisbon", timezone="Europe/Lisbon", is_home=True)\n'
    )

    # The section and the dialog, with nothing ticked refused.
    _open_dialog(page, receipts_server)
    dialog = page.locator('#account-export-modal [role=dialog]')
    expect(dialog).to_contain_text('Download your data')
    expect(dialog.locator('#account-export-json')).to_be_checked()
    expect(dialog.locator('#account-export-xlsx')).not_to_be_checked()
    expect(dialog).to_contain_text('This is free.')
    expect(dialog).to_contain_text('Also download files')  # Receipts, To-do, W-9s and Notes
    dialog.locator('#account-export-json').uncheck()
    dialog.locator('#account-export-send-code').click()
    expect(dialog).to_contain_text('Choose at least one format: JSON, XLSX or both.')
    page.keyboard.press('Escape')
    expect(page.locator('#account-export-modal [role=dialog]')).to_have_count(0)

    # JSON only: the code, the export's page and the zip.
    _start(page, receipts_server, xlsx=False)
    expect(page.locator('body')).to_contain_text("We're preparing your data")
    panel = page.locator('#account-export-panel')
    expect(panel).to_contain_text('Ready')
    expect(panel).to_contain_text('Formats: JSON.')
    archive = _zip_from(page, tmp_path, 'json.zip')
    names = archive.namelist()
    assert {'manifest.json', 'README.txt', 'account/profile.json'} <= set(names)
    assert 'account/schemas/profile.schema.json' in names
    assert not [name for name in names if name.endswith('.xlsx')]
    manifest = json.loads(archive.read('manifest.json'))
    assert manifest['schema_version'] == 1 and manifest['options']['formats'] == ['json']
    assert manifest['user']['email'] == receipts_server.email
    profile = json.loads(archive.read('account/profile.json'))
    assert profile['email'] == receipts_server.email and 'password' not in profile
    feedback = json.loads(archive.read('feedback/feedback.json'))
    assert [item['description'] for item in feedback] == ['Please add an export']
    assert 'HELD BUT NOT EXPORTED' in archive.read('README.txt').decode()
    # Every app has its folder in the zip, and the apps of PR 3 hold what was just made.
    for label in manifest['apps']:
        assert any(name.startswith(f'{label}/') for name in names), label
    assert {
        'account',
        'billing',
        'feedback',
        'vendors',
        'receipts',
        'w9',
        'todo',
        'notes',
        'qr_code',
        'file_transfer',
        'short_url',
        'world_time',
    } <= set(manifest['apps'])
    qr_codes = json.loads(archive.read('qr_code/qr_codes.json'))
    assert [row['name'] for row in qr_codes] == ['E2E door']
    assert archive.read(f'qr_code/{qr_codes[0]["image"]}')[:8] == b'\x89PNG\r\n\x1a\n'
    assert [t['title'] for t in json.loads(archive.read('file_transfer/transfers.json'))] == [
        'E2E transfer'
    ]
    assert [link['code'] for link in json.loads(archive.read('short_url/links.json'))] == [
        'e2e-link'
    ]
    assert [row['name'] for row in json.loads(archive.read('world_time/tabs.json'))] == ['E2E tab']
    assert json.loads(archive.read('world_time/locations.json'))[0]['timezone'] == 'Europe/Lisbon'
    ledger = json.loads(archive.read('billing/transactions.json'))
    assert ledger and ledger[0]['amount'] == 50

    # The list, the ready notice in the bell and the email.
    page.goto(f'{url}/account/export/')
    expect(page.locator('#main')).to_contain_text('Formats: JSON.')
    page.goto(f'{url}/notifications/')
    expect(page.locator('#notification-list')).to_contain_text('Your data export is ready')
    page.goto(f'{url}/__e2e__/mail/?to={receipts_server.email}')
    expect(
        page.locator('article.email', has_text='Your ZipTrigo data export is ready')
    ).to_have_count(1)

    # Both formats: a workbook per app next to the JSON. (Drop the 60 s wait between two codes.)
    receipts_server.shell(
        'from apps.core.models import CoreSettings\n'
        'config = CoreSettings.load()\n'
        'CoreSettings.objects.filter(pk=config.pk).update('
        'email_verification_resend_cooldown_seconds=0)\n'
    )
    page.goto(f'{url}/account/export/')
    _start(page, receipts_server, xlsx=True)
    expect(page.locator('#account-export-panel')).to_contain_text('Formats: JSON and XLSX.')
    both = _zip_from(page, tmp_path, 'both.zip')
    assert {'account/account.xlsx', 'billing/billing.xlsx', 'feedback/feedback.xlsx'} <= set(
        both.namelist()
    )
    assert both.read('account/account.xlsx')[:2] == b'PK'  # a workbook is a zip itself

    # Deleting it (a confirmation first) removes it and its page.
    page.click('button:has-text("Delete")')
    page.locator('[role=dialog] button:has-text("Delete")').click()
    expect(page.locator('body')).to_contain_text('The export was deleted.')
    expect(page.locator('body')).to_contain_text('Formats: JSON.')  # the first one is still listed


def test_download_your_data_with_files(page: Page, receipts_server: ReceiptsServer, tmp_path):
    from PIL import Image, ImageDraw

    url = receipts_server.url
    receipts_server.login(page)
    receipts_server.shell(
        'from apps.core.models import CoreSettings\n'
        'config = CoreSettings.load()\n'
        'CoreSettings.objects.filter(pk=config.pk).update('
        'email_verification_resend_cooldown_seconds=0)\n'
    )

    # A receipt with a file (the fake AI reads it during the upload).
    photo = tmp_path / 'staples.jpg'
    image = Image.new('RGB', (240, 320), (245, 245, 245))
    ImageDraw.Draw(image).text((20, 20), 'STAPLES 42.10', fill=(0, 0, 0))
    image.save(photo, format='JPEG')
    page.goto(f'{url}/receipts/upload/')
    page.set_input_files('#file-input', str(photo))
    expect(page.locator('#upload-list')).to_contain_text('Uploaded')

    # Ticking "Also download files" reveals what and from which app, each with its price.
    _open_dialog(page, receipts_server)
    dialog = page.locator('#account-export-modal [role=dialog]')
    dialog.locator('#account-export-files').check()
    expect(dialog.locator('#account-export-current')).to_be_checked()
    receipts_line = dialog.locator('#account-export-app-receipts').locator('xpath=ancestor::label')
    expect(receipts_line).to_contain_text('1 file')
    expect(receipts_line).to_contain_text('3 credits (3 each)')
    # Every app with files is ticked to begin with, except W-9 Tracker: its files hold full
    # taxpayer IDs, so the user ticks it on purpose and then sees the warning; unticking it takes
    # the warning away.
    expect(dialog.locator('#account-export-app-w9')).not_to_be_checked()
    expect(dialog.locator('[data-export-warning]')).to_have_count(0)
    dialog.locator('#account-export-app-w9').check()
    expect(dialog.locator('[data-export-warning=w9]')).to_contain_text('not encrypted')
    dialog.locator('#account-export-app-w9').uncheck()
    expect(dialog.locator('[data-export-warning]')).to_have_count(0)
    expect(dialog.locator('#account-export-app-receipts')).to_be_checked()

    expect(dialog).to_contain_text('This costs 3 credits.')
    dialog.locator('#account-export-send-code').click()
    expect(dialog).to_contain_text('Enter your code')
    dialog.locator('#account-export-code').fill(_code_from_mailbox(page, receipts_server))
    dialog.locator('#account-export-start').click()
    page.wait_for_url(re.compile(r'/account/export/[0-9a-f-]{36}/$'))
    expect(page.locator('#account-export-panel')).to_contain_text('Ready')

    archive = _zip_from(page, tmp_path, 'files.zip')
    names = archive.namelist()
    receipts = json.loads(archive.read('receipts/receipts.json'))
    assert len(receipts) == 1 and receipts[0]['vendor'] == 'Staples'
    path = receipts[0]['pages'][0]['file']
    assert path.startswith('files/Staples/') and path.endswith('staples.jpg')
    assert f'receipts/{path}' in names
    assert archive.read(f'receipts/{path}')[:2] == b'\xff\xd8'  # a JPEG
    manifest = json.loads(archive.read('manifest.json'))
    assert manifest['apps']['receipts']['files'] == {'count': 1, 'skipped': 0}
    assert manifest['options']['files']['apps'] == ['receipts', 'todo', 'notes']  # not W-9s
    assert manifest['apps']['todo']['files'] == {'count': 0, 'skipped': 0}
    assert 'files' not in manifest['apps']['w9']
    # The other apps' records are there too, empty or not.
    for name in ('vendors/vendors.json', 'todo/tasks.json', 'notes/notes.json', 'w9/forms.json'):
        assert name in names
    assert json.loads(archive.read('vendors/vendors.json'))[0]['name'] == 'Staples'
    spent = [
        row
        for row in json.loads(archive.read('billing/transactions.json'))
        if row['app'] == 'receipts' and 'Data export' in row['description']
    ]
    assert [row['amount'] for row in spent] == [-3]  # part 1 is built after the charge
