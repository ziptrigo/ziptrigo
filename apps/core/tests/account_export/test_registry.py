"""The account export registry and its options (issue #416)."""

import pytest
from django.http import QueryDict

from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.products import get_products
from apps.core.services.account_export.options import (
    APPS_ERROR,
    FORMATS_ERROR,
    KINDS_ERROR,
    ExportOptions,
    parse_options,
)

from .schema_check import check_schema, validate

pytestmark = [pytest.mark.unit]

SCHEMA = s.obj({'id': s.string()})


def exporter(label='demo', **kwargs):
    return registry.AccountExporter(label=label, name=label.title(), **kwargs)


class TestRegistering:
    def test_an_exporter_is_registered_by_label_and_registering_again_replaces_it(self):
        with registry.registered():
            registry.register(exporter('one', warning='first'))
            registry.register(exporter('two'))
            registry.register(exporter('one', warning='second'))
            assert [e.label for e in registry.get_exporters()] == ['one', 'two']
            one = registry.get_exporter('one')
            assert one is not None and one.warning == 'second'
            assert registry.get_exporter('missing') is None

    def test_the_registry_is_put_back_after_a_block(self):
        before = [e.label for e in registry.get_exporters()]
        with registry.registered(exporter('temp')):
            assert [e.label for e in registry.get_exporters()] == ['temp']
        assert [e.label for e in registry.get_exporters()] == before

    @pytest.mark.parametrize('label', ['', 'Bad', '1x', 'a-b', 'x' * 70])
    def test_a_bad_label_is_refused(self, label):
        with pytest.raises(ValueError, match='label'):
            registry.register(exporter(label))

    def test_record_type_names_are_safe_file_names_and_unique(self):
        def records(context):
            return []

        with pytest.raises(ValueError, match='bad record type name'):
            registry.register(
                exporter(record_types=(registry.RecordType('../x', SCHEMA, records),))
            )
        with pytest.raises(ValueError, match='unique'):
            registry.register(
                exporter(
                    record_types=(
                        registry.RecordType('a', SCHEMA, records),
                        registry.RecordType('a', SCHEMA, records),
                    )
                )
            )

    def test_files_need_a_storage_and_a_charge_and_a_refund_together(self):
        plan = lambda user, choices: registry.FilesPlan([], 0)  # noqa: E731
        with pytest.raises(ValueError, match='needs storage'):
            registry.register(exporter(plan_files=plan))
        with pytest.raises(ValueError, match='charge and refund come together'):
            registry.register(exporter(charge=lambda *a: None))
        with pytest.raises(ValueError, match='files are charged'):
            registry.register(exporter(plan_files=plan, storage=lambda: object()))

    def test_exporters_with_files_are_those_that_plan_files(self):
        plan = lambda user, choices: registry.FilesPlan([], 0)  # noqa: E731
        noop = lambda *a: None  # noqa: E731
        with registry.registered(
            exporter('a'),
            exporter('b', plan_files=plan, storage=lambda: 1, charge=noop, refund=noop),
        ):
            assert [e.label for e in registry.exporters_with_files()] == ['b']

    def test_the_real_exporters_of_the_apps_that_have_one_are_registered(self):
        labels = [e.label for e in registry.get_exporters()]
        assert {'account', 'billing', 'notifications', 'feedback'} <= set(labels)

    def test_a_confirmer_only_acts_for_an_unconfirmed_user(self):
        class Person:
            def __init__(self, confirmed):
                self.email_confirmed = confirmed

        seen = []
        registry.set_email_confirmer(lambda user: seen.append(user) or True)
        try:
            assert registry.confirm_email(Person(True)) is False and not seen
            person = Person(False)
            assert registry.confirm_email(person) is True and seen == [person]
        finally:
            from apps.accounts.account_export import _confirm_email

            registry.set_email_confirmer(_confirm_email)

    def test_without_a_confirmer_nothing_is_confirmed(self):
        from apps.accounts.account_export import _confirm_email

        registry.set_email_confirmer(None)
        try:
            assert registry.confirm_email(type('P', (), {'email_confirmed': False})()) is False
        finally:
            registry.set_email_confirmer(_confirm_email)

    def test_billing_registers_the_balance_and_the_not_enough_exception(self):
        from apps.billing.services import InsufficientCreditsError

        credits = registry.get_credits()
        assert credits is not None and credits.insufficient is InsufficientCreditsError
        assert registry.insufficient_credits_error() is InsufficientCreditsError


# Every product that registers an exporter is no longer listed here. PR 3 of issue #416 (QR codes,
# file transfer, short URLs, World Time) writes the last ones and empties this list.
PENDING_PRODUCTS = frozenset({'qr_code', 'file_transfer', 'short_url', 'world_time'})


def test_every_product_registers_an_account_exporter_or_is_listed_as_pending():
    registered = {exporter.label for exporter in registry.get_exporters()}
    missing = {product.label for product in get_products()} - registered
    assert missing <= PENDING_PRODUCTS, (
        f'{sorted(missing - PENDING_PRODUCTS)} registered no account exporter: write one '
        '(apps.core.account_export) or, until its pull request lands, list it in PENDING_PRODUCTS'
    )
    # A product that has an exporter must come off the list, so the list only ever shrinks.
    assert not (PENDING_PRODUCTS & registered), (
        f'{sorted(PENDING_PRODUCTS & registered)} have an exporter now: remove them from '
        'PENDING_PRODUCTS'
    )


class TestSchemaBuilders:
    def test_nullable_types_and_enums(self):
        assert s.string(nullable=True) == {'type': ['string', 'null']}
        assert s.string(enum=['a', 'b']) == {'type': 'string', 'enum': ['a', 'b']}
        assert s.string(nullable=True, enum=['a'])['enum'] == ['a', None]
        assert s.datetime()['format'] == 'date-time' and s.uuid()['format'] == 'uuid'

    def test_an_object_is_closed_and_requires_every_property_unless_told(self):
        schema = s.obj({'a': s.integer(), 'b': s.boolean()}, required=['a'])
        assert schema['additionalProperties'] is False and schema['required'] == ['a']
        assert s.obj({'a': s.integer()})['required'] == ['a']

    def test_the_checker_finds_what_is_wrong(self):
        schema = s.obj({'id': s.uuid(), 'n': s.integer(nullable=True), 'tags': s.array(s.string())})
        assert not check_schema(schema)
        good = {'id': '9f2c3d1e-0000-4000-8000-000000000001', 'n': None, 'tags': ['x']}
        assert validate(good, schema) == []
        assert validate({**good, 'id': 'nope'}, schema)
        assert validate({**good, 'extra': 1}, schema)
        assert validate({'id': good['id']}, schema)
        assert validate({**good, 'tags': [1]}, schema)
        assert check_schema({'type': 'wat'})


class TestSpecialFolders:
    def test_user_text_is_one_folder_and_never_a_special_one(self):
        assert registry.folder_text('a/b\\c', 'x') == 'a_b_c'
        assert registry.folder_text('', 'fallback') == 'fallback'
        assert registry.folder_text('_Trash', 'x') == '_Trash (1)'
        assert registry.folder_text('_ORIGINALS.', 'x') == '_ORIGINALS (1)'  # cleaned first
        assert registry.folder_text('Trash', 'x') == 'Trash'
        assert registry.unreserved('_trash') == '_trash (1)'

    def test_the_special_folders_are_outermost_first(self):
        assert registry.special_folders(trashed=False, original=False) == []
        assert registry.special_folders(trashed=True, original=True) == ['_Trash', '_Originals']


class TestOptions:
    def parse(self, data=None, apps=('shop',), defaults=('shop',)):
        return parse_options(
            QueryDict(data or '', mutable=False), file_apps=apps, default_apps=defaults
        )

    def test_an_unposted_dialog_has_the_defaults(self):
        parsed = self.parse()
        assert parsed.valid and not parsed.posted
        assert parsed.options == ExportOptions(json=True, xlsx=False, files=False, current=True)

    def test_a_posted_form_means_an_absent_box_is_off(self):
        parsed = self.parse('options_posted=1&xlsx=1')
        assert parsed.options.json is False and parsed.options.xlsx is True

    def test_at_least_one_format(self):
        parsed = self.parse('options_posted=1')
        assert parsed.errors == {'json': [FORMATS_ERROR]}

    def test_files_need_a_kind_and_an_app(self):
        parsed = self.parse('options_posted=1&json=1&files=1&files_posted=1&file_app=shop')
        assert parsed.errors == {'file_current': [KINDS_ERROR]}
        parsed = self.parse('options_posted=1&json=1&files=1&files_posted=1&file_current=1')
        assert parsed.errors == {'file_app': [APPS_ERROR]}
        both = self.parse(
            'options_posted=1&json=1&files=1&files_posted=1&file_current=1&file_originals=1&file_app=shop'
        )
        assert both.valid and both.options.current and both.options.originals
        assert both.options.apps == ('shop',)

    def test_ticking_files_for_the_first_time_offers_the_usual_choices(self):
        # The choices under "Also download files" were not on the page that sent this: an absent
        # box is "not seen", so the defaults apply (current files, every app, no originals).
        parsed = self.parse('options_posted=1&json=1&files=1')
        assert parsed.valid
        assert parsed.options.current and not parsed.options.originals
        assert parsed.options.apps == ('shop',)
        # Once the section was on the page (`files_posted`), what is unticked is off.
        unticked = self.parse('options_posted=1&json=1&files=1&files_posted=1&file_originals=1')
        assert unticked.errors == {'file_app': [APPS_ERROR]}
        assert unticked.options.current is False

    def test_the_first_tick_offers_only_the_default_apps_whatever_was_posted(self):
        # An app left out of `default_apps` (one with a warning) is not taken from the request
        # either: only the form that showed its choices (`files_posted`) can select it.
        parsed = self.parse(
            'options_posted=1&json=1&files=1&file_app=shop&file_app=risky',
            apps=('shop', 'risky'),
            defaults=('shop',),
        )
        assert parsed.options.apps == ('shop',)
        only_risky = self.parse(
            'options_posted=1&json=1&files=1&file_app=risky', apps=('risky',), defaults=()
        )
        assert only_risky.errors == {'file_app': [APPS_ERROR]}
        shown = self.parse(
            'options_posted=1&json=1&files=1&files_posted=1&file_current=1&file_app=risky',
            apps=('risky',),
            defaults=(),
        )
        assert shown.valid and shown.options.apps == ('risky',)

    def test_files_choices_are_ignored_while_files_is_off(self):
        parsed = self.parse('options_posted=1&json=1&file_app=shop&file_originals=1')
        assert parsed.valid and parsed.options.apps == () and parsed.options.files is False

    def test_unknown_and_repeated_apps_are_dropped(self):
        parsed = self.parse(
            'options_posted=1&json=1&files=1&files_posted=1&file_current=1&file_app=shop&file_app=shop&file_app=ghost'
        )
        assert parsed.options.apps == ('shop',)
        only_ghost = self.parse(
            'options_posted=1&json=1&files=1&files_posted=1&file_current=1&file_app=ghost'
        )
        assert only_ghost.errors == {'file_app': [APPS_ERROR]}

    def test_it_takes_a_plain_dict_too(self):
        parsed = parse_options(
            {
                'options_posted': '1',
                'json': '1',
                'files': '1',
                'files_posted': '1',
                'file_current': '1',
                'file_app': ['a', 'b'],
            },
            file_apps=['a', 'b'],
        )
        assert parsed.options.apps == ('a', 'b')

    def test_the_options_round_trip_and_summarise_in_words(self):
        options = ExportOptions(
            json=True, xlsx=True, files=True, current=True, originals=True, apps=('shop',)
        )
        assert ExportOptions.from_dict(options.to_dict()) == options
        assert options.summary({'shop': 'Shop'}) == [
            'Formats: JSON and XLSX.',
            'Files: current files and kept originals, of Shop.',
        ]
        assert ExportOptions().summary() == ['Formats: JSON.', 'Files: not included.']
        assert ExportOptions.from_dict(None) == ExportOptions()
