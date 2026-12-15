from typing import Annotated, Literal

from pydantic import BaseModel, EmailStr, Field, StrictBool, field_validator

from ..validators import UNKNOWN_TIMEZONE_MESSAGE, is_valid_timezone

#: `User.name`'s `max_length` (a test keeps the two equal).
NAME_MAX_LENGTH = 255

#: A product label in a request (`app_order`, `hidden_apps`) and how many a list may hold: far
#: more than there are products, so an unknown label is ignored rather than refused, but a body
#: can't be padded.
APP_LABEL_MAX_LENGTH = 64
APP_LIST_MAX_ITEMS = 100
AppLabel = Annotated[str, Field(max_length=APP_LABEL_MAX_LENGTH)]

#: The colour themes and the colour schemes the site offers (`User.THEME_CHOICES`, the ids of
#: `apps.core.color_schemes.CHOICES`), spelled out so the OpenAPI document lists them as an `enum`;
#: a test compares both with their sources, so a new scheme can't be forgotten here.
Theme = Literal['system', 'light', 'dark']
ColorScheme = Literal['sage', 'honey', 'ember', 'sky', 'midnight', 'lagoon', 'plum', 'graphite']


class AccountSchema(BaseModel):
    """The current user's account, as `GET /api/account` returns it."""

    id: str
    name: str
    email: str
    # An IANA name, or `""` while none is set (treated as UTC).
    timezone: str
    # How the site writes this user's dates and times (issue #245).
    date_format: Literal['mdy', 'dmy']
    time_format: Literal['12h', '24h']
    # The appearance the user chose on the account page (issue #424). Always a valid value: one
    # that is stored but no longer offered reads as the default.
    theme: Theme = Field(
        description='The colour theme: `system` (follow the device), `light` or `dark`.'
    )
    color_scheme: ColorScheme = Field(
        description=(
            'The colour scheme (accent and neutrals), independent of light and dark; `sage` is '
            'the default. A closed list: a scheme added to the site is a breaking change, so '
            'clients with a strict enum must ship support for it before the API adds it.'
        )
    )
    high_contrast: bool = Field(
        description='Whether high contrast is on: stronger text and borders in every scheme.'
    )
    # The apps the user has chosen to see (issue #425; the account page's "Apps" section): the
    # product labels (`todo`, `notes`, `receipts`, ...) in the user's order, and the ones switched
    # off. Only registered products, each once. Both empty = never chosen: use the registry order
    # with every app on. A registered product missing from `app_order` (added since the user
    # saved) counts as last and on.
    app_order: list[str] = Field(
        description=(
            'Product labels (`todo`, `notes`, `receipts`, ...) in the order the user wants their '
            'apps. Only registered products, each once. `[]` while the user never chose: use the '
            'registry order. A registered product missing from the list (added since the user '
            'saved) counts as last and on.'
        )
    )
    hidden_apps: list[str] = Field(
        description=(
            'The product labels the user has switched off. Only registered products, each once. '
            '`[]` while the user never chose: every app is on. A switched-off app leaves the web '
            'menu and the home page; nothing in it is deleted.'
        )
    )


class AccountUpdateRequest(BaseModel):
    """Schema for updating user account information."""

    # A longer value is a 422 here rather than a database error (a 500) on Postgres.
    name: str | None = Field(None, max_length=NAME_MAX_LENGTH)
    email: EmailStr | None = None
    # Required to change the email (a bearer token alone must not be able to move the account to
    # another address); ignored otherwise.
    current_password: str | None = None
    # An IANA zone name (`Europe/Lisbon`), or `""` to clear it. Not security-relevant, so it needs
    # no password. An unknown name is a 422.
    timezone: str | None = None
    # The date order (`mdy` or `dmy`) and clock (`12h` or `24h`) the site writes dates and times
    # in (issue #245). Not security-relevant, so no password; an unknown value is a 422.
    date_format: Literal['mdy', 'dmy'] | None = None
    time_format: Literal['12h', '24h'] | None = None
    # The appearance settings (issue #424), as the account page's Appearance section saves them.
    # Not security-relevant, so no password. Left out or `null` = unchanged (`high_contrast`
    # `false` turns it off); an unknown theme or colour scheme is a 422.
    theme: Theme | None = Field(
        None, description='The colour theme. Left out or `null`: unchanged.'
    )
    color_scheme: ColorScheme | None = Field(
        None, description='The colour scheme. Left out or `null`: unchanged.'
    )
    # `StrictBool`: only JSON `true` / `false` (or `null`); `"yes"`, `1` and the like are a 422
    # rather than being coerced.
    high_contrast: StrictBool | None = Field(
        None, description='High contrast on or off. Left out or `null`: unchanged.'
    )
    # Which apps the user sees and in what order (issue #425), as `GET /api/account` shows them.
    # Not security-relevant, so no password. Left out or `null` = unchanged. A label that is not a
    # registered product is ignored (never an error) and a repeat counts once. `app_order` is the
    # order (a registered product it leaves out goes last, in registry order, so `[]` means the
    # registry order); `hidden_apps` is exactly the apps switched off, whether or not they are in
    # `app_order`, and a product in neither list is shown. Sent alone, `app_order` keeps the apps
    # that are switched off and `hidden_apps` keeps the order.
    app_order: list[AppLabel] | None = Field(
        None,
        max_length=APP_LIST_MAX_ITEMS,
        description=(
            'The order of the apps, as product labels. Left out or `null`: unchanged. A label '
            'that is not a registered product is ignored, and a repeat counts once. A registered '
            'product the list leaves out goes last, in registry order, so `[]` means the registry '
            'order. At most 100 labels of at most 64 characters each; more or longer is a 422. '
            'Sent alone it keeps the apps already switched off.'
        ),
    )
    hidden_apps: list[AppLabel] | None = Field(
        None,
        max_length=APP_LIST_MAX_ITEMS,
        description=(
            'The apps switched off, as product labels: exactly these, whether or not they are in '
            '`app_order`; a product in neither list is shown. Left out or `null`: unchanged. '
            'Unknown labels are ignored. At most 100 labels of at most 64 characters each; more or '
            'longer is a 422. Sent alone it keeps the current order.'
        ),
    )

    @field_validator('timezone')
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is not None and not is_valid_timezone(value):
            raise ValueError(UNKNOWN_TIMEZONE_MESSAGE)
        return value


class AccountUpdateResponse(BaseModel):
    """Response schema for account update."""

    message: str
    user: dict
