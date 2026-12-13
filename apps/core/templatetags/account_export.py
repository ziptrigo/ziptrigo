"""`{% account_export_section %}`: the account page's "Your data" section (issue #416). Core's
own markup, so the account page includes it with a tag rather than an import."""

from typing import Any

from django import template

from apps.core.legal import CONTACT_EMAIL
from apps.core.services.account_export import storage
from apps.core.templatetags.app_actions import script_loaded

register = template.Library()


@register.inclusion_tag('core/partials/account_export_section.html', takes_context=True)
def account_export_section(context: template.Context) -> dict[str, Any]:
    from apps.core.models import AccountExport

    request = context.get('request')
    user = getattr(request, 'user', None)
    signed_in = bool(user is not None and user.is_authenticated)
    return {
        'enabled': signed_in and storage.is_available(),
        # `fragmentModal`'s classic script: once per page, whichever section asks for it first.
        'load_modal_script': not script_loaded(request, 'core/js/fragment_modal.js'),
        'contact_email': CONTACT_EMAIL,
        'has_exports': signed_in and AccountExport.objects.filter(user=user).exists(),
    }
