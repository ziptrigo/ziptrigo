"""The hover highlight of a task row follows the rounded card (issue #438)."""

import re
from pathlib import Path

import pytest
from django.template.loader import render_to_string

SITE_CSS = Path(__file__).resolve().parents[2] / 'core' / 'static' / 'core' / 'css' / 'site.css'


def test_site_css_rounds_the_first_and_last_row():
    css = SITE_CSS.read_text()
    assert re.search(r'\.task-row:first-of-type\s*\{[^}]*border-top-left-radius', css)
    assert re.search(
        r'ul:last-child > \.task-row:last-of-type\s*\{[^}]*border-bottom-left-radius', css
    )


@pytest.mark.django_db
def test_rows_are_the_hook_the_css_targets(user):
    from apps.todo.services import tasks

    task = tasks.create_task(user, title='Corner')
    html = render_to_string(
        'todo/partials/task_row.html',
        {'task': task, 'view': 'all', 'today': None, 'oob_nav': False},
    )
    assert re.search(r'<li[^>]*class="task-row ', html)
