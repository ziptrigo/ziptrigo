"""Downloading from the photo album page (issue #491) in a real browser: one photo, a range selected
with Shift, everything, a low-res-only album, and "Save to Photos" on a phone. Runs on the server of
`receipts_server`, where tasks run inline, so a zip is ready as soon as it is asked for.
"""

import io
import zipfile
from pathlib import Path

from playwright.sync_api import Browser, Download, Page, Route, expect

from tests_e2e.conftest import ReceiptsServer
from tests_e2e.test_photo_album_view import _send_album, _viewer, albums_on, visitor

__all__ = ['albums_on', 'visitor']


def _names(download: Download) -> list[str]:
    data = Path(download.path()).read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        return sorted(zf.namelist())


def _low_only(server: ReceiptsServer, link: str) -> None:
    slug = link.rstrip('/').split('/')[-1]
    server.shell(
        'from apps.file_transfer.models import Transfer\n'
        f"Transfer.objects.filter(slug='{slug}').update(album_quality='low')\n"
    )


def _counted(server: ReceiptsServer, link: str) -> str:
    slug = link.rstrip('/').split('/')[-1]
    return server.shell(
        'from apps.file_transfer.models import DownloadEvent\n'
        f"events = DownloadEvent.objects.filter(transfer__slug='{slug}')\n"
        "print('counted', sorted(e.photo_count or 0 for e in events))\n"
    )


def test_selecting_and_downloading(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    visitor.goto(link)
    grid, bar = visitor.locator('#album-grid'), visitor.locator('#album-bar')
    expect(grid.locator('img')).to_have_count(3)
    expect(bar).to_be_hidden()

    # Shift takes the ones in between; then a click on a photo selects instead of opening.
    grid.get_by_role('checkbox', name='Select c.jpg').check()
    grid.get_by_role('checkbox', name='Select b.jpg').click(modifiers=['Shift'])
    expect(bar).to_contain_text('3 selected')
    grid.get_by_role('button', name='Select a.jpg').click()
    expect(bar).to_contain_text('2 selected')
    expect(_viewer(visitor)).to_be_hidden()

    # The sizes sit after a visible "Download:", which also names them for a screen reader.
    sizes = bar.get_by_role('group', name='Download')
    expect(sizes.get_by_text('Download:', exact=True)).to_be_visible()
    expect(sizes.get_by_role('button')).to_have_count(2)
    sizes.get_by_role('button', name='High res').click()
    expect(bar).to_contain_text('Your zip is ready: 2 photos')
    with visitor.expect_download() as taken:
        bar.get_by_role('link', name='Download').click()
    assert taken.value.suggested_filename == 'algarve-high-res.zip'
    assert _names(taken.value) == ['b.jpg', 'c.jpg']
    expect(bar).to_be_hidden()
    assert 'counted [2]' in _counted(receipts_server, link)

    # One photo needs no zip, and low res isn't counted.
    grid.get_by_role('checkbox', name='Select a.jpg').check()
    with visitor.expect_download() as taken:
        bar.get_by_role('button', name='Low res').click()
    assert taken.value.suggested_filename == 'a.webp'
    expect(bar).to_be_hidden()

    visitor.get_by_role('button', name='Select all').click()
    expect(bar).to_contain_text('3 selected')
    visitor.get_by_role('button', name='Clear selection').click()
    expect(bar).to_be_hidden()

    # Everything, by both sizes; the text file is only in the originals.
    menu = visitor.get_by_role('button', name='Download all')
    menu.click()
    expect(visitor.locator('#album-download-menu')).to_contain_text('Includes 1 other file.')
    visitor.locator('#album-download-menu').get_by_role('button', name='Low res').click()
    expect(bar).to_contain_text('Your zip is ready: 3 photos')
    with visitor.expect_download() as taken:
        bar.get_by_role('link', name='Download').click()
    assert _names(taken.value) == ['a.webp', 'b.webp', 'c.webp']
    menu.click()
    visitor.locator('#album-download-menu').get_by_role('button', name='High res').click()
    expect(bar).to_contain_text('Your zip is ready: everything')
    with visitor.expect_download() as taken:
        bar.get_by_role('link', name='Download').click()
    assert _names(taken.value) == ['Other files/notes.txt', 'a.jpg', 'b.jpg', 'c.jpg']

    # From the viewer; Escape closes its menu first.
    grid.get_by_role('button', name='Open c.jpg').click()
    viewer = _viewer(visitor)
    viewer.get_by_role('button', name='Download this photo').click()
    expect(visitor.locator('#photo-menu')).to_be_visible()
    expect(viewer.get_by_role('button', name='Save to Photos')).to_have_count(0)  # A computer.
    visitor.keyboard.press('Escape')
    expect(visitor.locator('#photo-menu')).to_be_hidden()
    expect(viewer).to_be_visible()
    viewer.get_by_role('button', name='Download this photo').click()
    with visitor.expect_download() as taken:
        visitor.locator('#photo-menu').get_by_role('button', name='High res').click()
    assert taken.value.suggested_filename == 'c.jpg'
    assert 'counted [0, 0, 2]' in _counted(receipts_server, link)


def test_low_res_only_and_a_zip_that_fails(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    _low_only(receipts_server, link)
    visitor.goto(link)
    bar = visitor.locator('#album-bar')
    expect(visitor.locator('body')).to_contain_text('in low res only')
    visitor.get_by_role('button', name='Select all').click()
    expect(bar.get_by_role('button', name='High res')).to_have_count(0)
    visitor.route('**/album/zip/', lambda route: route.abort())
    bar.get_by_role('button', name='Download low res').click()
    expect(bar).to_contain_text('No connection. Check your network and try again.')
    visitor.unroute('**/album/zip/')
    bar.get_by_role('button', name='Try again').click()
    expect(bar).to_contain_text('Your zip is ready: 3 photos')
    bar.get_by_role('button', name='Close').click()
    expect(bar).to_contain_text('3 selected')


def test_the_zip_asked_for_last_and_the_focus(
    page: Page, receipts_server: ReceiptsServer, albums_on, visitor: Page, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    visitor.goto(link)
    bar, menu = visitor.locator('#album-bar'), visitor.locator('#album-download-menu')
    everything = visitor.get_by_role('button', name='Download all')
    # Escape closes the menu and stays on its button.
    everything.click()
    expect(menu).to_be_visible()
    visitor.keyboard.press('Tab')
    visitor.keyboard.press('Escape')
    expect(menu).to_be_hidden()
    expect(everything).to_be_focused()

    # Low res is asked for, then high res; the low-res answer comes last and changes nothing.
    held = []

    def hold_low(route: Route) -> None:
        if '"low"' in (route.request.post_data or ''):
            held.append(route)
        else:
            route.continue_()

    visitor.route('**/album/zip/', hold_low)
    everything.click()
    menu.get_by_role('button', name='Low res').click()
    expect(bar).to_contain_text('Preparing your zip')
    everything.click()
    menu.get_by_role('button', name='High res').click()
    expect(bar).to_contain_text('Your zip is ready: everything')
    held[0].continue_()
    visitor.wait_for_timeout(500)
    expect(bar).to_contain_text('Your zip is ready: everything')

    # The keyboard is in the bar, one stop from the download, and goes back to the photos.
    visitor.keyboard.press('Tab')
    expect(bar.get_by_role('link', name='Download')).to_be_focused()
    bar.get_by_role('button', name='Close').click()
    expect(visitor.get_by_role('button', name='Select all')).to_be_focused()
    visitor.get_by_role('checkbox', name='Select a.jpg').check()
    bar.get_by_role('button', name='Clear').click()
    expect(visitor.get_by_role('button', name='Open a.jpg')).to_be_focused()


def test_save_to_photos(
    page: Page, receipts_server: ReceiptsServer, albums_on, browser: Browser, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    context = browser.new_context(
        viewport={'width': 390, 'height': 780}, has_touch=True, is_mobile=True
    )
    phone = context.new_page()
    # A share sheet that refuses the first time, as when loading took too long since the tap.
    phone.add_init_script(
        'window.shared = []; let asked = 0;'
        'navigator.canShare = () => true;'
        'navigator.share = async ({files}) => { asked += 1;'
        " if (asked === 1) throw new DOMException('late', 'NotAllowedError');"
        ' const head = new Uint8Array(await files[0].slice(0, 2).arrayBuffer());'
        ' window.shared.push([files[0].name, files[0].type, head[0] === 255 && head[1] === 216]); };'
    )
    phone.goto(link)
    phone.get_by_role('button', name='Open c.jpg').tap()
    viewer = _viewer(phone)
    viewer.get_by_role('button', name='Download this photo').tap()
    phone.get_by_role('button', name='Save to Photos, low res').tap()
    viewer.get_by_role('button', name='Ready: save to Photos').tap()
    phone.wait_for_function('window.shared.length === 1')
    expect(viewer.get_by_role('button', name='Ready: save to Photos')).to_be_hidden()
    viewer.get_by_role('button', name='Download this photo').tap()
    phone.get_by_role('button', name='Save to Photos, high res').tap()
    phone.wait_for_function('window.shared.length === 2')
    # The low-res copy is a WebP; a photo library is given a JPEG.
    assert phone.evaluate('window.shared') == [['c.jpg', 'image/jpeg', True]] * 2
    assert 'counted [0]' in _counted(receipts_server, link)
    context.close()


def test_an_original_is_fetched_once_and_only_if_the_phone_takes_it(
    page: Page, receipts_server: ReceiptsServer, albums_on, browser: Browser, tmp_path
):
    link = _send_album(page, receipts_server, tmp_path)
    context = browser.new_context(
        viewport={'width': 390, 'height': 780}, has_touch=True, is_mobile=True
    )
    phone = context.new_page()
    # A phone that takes no original called c.jpg, and never opens the share sheet.
    phone.add_init_script(
        "navigator.canShare = ({files}) => files[0].name !== 'c.jpg';"
        "navigator.share = async () => { throw new DOMException('never', 'NotAllowedError'); };"
    )
    phone.goto(link)
    phone.get_by_role('button', name='Open c.jpg').tap()
    viewer = _viewer(phone)
    download = viewer.get_by_role('button', name='Download this photo')
    # The menu stops the slideshow, which would take the photo away.
    viewer.get_by_role('button', name='Play slideshow').tap()
    download.tap()
    expect(viewer.get_by_role('button', name='Play slideshow')).to_be_visible()
    high = phone.get_by_role('button', name='Save to Photos, high res')
    expect(phone.get_by_role('button', name='Save to Photos, low res')).to_be_visible()
    expect(high).to_be_hidden()

    phone.keyboard.press('ArrowRight')
    held = []
    phone.route('**/files/**', held.append)
    download.tap()
    high.tap()
    expect(viewer.get_by_text('Preparing the photo...')).to_be_visible()
    download.tap()
    high.tap()
    phone.wait_for_timeout(300)
    assert len(held) == 1
    # Someone who moves on and comes back finds it kept.
    phone.keyboard.press('ArrowRight')
    held[0].continue_()
    phone.wait_for_timeout(1000)
    phone.keyboard.press('ArrowLeft')
    download.tap()
    high.tap()
    expect(viewer.get_by_text("couldn't be saved to Photos")).to_be_visible()
    expect(viewer.get_by_role('button', name='Ready: save to Photos')).to_be_hidden()
    assert len(held) == 1
    assert 'counted [0]' in _counted(receipts_server, link)
    context.close()
