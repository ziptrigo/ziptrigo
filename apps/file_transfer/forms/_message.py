"""The message box of the send forms."""

from django import forms
from django.utils.text import normalize_newlines


class MessageField(forms.CharField):
    """A `CharField` whose `max_length` counts a line break once, as the text box does: a plain
    form post sends `\\r\\n`."""

    def to_python(self, value):
        return normalize_newlines(super().to_python(value))
