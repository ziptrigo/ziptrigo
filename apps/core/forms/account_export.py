"""The two fields of the "Download your data" dialog that are not its options (issue #416): the
total the dialog showed (credits are never spent unseen) and the emailed code. The options
themselves are `apps.core.services.account_export.options`."""

from django import forms

from apps.core.services.account_export.code import CODE_MAX_LENGTH


class ExportConfirmForm(forms.Form):
    #: The total the dialog showed. Required for the web: a post without it is refused and the
    #: dialog shows the cost again.
    confirm_cost = forms.IntegerField(
        min_value=0,
        required=False,
        error_messages={'invalid': 'Confirm the cost.', 'min_value': 'Confirm the cost.'},
    )


class ExportCodeForm(ExportConfirmForm):
    #: Typed with spaces or hyphens often (`123 456`): cleaned by `code.clean_code`; the length
    #: here is only generous bound.
    code = forms.CharField(required=False, max_length=CODE_MAX_LENGTH * 2, strip=True)
