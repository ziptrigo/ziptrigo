"""Changing a transfer after it was sent (`/transfer/<id>/edit/`) in a real browser: an album's photos
added, moved, removed and its cover, the files of an ordinary transfer, and telling the recipients.
Runs on the server of `receipts_server`, where file transfer's S3 is an in-memory fake and tasks run
inline.
"""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Browser, Locator, Page, expect

from tests_e2e.conftest import ReceiptsServer

_SWITCH = (
    'from apps.file_transfer.models import FileTransferSettings\n'
    'row = FileTransferSettings.load()\n'
    'row.albums_enabled = {on}\n'
    'row.save()\n'
)
#: Makes the last send's emails old enough to be sent again.
_AGE_EMAILS = (
    'from datetime import timedelta\n'
    'from django.db.models import F\n'
    'from apps.file_transfer.models import TransferRecipient\n'
    "TransferRecipient.objects.update(last_sent_at=F('last_sent_at') - timedelta(minutes=11))\n"
)


@pytest.fixture(scope='module')
def albums_on(receipts_server: ReceiptsServer) -> Iterator[None]:
    receipts_server.shell(_SWITCH.format(on=True))
    yield
    receipts_server.shell(_SWITCH.format(on=False))


@pytest.fixture(autouse=True)
def no_script_errors(page: Page) -> Iterator[None]:
    problems = []
    page.on('pageerror', lambda error: problems.append(str(error)))
    page.on('console', lambda m: problems.append(m.text) if 'Alpine' in m.text else None)
    yield
    assert problems == []


def _photo(folder: Path, name: str, color: str) -> str:
    Image.new('RGB', (640, 480), color).save(folder / name)
    return str(folder / name)


def _send(page: Page, server: ReceiptsServer, paths: list[str], *, album: bool) -> str:
    """Send files to one recipient; returns the link."""
    server.login(page)
    page.goto(f'{server.url}/transfer/send/')
    page.set_input_files('#file-input', paths)
    expect(page.locator('#file-list .fa-check')).to_have_count(len(paths))
    if album:
        page.locator('#album-on').check()
        expect(page.locator('#album-grid img')).not_to_have_count(0)
    page.fill('[name="title"]', 'Algarve')
    page.fill('[name="recipients"]', 'friend@example.com')
    page.locator('#send-submit-btn').click()
    page.wait_for_url('**/transfer/sent/**')
    return page.locator('#download-url-input').input_value()


def _names(grid: Locator, names: list[str]) -> None:
    expect(grid.locator('img')).to_have_count(len(names))
    for index, name in enumerate(names):
        expect(grid.locator('li').nth(index).locator('img')).to_have_attribute('alt', name)


def _saved(page: Page) -> None:
    expect(page.locator('#edit-state')).to_have_text('Saved')


def test_an_album_is_changed_after_it_was_sent(
    page: Page, browser: Browser, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    paths = [_photo(tmp_path, n, c) for n, c in (('a.jpg', 'red'), ('b.jpg', 'green'))]
    notes = tmp_path / 'notes.txt'
    notes.write_text('not a photo')
    link = _send(page, receipts_server, [*paths, str(notes)], album=True)

    page.goto(link)
    page.get_by_role('link', name='Edit album').click()
    page.wait_for_url('**/edit/')
    grid = page.locator('#album-grid')
    _names(grid, ['a.jpg', 'b.jpg'])
    expect(page.locator('#edit-others')).to_contain_text('1 other file')
    expect(page.locator('#edit-files')).to_contain_text('notes.txt')

    # Add one. It is live once prepared, and marked as new here.
    page.set_input_files('#file-input', _photo(tmp_path, 'c.jpg', 'navy'))
    _names(grid, ['a.jpg', 'b.jpg', 'c.jpg'])
    expect(grid.locator('li').nth(2)).to_contain_text('New')
    expect(page.locator('#album-count')).to_have_text('3 photos')

    # Drag it to the front, then choose it as the cover.
    grid.locator('li').nth(2).locator('[data-handle]').drag_to(
        grid.locator('li').nth(0), target_position={'x': 5, 'y': 60}
    )
    _names(grid, ['c.jpg', 'a.jpg', 'b.jpg'])
    expect(page.get_by_role('button', name='Manual')).to_have_attribute('aria-pressed', 'true')
    page.get_by_role('button', name='Change cover').click()
    dialog = page.get_by_role('dialog', name='Choose the cover')
    dialog.get_by_role('button', name='b.jpg').click()
    dialog.get_by_role('button', name='Use as cover').click()
    expect(grid.locator('li.is-cover img')).to_have_attribute('alt', 'b.jpg')
    expect(
        grid.locator('li > span', has_text=re.compile('^Cover$')).filter(visible=True)
    ).to_have_count(1)
    _saved(page)

    # A change that isn't saved says so, and is put right by the next one that is.
    page.route('**/album/sort/', lambda route: route.abort())
    page.get_by_role('button', name='File name').click()
    expect(page.locator('#album-error')).to_contain_text("The order wasn't saved.")
    expect(page.locator('#edit-state')).to_have_text('Not saved')
    page.unroute('**/album/sort/')
    page.get_by_role('button', name='Manual').click()
    page.get_by_role('button', name='File name').click()
    _saved(page)
    page.get_by_role('button', name='Manual').click()
    c_first = page.get_by_role('button', name='Move c.jpg. Use the arrow keys.')
    c_first.focus()
    page.keyboard.press('ArrowLeft')
    page.keyboard.press('ArrowLeft')
    _names(grid, ['c.jpg', 'a.jpg', 'b.jpg'])

    # The title and message, without leaving the page.
    page.get_by_role('button', name='Edit title & message').click()
    page.get_by_label('Title (optional)').fill('Algarve, again')
    page.get_by_label('Message (optional)').fill('With **one more**.')
    page.get_by_role('button', name='Save changes').click()
    expect(page.locator('#edit-title')).to_have_text('Algarve, again')
    expect(page.locator('[data-transfer-message] strong')).to_have_text('one more')

    # Remove a photo, then try to remove the rest.
    first = grid.locator('li').nth(1)
    first.hover()
    first.get_by_role('button', name='Remove a.jpg').click()
    confirm = page.locator('#remove-dialog')
    expect(confirm).to_contain_text('a.jpg is deleted for good.')
    confirm.get_by_role('button', name='Remove').click()
    _names(grid, ['c.jpg', 'b.jpg'])
    page.get_by_role('checkbox', name='Select c.jpg').check()
    page.get_by_role('checkbox', name='Select b.jpg').check()
    page.locator('#album-bar').get_by_role('button', name='Remove').click()
    expect(confirm).to_contain_text('These are all the photos')
    expect(confirm.get_by_role('button', name='Remove')).to_be_hidden()
    confirm.get_by_role('button', name='Close').click()

    # A reload shows what was saved, and so does the page people see.
    page.wait_for_load_state('networkidle')
    page.reload()
    _names(grid, ['c.jpg', 'b.jpg'])
    expect(grid.locator('li.is-cover img')).to_have_attribute('alt', 'b.jpg')
    visitor = browser.new_context().new_page()
    visitor.goto(link)
    expect(visitor.get_by_role('heading', name='Algarve, again')).to_be_visible()
    expect(visitor.get_by_text('2 photos').first).to_be_visible()
    expect(visitor.get_by_role('link', name='Edit album')).to_have_count(0)
    visitor.context.close()

    # Back on it, the owner can tell the recipient, once the last email is old enough.
    page.get_by_role('link', name='Done').click()
    page.wait_for_url(link)
    card = page.locator('[data-unannounced]')
    expect(card).to_contain_text('You added 1 photo.')
    receipts_server.shell(_AGE_EMAILS)
    card.get_by_role('button', name='Email them again').click()
    expect(page.get_by_text('Emailed 1 recipient again.')).to_be_visible()
    expect(card).to_have_count(0)


def test_the_files_of_a_transfer_are_changed(page: Page, receipts_server: ReceiptsServer, tmp_path):
    one = tmp_path / 'one.txt'
    one.write_text('one')
    link = _send(page, receipts_server, [str(one)], album=False)
    page.goto(link)
    page.get_by_role('link', name='Edit files').click()
    files = page.locator('#edit-files li')
    expect(files).to_have_count(1)

    page.get_by_role('button', name='Remove one.txt').click()
    dialog = page.locator('#remove-dialog')
    expect(dialog).to_contain_text('This is the only file')
    page.keyboard.press('Escape')
    expect(page.get_by_role('button', name='Remove one.txt')).to_be_focused()

    # An upload that fails is said on its row, and taken up again from there.
    page.route('**/__e2e__/ft-s3/**', lambda route: route.abort())
    two = tmp_path / 'two.pdf'
    two.write_bytes(b'%PDF-1.4 two')
    page.set_input_files('#file-input', str(two))
    row = files.filter(has_text='two.pdf')
    expect(row.get_by_role('alert')).to_be_visible(timeout=30_000)
    page.unroute('**/__e2e__/ft-s3/**')
    row.get_by_role('button', name=re.compile('Retry|Choose the file')).click()
    if page.get_by_role('button', name='Choose the file').count():
        page.set_input_files('#file-input', str(two))
    expect(row).to_contain_text('New')

    page.get_by_role('button', name='Remove one.txt').click()
    dialog.get_by_role('button', name='Remove').click()
    expect(files).to_have_count(1)
    expect(page.get_by_role('button', name='Remove two.pdf')).to_be_focused()

    page.get_by_role('link', name='Done').click()
    expect(page.get_by_text('two.pdf').first).to_be_visible()
    expect(page.get_by_text('one.txt')).to_have_count(0)
    card = page.locator('[data-unannounced]')
    expect(card).to_contain_text('You added 1 file.')
    card.get_by_role('button', name='Dismiss').click()
    expect(card).to_be_hidden()
    page.reload()
    expect(card).to_be_hidden()


@pytest.fixture
def album_page(page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path) -> Locator:
    """The edit page of an album of three photos; its grid."""
    paths = [_photo(tmp_path, f'{n}.jpg', c) for n, c in zip('abc', ('red', 'green', 'navy'))]
    page.goto(_send(page, receipts_server, paths, album=True))
    page.get_by_role('link', name='Edit album').click()
    grid = page.locator('#album-grid')
    _names(grid, ['a.jpg', 'b.jpg', 'c.jpg'])
    page.wait_for_load_state('networkidle')
    return grid


def _remove(page: Page, *names: str) -> None:
    for name in names:
        page.get_by_role('checkbox', name=f'Select {name}').check()
    page.locator('#album-bar').get_by_role('button', name='Remove').click()
    page.locator('#remove-dialog').get_by_role('button', name='Remove').click()


def test_done_waits_for_what_is_still_being_saved(page: Page, album_page: Locator):
    done = page.get_by_role('link', name='Done')
    state = page.locator('#edit-state')

    # Two removals: the first held back, the second not even asked for yet.
    held = []
    page.route('**/remove/', held.append)
    _remove(page, 'a.jpg', 'b.jpg')
    expect(state).to_have_text('Removing 2')
    done.click()
    page.wait_for_timeout(300)
    assert '/edit/' in page.url
    held[0].continue_()
    expect(state).to_have_text('Removing 1')
    page.wait_for_timeout(300)
    assert '/edit/' in page.url
    held[1].continue_()
    page.wait_for_url('**/t/**')
    page.wait_for_load_state('networkidle')
    expect(page.locator('main, body').first).to_contain_text('1 photo')


def test_done_saves_a_move_just_made_and_the_text(page: Page, album_page: Locator):
    page.get_by_role('button', name='Edit title & message').click()
    page.get_by_label('Title (optional)').fill('Typed')
    expect(page.locator('#edit-state')).to_have_text('Not saved yet')
    page.get_by_role('button', name='Move a.jpg. Use the arrow keys.').focus()
    page.keyboard.press('ArrowRight')
    expect(page.locator('#edit-state')).to_have_text('Saving')
    page.get_by_role('link', name='Done').click()
    page.wait_for_url('**/t/**')
    expect(page.get_by_role('heading', name='Typed')).to_be_visible()
    page.get_by_role('link', name='Edit album').click()
    _names(album_page, ['b.jpg', 'a.jpg', 'c.jpg'])


def test_done_stays_when_the_text_is_refused(page: Page, album_page: Locator):
    page.get_by_role('button', name='Edit title & message').click()
    title = page.get_by_label('Title (optional)')
    title.evaluate('(field) => field.removeAttribute("maxlength")')
    title.fill('x' * 101)
    page.get_by_role('link', name='Done').click()
    expect(page.locator('#edit-details-msg')).to_contain_text('Keep the title to 100 characters')
    assert '/edit/' in page.url
    page.get_by_role('button', name='Cancel').click()
    _saved(page)


def test_a_removal_that_fails_is_seen(page: Page, album_page: Locator):
    page.route('**/remove/', lambda route: route.abort())
    _remove(page, 'a.jpg')
    expect(page.locator('#edit-state')).to_have_text('Not saved')
    expect(page.locator('#upload-error')).to_contain_text('Could not remove the file')
    expect(page.locator('#upload-error')).to_be_in_viewport()
    expect(album_page.locator('img')).to_have_count(3)


def test_an_upload_can_be_cancelled_and_says_why_it_stopped(
    page: Page, album_page: Locator, tmp_path
):
    held = []
    page.route('**/__e2e__/ft-s3/**', held.append)
    page.set_input_files('#file-input', _photo(tmp_path, 'd.jpg', 'teal'))
    page.get_by_role('button', name='Cancel: d.jpg').click()
    expect(album_page.locator('li')).to_have_count(3)
    page.unroute('**/__e2e__/ft-s3/**')

    page.route('**/parts/', lambda route: route.fulfill(status=422, json={'error': 'No room.'}))
    page.set_input_files('#file-input', _photo(tmp_path, 'e.jpg', 'teal'))
    expect(page.locator('#album-upload-errors')).to_have_text('Could not upload e.jpg: No room.')
    page.unroute('**/parts/')
    page.get_by_role('button', name='Retry: e.jpg').click()
    _names(album_page, ['a.jpg', 'b.jpg', 'c.jpg', 'e.jpg'])
    expect(page.locator('#album-upload-errors')).to_be_empty()


def test_the_grid_by_keyboard(page: Page, album_page: Locator):
    # The cover's own button goes once it is the cover: the focus stays on its photo.
    tile = album_page.locator('li').nth(1)
    tile.hover()
    tile.get_by_role('button', name='Set b.jpg as the cover').click()
    expect(page.get_by_role('checkbox', name='Select b.jpg')).to_be_focused()

    # The bar is right before the first photo.
    first = page.get_by_role('checkbox', name='Select a.jpg')
    first.focus()
    page.keyboard.press('Space')
    page.keyboard.press('Shift+Tab')
    expect(page.locator('#album-bar').get_by_role('button', name='Remove')).to_be_focused()

    # Moving the ticked photos right after an arrow key: the last one asked for wins.
    page.get_by_role('button', name='Move b.jpg. Use the arrow keys.').focus()
    page.keyboard.press('ArrowRight')
    page.locator('#album-bar').get_by_role('button', name='To end').click()
    _names(album_page, ['c.jpg', 'b.jpg', 'a.jpg'])
    page.wait_for_timeout(800)
    page.wait_for_load_state('networkidle')
    _names(album_page, ['c.jpg', 'b.jpg', 'a.jpg'])


def test_clicking_a_photo_ticks_it_at_once(page: Page, album_page: Locator):
    selected_after_click = album_page.locator('li').first.evaluate(
        """(li) => {
            const picture = li.firstElementChild;
            picture.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
            picture.click();
            return li.classList.contains('is-selected') && li.querySelector('input').checked;
        }"""
    )
    assert selected_after_click
