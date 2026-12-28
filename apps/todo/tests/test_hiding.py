"""Hiding a task from the lists until a day (issue #473): the rules, what follows the due date and
the next occurrence, the lists, search and saved filters, the dialog's endpoint and the pages."""

import itertools
from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.core import datetime_format

from ..models import SavedFilter, Task, TaskEvent
from ..services import (
    FilterParams,
    blockers,
    close_task,
    create_task,
    describe_params,
    filter_tasks,
    hidden_tasks,
    hiding,
    listed_tasks,
    open_tasks,
    parse_filter_params,
    postpone_task,
    projects,
    reminders,
    reorder,
    reschedule_overdue,
    save_filter,
    search_tasks,
    today_count,
    today_set,
    trash_task,
    uncomplete_task,
    upcoming_set,
    update_task,
)
from ..services.dates import hidden
from ..services.event_text import describe
from ..services.hiding import HideRule
from ..services.saved_filters import filter_counts, stored_params
from .api_support import bearer
from .factories import make_task, make_user, utc

HTMX = {'HTTP_HX_REQUEST': 'true'}
#: Today is Wednesday 2026-10-28 (the `wednesday` fixture, on for every test here).
TODAY = date(2026, 10, 28)
FAR = date(2027, 4, 28)
MONTH_BEFORE = HideRule(amount=1, unit='month')

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('wednesday')]


def reload(task: Task) -> Task:
    return Task.objects.select_related('parent', 'user', 'project').get(pk=task.pk)


def message(exc: pytest.ExceptionInfo) -> str:
    return exc.value.message_dict['hide'][0]


def text(response) -> str:
    return ' '.join(response.content.decode().split())


@pytest.fixture
def tires(funded_user) -> Task:
    """Due in six months, hidden until a month before."""
    return create_task(funded_user, title='Replace car tires', due_date=FAR, hide=MONTH_BEFORE)


# -- The day -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ('due', 'amount', 'unit', 'day'),
    [
        (date(2027, 4, 28), 1, 'month', date(2027, 3, 28)),
        (date(2027, 3, 31), 1, 'month', date(2027, 2, 28)),  # clamped
        (date(2028, 3, 31), 1, 'month', date(2028, 2, 29)),
        (date(2027, 1, 15), 13, 'month', date(2025, 12, 15)),
        (date(2027, 1, 5), 2, 'week', date(2026, 12, 22)),
        (date(2027, 1, 1), 1, 'day', date(2026, 12, 31)),
        (date(1, 1, 5), 1, 'month', date.min),  # before the calendar starts
        (date(1, 1, 5), 2, 'week', date.min),
    ],
)
def test_some_time_before_the_due_date(due, amount, unit, day):
    assert hiding.before(due, amount, unit) == day


def test_the_query_and_the_property_agree(user):
    """`dates.hidden` and `Task.is_hidden` are one rule said twice: every combination of days, with
    and without a parent, must read the same."""
    days = [None, TODAY - timedelta(days=1), TODAY, TODAY + timedelta(days=5)]
    late = TODAY + timedelta(days=9)
    #: A day, or hidden with no day.
    rules = [{'hidden_until': day} for day in [*days, late]] + [{'hidden_indefinitely': True}]
    for due, rule in itertools.product([*days, late], rules):
        for closed in (None, timezone.now()):
            parent = make_task(user, due_date=due, completed_at=closed, **rule)
            for sub_due, sub_rule in itertools.product(days, [*rules[:4], rules[-1]]):
                make_task(user, parent=parent, due_date=sub_due, **sub_rule)

    everything = Task.objects.select_related('parent')
    by_query = set(everything.filter(hidden(TODAY)).values_list('pk', flat=True))
    by_property = {task.pk for task in everything if task.is_hidden(TODAY)}

    assert by_query == by_property and by_query
    # ... and its negation is exactly the rest, whatever is null.
    shown = set(everything.filter(~hidden(TODAY)).values_list('pk', flat=True))
    assert shown == {task.pk for task in everything} - by_query


def test_the_day_it_comes_back_is_never_after_the_due_date(user):
    task = make_task(user, due_date=TODAY + timedelta(days=3), hidden_until=FAR)

    assert task.hidden_day(TODAY) == TODAY + timedelta(days=3)
    assert task.hidden_day(TODAY + timedelta(days=3)) is None


class TestIndefinitely:
    """Hidden with no day to come back: until the person shows it, or until it is due."""

    @pytest.fixture
    def cello(self, funded_user) -> Task:
        return create_task(funded_user, title='Cello', hide=HideRule(indefinitely=True))

    def test_without_a_due_date_it_stays_hidden(self, cello, funded_user):
        cello = reload(cello)

        assert cello.hide_mode == 'indefinitely' and cello.hidden_until is None
        assert cello.is_hidden(date(2099, 1, 1)) and cello.hidden_day(TODAY) is None
        assert cello not in listed_tasks(funded_user)
        assert cello in hidden_tasks(funded_user)

    def test_the_due_date_still_wins(self, funded_user):
        task = create_task(funded_user, title='A', due_date=FAR, hide=HideRule(indefinitely=True))

        assert task.hidden_day(TODAY) == FAR
        assert not task.is_hidden(FAR)

    def test_a_task_due_today_is_refused(self, funded_user):
        with pytest.raises(ValidationError) as exc:
            create_task(funded_user, title='No', due_date=TODAY, hide=HideRule(indefinitely=True))

        assert message(exc) == hiding.DUE_MESSAGE

    def test_showing_it_and_replacing_the_rule(self, cello):
        update_task(cello, changes={'hide': HideRule(until=date(2027, 1, 12))})
        assert (reload(cello).hide_mode, reload(cello).hidden_indefinitely) == ('date', False)

        update_task(cello, changes={'hide': HideRule(indefinitely=True)})
        assert (reload(cello).hidden_until, reload(cello).hidden_indefinitely) == (None, True)

        update_task(cello, changes={'hide': None})
        assert reload(cello).hide_mode == '' and not reload(cello).is_hidden(TODAY)

    def test_the_log_says_so(self, cello):
        assert describe(TaskEvent.objects.get(task=cello)).endswith('Hidden indefinitely')

    def test_subtasks_are_hidden_with_it(self, cello, funded_user):
        step = create_task(funded_user, title='Step', parent=cello)

        assert reload(step).is_hidden(TODAY) and step not in listed_tasks(funded_user)

    def test_the_next_occurrence_starts_shown(self, funded_user):
        task = create_task(
            funded_user,
            title='Water',
            due_date=FAR,
            rrule='FREQ=MONTHLY',
            hide=HideRule(indefinitely=True),
        )
        close_task(task)

        following = Task.objects.get(recurrence=task.recurrence, completed_at__isnull=True)
        assert following.hide_mode == ''

    def test_the_row_and_the_page_say_so(self, web, cello):
        row = text(web.get(reverse('todo:all'), {'hidden': '1'}))
        assert 'Hidden indefinitely' in row and "Change when it's hidden" in row

        page = text(web.get(reverse('todo:task', args=[cello.number])))
        assert 'This task is hidden indefinitely:' in page

    def test_the_dialog_sets_it(self, web, funded_user):
        task = make_task(funded_user, title='Sail')

        response = web.post(
            reverse('todo:hide', args=[task.number]),
            {'hide_mode': 'indefinitely', 'view': 'all', 'ctx': 'row'},
            **HTMX,
        )

        assert 'Hidden indefinitely.' in text(response)
        assert reload(task).hidden_indefinitely

    def test_the_last_day_of_the_calendar_means_no_day(self, funded_user):
        assert hiding.read_rule('date', until=date.max) == HideRule(indefinitely=True)
        for sent in (True, None):
            rule = hiding.read_fields(amount=None, unit=None, until=date.max, indefinitely=sent)
            assert rule == HideRule(indefinitely=True)

    def test_reopening_shows_it(self, cello, funded_user):
        close_task(cello)
        uncomplete_task(reload(cello))

        assert reload(cello).hide_mode == '' and reload(cello) in listed_tasks(funded_user)
        entry = TaskEvent.objects.filter(task=cello, kind='hide').get()
        assert entry.automatic and describe(entry) == 'Shown in the lists again'


class TestADueTaskMovedOn:
    """An indefinitely hidden task whose date has come is in the lists: moving that date must not
    take it out again unasked."""

    @pytest.fixture
    def due(self, funded_user) -> Task:
        return make_task(funded_user, title='Invoice', due_date=TODAY, hidden_indefinitely=True)

    def shown_and_logged(self, task, user) -> None:
        task = reload(task)
        assert task.hide_mode == '' and task in listed_tasks(user)
        entry = TaskEvent.objects.get(task=task, kind='hide')
        assert entry.automatic and describe(entry) == 'Shown in the lists again'

    def test_postponed(self, due, funded_user):
        postpone_task(due, preset='tomorrow')

        self.shown_and_logged(due, funded_user)

    @pytest.mark.parametrize('to', [FAR, None])
    def test_its_date_changed_or_cleared(self, due, funded_user, to):
        update_task(due, changes={'due_date': to})

        self.shown_and_logged(due, funded_user)

    def test_also_when_the_same_rule_is_sent_with_the_date(self, due, funded_user):
        update_task(due, changes={'due_date': FAR, 'hide': HideRule(indefinitely=True)})

        self.shown_and_logged(due, funded_user)

    def test_rescheduling_to_today_keeps_it_until_it_moves_on(self, funded_user):
        task = make_task(funded_user, due_date=TODAY - timedelta(days=3), hidden_indefinitely=True)
        reschedule_overdue(funded_user)
        assert reload(task).hidden_indefinitely and not reload(task).is_hidden(TODAY)

        postpone_task(reload(task), preset='tomorrow')
        assert not reload(task).hidden_indefinitely

    def test_one_not_due_yet_stays_hidden(self, funded_user):
        task = make_task(funded_user, due_date=FAR, hidden_indefinitely=True)

        postpone_task(task, preset='tomorrow')
        assert reload(task).is_hidden(TODAY)
        update_task(reload(task), changes={'due_date': None})
        assert reload(task).is_hidden(TODAY) and reload(task).hidden_day(TODAY) is None

    def test_from_its_row(self, web, due):
        response = web.post(
            reverse('todo:postpone', args=[due.number]),
            {'preset': 'tomorrow', 'view': 'all', 'ctx': 'row'},
            **HTMX,
        )

        assert f'id="task-{due.number}"' in text(response)


# -- Setting it ----------------------------------------------------------------------------------


class TestCreate:
    def test_before_it_is_due(self, tires):
        tires = reload(tires)

        assert tires.hidden_until == date(2027, 3, 28)
        assert (tires.hide_before_amount, tires.hide_before_unit) == (1, 'month')
        assert tires.hide_mode == 'before' and tires.hidden_day(TODAY) == date(2027, 3, 28)

    def test_until_a_date_without_a_due_date(self, funded_user):
        task = create_task(funded_user, title='Beds', hide=HideRule(until=date(2027, 1, 12)))

        assert task.hidden_until == date(2027, 1, 12) and task.hide_mode == 'date'

    def test_the_log_says_so(self, tires, funded_user):
        entry = TaskEvent.objects.get(task=tires)
        with datetime_format.override(datetime_format.DisplayFormats('mdy', '12h')):
            assert describe(entry).endswith("Hidden until 1 month before it's due (03/28/2027)")

    @pytest.mark.parametrize(
        ('due', 'rule', 'said'),
        [
            (TODAY, MONTH_BEFORE, hiding.DUE_MESSAGE),
            (TODAY - timedelta(days=1), HideRule(until=FAR), hiding.DUE_MESSAGE),
            (None, MONTH_BEFORE, hiding.NO_DUE_MESSAGE),
            (None, HideRule(until=TODAY), hiding.PAST_MESSAGE),
            (FAR, HideRule(until=FAR + timedelta(days=1)), 'It is due'),
        ],
    )
    def test_refusals_write_nothing(self, funded_user, due, rule, said):
        with pytest.raises(ValidationError) as exc:
            create_task(funded_user, title='No', due_date=due, hide=rule)

        assert message(exc).startswith(said)
        assert not Task.objects.exists()

    def test_the_due_date_itself_is_fine(self, funded_user):
        assert create_task(funded_user, title='A', due_date=FAR, hide=HideRule(until=FAR))

    def test_a_day_that_has_passed_already_keeps_the_task_in_the_lists(self, funded_user):
        task = create_task(
            funded_user, title='Soon', due_date=TODAY + timedelta(days=5), hide=MONTH_BEFORE
        )

        assert task.hidden_day(TODAY) is None and task.hide_mode == 'before'
        assert task in listed_tasks(funded_user)

    @pytest.mark.parametrize(
        ('kwargs', 'said'),
        [
            ({'mode': 'before', 'amount': 0, 'unit': 'day'}, hiding.AMOUNT_MESSAGE),
            ({'mode': 'before', 'amount': 366, 'unit': 'day'}, hiding.AMOUNT_MESSAGE),
            ({'mode': 'before', 'amount': None, 'unit': 'day'}, hiding.AMOUNT_MESSAGE),
            ({'mode': 'before', 'amount': 1, 'unit': 'year'}, hiding.UNIT_MESSAGE),
            ({'mode': 'date'}, hiding.DATE_MESSAGE),
            ({'mode': 'never'}, hiding.MODE_MESSAGE),
        ],
    )
    def test_what_a_form_may_say(self, kwargs, said):
        mode = kwargs.pop('mode')
        with pytest.raises(ValidationError) as exc:
            hiding.read_rule(mode, **kwargs)
        assert message(exc) == said


class TestUpdate:
    def test_a_rule_replaces_another_and_none_shows_it(self, tires):
        update_task(tires, changes={'hide': HideRule(until=date(2027, 1, 12))})
        assert (reload(tires).hidden_until, reload(tires).hide_before_amount) == (
            date(2027, 1, 12),
            None,
        )

        update_task(tires, changes={'hide': None})
        tires = reload(tires)
        assert (tires.hidden_until, tires.hide_before_amount, tires.hide_before_unit) == (
            None,
            None,
            '',
        )

    def test_each_change_is_logged_once_and_no_change_is_not(self, tires):
        TaskEvent.objects.all().delete()
        update_task(tires, changes={'hide': MONTH_BEFORE})
        assert not TaskEvent.objects.exists()

        update_task(tires, changes={'hide': HideRule(until=date(2027, 1, 12))})
        update_task(tires, changes={'hide': None})

        entries = [describe(entry) for entry in TaskEvent.objects.order_by('created_at')]
        assert entries == ['Hidden until Jan 12, 2027', 'Shown in the lists again']
        assert not TaskEvent.objects.filter(automatic=True).exists()

    def test_a_relative_rule_follows_the_due_date(self, tires):
        TaskEvent.objects.all().delete()

        update_task(tires, changes={'due_date': date(2027, 3, 31)})

        assert reload(tires).hidden_until == date(2027, 2, 28)
        assert [entry.kind for entry in TaskEvent.objects.all()] == ['due']  # that says it

    def test_and_goes_with_it(self, tires):
        TaskEvent.objects.all().delete()

        update_task(tires, changes={'due_date': None, 'hide': MONTH_BEFORE})  # what the page posts

        assert reload(tires).hide_mode == '' and reload(tires).hidden_until is None
        gone = TaskEvent.objects.get(kind='hide')
        assert describe(gone) == 'Shown in the lists again' and gone.automatic

    def test_removing_both_at_once_is_the_persons_own_change(self, tires):
        TaskEvent.objects.all().delete()

        update_task(tires, changes={'due_date': None, 'hide': None})

        assert not TaskEvent.objects.get(kind='hide').automatic

    def test_a_chosen_day_stays_and_the_due_date_wins(self, funded_user):
        task = create_task(funded_user, title='A', due_date=FAR, hide=HideRule(until=FAR))

        # The page posts the unchanged rule with the new date: it is not judged again.
        update_task(task, changes={'due_date': TODAY, 'hide': HideRule(until=FAR)})

        task = reload(task)
        assert task.hidden_until == FAR and task.hidden_day(TODAY) is None
        assert task in today_set(funded_user)

        update_task(task, changes={'due_date': None})
        assert reload(task).hidden_day(TODAY) == FAR

    def test_a_closed_task_cannot_be_hidden(self, funded_user):
        task = close_task(create_task(funded_user, title='A'))

        with pytest.raises(ValidationError) as exc:
            update_task(task, changes={'hide': HideRule(until=FAR)})
        assert message(exc) == hiding.CLOSED_MESSAGE

    def test_postponing_moves_the_day(self, tires):
        postpone_task(tires, preset='date', date=date(2027, 6, 30))

        assert reload(tires).hidden_until == date(2027, 5, 30)

    def test_rescheduling_the_overdue_ones_keeps_the_day_right(self, funded_user):
        overdue = make_task(
            funded_user,
            due_date=TODAY - timedelta(days=3),
            hidden_until=TODAY - timedelta(days=10),
            hide_before_amount=1,
            hide_before_unit='week',
        )
        fixed = make_task(
            funded_user, due_date=TODAY - timedelta(days=3), hidden_until=TODAY - timedelta(days=9)
        )

        assert reschedule_overdue(funded_user) == 2

        assert reload(overdue).hidden_until == TODAY - timedelta(days=7)
        assert reload(fixed).hidden_until == TODAY - timedelta(days=9)


class TestStaleCopies:
    """Another tab changed the task after this copy was read: postponing uses the row as it is now."""

    def test_a_rule_removed_meanwhile_does_not_come_back(self, tires):
        stale = reload(tires)
        update_task(tires, changes={'hide': None})

        postpone_task(stale, preset='date', date=date(2027, 6, 30))

        fresh = reload(tires)
        assert (fresh.due_date, fresh.hide_mode, fresh.hidden_until) == (
            date(2027, 6, 30),
            '',
            None,
        )

    def test_a_rule_set_meanwhile_gives_the_day(self, funded_user):
        task = create_task(funded_user, title='A', due_date=date(2026, 12, 1))
        stale = reload(task)
        update_task(task, changes={'hide': HideRule(amount=1, unit='week')})

        postpone_task(stale, preset='date', date=FAR)

        assert reload(task).hidden_until == FAR - timedelta(days=7)

    def test_a_task_closed_or_trashed_meanwhile_is_refused(self, tires, funded_user):
        other = create_task(funded_user, title='B')
        stale, stale_other = reload(tires), reload(other)
        close_task(tires)
        trash_task(other)

        for task in (stale, stale_other):
            with pytest.raises(ValidationError):
                postpone_task(task, preset='tomorrow')

    def test_the_account_is_locked_before_the_task(self, tires, monkeypatch):
        from ..services import tasks as service

        order = []
        lock_account, lock_tasks = service.lock_account, service.lock_tasks
        monkeypatch.setattr(
            service, 'lock_account', lambda pk: order.append('account') or lock_account(pk)
        )
        monkeypatch.setattr(
            service, 'lock_tasks', lambda *pks: order.append('task') or lock_tasks(*pks)
        )

        postpone_task(tires, preset='tomorrow')

        assert order[:2] == ['account', 'task']


class TestRepeats:
    def following(self, task: Task) -> Task:
        close_task(task)
        return Task.objects.get(number=task.number + 1)

    def test_a_relative_rule_is_copied(self, funded_user):
        task = create_task(
            funded_user, title='Boiler', due_date=FAR, rrule='FREQ=YEARLY', hide=MONTH_BEFORE
        )

        following = self.following(task)

        assert following.due_date == date(2028, 4, 28)
        assert following.hidden_until == date(2028, 3, 28)
        assert following.hidden_day(TODAY) is not None

    def test_also_when_the_next_one_is_too_close_to_hide(self, funded_user):
        """Completing never fails over it: the next one is due today, which can't be *set* hidden."""
        task = create_task(
            funded_user, title='Water', due_date=TODAY - timedelta(days=1), rrule='FREQ=DAILY'
        )
        Task.objects.filter(pk=task.pk).update(hide_before_amount=1, hide_before_unit='week')

        following = self.following(reload(task))

        assert following.due_date == TODAY and following.hide_before_amount == 1
        assert following.hidden_day(TODAY) is None

    def test_a_chosen_day_is_this_ones_only(self, funded_user):
        task = create_task(
            funded_user,
            title='Boiler',
            due_date=FAR,
            rrule='FREQ=YEARLY',
            hide=HideRule(until=date(2027, 1, 12)),
        )

        assert self.following(task).hide_mode == ''


# -- What it leaves out --------------------------------------------------------------------------


class TestLists:
    def test_it_leaves_upcoming_and_all_and_still_counts_as_open(self, funded_user):
        shown = create_task(funded_user, title='Shown', due_date=TODAY + timedelta(days=3))
        create_task(
            funded_user,
            title='Hidden',
            due_date=TODAY + timedelta(days=3),
            hide=HideRule(amount=1, unit='day'),
        )

        assert list(upcoming_set(funded_user)) == [shown]
        assert list(listed_tasks(funded_user)) == [shown]
        assert hidden_tasks(funded_user).count() == 1
        assert open_tasks(funded_user).count() == 2

    def test_it_comes_back_on_its_day_by_itself(self, tires, funded_user, freeze_now):
        freeze_now(2027, 3, 27)
        assert tires not in listed_tasks(funded_user)

        freeze_now(2027, 3, 28)
        assert tires in listed_tasks(funded_user)

    def test_the_day_is_the_users_own(self, freeze_now):
        user = make_user(timezone='America/Los_Angeles')
        task = make_task(user, hidden_until=date(2027, 1, 12))

        freeze_now(2027, 1, 12, 7)  # still 11 PM on the 11th in Los Angeles
        assert task not in listed_tasks(user)
        freeze_now(2027, 1, 12, 9)
        assert task in listed_tasks(user)

    def test_a_task_due_today_is_never_left_out(self, funded_user):
        make_task(funded_user, due_date=TODAY, hidden_until=FAR)

        assert today_count(funded_user) == 1 and not hidden_tasks(funded_user).exists()

    def test_subtasks_are_hidden_with_an_open_parent(self, tires, funded_user):
        plain = create_task(funded_user, title='Pick a brand', parent=tires)
        due = create_task(funded_user, title='Ask a price', parent=tires, due_date=TODAY)

        assert set(listed_tasks(funded_user)) == {due}  # due today: it shows
        assert reload(plain).hidden_day(TODAY) == tires.hidden_until

        close_task(tires, subtasks='leave')
        assert set(listed_tasks(funded_user)) == {due, plain}

    def test_closed_tasks_and_tasks_in_an_archived_project(self, tires, funded_user):
        project = projects.create_project(funded_user, name='Car')
        projects.move_task(tires, project)
        projects.archive_project(project)
        assert not hidden_tasks(funded_user).exists()  # out of the lists for another reason

        assert reload(close_task(tires)).hidden_day(TODAY) is None
        assert reload(uncomplete_task(tires)).hidden_day(TODAY) is not None  # it kept its rule

    def test_reminders_are_still_sent(self, funded_user):
        due = TODAY + timedelta(days=2)
        task = create_task(
            funded_user, title='A', due_date=due, hide=HideRule(amount=1, unit='day')
        )
        reminders.add_reminder(task, minutes_before=2 * 1440, channel='in_app')

        assert task.hidden_day(TODAY) is not None
        assert reminders.deliver_due(utc(2026, 10, 28, 9, 1)) == 1

    def test_a_hidden_blocker_still_blocks(self, tires, funded_user):
        task = create_task(funded_user, title='Road trip')

        blockers.add_blocker(task, tires)

        assert reload(task).state == 'blocked'


def test_a_manual_order_keeps_the_place_of_hidden_tasks(funded_user):
    first, second, third = (create_task(funded_user, title=title) for title in 'ABC')
    update_task(second, changes={'hide': HideRule(until=FAR)})

    reorder(funded_user, scope='all', ids=[third.pk, first.pk])

    by_place = open_tasks(funded_user).order_by('all_position')
    assert [task.title for task in by_place] == ['C', 'B', 'A']


class TestSearchAndFilters:
    def test_a_search_finds_hidden_tasks(self, tires, funded_user):
        params = parse_filter_params(QueryDict('q=tires'), funded_user)

        assert params.include_hidden
        assert list(filter_tasks(funded_user, params)) == [tires]

    def test_unless_the_box_is_unticked(self, tires, funded_user):
        params = parse_filter_params(QueryDict('q=tires&include_hidden=0'), funded_user)

        assert not filter_tasks(funded_user, params).exists()
        assert params.to_query() == 'q=tires&include_hidden=0'

    def test_a_ticked_box_comes_after_the_forms_zero(self, funded_user):
        assert parse_filter_params(QueryDict('include_hidden=0&include_hidden=1')).include_hidden

    def test_a_filter_saved_before_leaves_them_out(self, tires, funded_user):
        saved = SavedFilter.objects.create(
            user=funded_user, name='Old', params={'date_range': 'any', 'priorities': [0]}
        )

        assert not stored_params(saved).include_hidden
        assert filter_counts(funded_user, [saved]) == {saved.pk: 0}

    def test_a_filter_keeps_what_it_was_saved_with(self, tires, funded_user):
        saved = save_filter(funded_user, 'All', FilterParams(priorities=(0,), include_hidden=True))

        assert saved.params['include_hidden'] is True
        assert filter_counts(funded_user, [saved]) == {saved.pk: 1}
        assert describe_params(stored_params(saved)) == 'priority none · including hidden'

    def test_closed_tasks_are_not_narrowed_by_it(self, tires, funded_user):
        close_task(tires)
        params = FilterParams(q='tires', include_completed=True)

        assert filter_tasks(funded_user, params).count() == 1

    def test_the_search_service(self, tires, funded_user):
        page = search_tasks(funded_user, q='tires', filters=FilterParams(include_hidden=True))

        assert [task.pk for task in page.object_list] == [tires.pk]


# -- The pages -----------------------------------------------------------------------------------


class TestAllPage:
    def test_the_switch_and_the_list(self, web, tires, funded_user):
        create_task(funded_user, title='Book the dentist')

        html = text(web.get(reverse('todo:all')))
        assert 'Replace car tires' not in html and '1 hidden' in html
        assert f'href="{reverse("todo:all")}?hidden=1"' in html

        shown = text(web.get(reverse('todo:all'), {'hidden': '1'}))
        assert 'Replace car tires' in shown and 'Hidden until 03/28/2027' in shown
        assert '"hidden": "1"' in shown and 'Hide again' in shown

    def test_no_switch_when_nothing_is_hidden(self, web, funded_user):
        create_task(funded_user, title='Book the dentist')

        html = text(web.get(reverse('todo:all')))
        assert 'id="hidden-switch"' in html and ' hidden &middot;' not in html

    def test_the_sort_and_the_switch_keep_each_other(self, web, tires):
        html = text(web.get(reverse('todo:all'), {'sort': 'title', 'hidden': '1'}))
        assert '?sort=priority&amp;hidden=1' in html or '?sort=priority&hidden=1' in html
        assert f'href="{reverse("todo:all")}?sort=title"' in html  # leaves them out again

        partial = web.get(reverse('todo:list'), {'view': 'all', 'hidden': '1'}, **HTMX)
        assert partial['HX-Push-Url'] == f'{reverse("todo:all")}?hidden=1'
        direct = web.get(reverse('todo:list'), {'view': 'all', 'hidden': '1'})
        assert direct['Location'] == f'{reverse("todo:all")}?hidden=1'

    def test_rows_cost_no_query_each(self, web, funded_user):
        def cost() -> int:
            with CaptureQueriesContext(connection) as queries:
                web.get(reverse('todo:all'), {'hidden': '1'})
            return len(queries)

        for number in range(2):
            parent = create_task(funded_user, title=f'P{number}', hide=HideRule(until=FAR))
            create_task(funded_user, title=f'S{number}', parent=parent)
        few = cost()
        for number in range(6):
            parent = make_task(funded_user, hidden_until=FAR)
            make_task(funded_user, parent=parent)
        assert cost() == few


class TestProjectPage:
    def test_hidden_tasks_are_left_out_but_counted(self, web, funded_user):
        project = projects.create_project(funded_user, name='Car')
        create_task(funded_user, title='Tires', project=project, hide=HideRule(until=FAR))
        create_task(funded_user, title='Wash it', project=project)
        url = reverse('todo:project', args=[project.pk])

        html = text(web.get(url))
        assert (
            '2 open &middot; 0 closed<span id="project-hidden-count"> &middot; 1 hidden</span>'
            in html
        )
        assert '>Tires<' not in html and '>Wash it<' in html
        assert f'href="{url}?hidden=1"' in html

        shown = text(web.get(url, {'hidden': '1', 'closed': '1'}))
        assert '>Tires<' in shown and f'href="{url}?closed=1"' in shown

    def test_when_every_open_task_is_hidden_it_says_so(self, web, funded_user):
        project = projects.create_project(funded_user, name='Car')
        create_task(funded_user, title='Tires', project=project, hide=HideRule(until=FAR))

        for url in (reverse('todo:project', args=[project.pk]), reverse('todo:all')):
            html = text(web.get(url))
            assert 'Every open task here is hidden.' in html
            assert 'No open tasks. Add' not in html and 'No open tasks in this' not in html

    def test_hiding_a_row_refreshes_both_counts(self, web, funded_user):
        project = projects.create_project(funded_user, name='Car')
        task = create_task(funded_user, title='Tires', project=project)

        html = text(
            web.post(
                reverse('todo:hide', args=[task.number]),
                {'view': 'project', 'ctx': 'row', 'hide_mode': 'date', 'hide_until': '2027-01-12'},
                **HTMX,
            )
        )

        header = html.split('id="project-hidden-count" hx-swap-oob="true">')[1]
        assert header.startswith(' &middot; 1 hidden</span>')


class TestHideEndpoint:
    def hide(self, web, task, current='', **data):
        headers = {'HTTP_HX_CURRENT_URL': f'http://testserver{current}'} if current else {}
        payload = {'view': 'all', 'ctx': 'row', **data}
        return web.post(reverse('todo:hide', args=[task.number]), payload, **HTMX, **headers)

    def test_the_row_leaves_and_the_page_says_until_when(self, web, funded_user):
        task = create_task(funded_user, title='Tires', due_date=FAR)

        response = self.hide(
            web,
            task,
            f'{reverse("todo:all")}?sort=title',
            dialog='1',
            hide_mode='before',
            hide_amount='1',
            hide_unit='month',
        )
        html = text(response)

        assert response.status_code == 200 and response['HX-Trigger'] == 'taskChanged'
        assert 'id="task-' not in html
        assert 'Hidden until 03/28/2027.' in html and 'Show it now' in html
        assert '1 hidden' in html and '?sort=title&amp;hidden=1' in html
        assert reload(task).hidden_until == date(2027, 3, 28)

    def test_a_list_that_shows_hidden_tasks_keeps_the_row(self, web, funded_user):
        task = create_task(funded_user, title='Tires')

        html = text(self.hide(web, task, hidden='1', hide_mode='date', hide_until='2027-01-12'))

        assert f'id="task-{task.number}"' in html and 'Hidden until 01/12/2027' in html

    def test_show_it_now(self, web, tires):
        html = text(self.hide(web, tires, hidden='1', hide_mode=''))

        assert 'Replace car tires is back in the lists.' in html
        assert 'Show it now' not in html.split('id="todo-msg"')[1]
        assert reload(tires).hide_mode == ''

    def test_the_way_back_is_a_plain_post(self, web, tires):
        response = web.post(
            reverse('todo:hide', args=[tires.number]),
            {'hide_mode': ''},
            HTTP_REFERER=f'http://testserver{reverse("todo:all")}',
        )

        assert response.status_code == 302 and response['Location'].endswith(reverse('todo:all'))
        assert 'Replace car tires is back in the lists.' in text(web.get(reverse('todo:all')))

    def test_from_the_task_page_it_answers_the_panel(self, web, tires):
        html = text(self.hide(web, tires, ctx='page', hide_mode=''))

        assert 'id="task-panel"' in html and 'This task is hidden' not in html

    @pytest.mark.parametrize(
        ('data', 'said'),
        [
            ({'hide_mode': 'date'}, 'Hide: Choose a date.'),
            ({'hide_mode': 'date', 'hide_until': 'soon'}, 'Hide: Choose a date.'),
            ({'hide_mode': 'date', 'hide_until': '2026-10-28'}, 'Hide: Choose a day after today.'),
            ({'hide_mode': 'date', 'hide_until': '2027-05-01'}, 'Hide: It is due 04/28/2027.'),
            ({'hide_mode': 'before', 'hide_amount': 'x'}, 'Hide: Choose a number from 1 to 365.'),
            ({'hide_mode': 'sometime'}, 'Hide: Choose when to show the task again.'),
        ],
    )
    def test_a_refusal_shows_in_the_dialog_and_spends_nothing(
        self, web, funded_user, settings, ratelimit_clock, data, said
    ):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_EDIT_USER': (1, 60)}
        task = create_task(funded_user, title='Tires', due_date=FAR)

        response = self.hide(web, task, dialog='1', **data)

        assert response.status_code == 422 and response['HX-Retarget'] == '#hide-dialog-msg'
        assert said in text(response) and reload(task).hide_mode == ''
        assert self.hide(web, task, hide_mode='date', hide_until='2027-01-12').status_code == 200
        assert self.hide(web, task, hide_mode='').status_code == 429

    def test_another_users_task_and_a_trashed_one_are_a_404(self, web, tires, other_user):
        assert self.hide(web, make_task(other_user), hide_mode='').status_code == 404
        trash_task(tires)
        assert self.hide(web, tires, hide_mode='').status_code == 404

    def test_the_rows_of_its_subtasks_follow(self, web, funded_user):
        parent = create_task(funded_user, title='Tires')
        subtask = create_task(funded_user, title='Brand', parent=parent)
        due = create_task(funded_user, title='Price', parent=parent, due_date=TODAY)
        rule = {'hide_mode': 'date', 'hide_until': '2027-01-12'}

        html = text(self.hide(web, parent, **rule))
        assert f'<li id="task-{subtask.number}" hx-swap-oob="delete">' in html
        assert f'<li id="task-{due.number}" hx-swap-oob="delete">' not in html  # due today

        html = text(self.hide(web, parent, hidden='1', sortable='1', **rule))
        row = html.split(f'<li id="task-{subtask.number}"')[1]
        assert 'hx-swap-oob="true"' in row and 'Hidden until 01/12/2027' in row
        assert 'drag-handle' in row  # of a list in its own order

        html = text(self.hide(web, parent, hidden='1', hide_mode=''))
        assert 'Hidden until' not in html.split(f'<li id="task-{subtask.number}"')[1]

    def test_postponing_a_hidden_parent_moves_its_subtasks_too(self, web, tires, funded_user):
        subtask = create_task(funded_user, title='Brand', parent=tires)

        response = web.post(
            reverse('todo:postpone', args=[tires.number]),
            {'view': 'all', 'ctx': 'row', 'hidden': '1', 'preset': 'date', 'date': '2027-06-30'},
            **HTMX,
        )

        row = text(response).split(f'<li id="task-{subtask.number}"')[1]
        assert 'Hidden until 05/30/2027' in row

    def test_showing_a_repeating_task_says_the_next_ones_show_too(self, web, funded_user):
        def show(rule) -> str:
            task = create_task(
                funded_user, title='Boiler', due_date=FAR, rrule='FREQ=YEARLY', hide=rule
            )
            return text(self.hide(web, task, hide_mode=''))

        said = 'It repeats: the next ones will show too.'
        assert said in show(MONTH_BEFORE)
        assert said not in show(HideRule(until=FAR))  # it was for this one only

    def test_a_closed_task_is_refused_for_free(self, web, funded_user, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {**settings.RATELIMIT_RULES, 'TODO_EDIT_USER': (1, 60)}
        task = close_task(create_task(funded_user, title='A'))

        for _ in range(2):
            response = self.hide(web, task, hide_mode='date', hide_until='2027-01-12')
            assert response.status_code == 422 and hiding.CLOSED_MESSAGE in text(response)

    def test_a_subtask_hidden_by_its_parent_says_so(self, web, tires, funded_user):
        subtask = create_task(funded_user, title='Brand', parent=tires)

        html = text(self.hide(web, subtask, hide_mode=''))

        assert 'Still hidden with its parent, until 03/28/2027.' in html


class TestForms:
    def test_quick_add(self, web, funded_user):
        response = web.post(
            reverse('todo:create'),
            {
                'title': 'Tires',
                'view': 'all',
                'due_date': '2027-04-28',
                'hide_mode': 'before',
                'hide_amount': '2',
                'hide_unit': 'week',
            },
            **HTMX,
        )

        assert Task.objects.get().hidden_until == date(2027, 4, 14)
        assert 'Task added. Hidden until 04/14/2027.' in text(response)

    def test_a_refused_quick_add_creates_nothing(self, web):
        response = web.post(
            reverse('todo:create'),
            {'title': 'Tires', 'hide_mode': 'before', 'hide_amount': '2', 'hide_unit': 'week'},
            **HTMX,
        )

        assert response.status_code == 422 and response['HX-Retarget'] == '#quick-add-msg'
        assert f'Hide: {hiding.NO_DUE_MESSAGE}' in text(response) and not Task.objects.exists()

    def details(self, web, task, **data):
        payload = {'part': 'details', 'ctx': 'page', 'priority': '0', **data}
        return web.post(reverse('todo:edit', args=[task.number]), payload, **HTMX)

    def test_a_refusal_spends_no_budget(self, web, funded_user, settings):
        settings.RATELIMIT_ENABLE = True
        settings.RATELIMIT_RULES = {
            **settings.RATELIMIT_RULES,
            'TODO_CREATE_USER': (1, 60),
            'TODO_EDIT_USER': (1, 60),
        }

        def add(until: str) -> int:
            payload = {'title': 'A', 'view': 'all', 'hide_mode': 'date', 'hide_until': until}
            return web.post(reverse('todo:create'), payload, **HTMX).status_code

        assert [add('2026-10-28'), add('2027-01-12'), add('2027-01-12')] == [422, 200, 429]
        task = Task.objects.get()

        def save(until: str) -> int:
            return self.details(web, task, hide_mode='date', hide_until=until).status_code

        assert [save('2026-10-28'), save('2027-01-13'), save('2027-01-14')] == [422, 200, 429]

    def test_a_repeat_without_a_date_is_judged_by_its_first_one(self, web):
        response = web.post(
            reverse('todo:create'),
            {
                'title': 'Boiler',
                'view': 'all',
                'rrule': 'FREQ=YEARLY;BYMONTH=4;BYMONTHDAY=28',
                'hide_mode': 'before',
                'hide_amount': '1',
                'hide_unit': 'month',
            },
            **HTMX,
        )

        assert response.status_code == 200
        assert Task.objects.get().hidden_until == date(2027, 3, 28)

    def test_the_details_save_it(self, web, funded_user):
        task = create_task(funded_user, title='Tires', due_date=FAR)

        response = self.details(
            web, task, due_date='2027-04-28', hide_mode='date', hide_until='2027-01-12'
        )

        html = text(response)
        assert reload(task).hidden_until == date(2027, 1, 12)
        assert 'This task is hidden until Tue 01/12/2027' in html
        assert 'name="hide_until" value="2027-01-12"' in html

    def test_a_save_without_the_control_leaves_it_alone(self, web, tires):
        assert self.details(web, tires, due_date='2027-04-28').status_code == 200

        assert reload(tires).hide_mode == 'before'

    def test_the_page_of_a_hidden_task(self, web, tires, funded_user):
        create_task(funded_user, title='Pick a brand', parent=tires)

        html = text(web.get(reverse('todo:task', args=[tires.number])))

        assert 'Pick a brand' in html  # the parent's page always lists them all
        assert 'data-mode="before" data-amount="1" data-unit="month"' in html
        assert 'its reminders are still sent' in html

    def test_a_closed_task_has_no_control(self, web, tires):
        close_task(tires)

        assert 'x-data="hideControl"' not in text(
            web.get(reverse('todo:task', args=[tires.number]))
        )

    def test_a_task_due_today_offers_no_dialog(self, web, funded_user):
        create_task(funded_user, title='Plumber', due_date=TODAY)

        html = text(web.get(reverse('todo:today')))
        assert "Due today or earlier, so it can't be hidden." in html
        assert 'Hide&hellip;</button>' not in html


class TestSearchPage:
    def test_the_box_is_ticked_and_finds_hidden_tasks(self, web, tires):
        html = text(web.get(reverse('todo:search'), {'q': 'tires'}))

        assert 'name="include_hidden" value="1" checked' in html
        assert 'Hidden until 03/28/2027' in html

    def test_unticked(self, web, tires):
        html = text(web.get(reverse('todo:search'), {'q': 'tires', 'include_hidden': '0'}))

        assert 'Hidden tasks are left out unless you tick Include hidden.' in html

    def test_an_old_link_to_a_filter_is_not_an_edit(self, web, tires, funded_user):
        saved = save_filter(funded_user, 'F', FilterParams(q='tires'))
        url = reverse('todo:filter', args=[saved.pk])

        assert 'Update filter' not in text(web.get(url, {'q': 'tires', 'sort': 'date'}))
        edited = text(web.get(url, {'q': 'tires', 'include_hidden': '1'}))
        assert 'Update filter' in edited and 'name="include_hidden" value="1"' in edited


class TestApi:
    """Only what this first part needs; the fields of a task come with the API's own part."""

    @pytest.fixture
    def auth(self, funded_user):
        return bearer(funded_user)

    def test_the_lists_leave_hidden_tasks_out_and_a_search_finds_them(self, client, auth, tires):
        def titles(**query):
            body = client.get('/api/todo/tasks', query, **auth).json()
            return [task['title'] for task in body['results']]

        assert titles() == [] and titles(include_closed='true') == []
        assert titles(q='tires') == ['Replace car tires']

    def test_a_filter_saved_on_the_website_reads_back(self, client, auth, tires, funded_user):
        save_filter(funded_user, 'F', FilterParams(q='tires', include_hidden=True))

        listed = client.get('/api/todo/filters', **auth).json()
        assert listed[0]['params']['include_hidden'] is True
        ran = client.get(f'/api/todo/filters/{listed[0]["id"]}/tasks', **auth).json()
        assert ran['count'] == 1

    def test_include_hidden_says_otherwise(self, client, auth, funded_user):
        due = TODAY + timedelta(days=3)
        create_task(
            funded_user, title='Hidden A', due_date=due, hide=HideRule(amount=1, unit='day')
        )
        create_task(funded_user, title='Shown A', due_date=due)

        def titles(**query):
            body = client.get('/api/todo/tasks', query, **auth).json()
            return sorted(task['title'] for task in body['results'])

        both = ['Hidden A', 'Shown A']
        for view in ('all', 'upcoming'):
            assert titles(view=view) == ['Shown A']
            assert titles(view=view, include_hidden='true') == both
            assert titles(view=view, q='a') == both
            assert titles(view=view, q='a', include_hidden='false') == ['Shown A']

    def test_a_saved_filters_params_list_the_same_tasks_there(self, client, auth, funded_user):
        create_task(funded_user, title='Hidden A', priority=1, hide=HideRule(until=FAR))
        create_task(funded_user, title='Shown A', priority=1)
        kept = save_filter(funded_user, 'P', FilterParams(priorities=(1,), include_hidden=True))
        left = save_filter(funded_user, 'Q', FilterParams(q='a', include_hidden=False))

        def count(path, **query):
            return client.get(f'/api/todo{path}', query, **auth).json()['count']

        assert count(f'/filters/{kept.pk}/tasks') == 2
        assert count('/tasks', priority='1', include_hidden='true') == 2
        assert count(f'/filters/{left.pk}/tasks') == 1
        assert count('/tasks', q='a', include_hidden='false') == 1

    def test_the_subtasks_of_a_hidden_task(self, client, auth, tires, funded_user):
        create_task(funded_user, title='Brand', parent=tires)

        def count(**query):
            return client.get('/api/todo/tasks', query, **auth).json()['count']

        assert count(parent=tires.number) == 1  # the task's own list has them all
        assert count(parent=tires.number, view='all') == 0
