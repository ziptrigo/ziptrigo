"""The website (`apps/web`, issue #450) in a real browser: the stylesheet, the mobile menu, the
screenshot lightbox, FAQ links, reduced motion and the signed-in header.

Needs the website's stylesheet (`inv web css`): it is built here when it is missing.
"""

import pytest
from playwright.sync_api import Page, expect

from apps.web import build_css
from tests_e2e.conftest import ReceiptsServer


@pytest.fixture(scope='module', autouse=True)
def _stylesheet():
    if not build_css.OUTPUT.exists():
        build_css.build()


def test_the_stylesheet_and_the_font_are_applied(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/faq')

    styles = page.evaluate(
        """() => ({
            background: getComputedStyle(document.body).backgroundColor,
            font: getComputedStyle(document.body).fontFamily,
            header: getComputedStyle(document.querySelector('header')).position,
        })"""
    )
    assert styles['background'] == 'rgb(143, 168, 158)'
    assert 'Figtree' in styles['font']
    assert styles['header'] == 'sticky'
    assert page.evaluate("() => document.fonts.check('16px Figtree')")


def test_a_visitors_home_page_is_the_website(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/')

    expect(page.get_by_role('heading', level=1)).to_contain_text('Everyday online tools')
    expect(page.get_by_role('link', name='Create a free account').first).to_be_visible()
    for slug in ('file-transfer', 'w9-tracker'):
        assert page.locator(f'a[href="/apps/{slug}"]').count() >= 1


def test_the_mobile_menu_opens_and_closes(page: Page, receipts_server: ReceiptsServer):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(f'{receipts_server.url}/faq')

    menu = page.locator('#mobile-nav')
    button = page.locator('button[aria-controls="mobile-nav"]')
    expect(menu).to_be_hidden()
    expect(button).to_have_attribute('aria-expanded', 'false')

    button.click()
    expect(menu).to_be_visible()
    expect(button).to_have_attribute('aria-expanded', 'true')
    expect(menu.get_by_role('link', name='Why ZipTrigo')).to_be_visible()

    button.click()
    expect(menu).to_be_hidden()


def test_a_screenshot_opens_in_a_lightbox(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/apps/notes')

    link = page.locator('a[href$="/notes/editor.webp"]')
    dialog = page.locator('dialog').first
    expect(dialog).to_be_hidden()

    link.click()
    expect(dialog).to_be_visible()
    expect(dialog.locator('img')).to_be_visible()
    # The page behind does not scroll while it is open.
    assert page.evaluate('() => getComputedStyle(document.documentElement).overflow') == 'hidden'

    page.keyboard.press('Escape')
    expect(dialog).to_be_hidden()
    expect(link).to_be_focused()

    link.click()
    expect(dialog).to_be_visible()
    dialog.get_by_role('button', name='Close').click()
    expect(dialog).to_be_hidden()

    link.click()
    page.mouse.click(5, 5)  # the backdrop
    expect(dialog).to_be_hidden()


def test_a_modified_click_on_a_screenshot_opens_the_file(
    page: Page, receipts_server: ReceiptsServer
):
    page.goto(f'{receipts_server.url}/apps/notes')

    with page.context.expect_page() as opened:
        page.locator('a[href$="/notes/editor.webp"]').click(modifiers=['ControlOrMeta'])

    assert opened.value.url.endswith('/static/web/screenshots/notes/editor.webp')
    expect(page.locator('dialog').first).to_be_hidden()


def test_a_faq_link_opens_its_answer(page: Page, receipts_server: ReceiptsServer):
    page.goto(f'{receipts_server.url}/faq#phone-app')
    expect(page.locator('details#phone-app')).to_have_attribute('open', '')
    expect(page.locator('details#free')).not_to_have_attribute('open', '')

    page.evaluate("() => { location.hash = '#free' }")
    expect(page.locator('details#free')).to_have_attribute('open', '')

    page.get_by_text('Can I delete my data?').click()
    expect(page.locator('details#delete-data')).to_have_attribute('open', '')


def test_reduced_motion_stops_the_background_and_the_animation(
    page: Page, receipts_server: ReceiptsServer
):
    page.goto(f'{receipts_server.url}/apps/world-time')
    animated = page.evaluate(
        "() => getComputedStyle(document.querySelector('.aurora-blob-forest')).animationName"
    )
    assert animated != 'none'
    assert (
        page.locator('picture img').first.evaluate('i => i.currentSrc').endswith('grid-select.webp')
    )

    page.emulate_media(reduced_motion='reduce')
    page.reload()

    still = page.evaluate(
        "() => getComputedStyle(document.querySelector('.aurora-blob-forest')).animationName"
    )
    assert still == 'none'
    assert page.locator('picture img').first.evaluate('i => i.currentSrc').endswith('/grid.webp')


def test_a_signed_in_visitor_is_offered_their_apps(page: Page, receipts_server: ReceiptsServer):
    receipts_server.login(page)
    page.goto(f'{receipts_server.url}/apps/todo')

    header = page.locator('header')
    expect(header.get_by_role('link', name='Open your apps')).to_be_visible()
    expect(header.get_by_role('link', name='Sign in')).to_have_count(0)
    expect(page.get_by_role('link', name='Open To-do')).to_be_visible()

    header.get_by_role('link', name='Open your apps').click()
    expect(page.get_by_role('heading', name='Welcome to ZipTrigo')).to_be_visible()
