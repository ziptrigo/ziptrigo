"""What the account export refuses with. `core` can't import billing, so "not enough credits" is
its own error here (`create_export` turns the exception billing registered into it). Every one is
a `ValidationError`, so a caller that handles those handles these; the views catch them by class,
never by text."""

from django.core.exceptions import ValidationError


class ExportsOffError(ValidationError):
    """No storage is registered (or the bucket is not set up here): the feature is off."""

    MESSAGE = "Downloading your data isn't available on this site right now."

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


class NotEnoughCreditsError(ValidationError):
    """The files cost more than the balance. Nothing was charged."""

    MESSAGE = "You don't have enough credits for the files."

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


class ExportQuotaError(ValidationError):
    """Three exports were started in the last 30 days. `retry_after` is the seconds until the next
    one is allowed (the oldest of them leaves the rolling window)."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CodeError(ValidationError):
    """The emailed code could not be sent or was not accepted (a message safe to show)."""


class CodeCooldownError(CodeError):
    """A code was sent a moment ago: `retry_after` seconds until another can be."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            'A code was sent a moment ago. Check your inbox, or ask for another in '
            f'{retry_after} second{"" if retry_after == 1 else "s"}.'
        )
        self.retry_after = retry_after
