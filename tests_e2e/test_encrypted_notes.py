"""Encrypted notes in a real browser (issue #468): writing, opening, editing and changing the password of
one, encrypting an existing note, the conflict of two tabs, and sharing one by link. Throughout, **no request the browser
makes carries the text or a password**, and none is in the database afterwards.

Every note this makes has the title prefix `Ze `; the module removes them first and last.
"""

import re

import pytest
import requests
from playwright.sync_api import Browser, Page, expect

from admin.note_crypto import WrongPassword, decrypt_note
from apps.web import build_css
from tests_e2e.conftest import ReceiptsServer

SECRET = 'Wi-Fi password: example-only-4821 \U0001f511'
EDITED = 'Wi-Fi password: another-secret-7734'
OLD_PASSWORD = 'copper lantern caf\u00e9 river'
NEW_PASSWORD = 'orchid-saddle-pebble-violin'
LINK_PASSWORD = 'thistle-marble-canoe-fig'
PRIVATE = (
    'example-only-4821',
    'another-secret-7734',
    'typed-in-other-tab',
    'copper lantern',
    'orchid-saddle',
    'thistle-marble',
)
CLEANUP = (
    'import os\n'
    'from apps.notes.models import Note\n'
    "Note.objects.filter(user__email=os.environ['E2E_EMAIL'], title__startswith='Ze ').delete()\n"
)
FIND_PRIVATE = (
    'from django.apps import apps\n'
    f'private = {PRIVATE!r}\n'
    'for model in apps.get_models():\n'
    '    for row in model._base_manager.values_list():\n'
    '        text = repr(row)\n'
    '        if any(word in text for word in private):\n'
    "            print('FOUND', model.__name__)\n"
)


@pytest.fixture(scope='module', autouse=True)
def _prepared(receipts_server: ReceiptsServer):
    build_css.build('secure')
    receipts_server.shell(CLEANUP)
    yield
    receipts_server.shell(CLEANUP)


class Watched:
    """A page (signed in, unless `visitor`) whose every request, console error and policy violation is recorded."""

    def __init__(self, page: Page, server: ReceiptsServer, *, visitor: bool = False):
        self.page = page
        self.sent: list[str] = []
        self.errors: list[str] = []
        if not visitor:  # before watching: the sign-in page is an ordinary one, with CDN scripts
            server.login(page)
        page.on('request', lambda r: self.sent.append(f'{r.url}\n{r.headers}\n{r.post_data or ""}'))
        page.on('console', self._console)
        page.on('pageerror', lambda error: self.errors.append(str(error)))

    def _console(self, message) -> None:
        # The browser reports every 4xx answer; the refusals tested here are meant.
        if message.type == 'error' and 'Failed to load resource' not in message.text:
            self.errors.append(message.text)

    def check(self, server: ReceiptsServer) -> None:
        assert self.errors == []
        assert self.sent
        for word in PRIVATE:
            assert not [sent for sent in self.sent if word in sent], word
        assert [s for s in self.sent if not s.startswith((server.url, 'data:', 'blob:'))] == []


@pytest.fixture
def watched(page: Page, receipts_server: ReceiptsServer) -> Watched:
    return Watched(page, receipts_server)


def create(page: Page, server: ReceiptsServer, title: str, text: str, password: str) -> None:
    page.goto(f'{server.url}/notes/new/encrypted/')
    page.fill('#new-title', title)
    page.fill('#new-text', text)
    page.fill('#new-password', password)
    page.check('#new-saved')
    page.click('#new-form [data-submit]')
    # A free note, or one that costs a credit when other tests used the free ones up.
    done = page.locator('[data-page="note"], #cost-panel:not([hidden])')
    done.first.wait_for()
    if page.locator('#cost-panel:not([hidden])').count():
        page.click('[data-confirm-cost]')
    page.wait_for_url(re.compile(r'/notes/[0-9a-f-]{36}/$'))
    expect(page.get_by_text('Encrypted note created.')).to_be_visible()


def open_note(page: Page, password: str) -> None:
    page.fill('#open-password', password)
    page.click('#open-form [data-submit]')


def test_write_open_edit_and_change_the_password(watched: Watched, receipts_server: ReceiptsServer):
    page = watched.page
    page.goto(f'{receipts_server.url}/notes/new/encrypted/')
    expect(page.locator('nav[aria-label="Kind of note"] [aria-current="page"]')).to_contain_text(
        'Encrypted'
    )

    # A password is suggested; it has to be long enough and said to be saved.
    suggested = page.input_value('#new-password')
    assert len(suggested.split('-')) >= 5 and page.get_attribute('#new-password', 'type') == 'text'
    page.fill('#new-title', 'Ze Wi-Fi')
    page.fill('#new-password', 'short')
    page.click('#new-form [data-submit]')
    expect(page.locator('#new-form [data-errors]')).to_contain_text('at least 12 characters')
    page.click('#new-form [data-generate]')
    page.check('#new-saved')
    page.click('#new-form [data-generate]')
    expect(page.locator('#new-saved')).not_to_be_checked()
    page.click('#new-form [data-submit]')
    expect(page.locator('#new-form [data-errors]')).to_contain_text('Save the password')

    create(page, receipts_server, 'Ze Wi-Fi', SECRET, OLD_PASSWORD)
    expect(page.locator('#note-text')).to_be_hidden()
    assert SECRET not in page.content()

    open_note(page, 'not the password')
    expect(page.locator('#open-form [data-errors]')).to_contain_text('does not open this note')
    open_note(page, OLD_PASSWORD)
    expect(page.locator('#note-text')).to_have_text(SECRET)
    assert page.input_value('#open-password') == ''

    # Closing it, or reloading, forgets everything.
    page.click('[data-action="close"]')
    expect(page.locator('#open-password')).to_be_focused()
    assert SECRET not in page.content() and page.text_content('#note-text') == ''
    open_note(page, OLD_PASSWORD)
    expect(page.locator('#note-text')).to_be_visible()
    page.reload()
    expect(page.locator('#open-form')).to_be_visible()
    expect(page.locator('#note-text')).to_be_hidden()

    # The accent typed as two characters is the same password.
    open_note(page, OLD_PASSWORD.replace('\u00e9', 'e\u0301'))
    page.click('[data-action="edit"]')
    page.fill('#edit-title', 'Ze Wi-Fi (new)')
    page.fill('#edit-text', EDITED)
    page.click('#edit-form [data-submit]')
    expect(page.locator('#note-status')).to_have_text('Encrypted and saved.')
    expect(page.locator('#note-text')).to_have_text(EDITED)
    expect(page.locator('#note-title')).to_have_text('Ze Wi-Fi (new)')

    page.click('[data-action="password"]')
    page.fill('#old-password', 'not the password')
    page.fill('#changed-password', NEW_PASSWORD)
    page.check('#changed-saved')
    page.click('#password-form [data-submit]')
    expect(page.locator('#password-form [data-errors]')).to_contain_text('current password')
    page.fill('#old-password', OLD_PASSWORD)
    page.click('#password-form [data-submit]')
    expect(page.locator('#note-status')).to_contain_text('Password changed')
    page.reload()
    open_note(page, OLD_PASSWORD)
    expect(page.locator('#open-form [data-errors]')).to_be_visible()
    open_note(page, NEW_PASSWORD)
    expect(page.locator('#note-text')).to_have_text(EDITED)

    watched.check(receipts_server)
    # A version made before opens with today's password, since the key is the same.
    page.click('a:has-text("History")')
    page.locator('a:has-text("View")').last.click()
    open_note(page, NEW_PASSWORD)
    expect(page.locator('#note-text')).to_be_visible()

    page.goto(f'{receipts_server.url}/notes/')
    row = page.locator('li.note-row', has_text='Ze Wi-Fi')
    expect(row).to_contain_text('Open it with its password to read it.')
    assert 'FOUND' not in receipts_server.shell(FIND_PRIVATE)


def test_the_command_line_opens_what_the_browser_encrypted(
    watched: Watched, receipts_server: ReceiptsServer
):
    """From the browser, through the API, to the Notes CLI's own decryption."""
    page = watched.page
    create(page, receipts_server, 'Ze From the browser', SECRET, OLD_PASSWORD)
    api = f'{receipts_server.url}/api'
    signed_in = requests.post(
        f'{api}/auth/login',
        json={'email': receipts_server.email, 'password': receipts_server.password},
        timeout=30,
    ).json()
    note = requests.get(
        f'{api}/notes/notes/{page.url.rstrip("/").split("/")[-1]}',
        headers={'Authorization': f'Bearer {signed_in["access_token"]}'},
        timeout=30,
    ).json()
    assert note['encrypted'] and note['content'] == ''
    assert decrypt_note(note['encrypted_content'], note['wrapped_key'], OLD_PASSWORD) == SECRET
    with pytest.raises(WrongPassword):
        decrypt_note(note['encrypted_content'], note['wrapped_key'], NEW_PASSWORD)


def test_two_tabs_editing_one_note(
    watched: Watched, browser: Browser, receipts_server: ReceiptsServer
):
    page = watched.page
    create(page, receipts_server, 'Ze Two tabs', SECRET, OLD_PASSWORD)
    address = page.url
    with browser.new_context(storage_state=page.context.storage_state()) as context:
        other = context.new_page()
        other.goto(address)
        for tab in (page, other):
            open_note(tab, OLD_PASSWORD)
            tab.click('[data-action="edit"]')
        other.fill('#edit-text', 'typed-in-other-tab')
        other.click('#edit-form [data-submit]')
        expect(other.locator('#note-status')).to_have_text('Encrypted and saved.')

        page.fill('#edit-text', EDITED)
        page.click('#edit-form [data-submit]')
        expect(page.locator('#conflict')).to_be_visible()
        expect(page.locator('#conflict-text')).to_have_text('typed-in-other-tab')
        assert page.input_value('#edit-text') == EDITED
        page.click('#edit-form [data-submit]')
        expect(page.locator('#note-text')).to_have_text(EDITED)
    watched.check(receipts_server)


def test_encrypting_a_note_that_was_readable(watched: Watched, receipts_server: ReceiptsServer):
    page = watched.page
    # Made by the server, not typed here: this request is the one that may hold the text.
    note_id = receipts_server.shell(
        'import os\n'
        'from apps.accounts.models import User\n'
        'from apps.notes.services import create_note, links\n'
        "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
        f"note = create_note(user, title='Ze Readable', content='\\n# Plan\\n\\n{SECRET}\\n')\n"
        "print(note.pk, links.create_link(note, mode='read').code)\n"
    ).split()[-2:]
    page.goto(f'{receipts_server.url}/notes/{note_id[0]}/encrypt/')
    expect(page.locator('#consequences')).to_contain_text('1 share link stops working')
    page.fill('#new-password', OLD_PASSWORD)
    page.check('#new-saved')
    page.click('[data-page="convert"] [data-submit]')
    page.wait_for_url(f'**/notes/{note_id[0]}/')
    expect(page.get_by_text('Note encrypted.')).to_be_visible()
    open_note(page, OLD_PASSWORD)
    expect(page.locator('#note-text')).to_contain_text(SECRET)
    # Exactly as it was, the blank first line included.
    assert page.text_content('#note-text') == f'\n# Plan\n\n{SECRET}\n'
    assert 'FOUND' not in receipts_server.shell(FIND_PRIVATE)
    watched.check(receipts_server)
    page.goto(f'{receipts_server.url}/n/{note_id[1]}')
    expect(page.get_by_text("This note isn't available")).to_be_visible()


def test_a_damaged_note_and_a_lost_session_are_told_apart(
    watched: Watched, receipts_server: ReceiptsServer
):
    page = watched.page
    create(page, receipts_server, 'Ze Session', SECRET, OLD_PASSWORD)
    open_note(page, OLD_PASSWORD)
    page.click('[data-action="edit"]')
    page.fill('#edit-text', EDITED)
    page.context.clear_cookies()
    page.click('#edit-form [data-submit]')
    expect(page.locator('#edit-form [data-errors]')).to_contain_text('session has ended')
    assert page.input_value('#edit-text') == EDITED  # still there to be copied

    receipts_server.shell(
        'from apps.notes.models import Note\n'
        "note = Note.objects.get(title='Ze Session')\n"
        'text = note.encrypted_content\n'
        "text['ct'] = ('B' if text['ct'][0] != 'B' else 'C') + text['ct'][1:]\n"
        "note.save(update_fields=['encrypted_content'])\n"
    )
    page.once('dialog', lambda dialog: dialog.accept())
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/notes/')
    page.click('li.note-row a:has-text("Ze Session")')
    open_note(page, OLD_PASSWORD)
    expect(page.locator('#open-form [data-errors]')).to_contain_text('damaged')


def make_link(page: Page, password: str, *, views: str = '1', delete: bool = False) -> str:
    """Share the open note and return the link's address."""
    page.click('[data-action="share"]')
    page.fill('#share-label', 'Dana')
    page.fill('#share-password', password)
    page.select_option('#share-views', views)
    if delete:
        page.check('#share-after-note')
    page.click('#share-form [data-submit]')
    expect(page.locator('#shared-heading')).to_have_text('Link created for Dana')
    expect(page.locator('#shared-password')).to_have_text(password)
    return page.locator('#shared-link').inner_text()


def test_sharing_by_link(watched: Watched, browser: Browser, receipts_server: ReceiptsServer):
    page = watched.page
    create(page, receipts_server, 'Ze Shared', SECRET, OLD_PASSWORD)
    note_url = page.url
    open_note(page, OLD_PASSWORD)

    # A password is suggested, and "after the last time" is only asked when there is one.
    page.click('[data-action="share"]')
    assert len(page.input_value('#share-password').split('-')) >= 5
    expect(page.locator('#share-after')).to_be_visible()
    page.select_option('#share-views', '')
    expect(page.locator('#share-after')).to_be_hidden()
    page.click('[data-action="cancel-share"]')
    expect(page.locator('#note-text')).to_have_text(SECRET)

    address = make_link(page, LINK_PASSWORD)
    expect(page.locator('#shared-terms')).to_contain_text('Can be opened once')
    expect(page.locator('#links')).to_contain_text(address)
    page.click('[data-action="shared-done"]')
    expect(page.locator('#note-text')).to_have_text(SECRET)
    assert LINK_PASSWORD not in page.content()

    with browser.new_context() as context:
        visitor = Watched(context.new_page(), receipts_server, visitor=True)
        guest = visitor.page
        for _ in range(2):  # looking uses nothing up
            guest.goto(address)
        expect(guest.get_by_role('heading', name='Encrypted note')).to_be_visible()
        assert 'Ze Shared' not in guest.content()
        open_note(guest, OLD_PASSWORD)  # the owner's password is not the link's
        expect(guest.locator('#open-form [data-errors]')).to_contain_text('did not count')
        open_note(guest, LINK_PASSWORD)
        expect(guest.locator('#note-text')).to_have_text(SECRET)
        expect(guest.locator('#note-title')).to_have_text('Ze Shared')
        expect(guest.locator('#used-up')).to_be_visible()
        expect(guest.locator('#note-deleted')).to_be_hidden()
        with guest.expect_download() as download:
            guest.click('[data-action="download"]')
        assert download.value.suggested_filename == 'ze-shared.txt'
        assert download.value.path().read_text() == SECRET

        # Reporting opens another tab, so the note that can't be opened again stays here.
        guest.click('summary:has-text("Report this note")')
        guest.select_option('[name="reason"]', 'spam')
        with context.expect_page() as opened:
            guest.click('button:has-text("Submit report")')
        expect(opened.value.get_by_text('your report has been submitted')).to_be_visible()
        expect(guest.locator('#note-text')).to_have_text(SECRET)
        visitor.check(receipts_server)

        guest.once('dialog', lambda dialog: dialog.accept())  # it warns before leaving
        guest.goto(address)
        expect(guest.get_by_text("This note isn't available")).to_be_visible()

        # The owner sees it was opened, and revokes a second link.
        page.goto(note_url)
        expect(page.locator('#links')).to_contain_text('Used up')
        open_note(page, OLD_PASSWORD)
        second = make_link(page, LINK_PASSWORD, views='')
        page.click('[data-action="shared-done"]')
        page.click('[data-action="share"]')
        expect(page.locator('#share-after')).to_be_visible()  # "No limit" was the last link's
        page.click('[data-action="cancel-share"]')
        page.locator('#links summary').first.click()
        page.locator('#links button:has-text("Revoke this link")').first.click()
        expect(page.get_by_text('Link revoked.')).to_be_visible()
        guest.goto(second)
        expect(guest.get_by_text("This note isn't available")).to_be_visible()

        # The last opening can take the note with it.
        open_note(page, OLD_PASSWORD)
        third = make_link(page, LINK_PASSWORD, delete=True)
        # That choice is not kept for the next link.
        page.click('[data-action="shared-done"]')
        page.click('[data-action="share"]')
        expect(page.locator('#share-after-link')).to_be_checked()
        assert page.input_value('#share-views') == '1' and page.input_value('#share-expiry') == '7'
        page.click('[data-action="cancel-share"]')
        guest.goto(third)
        open_note(guest, LINK_PASSWORD)
        expect(guest.locator('#note-text')).to_have_text(SECRET)
        expect(guest.locator('#note-deleted')).to_be_visible()
        assert page.request.get(note_url).status == 404
        guest.once('dialog', lambda dialog: dialog.accept())
    watched.check(receipts_server)
    assert 'FOUND' not in receipts_server.shell(FIND_PRIVATE)
