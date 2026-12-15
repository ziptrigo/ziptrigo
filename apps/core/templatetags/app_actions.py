"""`{% app_actions %}`: the per-app actions block of the account page's "Apps" section."""

import logging
from typing import Any

from django import template
from django.template import Context
from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe

from apps.core.products import products_for

register = template.Library()
logger = logging.getLogger(__name__)


def _blocks(context: Context) -> tuple[list[dict[str, Any]], list[str]]:
    """The products' blocks, and the scripts they need (each once, in the order first asked)."""
    request = context.get('request')
    user = getattr(request, 'user', None)
    if request is None or user is None or not getattr(user, 'is_authenticated', False):
        return [], []
    blocks: list[dict[str, Any]] = []
    scripts: list[str] = []
    # Every product, switched-off ones too: an app hidden from the menu still has the user's data.
    for product, _visible in products_for(user):
        if product.actions is None:
            continue
        try:
            actions = product.actions(request)
            if actions is None:
                continue
            html: SafeString | None = mark_safe(
                render_to_string(actions.template, actions.context, request=request)
            )
        except Exception:
            logger.exception('Actions of %s failed', product.label)
            html = None
        else:
            scripts.extend(path for path in actions.scripts if path not in scripts)
        blocks.append({'product': product, 'html': html})
    return blocks, scripts


@register.simple_tag(takes_context=True)
def app_actions_for(context: Context, label: str) -> SafeString:
    """One product's actions block on a page of its own (issue #422): the same markup and
    provider the account page's "App actions" uses, so a user acting as another account, who
    can't open the account page, finds Download files and the exports there. Nothing for a
    product with no actions, for a visitor who is not signed in, or when the provider fails."""
    request = context.get('request')
    user = getattr(request, 'user', None)
    if request is None or user is None or not getattr(user, 'is_authenticated', False):
        return mark_safe('')
    product = next((p for p, _visible in products_for(user) if p.label == label), None)
    if product is None or product.actions is None:
        return mark_safe('')
    try:
        actions = product.actions(request)
        if actions is None:
            return mark_safe('')
        html: SafeString | None = mark_safe(
            render_to_string(actions.template, actions.context, request=request)
        )
        scripts = list(actions.scripts)
    except Exception:
        logger.exception('Actions of %s failed', product.label)
        html, scripts = None, []
    return mark_safe(
        render_to_string(
            'core/partials/app_actions_single.html',
            {'product': product, 'html': html, 'scripts': scripts},
            request=request,
        )
    )


def script_loaded(request: Any, path: str) -> bool:
    """Whether `{% app_actions %}` already wrote the classic script `path` into this page."""
    return path in getattr(request, '_loaded_scripts', ())


@register.simple_tag(takes_context=True)
def app_actions(context: Context) -> SafeString:
    """The "App actions" subsection, or nothing when no product has actions to show."""
    blocks, scripts = _blocks(context)
    if not blocks:
        return mark_safe('')
    request = context.get('request')
    if request is not None:
        # Another section of the same page (core's "Your data") asks this before loading a script
        # again: see `script_loaded`.
        request._loaded_scripts = {*getattr(request, '_loaded_scripts', ()), *scripts}
    return mark_safe(
        render_to_string(
            'core/partials/app_actions.html',
            {'blocks': blocks, 'scripts': scripts},
            request=context.get('request'),
        )
    )
