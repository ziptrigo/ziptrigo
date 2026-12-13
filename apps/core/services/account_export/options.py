"""What the user chose in the "Download your data" dialog (issue #416): the formats (JSON, XLSX,
at least one), whether to also download files and which (what the apps show now, the kept
originals, at least one), and which apps' files.

`parse_options(data, defaults=...)` reads a GET or POST. A checkbox that is not ticked sends
nothing, so a form says it was submitted with the hidden `options_posted` field: without it
(the dialog's first opening) the defaults apply, with it an absent box means off. It returns the
options and the errors by input name, for the dialog to show under the control.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from apps.core.account_export import FileChoices

#: The hidden field every form of the dialog carries.
POSTED_FIELD = 'options_posted'
#: Sent by the "Which files" part of the dialog, which is only rendered while "Also download
#: files" is ticked. A form that ticks it for the first time does not have it yet: the choices
#: under it were not on the page, so an unticked box there means "not seen", not "off", and the
#: defaults apply (current files, the apps in `default_apps`).
FILES_POSTED_FIELD = 'files_posted'

FORMATS_ERROR = 'Choose at least one format: JSON, XLSX or both.'
KINDS_ERROR = 'Choose current files, kept originals or both.'
APPS_ERROR = 'Choose at least one app, or untick Also download files.'


@dataclass(frozen=True, slots=True)
class ExportOptions:
    json: bool = True
    xlsx: bool = False
    files: bool = False
    current: bool = True
    originals: bool = False
    apps: tuple[str, ...] = ()
    """The labels of the apps whose files are ticked (only read when `files`)."""

    unavailable: tuple[str, ...] = ()
    """Set when the export is created: ticked apps whose storage was not set up, left out."""

    @property
    def choices(self) -> FileChoices:
        return FileChoices(current=self.current, originals=self.originals)

    def to_dict(self) -> dict[str, Any]:
        return {
            'json': self.json,
            'xlsx': self.xlsx,
            'files': self.files,
            'current': self.current,
            'originals': self.originals,
            'apps': list(self.apps),
            'unavailable': list(self.unavailable),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> 'ExportOptions':
        data = data or {}
        return cls(
            json=bool(data.get('json', True)),
            xlsx=bool(data.get('xlsx', False)),
            files=bool(data.get('files', False)),
            current=bool(data.get('current', True)),
            originals=bool(data.get('originals', False)),
            apps=tuple(str(label) for label in data.get('apps', ())),
            unavailable=tuple(str(label) for label in data.get('unavailable', ())),
        )

    def summary(self, names: Mapping[str, str] | None = None) -> list[str]:
        """The choices in words, for the export's page."""
        formats = [name for name, on in (('JSON', self.json), ('XLSX', self.xlsx)) if on]
        lines = [f'Formats: {" and ".join(formats)}.']
        if self.files:
            kinds = [
                name
                for name, on in (
                    ('current files', self.current),
                    ('kept originals', self.originals),
                )
                if on
            ]
            apps = [(names or {}).get(label, label) for label in self.apps]
            lines.append(
                f'Files: {" and ".join(kinds)}' + (f', of {", ".join(apps)}.' if apps else '.')
            )
        else:
            lines.append('Files: not included.')
        return lines


@dataclass(slots=True)
class ParsedOptions:
    options: ExportOptions
    errors: dict[str, list[str]] = field(default_factory=dict)
    posted: bool = False

    @property
    def valid(self) -> bool:
        return not self.errors


def _on(data: Any, name: str) -> bool:
    return data.get(name, '') not in ('', '0', 'false', 'off')


def _getlist(data: Any, name: str) -> list[str]:
    if hasattr(data, 'getlist'):
        return list(data.getlist(name))
    value = data.get(name, [])
    return [value] if isinstance(value, str) else list(value)


def parse_options(
    data: Any,
    *,
    file_apps: Collection[str] = (),
    default_apps: tuple[str, ...] = (),
) -> ParsedOptions:
    """The options of a request (a `QueryDict`, or a dict whose `file_app` may be a list).
    `file_apps` are the labels of the apps that can have files: a posted label that is not one is
    ignored (a page rendered before an app changed), and an unposted dialog ticks `default_apps`."""
    posted = POSTED_FIELD in data
    if posted:
        json_on, xlsx_on = _on(data, 'json'), _on(data, 'xlsx')
        files_on = _on(data, 'files')
        current_on, originals_on = _on(data, 'file_current'), _on(data, 'file_originals')
    else:
        json_on, xlsx_on, files_on, current_on, originals_on = True, False, False, True, False
    chosen = [label for label in _getlist(data, 'file_app') if label]
    known = set(file_apps)
    apps = (
        tuple(dict.fromkeys(label for label in chosen if label in known))
        if posted
        else tuple(default_apps)
    )
    if posted and files_on and FILES_POSTED_FIELD not in data:
        # Just ticked: the choices below were not on the page. Offer the usual ones (the caller
        # leaves out of `default_apps` an app that must be ticked on purpose, like W-9 Tracker's
        # files, which hold taxpayer IDs: so no request that never showed its warning selects it).
        current_on, originals_on, apps = True, False, tuple(default_apps)

    errors: dict[str, list[str]] = {}
    if not (json_on or xlsx_on):
        errors['json'] = [FORMATS_ERROR]
    if files_on and not (current_on or originals_on):
        errors['file_current'] = [KINDS_ERROR]
    if files_on and not apps:
        errors['file_app'] = [APPS_ERROR]
    options = ExportOptions(
        json=json_on,
        xlsx=xlsx_on,
        files=files_on,
        current=current_on,
        originals=originals_on,
        apps=apps if files_on else (),
    )
    return ParsedOptions(options=options, errors=errors, posted=posted)
