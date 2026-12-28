"""Hiding a task from the lists until a day, or indefinitely (issue #473).

A task far in the future ("Replace car tires", due in 6 months) can be kept out of Today, Upcoming,
All and its project's page until it matters. The person says when it comes back in one of three ways:

- **some time before it's due** (`amount` and `unit`: "1 month before"). The day follows the due
  date when that moves, and each next occurrence of a repeating task is hidden the same way;
- **a day** (`until`). "5 days from now" is this too: the page saves the day it lands on, so it does
  not slide forward. It belongs to one occurrence only;
- **indefinitely**: no day, until the person shows it. It belongs to one occurrence only.

`Task.hidden_until` always holds the day, chosen or worked out; the lists compare it with the user's
today (`dates.hidden`, `Task.is_hidden`), so nothing has to run for a task to reappear. A task
hidden indefinitely has `hidden_indefinitely` instead. **A task always shows from its due date on**,
one hidden indefinitely too: moving the due date before the chosen day is not refused, it just
wins. Moving the date of a task that had already come due, to a later day or to none, drops
"indefinitely": the task was in the lists, and stays there.

`date.max` (9999-12-31) means "no day": it is never stored, a rule asked until then is
"indefinitely", and it is what the API writes for one (`api.common`), so a client that only knows
days hides such a task too. Hiding is not a state: the task stays open, counts toward the cap, costs the same and
**its reminders are still sent** (they were set on purpose), unlike On hold.

Setting it is refused (a `ValidationError` keyed `hide`) for a task due today or earlier, a day that
is not after today, and a day after the due date. A rule left as it was is never judged again, so an
unrelated edit can't be refused over it.
"""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from django.core.exceptions import ValidationError

from apps.core.datetime_format import format_date

from ..limits import HIDE_MAX_AMOUNT
from ..models import HideUnit, Task

HIDE_MODES = ('before', 'date', 'indefinitely')

NO_DUE_MESSAGE = 'Choose a due date first, or hide it until a date.'
DUE_MESSAGE = 'This task is due today or earlier. Postpone it before hiding it.'
PAST_MESSAGE = 'Choose a day after today.'
AMOUNT_MESSAGE = f'Choose a number from 1 to {HIDE_MAX_AMOUNT}.'
UNIT_MESSAGE = 'Choose days, weeks or months.'
DATE_MESSAGE = 'Choose a date.'
#: What an API body is told: the values it takes, not the words of the page's select.
UNIT_NAMES_MESSAGE = 'Use day, week or month as the unit.'
BOTH_MESSAGE = 'Send only one of until, amount with unit, or indefinitely.'
MODE_MESSAGE = 'Choose when to show the task again.'
CLOSED_MESSAGE = 'Only an open task can be hidden.'
#: The day that stands for "no day to come back" (the API's `until` and `hidden_until`).
NO_DAY = date.max


@dataclass(frozen=True, slots=True)
class HideRule:
    """When a task comes back: `amount` `unit`s before it's due, on `until`, or only when the person
    shows it (`indefinitely`). One of the three."""

    until: date | None = None
    amount: int | None = None
    unit: str = ''
    indefinitely: bool = False


def _error(message: str) -> ValidationError:
    return ValidationError({'hide': message})


def read_rule(mode: str, *, amount: Any = None, unit: str = '', until: date | None = None):
    """The `HideRule` a form asks for, or `None` for "always shown" (an empty `mode`)."""
    if not mode:
        return None
    if mode == 'before':
        if not isinstance(amount, int) or not 1 <= amount <= HIDE_MAX_AMOUNT:
            raise _error(AMOUNT_MESSAGE)
        if unit not in HideUnit.values:
            raise _error(UNIT_MESSAGE)
        return HideRule(amount=amount, unit=unit)
    if mode == 'date':
        if until is None:
            raise _error(DATE_MESSAGE)
        return HideRule(indefinitely=True) if until == NO_DAY else HideRule(until=until)
    if mode == 'indefinitely':
        return HideRule(indefinitely=True)
    raise _error(MODE_MESSAGE)


def read_fields(
    *, amount: int | None, unit: str | None, until: date | None, indefinitely: bool | None = None
) -> HideRule:
    """The `HideRule` of an API body: `until`, `amount` with `unit`, or `indefinitely`."""
    if until == NO_DAY:  # what `TaskHideSchema` writes for an indefinite rule, sent back
        until, indefinitely = None, True
    relative = amount is not None or bool(unit)
    if sum((until is not None, relative, bool(indefinitely))) > 1:
        raise _error(BOTH_MESSAGE)
    if indefinitely:
        return HideRule(indefinitely=True)
    mode = 'date' if until is not None or (amount is None and not unit) else 'before'
    if mode == 'before' and amount is not None and unit not in HideUnit.values:
        raise _error(UNIT_NAMES_MESSAGE)
    rule = read_rule(mode, amount=amount, unit=unit or '', until=until)
    assert rule is not None  # only an empty mode is no rule
    return rule


def as_dict(rule: HideRule | None) -> dict[str, Any] | None:
    """`rule` as the API and the data export write it (what `read_fields` takes back)."""
    if rule is None:
        return None
    return {
        'amount': rule.amount,
        'unit': rule.unit or None,
        'until': rule.until,
        'indefinitely': rule.indefinitely,
    }


def rule_of(task: Task) -> HideRule | None:
    """What the task has now."""
    if task.hidden_indefinitely:
        return HideRule(indefinitely=True)
    if task.hide_before_amount:
        return HideRule(amount=task.hide_before_amount, unit=task.hide_before_unit)
    return HideRule(until=task.hidden_until) if task.hidden_until is not None else None


def carried_over(task: Task) -> HideRule | None:
    """What the next occurrence of a repeating task gets: only a rule relative to the due date."""
    rule = rule_of(task)
    return rule if rule is not None and rule.amount else None


def before(due: date, amount: int, unit: str) -> date:
    """`amount` `unit`s before `due`. A month before 31 March is the last day of February."""
    try:
        if unit == HideUnit.MONTH:
            year, month = divmod(due.year * 12 + due.month - 1 - amount, 12)
            return date(year, month + 1, min(due.day, monthrange(year, month + 1)[1]))
        return due - timedelta(days=amount * (7 if unit == HideUnit.WEEK else 1))
    except ValueError, OverflowError:  # a due date in the first years of the calendar
        return date.min


def day_of(rule: HideRule | None, due: date | None) -> date | None:
    """The day `rule` gives for a task due `due`."""
    if rule is None:
        return None
    if rule.amount:
        return before(due, rule.amount, rule.unit) if due is not None else None
    return rule.until


def columns(rule: HideRule | None, due: date | None) -> dict[str, Any]:
    """The task's columns for `rule`. A rule relative to a due date the task doesn't have is
    dropped."""
    if rule is not None and rule.amount and due is None:
        rule = None
    return {
        'hidden_until': day_of(rule, due),
        'hide_before_amount': rule.amount if rule is not None else None,
        'hide_before_unit': rule.unit if rule is not None else '',
        'hidden_indefinitely': rule is not None and rule.indefinitely,
    }


def check(rule: HideRule | None, due: date | None, today: date) -> None:
    """Refuse a `rule` that makes no sense for a task due `due`. One whose day before the due date
    has already passed is fine: the task stays in the lists, and its next occurrences follow it."""
    if rule is None:
        return
    if due is not None and due <= today:
        raise _error(DUE_MESSAGE)
    if rule.indefinitely:
        return
    if rule.amount:
        if due is None:
            raise _error(NO_DUE_MESSAGE)
        return
    assert rule.until is not None  # `read_rule`
    if rule.until <= today:
        raise _error(PAST_MESSAGE)
    if due is not None and rule.until > due:
        raise _error(f'It is due {format_date(due)}. Choose that day or an earlier one.')


def follow_due_date(task: Task, due: date | None, today: date) -> dict[str, Any]:
    """The columns that change when the task's due date becomes `due`: the day of a rule relative to
    it (the rule goes when the date does). A chosen day stays. An indefinite rule goes when a task
    that had come due is moved to later or to no date: it was showing, and must not vanish unasked."""
    had_come = task.due_date is not None and task.due_date <= today
    if task.hidden_indefinitely and had_come and (due is None or due > today):
        return columns(None, due)
    return columns(rule_of(task), due) if task.hide_before_amount else {}


def event_data(rule: HideRule | None, due: date | None) -> dict[str, Any]:
    """What the activity log keeps of a change (`services.events`)."""
    if rule is not None and rule.indefinitely:
        return {'until': None, 'indefinitely': True}
    day = day_of(rule, due)
    if rule is None or day is None:
        return {'until': None}
    data: dict[str, Any] = {'until': day.isoformat()}
    if rule.amount:
        data |= {'amount': rule.amount, 'unit': rule.unit}
    return data


def describe(amount: int, unit: str) -> str:
    """`1 month before it's due`."""
    return f"{amount} {unit}{'' if amount == 1 else 's'} before it's due"
