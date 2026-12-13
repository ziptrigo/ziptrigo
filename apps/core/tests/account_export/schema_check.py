"""A small JSON Schema checker for the exporters' schemas (issue #416): the subset
`apps.core.account_export_schema` builds (type, properties, required, additionalProperties, items,
enum, format), so the tests can check that what an exporter writes matches the schema it ships
without a new dependency. `check_schema` also checks the schema is well formed in that subset."""

import uuid
from datetime import date, datetime
from typing import Any

_TYPES = {'object', 'array', 'string', 'integer', 'number', 'boolean', 'null'}
_KEYS = {
    '$schema',
    'title',
    'description',
    'type',
    'properties',
    'required',
    'additionalProperties',
    'items',
    'enum',
    'format',
}


def check_schema(schema: dict[str, Any], path: str = '$') -> list[str]:
    """What is wrong with the schema itself (an empty list: nothing)."""
    problems = []
    for key in schema:
        if key not in _KEYS:
            problems.append(f'{path}: unknown keyword {key}')
    types = schema.get('type')
    if types is None:
        problems.append(f'{path}: no type')
    else:
        for kind in [types] if isinstance(types, str) else types:
            if kind not in _TYPES:
                problems.append(f'{path}: bad type {kind}')
    for name, sub in schema.get('properties', {}).items():
        problems += check_schema(sub, f'{path}.{name}')
    if 'items' in schema:
        problems += check_schema(schema['items'], f'{path}[]')
    properties = schema.get('properties', {})
    for name in schema.get('required', []):
        if name not in properties:
            problems.append(f'{path}: required {name} is not a property')
    return problems


def _is(value: Any, kind: str) -> bool:
    return {
        'object': lambda v: isinstance(v, dict),
        'array': lambda v: isinstance(v, list),
        'string': lambda v: isinstance(v, str),
        'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
        'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        'boolean': lambda v: isinstance(v, bool),
        'null': lambda v: v is None,
    }[kind](value)


def _format_ok(value: str, fmt: str) -> bool:
    try:
        if fmt == 'uuid':
            uuid.UUID(value)
        elif fmt == 'date-time':
            datetime.fromisoformat(value)
        elif fmt == 'date':
            date.fromisoformat(value)
        elif fmt == 'email':
            return '@' in value
    except ValueError:
        return False
    return True


def validate(instance: Any, schema: dict[str, Any], path: str = '$') -> list[str]:
    """What is wrong with `instance` against `schema` (an empty list: it is valid)."""
    problems: list[str] = []
    types = schema.get('type')
    kinds = [types] if isinstance(types, str) else list(types or [])
    if kinds and not any(_is(instance, kind) for kind in kinds):
        return [f'{path}: {instance!r} is not {"/".join(kinds)}']
    if 'enum' in schema and instance not in schema['enum']:
        problems.append(f'{path}: {instance!r} is not one of {schema["enum"]}')
    if (
        isinstance(instance, str)
        and 'format' in schema
        and not _format_ok(instance, schema['format'])
    ):
        problems.append(f'{path}: {instance!r} is not a {schema["format"]}')
    if isinstance(instance, dict):
        properties = schema.get('properties', {})
        for name in schema.get('required', []):
            if name not in instance:
                problems.append(f'{path}: {name} is missing')
        for name, value in instance.items():
            if name in properties:
                problems += validate(value, properties[name], f'{path}.{name}')
            elif schema.get('additionalProperties') is False:
                problems.append(f'{path}: {name} is not in the schema')
    if isinstance(instance, list) and 'items' in schema:
        for index, item in enumerate(instance):
            problems += validate(item, schema['items'], f'{path}[{index}]')
    return problems
