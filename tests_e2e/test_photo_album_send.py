"""File transfer's send page, photo albums (issue #491): the suggestion, the warning about files that
aren't photos, ordering by keyboard, the cover, "Low res only", a reload keeping the choices, and
sending. Runs on the server of `receipts_server`, where file transfer's S3 is an in-memory fake and
tasks run inline, so a photo's thumbnail exists as soon as its upload completes.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Locator, Page, expect

from tests_e2e.conftest import ReceiptsServer

_SWITCH = (
    'from apps.file_transfer.models import FileTransferSettings\n'
    'row = FileTransferSettings.load()\n'
    'row.albums_enabled = {on}\n'
    'row.save()\n'
)


@pytest.fixture
def albums_on(receipts_server: ReceiptsServer) -> Iterator[None]:
    receipts_server.shell(_SWITCH.format(on=True))
    yield
    receipts_server.shell(_SWITCH.format(on=False))


def _photos(folder: Path) -> list[str]:
    paths = []
    for name, color in (('b.jpg', (200, 40, 40)), ('a.jpg', (40, 160, 60)), ('c.jpg', 'navy')):
        Image.new('RGB', (320, 240), color).save(folder / name)
        paths.append(str(folder / name))
    return paths


def _names(grid: Locator) -> list[str]:
    return [img.get_attribute('alt') or '' for img in grid.locator('img').all()]


def _expect_names(grid: Locator, names: list[str]) -> None:
    expect(grid.locator('img')).to_have_count(len(names))
    for index, name in enumerate(names):
        expect(grid.locator('li').nth(index).locator('img')).to_have_attribute('alt', name)


def test_an_album_is_suggested_arranged_and_sent(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')

    box = page.get_by_role('checkbox', name='Photo album')
    expect(box).to_be_enabled()
    page.set_input_files('#file-input', _photos(tmp_path))
    expect(page.locator('#album-suggestion-text')).to_have_text(
        'All 3 files are photos. Send them as a photo album?'
    )
    expect(page.locator('#album-section')).to_be_hidden()
    page.get_by_role('button', name='Make it an album').click()

    expect(box).to_be_checked()
    expect(box).to_be_focused()
    expect(page.locator('#album-suggestion')).to_be_hidden()
    grid = page.locator('#album-grid')
    # Undated photos, so "Date taken" is by name.
    _expect_names(grid, ['a.jpg', 'b.jpg', 'c.jpg'])
    for img in grid.locator('img').all():
        expect(img).to_have_js_property('complete', True)
        expect(img).not_to_have_js_property('naturalWidth', 0)
    expect(page.locator('#send-label')).to_have_text('Send album')

    # A file that isn't a photo is warned about, and can be removed.
    notes = tmp_path / 'notes.txt'
    notes.write_text('not a photo')
    page.set_input_files('#file-input', str(notes))
    warning = page.locator('#album-others')
    expect(warning).to_contain_text("1 file is not a photo and won't be shown in the album.")
    expect(warning).to_contain_text('only included when someone downloads all the originals')
    expect(warning).to_contain_text('notes.txt')
    page.get_by_role('radio', name='Low res only').check()
    expect(warning).to_contain_text("With low res only, it won't be sent to recipients.")
    page.get_by_role('button', name='Remove these files').click()
    expect(warning).to_be_hidden()
    expect(page.locator('#file-list li')).to_have_count(3)
    expect(box).to_be_focused()

    # Moving a photo with the arrow keys makes the order Manual, and keeps the focus.
    handle = page.get_by_role('button', name='Move a.jpg. Use the arrow keys.')
    handle.focus()
    page.keyboard.press('ArrowRight')
    manual = page.get_by_role('button', name='Manual')
    expect(manual).to_have_attribute('aria-pressed', 'true')
    _expect_names(grid, ['b.jpg', 'a.jpg', 'c.jpg'])
    expect(handle).to_be_focused()
    expect(page.locator('#album-status')).to_contain_text('The order is now manual.')

    star = page.get_by_role('button', name='Use c.jpg as the cover')
    star.click()
    expect(star).to_have_attribute('aria-pressed', 'true')
    max_downloads = page.get_by_label('Max downloads')
    expect(max_downloads).to_be_disabled()

    # A reload keeps the choices (the draft is in the address since its first file).
    page.wait_for_load_state('networkidle')
    page.reload()
    expect(box).to_be_checked()
    _expect_names(grid, ['b.jpg', 'a.jpg', 'c.jpg'])
    expect(manual).to_have_attribute('aria-pressed', 'true')
    expect(star).to_have_attribute('aria-pressed', 'true')
    expect(page.get_by_role('radio', name='Low res only')).to_be_checked()
    expect(max_downloads).to_be_disabled()

    # Sending right after a move waits for it to be saved.
    page.get_by_role('button', name='Move c.jpg. Use the arrow keys.').focus()
    page.keyboard.press('ArrowLeft')
    page.get_by_role('button', name='Send album').click()
    page.wait_for_url('**/transfer/sent/**')
    summary = page.locator('[data-album-summary]')
    expect(summary).to_contain_text('3 photos')
    expect(summary).to_contain_text('Recipients can download low res only')

    output = receipts_server.shell(
        'from apps.file_transfer.models import Transfer\n'
        'from apps.file_transfer.services import album_choices\n'
        "t = Transfer.objects.filter(is_album=True).latest('created_at')\n"
        'photos = album_choices.ordered_photos(t)\n'
        'print(t.status, t.album_quality, t.album_sort, t.cover_file.name,'
        ' t.max_downloads, *[p.file.name for p in photos], t.derived_bytes > 0)\n'
    )
    assert 'active low manual c.jpg None b.jpg c.jpg a.jpg True' in output
    assert errors == []


def test_a_dismissed_suggestion_stays_away_and_a_failed_save_stops_the_send(
    page: Page, receipts_server: ReceiptsServer, albums_on, tmp_path
):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/transfer/send/')
    box = page.get_by_role('checkbox', name='Photo album')
    expect(box).to_be_enabled()
    page.set_input_files('#file-input', _photos(tmp_path))
    page.get_by_role('button', name='No, thanks').click()
    expect(page.locator('#album-suggestion')).to_be_hidden()
    expect(box).to_be_focused()
    page.reload()
    expect(page.locator('#file-list li')).to_have_count(3)
    expect(box).to_be_enabled()
    expect(page.locator('#album-suggestion')).to_be_hidden()

    box.check()
    expect(page.locator('#album-grid img')).to_have_count(3)
    page.wait_for_load_state('networkidle')

    # Send while a choice is being saved; the save then fails.
    held = []
    page.route('**/album/quality/', held.append)
    page.get_by_role('radio', name='Low res only').check()
    page.get_by_role('button', name='Send album').click()
    page.wait_for_timeout(300)
    assert '/sent/' not in page.url
    held[0].abort()
    expect(page.locator('#album-error')).to_contain_text("wasn't saved, so nothing was sent")
    expect(page.get_by_role('radio', name='Low and high res')).to_be_checked()
    assert '/sent/' not in page.url
