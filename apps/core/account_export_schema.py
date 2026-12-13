"""Small builders for the JSON Schemas an `AccountExporter`'s record types carry (issue #416), so a
schema is a few readable lines instead of nested dicts. Every builder returns a plain dict
(JSON Schema 2020-12): `nullable=True` allows `null`; `obj` closes the object
(`additionalProperties: false`) and, unless told otherwise, requires every property: an exporter
writes every key of its record, with `None` for "none" (the XLSX columns are the properties, in
order, so a record never leaves one out).
"""

from collections.abc import Mapping, Sequence
from typing import Any

Schema = dict[str, Any]


def _typed(kind: str, nullable: bool, **extra: Any) -> Schema:
    schema: Schema = {'type': [kind, 'null'] if nullable else kind}
    schema.update({key: value for key, value in extra.items() if value is not None})
    return schema


def string(
    *,
    nullable: bool = False,
    format: str | None = None,
    enum: Sequence[str] | None = None,
    description: str | None = None,
) -> Schema:
    schema = _typed('string', nullable, format=format, description=description)
    if enum is not None:
        schema['enum'] = [*enum, None] if nullable else list(enum)
    return schema


def uuid(*, nullable: bool = False, description: str | None = None) -> Schema:
    return string(nullable=nullable, format='uuid', description=description)


def datetime(*, nullable: bool = False, description: str | None = None) -> Schema:
    """An ISO 8601 instant (`2026-12-13T09:30:00+00:00`)."""
    return string(nullable=nullable, format='date-time', description=description)


def date(*, nullable: bool = False, description: str | None = None) -> Schema:
    return string(nullable=nullable, format='date', description=description)


def integer(*, nullable: bool = False, description: str | None = None) -> Schema:
    return _typed('integer', nullable, description=description)


def number(*, nullable: bool = False, description: str | None = None) -> Schema:
    return _typed('number', nullable, description=description)


def boolean(*, nullable: bool = False, description: str | None = None) -> Schema:
    return _typed('boolean', nullable, description=description)


def array(items: Schema, *, description: str | None = None) -> Schema:
    schema: Schema = {'type': 'array', 'items': items}
    if description:
        schema['description'] = description
    return schema


def free_object(*, nullable: bool = False, description: str | None = None) -> Schema:
    """An object whose keys are not fixed (an activity entry's data, a saved filter's params)."""
    return _typed('object', nullable, description=description)


def obj(
    properties: Mapping[str, Schema],
    *,
    required: Sequence[str] | None = None,
    description: str | None = None,
    nullable: bool = False,
) -> Schema:
    schema: Schema = {
        'type': ['object', 'null'] if nullable else 'object',
        'properties': dict(properties),
        'required': list(properties) if required is None else list(required),
        'additionalProperties': False,
    }
    if description:
        schema['description'] = description
    return schema
