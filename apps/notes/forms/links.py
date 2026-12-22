"""The owner's share panel: creating and editing a link. Only reads the fields; the rules (mode,
label length, the expiry not in the past, the password, the cap) are the service's
(`services.links`)."""

from datetime import date

from django import forms


class LinkForm(forms.Form):
    mode = forms.CharField(label='Mode', required=False)
    label = forms.CharField(label='Label', required=False, strip=False)
    #: A date (`YYYY-MM-DD`, what the date field posts); empty means "no expiry".
    expires_on = forms.DateField(
        label='Expires on',
        required=False,
        input_formats=['%Y-%m-%d'],
        error_messages={'invalid': 'Enter a date.'},
    )

    #: What to do with the link's password: `set` it to `password` or `remove` it. Anything else
    #: (nothing posted, or `keep`) leaves it as it is; a new link then has none.
    password_choice = forms.CharField(required=False)
    password = forms.CharField(label='Password', required=False, strip=False)

    def expiry(self) -> date | None:
        return self.cleaned_data.get('expires_on')

    def password_changes(self) -> dict:
        """The `password` argument for the link services, or nothing when it isn't being changed."""
        choice = self.cleaned_data.get('password_choice')
        if choice == 'set':
            return {'password': self.cleaned_data.get('password', '')}
        return {'password': None} if choice == 'remove' else {}
