"""Hiding a task through the JWT API (issue #473, part 2): `hide` and `hidden_until` on a task, and
`hide` on create and change. What the rules do is `test_hiding.py`'s."""

from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from ..models import Task, TaskEvent
from ..services import close_task, create_task, parsing, trash_task
from ..services.hiding import BOTH_MESSAGE, CLOSED_MESSAGE, UNIT_NAMES_MESSAGE, HideRule
from .api_support import auth, bearer, get, patch, post  # noqa: F401
from .factories import make_task, make_user

TODAY = date(2026, 10, 28)  # the `wednesday` fixture
FAR = date(2027, 4, 28)
MONTH = {'amount': 1, 'unit': 'month', 'until': None, 'indefinitely': False}
DAY = {'amount': None, 'unit': None, 'until': '2027-01-12', 'indefinitely': False}
FOREVER = {'amount': None, 'unit': None, 'until': '9999-12-31', 'indefinitely': True}

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('wednesday')]


@pytest.fixture
def tires(funded_user) -> Task:
    return create_task(
        funded_user, title='Tires', due_date=FAR, hide=HideRule(amount=1, unit='month')
    )


@pytest.fixture
def one_edit(settings):
    settings.RATELIMIT_ENABLE = True
    settings.RATELIMIT_RULES = {
        **settings.RATELIMIT_RULES,
        'TODO_EDIT_USER': (1, 60),
        'TODO_CREATE_USER': (1, 60),
    }


class Reader:
    """The title reader, finding `due` in every title (`None`: nothing)."""

    due: date | None = FAR
    calls = 0

    def parse(self, request):
        self.calls += 1
        reply = {'has_date': False, 'clean_title': request.title, 'confidence': 0.9}
        if self.due is not None:
            reply |= {'has_date': True, 'due_date': self.due.isoformat()}
        return parsing.ParsedTitle.model_validate(
            reply, context={'title': request.title, 'today': request.today}
        )


@pytest.fixture
def reader(monkeypatch) -> Reader:
    reader = Reader()
    monkeypatch.setattr(parsing, 'get_client', lambda: reader)
    return reader


class TestReading:
    def test_a_rule_relative_to_the_due_date(self, client, auth, tires):  # noqa: F811
        task = get(client, f'/tasks/{tires.number}', auth).json()

        assert task['hide'] == MONTH and task['hidden_until'] == '2027-03-28'

    def test_indefinitely(self, client, auth, funded_user):  # noqa: F811
        task = make_task(funded_user, hidden_indefinitely=True)
        due = make_task(funded_user, due_date=FAR, hidden_indefinitely=True)

        body = get(client, f'/tasks/{task.number}', auth).json()
        assert (body['hide'], body['hidden_until']) == (FOREVER, '9999-12-31')
        body = get(client, f'/tasks/{due.number}', auth).json()
        assert (body['hide'], body['hidden_until']) == (FOREVER, '2027-04-28')

    def test_a_subtask_under_an_indefinite_parent(self, client, auth, funded_user):  # noqa: F811
        parent = make_task(funded_user, hidden_indefinitely=True)
        step = make_task(funded_user, parent=parent)

        body = get(client, f'/tasks/{step.number}', auth).json()

        assert (body['hide'], body['hidden_until']) == (None, '9999-12-31')

    def test_a_day_and_the_due_date_wins(self, client, auth, funded_user):  # noqa: F811
        shown = make_task(funded_user, due_date=TODAY, hidden_until=date(2027, 1, 12))
        early = make_task(funded_user, due_date=date(2026, 12, 1), hidden_until=date(2027, 1, 12))
        plain = make_task(funded_user)

        def fields(task):
            body = get(client, f'/tasks/{task.number}', auth).json()
            return body['hide'], body['hidden_until']

        assert fields(shown) == (DAY, None)
        assert fields(early) == (DAY, '2026-12-01')
        assert fields(plain) == (None, None)

    def test_a_subtask_hidden_with_its_parent(self, client, auth, tires, funded_user):  # noqa: F811
        subtask = create_task(funded_user, title='Brand', parent=tires)

        body = get(client, f'/tasks/{subtask.number}', auth).json()

        assert body['hide'] is None and body['hidden_until'] == '2027-03-28'

    def test_a_closed_or_trashed_one_is_not_hidden(self, client, auth, tires, funded_user):  # noqa: F811
        other = create_task(funded_user, title='B', hide=HideRule(until=FAR))
        close_task(tires)
        trash_task(other)

        for task in (tires, other):
            body = get(client, f'/tasks/{task.number}', auth).json()
            assert body['hide'] is not None and body['hidden_until'] is None

    def test_in_a_list(self, client, auth, tires):  # noqa: F811
        body = get(client, '/tasks', auth, include_hidden='true').json()

        assert body['results'][0]['hidden_until'] == '2027-03-28'

    def test_today_is_the_owners(self, client, freeze_now):
        user = make_user(timezone='America/Los_Angeles')
        task = make_task(user, hidden_until=date(2027, 1, 12))

        def day():
            return get(client, f'/tasks/{task.number}', bearer(user)).json()['hidden_until']

        freeze_now(2027, 1, 12, 7)  # 11 PM on the 11th in Los Angeles
        assert day() == '2027-01-12'
        freeze_now(2027, 1, 12, 9)
        assert day() is None

    def test_a_list_of_subtasks_costs_no_query_each(self, client, auth, funded_user):  # noqa: F811
        def cost() -> int:
            with CaptureQueriesContext(connection) as queries:
                assert get(client, '/tasks', auth, include_hidden='true').status_code == 200
            return len(queries)

        def family():
            make_task(funded_user, parent=make_task(funded_user, hidden_until=FAR))

        family()
        cost()  # what only the first request reads
        few = cost()
        for _ in range(5):
            family()
        assert cost() == few


class TestCreating:
    @pytest.mark.parametrize('hide', [{'indefinitely': True}, {'until': '9999-12-31'}, FOREVER])
    def test_indefinitely(self, client, auth, funded_user, hide):  # noqa: F811
        response = post(client, '/tasks', auth, {'title': 'A', 'hide': hide})

        assert response.status_code == 201, response.json()
        assert response.json()['hide'] == FOREVER
        assert response.json()['hidden_until'] == '9999-12-31'
        task = Task.objects.get()
        assert task.hidden_indefinitely and task.hidden_until is None
        number = task.number
        # What was read may be sent back, as a client that only knows days does.
        for sent in (FOREVER, {'until': '9999-12-31'}):
            body = patch(client, f'/tasks/{number}', auth, {'hide': sent}).json()
            assert body['hide'] == FOREVER
        assert TaskEvent.objects.filter(kind='hide').count() == 0

    @pytest.mark.parametrize(
        ('hide', 'stored'),
        [
            ({'amount': 1, 'unit': 'month'}, date(2027, 3, 28)),
            (MONTH, date(2027, 3, 28)),
            ({'until': '2027-01-12'}, date(2027, 1, 12)),
            (DAY, date(2027, 1, 12)),
            (None, None),
        ],
    )
    def test_both_kinds(self, client, auth, funded_user, hide, stored):  # noqa: F811
        response = post(
            client, '/tasks', auth, {'title': 'A', 'due_date': '2027-04-28', 'hide': hide}
        )

        assert response.status_code == 201
        assert response.json()['hidden_until'] == (stored.isoformat() if stored else None)
        assert Task.objects.get().hidden_until == stored

    @pytest.mark.parametrize(
        ('body', 'said'),
        [
            ({'hide': {}}, 'Choose a date.'),
            ({'hide': {'amount': 1}}, UNIT_NAMES_MESSAGE),
            ({'hide': {'unit': 'day'}}, 'Choose a number from 1 to 365.'),
            ({'hide': {'amount': 0, 'unit': 'day'}}, 'Choose a number from 1 to 365.'),
            ({'hide': {'amount': 1, 'unit': 'days'}}, UNIT_NAMES_MESSAGE),
            ({'hide': {'amount': 1, 'unit': 'day', 'until': '2027-01-12'}}, BOTH_MESSAGE),
            ({'hide': {'amount': 1, 'unit': 'day'}, 'due_date': None}, 'Choose a due date first'),
            ({'hide': {'until': '2026-10-28'}}, 'Choose a day after today.'),
            ({'hide': {'until': '2027-05-01'}}, 'It is due Apr 28, 2027.'),
            ({'hide': {'indefinitely': True, 'until': '2027-01-12'}}, BOTH_MESSAGE),
            ({'hide': {'indefinitely': True, 'amount': 1, 'unit': 'day'}}, BOTH_MESSAGE),
        ],
    )
    def test_refusals_create_nothing_and_are_free(
        self,
        client,
        auth,  # noqa: F811
        one_edit,
        funded_user,
        body,
        said,
    ):
        response = post(client, '/tasks', auth, {'title': 'A', 'due_date': '2027-04-28', **body})

        assert response.status_code == 400 and response.json()['detail'].startswith(f'hide: {said}')
        assert not Task.objects.exists()
        assert post(client, '/tasks', auth, {'title': 'A'}).status_code == 201  # budget unspent

    @pytest.mark.parametrize(
        'hide', [{'until': 'soon'}, {'amount': 'x', 'unit': 'day'}, {'days': 5}, '2027-01-12']
    )
    def test_a_malformed_one_is_a_422(self, client, auth, hide):  # noqa: F811
        assert post(client, '/tasks', auth, {'title': 'A', 'hide': hide}).status_code == 422

    def test_the_date_read_from_the_title_counts(self, client, auth, reader):  # noqa: F811
        body = {'title': 'tires on april 28', 'parse_title': True, 'hide': MONTH}

        created = post(client, '/tasks', auth, body)
        assert created.status_code == 201
        assert created.json()['hidden_until'] == '2027-03-28'

        reader.due = None  # nothing read: the rule has no date to count from
        refused = post(client, '/tasks', auth, body)
        assert refused.status_code == 400 and 'Choose a due date first' in refused.json()['detail']
        assert Task.objects.count() == 1

    @pytest.mark.parametrize(
        ('hide', 'day'), [({'amount': 3, 'unit': 'day'}, '2027-04-25'), (DAY, '2027-01-12')]
    )
    @pytest.mark.parametrize('rrule', ['FREQ=MONTHLY', 'FREQ=MONTHLY;BYMONTHDAY=1'])
    def test_and_wins_over_the_first_date_of_a_repeat(
        self,
        client,
        auth,  # noqa: F811
        reader,
        hide,
        day,
        rrule,
    ):
        """The rule's own first date (today, or 1 November) would leave no room for either."""
        body = {'title': 'rent on april 28', 'parse_title': True, 'rrule': rrule, 'hide': hide}

        created = post(client, '/tasks', auth, body)

        assert created.status_code == 201
        assert created.json()['due_date'] == '2027-04-28'
        assert created.json()['hidden_until'] == day

    def test_a_repeat_alone_is_judged_by_its_first_date(self, client, auth, one_edit):  # noqa: F811
        body = {'title': 'rent', 'rrule': 'FREQ=MONTHLY', 'hide': MONTH}  # due today

        refused = post(client, '/tasks', auth, body)
        assert refused.status_code == 400 and 'due today or earlier' in refused.json()['detail']

        body['rrule'] = 'FREQ=YEARLY;BYMONTH=4;BYMONTHDAY=28'
        assert post(client, '/tasks', auth, body).json()['hidden_until'] == '2027-03-28'

    def test_a_day_that_has_passed_is_refused_before_the_title_is_read(
        self,
        client,
        auth,  # noqa: F811
        one_edit,
        reader,
    ):
        body = {'title': 'rent on april 28', 'parse_title': True, 'hide': {'until': '2026-10-28'}}

        refused = post(client, '/tasks', auth, body)

        assert refused.json()['detail'] == 'hide: Choose a day after today.' and reader.calls == 0
        assert post(client, '/tasks', auth, {'title': 'A'}).status_code == 201  # budget unspent


class TestChanging:
    def test_set_change_and_show(self, client, auth, tires):  # noqa: F811
        path = f'/tasks/{tires.number}'

        assert patch(client, path, auth, {'hide': {'until': '2027-01-12'}}).json()['hide'] == DAY
        assert patch(client, path, auth, {'title': 'T'}).json()['hide'] == DAY  # left alone
        shown = patch(client, path, auth, {'hide': None}).json()
        assert shown['hide'] is None and shown['hidden_until'] is None

        kinds = list(TaskEvent.objects.filter(task=tires, kind='hide').values_list('channel'))
        assert kinds == [('api',), ('api',)]

    def test_what_it_already_has_is_a_free_no_op(self, client, auth, one_edit, tires):  # noqa: F811
        path = f'/tasks/{tires.number}'
        for _ in range(3):
            assert patch(client, path, auth, {'hide': MONTH}).status_code == 200

        # Never judged either: sent back with a date that leaves no room for it.
        moved = patch(client, path, auth, {'hide': MONTH, 'due_date': TODAY.isoformat()})
        assert moved.status_code == 200 and moved.json()['hidden_until'] is None
        assert moved.json()['hide'] == MONTH

    def test_the_day_follows_the_date_and_goes_with_it(self, client, auth, tires):  # noqa: F811
        path = f'/tasks/{tires.number}'

        moved = patch(client, path, auth, {'due_date': '2027-06-30'}).json()
        assert moved['hidden_until'] == '2027-05-30'
        assert patch(client, path, auth, {'due_date': None}).json()['hide'] is None

    def test_postponing_moves_it(self, client, auth, tires):  # noqa: F811
        body = {'preset': 'date', 'date': '2027-06-30'}

        postponed = post(client, f'/tasks/{tires.number}/postpone', auth, body).json()

        assert postponed['hide'] == MONTH and postponed['hidden_until'] == '2027-05-30'

    def test_a_new_date_and_a_rule_together(self, client, auth, funded_user):  # noqa: F811
        task = make_task(funded_user, due_date=TODAY)

        body = {'due_date': '2027-04-28', 'hide': {'amount': 2, 'unit': 'week'}}
        changed = patch(client, f'/tasks/{task.number}', auth, body).json()

        assert changed['hidden_until'] == (FAR - timedelta(days=14)).isoformat()

    def test_refusals_are_free(self, client, auth, one_edit, tires, funded_user):  # noqa: F811
        closed = close_task(create_task(funded_user, title='B'))

        for task, hide, said in (
            (tires, {'until': '2026-10-28'}, 'Choose a day after today.'),
            (tires, {}, 'Choose a date.'),
            (closed, {'until': '2027-01-12'}, CLOSED_MESSAGE),
        ):
            response = patch(client, f'/tasks/{task.number}', auth, {'hide': hide})
            assert response.status_code == 400
            assert response.json()['detail'] == f'hide: {said}'
        assert patch(client, f'/tasks/{tires.number}', auth, {'hide': None}).status_code == 200

    def test_another_users_task_is_a_404(self, client, auth, other_user):  # noqa: F811
        task = make_task(other_user)

        assert patch(client, f'/tasks/{task.number}', auth, {'hide': None}).status_code == 404
