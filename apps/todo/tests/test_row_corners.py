"""The hover highlight of a task row follows the rounded card (issue #438).

The card is `overflow-visible`, so it can't clip its rows: `site.css` rounds the first and the last row itself. That only
works while the page keeps the shape the selectors assume, which this file pins: the list is the first element of the card,
and the only thing allowed below it is a section's "Add a task" form."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.urls import reverse

from ..services import create_task, projects

SITE_CSS = Path(__file__).resolve().parents[2] / 'core' / 'static' / 'core' / 'css' / 'site.css'
VOID = {
    'area',
    'base',
    'br',
    'col',
    'embed',
    'hr',
    'img',
    'input',
    'link',
    'meta',
    'source',
    'track',
    'wbr',
}


class Node:
    def __init__(self, tag: str, attrs: dict, parent: 'Node | None'):
        self.tag, self.attrs, self.parent, self.children = tag, attrs, parent, []

    @property
    def classes(self) -> list[str]:
        return str(self.attrs.get('class') or '').split()

    def sibling_after(self) -> 'Node | None':
        assert self.parent is not None
        siblings = self.parent.children
        index = siblings.index(self)
        return siblings[index + 1] if index + 1 < len(siblings) else None


class Tree(HTMLParser):
    def __init__(self):
        super().__init__()
        self.root = self.node = Node('#root', {}, None)

    def handle_starttag(self, tag, attrs):
        child = Node(tag, dict(attrs), self.node)
        self.node.children.append(child)
        if tag not in VOID:
            self.node = child

    def handle_endtag(self, tag):
        node = self.node
        while node.parent and node.tag != tag:
            node = node.parent
        if node.parent and node.tag == tag:
            self.node = node.parent

    def walk(self, node=None):
        node = node or self.root
        yield node
        for child in node.children:
            yield from self.walk(child)


def task_lists(html: str) -> list[Node]:
    tree = Tree()
    tree.feed(html)
    return [
        node
        for node in tree.walk()
        if node.tag == 'ul'
        and any(c.tag == 'li' and 'task-row' in c.classes for c in node.children)
    ]


def test_site_css_rounds_the_first_and_last_row():
    css = SITE_CSS.read_text()
    assert re.search(r'\.task-row:first-of-type\s*\{[^}]*border-top-left-radius', css)
    assert re.search(
        r'ul:last-child > \.task-row:last-of-type\s*\{[^}]*border-bottom-left-radius', css
    )


@pytest.mark.django_db
class TestPagesKeepTheShapeTheCssAssumes:
    def assert_lists_fit(self, html: str, expected: int):
        lists = task_lists(html)
        assert len(lists) >= expected
        for ul in lists:
            card = ul.parent
            assert card is not None
            # The card's own border is what the radius is reduced by, so the list must start right inside it.
            assert 'overflow-visible' in card.classes
            assert card.children[0] is ul
            # Nothing but a section's add form may sit under the list: it is why the bottom corners are conditional.
            after = ul.sibling_after()
            assert after is None or after.tag == 'form'

    def test_the_all_page(self, web, funded_user):
        create_task(funded_user, title='One')
        create_task(funded_user, title='Two')
        self.assert_lists_fit(web.get(reverse('todo:all')).content.decode(), 1)

    def test_a_project_page_with_a_section(self, web, funded_user):
        project = projects.create_project(funded_user, 'Website', '#5b8def')
        section = projects.create_section(project, 'Design')
        create_task(funded_user, title='Loose', project=project)
        create_task(funded_user, title='Filed', project=project, section=section)
        html = web.get(reverse('todo:project', args=[project.pk])).content.decode()
        self.assert_lists_fit(html, 2)
        # The section's list is followed by its add form: the case the bottom rule must not round.
        section_list = next(ul for ul in task_lists(html) if ul.sibling_after() is not None)
        form = section_list.sibling_after()
        assert form is not None and form.tag == 'form'
