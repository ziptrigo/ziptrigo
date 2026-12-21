import json
import re

from django import template
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import mark_safe

register = template.Library()

_URL = re.compile(r'(https?://[\w.~/-]*[\w~/-])')


@register.simple_tag
def json_ld(data):
    """A `<script type="application/ld+json">` with `data`. `<`, `>` and `&` are written as JSON
    unicode escapes, so no text inside the data can end the script early; `JSON.parse` reads it back
    the same."""
    text = json.dumps(data, ensure_ascii=False)
    text = text.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    return mark_safe(f'<script type="application/ld+json">{text}</script>')


@register.filter
def faq_links(answer):
    """An FAQ answer escaped, with each web address made a link; the text is unchanged."""
    parts = []
    for piece in _URL.split(str(answer)):
        if not piece:
            continue
        if _URL.fullmatch(piece):
            parts.append(
                format_html(
                    '<a href="{0}" class="rounded-sm font-semibold underline underline-offset-2 '
                    'focus-ring">{0}</a>',
                    piece,
                )
            )
        else:
            parts.append(conditional_escape(piece))
    return mark_safe(''.join(parts))
