"""Hiding a task until a day (issue #473), in a real browser: the dialog a row's Postpone menu opens, the
"N hidden" switch of All, the Hide control of the task page (it saves when it closes) and of the quick-add
box, and the search that still finds a hidden task.

Run on the shared e2e server (`receipts_server`); the tasks are made straight in the database and removed
after. Their dates are years ahead, so every rule here hides them whatever day the test runs on.
"""

import re

from playwright.sync_api import Page, expect

from tests_e2e.conftest import ReceiptsServer

TIRES = 94201
BEDS = 94202
SETUP = (
    'import os\n'
    'from datetime import date\n'
    'from apps.accounts.models import User\n'
    'from apps.todo.models import Task\n'
    'from apps.todo.services import get_account\n'
    "user = User.objects.get(email=os.environ['E2E_EMAIL'])\n"
    "Task.objects.filter(user=user, title__startswith='Hiding ').delete()\n"
    f"Task.objects.create(user=user, number={TIRES}, title='Hiding tires', due_date=date(2040, 6, 22))\n"
    f"Task.objects.create(user=user, number={BEDS}, title='Hiding beds')\n"
    'get_account(user)\n'
)
CLEANUP = (
    'import os\n'
    'from apps.todo.models import Task\n'
    "Task.objects.filter(user__email=os.environ['E2E_EMAIL'], title__startswith='Hiding ').delete()\n"
)


def _open_dialog(page: Page, number: int, item: str = 'Hide…'):
    row = page.locator(f'#task-{number}')
    row.get_by_role('button', name=re.compile('^Postpone ')).click()
    row.get_by_role('button', name=item).click()
    dialog = page.get_by_role('dialog', name='Hide…')
    expect(dialog).to_be_visible()
    return dialog


def test_hiding_from_a_row(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/all/')
        row = page.locator(f'#task-{TIRES}')
        switch = page.locator('#hidden-switch')
        expect(switch).to_have_text('')

        # The dialog suggests a month before the due date and answers while choosing.
        dialog = _open_dialog(page, TIRES)
        expect(dialog.get_by_label("Until some time before it's due")).to_be_checked()
        expect(dialog).to_contain_text('Comes back on Tue 05/22/2040.')
        dialog.get_by_label('Until a date').check()
        expect(dialog).to_contain_text('Choose a date.')
        expect(dialog.get_by_role('button', name='Save')).to_be_disabled()
        dialog.get_by_label('The day it shows again').fill('06/23/2040')
        dialog.get_by_label('The day it shows again').press('Tab')
        expect(dialog).to_contain_text('It is due 06/22/2040. Choose that day or an earlier one.')

        # Escape gives up and gives the focus back.
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(row.get_by_role('button', name=re.compile('^Postpone '))).to_be_focused()
        expect(row).to_be_visible()

        dialog = _open_dialog(page, TIRES)
        dialog.get_by_label("How long before it's due").fill('2')
        dialog.get_by_role('button', name='Save').click()
        expect(dialog).to_be_hidden()
        expect(row).to_have_count(0)
        expect(page.locator('#todo-msg')).to_contain_text('Hidden until 04/22/2040.')
        expect(page.locator('#todo-msg button')).to_be_focused()
        expect(switch).to_contain_text('1 hidden')

        # Shown on request, dimmed, with the day it comes back; the address keeps it.
        switch.get_by_role('link').click()
        expect(page).to_have_url(re.compile(r'\?hidden=1$'))
        expect(row).to_contain_text('Hidden until 04/22/2040')

        # Changing it in that list keeps the row there; so does showing it.
        dialog = _open_dialog(page, TIRES, "Change when it's hidden…")
        expect(dialog.get_by_label("How long before it's due")).to_have_value('2')
        dialog.get_by_label('Always shown').check()
        dialog.get_by_role('button', name='Save').click()
        expect(row).not_to_contain_text('Hidden until')
        expect(page.locator('#todo-msg')).to_contain_text('Hiding tires is back in the lists.')
        expect(switch).to_have_text('')
    finally:
        receipts_server.shell(CLEANUP)


def test_the_way_back(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/all/')
        dialog = _open_dialog(page, BEDS)
        # No due date: counted from today, and "before it's due" is not on offer.
        expect(dialog.get_by_label('For some time from today')).to_be_checked()
        expect(dialog.get_by_label("Until some time before it's due")).to_be_disabled()
        dialog.get_by_role('button', name='Save').click()
        expect(page.locator(f'#task-{BEDS}')).to_have_count(0)

        page.locator('#todo-msg').get_by_role('button', name='Show it now').click()
        expect(page.locator(f'#task-{BEDS}')).to_be_visible()
        expect(page.locator('body')).to_contain_text('Hiding beds is back in the lists.')
    finally:
        receipts_server.shell(CLEANUP)


def test_hiding_indefinitely(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/all/')
        dialog = _open_dialog(page, BEDS)
        dialog.get_by_label('Indefinitely').check()
        expect(dialog).to_contain_text('Stays hidden until you show it.')
        dialog.get_by_role('button', name='Save').click()
        expect(page.locator(f'#task-{BEDS}')).to_have_count(0)
        expect(page.locator('#todo-msg')).to_contain_text('Hidden indefinitely.')

        page.goto(f'{receipts_server.url}/todo/{BEDS}/')
        form = page.locator('#task-details-form')
        expect(page.locator('#task-hidden-note')).to_contain_text(
            'This task is hidden indefinitely:'
        )
        expect(form.get_by_role('button', name='Hidden indefinitely')).to_be_visible()

        # With a due date it comes back when it is due.
        page.goto(f'{receipts_server.url}/todo/all/')
        dialog = _open_dialog(page, TIRES)
        dialog.get_by_label('Indefinitely').check()
        expect(dialog).to_contain_text('Comes back on Fri 06/22/2040, when it is due.')
    finally:
        receipts_server.shell(CLEANUP)


def test_moving_the_date_of_a_due_task_ends_indefinitely(
    page: Page, receipts_server: ReceiptsServer
):
    receipts_server.shell(
        SETUP
        + f'Task.objects.filter(user=user, number={TIRES})'
        + '.update(due_date=date(2020, 1, 1), hidden_indefinitely=True)\n'
    )

    def is_save(response) -> bool:
        return f'/todo/{TIRES}/edit/' in response.url

    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/{TIRES}/')
        form = page.locator('#task-details-form')
        expect(form.get_by_role('button', name='Shown, as it is due')).to_be_visible()

        with page.expect_response(is_save):
            page.locator(f'#due-date-{TIRES}').fill('07/31/2040')
            page.locator(f'#due-date-{TIRES}').press('Tab')
        expect(form.get_by_role('button', name='Always shown')).to_be_visible()
        expect(page.locator('#task-hidden-note')).to_have_text('')

        # A later save does not send the old choice back.
        with page.expect_response(is_save):
            page.locator(f'#due-date-{TIRES}').fill('08/31/2040')
            page.locator(f'#due-date-{TIRES}').press('Tab')
        expect(page.locator('#task-hidden-note')).to_have_text('')
        expect(form.get_by_role('button', name='Always shown')).to_be_visible()
    finally:
        receipts_server.shell(CLEANUP)


def test_the_task_page_saves_it_when_the_popover_closes(
    page: Page, receipts_server: ReceiptsServer
):
    receipts_server.shell(SETUP)

    def is_save(response) -> bool:
        return f'/todo/{TIRES}/edit/' in response.url

    try:
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/{TIRES}/')
        form = page.locator('#task-details-form')
        note = page.locator('#task-hidden-note')

        form.get_by_role('button', name='Always shown').click()
        popover = page.get_by_role('dialog', name='Hide', exact=True)
        popover.get_by_label("Until some time before it's due").check()
        with page.expect_response(is_save):
            popover.get_by_role('button', name='Done').click()
        expect(note).to_contain_text('This task is hidden until Tue 05/22/2040')
        expect(form.get_by_role('button', name='1 month before due')).to_be_visible()

        # The day follows the due date.
        with page.expect_response(is_save):
            page.locator(f'#due-date-{TIRES}').fill('07/31/2040')
            page.locator(f'#due-date-{TIRES}').press('Tab')
        expect(note).to_contain_text('This task is hidden until Sat 06/30/2040')

        # A choice that says nothing yet is dropped when the popover closes: nothing is sent.
        sent: list[str] = []
        page.on('request', lambda r: sent.append(r.url) if '/edit/' in r.url else None)
        form.get_by_role('button', name='1 month before due').click()
        popover.get_by_label('Until a date').check()
        expect(popover).to_contain_text('Choose a date.')
        page.keyboard.press('Escape')
        page.wait_for_timeout(400)
        assert sent == []
        expect(form.get_by_role('button', name='1 month before due')).to_be_visible()

        note.get_by_role('button', name='Show it now').click()
        expect(page.locator('#task-hidden-note')).to_have_text('')
        expect(form.get_by_role('button', name='Always shown')).to_be_visible()
    finally:
        receipts_server.shell(CLEANUP)


def test_quick_add_on_a_phone_and_the_search(page: Page, receipts_server: ReceiptsServer):
    receipts_server.shell(SETUP)
    try:
        page.set_viewport_size({'width': 390, 'height': 844})
        receipts_server.login(page)
        page.goto(f'{receipts_server.url}/todo/all/')
        page.fill('#quick-title', 'Hiding seeds')
        page.locator('#quick-add-form').get_by_role('button', name='Always shown').click()
        popover = page.get_by_role('dialog', name='Hide', exact=True)
        popover.get_by_label('For some time from today').check()
        page.wait_for_timeout(300)  # the popover's own motion
        box = popover.bounding_box()
        assert box is not None and box['x'] >= 0 and box['x'] + box['width'] <= 390
        popover.get_by_role('button', name='Done').click()
        page.locator('#quick-add-form button[type="submit"]').click()

        expect(page.locator('#todo-msg')).to_contain_text('Task added. Hidden until ')
        expect(page.locator('#hidden-switch')).to_contain_text('1 hidden')
        expect(page.locator('#task-list')).not_to_contain_text('Hiding seeds')
        # The box is empty again, the Hide control too.
        expect(
            page.locator('#quick-add-form').get_by_role('button', name='Always shown')
        ).to_be_visible()

        page.goto(f'{receipts_server.url}/todo/search/?q=seeds')
        results = page.locator('#search-results')
        expect(results).to_contain_text('Hiding seeds')
        page.get_by_label('Include hidden').uncheck()
        expect(results).to_contain_text('Hidden tasks are left out unless you tick Include hidden.')
        expect(page).to_have_url(re.compile(r'include_hidden=0'))
    finally:
        receipts_server.shell(CLEANUP)
