from django import forms

from apps.core.products import get_products


def _choices() -> list[tuple[str, str]]:
    return [(product.label, product.name) for product in get_products()]


class DelegationAppsForm(forms.Form):
    """The apps ticked on a grant (issue #422): checked against the registered products, read
    when the form is built. The service checks "at least one" again."""

    apps = forms.MultipleChoiceField(
        required=False,
        choices=(),
        label='Apps',
        error_messages={'invalid_choice': 'Unknown app: %(value)s.'},
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields['apps'].choices = _choices()


class DelegationInviteForm(DelegationAppsForm):
    """ "People who can use my apps": the address to invite and the apps to share. Both are judged
    by `services.delegation.check_invite`; the form only gathers them (so every problem is
    reported at once, with the typed values kept)."""

    email = forms.CharField(required=False, max_length=254, label='Email address')
