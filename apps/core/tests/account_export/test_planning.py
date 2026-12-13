"""Planning, charging and creating an account export (issue #416)."""

from dataclasses import replace

import pytest
from django.db import IntegrityError

from apps.billing.models import CreditTransaction
from apps.billing.services import InsufficientCreditsError, add_credits, get_balance
from apps.core import account_export as registry
from apps.core.models import AccountExport, AccountExportItem, AccountExportPart, CoreSettings
from apps.core.models.exports import ExportStatus
from apps.core.services.account_export import planning
from apps.core.services.account_export import storage as export_storage
from apps.core.services.account_export.errors import ExportsOffError, NotEnoughCreditsError
from apps.core.services.account_export.options import ExportOptions
from apps.core.services.export_errors import ExportCostChangedError, ExportInProgressError

from .support import FakeFile, make_files_exporter

pytestmark = [pytest.mark.django_db]


def files_options(*apps, **kw) -> ExportOptions:
    return ExportOptions(files=True, apps=tuple(apps), **kw)


@pytest.fixture
def two_apps(bucket, only_core_exporters):
    one = make_files_exporter(
        'one',
        bucket,
        [FakeFile('a', 'a.txt', b'1' * 10), FakeFile('b', 'b.txt', b'2' * 20)],
        price=3,
    )
    two = make_files_exporter('two', bucket, [FakeFile('c', 'c.txt', b'3' * 30)], price=5)
    with registry.registered(*only_core_exporters, one, two):
        yield one, two


class TestTheQuote:
    def test_a_data_only_export_is_free_and_one_zip(self, funded, two_apps):
        quote = planning.quote_export(funded, ExportOptions())
        assert (quote.file_count, quote.total_bytes, quote.part_count, quote.cost) == (0, 0, 1, 0)
        assert quote.apps == ()  # files not ticked: nothing is read
        assert quote.retention_days == 7 and quote.part_bytes == 1024**3

    def test_every_app_with_files_is_listed_when_files_are_ticked_ticked_or_not(
        self, funded, two_apps
    ):
        quote = planning.quote_export(funded, files_options('two'))
        rows = {row.label: row for row in quote.apps}
        assert rows['one'].file_count == 2 and rows['one'].total_bytes == 30
        assert rows['one'].cost == 6 and rows['one'].selected is False
        assert rows['two'].cost == 5 and rows['two'].selected is True
        assert (quote.file_count, quote.cost, quote.balance) == (1, 5, 1000)
        assert quote.affordable

    def test_a_balance_short_of_the_cost_is_not_affordable(self, user, two_apps):
        add_credits(user, 4, description='x', source='t')
        quote = planning.quote_export(user, files_options('one', 'two'))
        assert quote.cost == 11 and not quote.affordable

    def test_only_the_wanted_kinds_are_planned(self, funded, bucket, only_core_exporters):
        shop = make_files_exporter(
            'shop',
            bucket,
            [FakeFile('a', 'a.txt', b'1'), FakeFile('o', 'o.txt', b'2', kind='original')],
            price=1,
        )
        with registry.registered(*only_core_exporters, shop):
            both = planning.quote_export(funded, files_options('shop', originals=True))
            current = planning.quote_export(funded, files_options('shop'))
            originals = planning.quote_export(
                funded, files_options('shop', current=False, originals=True)
            )
        assert (both.file_count, current.file_count, originals.file_count) == (2, 1, 1)

    def test_the_zips_follow_the_part_size_setting(self, funded, two_apps):
        CoreSettings.objects.update_or_create(pk=1, defaults={'account_export_part_bytes': 45})
        quote = planning.quote_export(funded, files_options('one', 'two'))
        assert quote.part_count == 2 and quote.part_bytes == 45

    def test_an_app_without_storage_is_listed_as_unavailable_and_left_out(
        self, funded, bucket, only_core_exporters
    ):
        down = make_files_exporter('down', bucket, [FakeFile('a', 'a', b'1')], available=False)
        with registry.registered(*only_core_exporters, down):
            prepared = planning.prepare_export(funded, files_options('down'))
        assert prepared.quote.apps[0].available is False
        assert prepared.options.unavailable == ('down',) and prepared.quote.file_count == 0

    def test_a_planning_hook_that_raises_leaves_that_app_out_without_failing_the_rest(
        self, funded, bucket, only_core_exporters, caplog
    ):
        good = make_files_exporter('good', bucket, [FakeFile('a', 'a', b'1')], price=1)

        def boom(user, choices):
            raise RuntimeError('planner broke')

        bad = replace(make_files_exporter('bad', bucket, [], price=1), plan_files=boom)
        with registry.registered(*only_core_exporters, bad, good):
            prepared = planning.prepare_export(funded, files_options('bad', 'good'))
        assert [row.label for row in prepared.quote.apps if row.available] == ['good']
        assert prepared.options.unavailable == ('bad',) and prepared.quote.cost == 1
        assert 'planner broke' in caplog.text

    def test_paths_are_cleaned_unique_and_under_the_apps_folder(
        self, funded, bucket, only_core_exporters
    ):
        files = [
            FakeFile('1', 'x/../../y/..', b'1'),
            FakeFile('2', '/abs/olute.txt', b'2'),
            FakeFile('3', 'dir\\win.txt', b'3'),
            FakeFile('4', 'same.txt', b'4'),
            FakeFile('5', 'SAME.txt', b'5'),
            FakeFile('6', 'CON.txt', b'6'),
        ]
        shop = make_files_exporter('shop', bucket, files, price=0)
        with registry.registered(*only_core_exporters, shop):
            prepared = planning.prepare_export(funded, files_options('shop'))
        paths = [file.path for file in prepared.files]
        assert all(path.startswith('shop/files/') for path in paths)
        assert not [path for path in paths if '..' in path or '\\' in path or '//' in path]
        assert len({path.casefold() for path in paths}) == 6
        assert 'shop/files/abs/olute.txt' in paths and 'shop/files/dir/win.txt' in paths

    @pytest.mark.parametrize(
        'path',
        ['shop.xlsx', 'files.json', 'schemas/files.schema.json', 'manifest.json', 'README.txt'],
    )
    def test_a_stored_file_is_under_files_whatever_it_is_called(
        self, funded, bucket, only_core_exporters, path
    ):
        """An app can't name a stored file like a generated one: it is always in `files/`."""
        shop = make_files_exporter('shop', bucket, [FakeFile('1', path, b'1')], price=0)
        with registry.registered(*only_core_exporters, shop):
            prepared = planning.prepare_export(funded, files_options('shop'))
        assert [file.path for file in prepared.files] == [f'shop/files/{path}']


class TestRefusals:
    def test_the_feature_is_off_without_storage(self, funded, two_apps):
        export_storage.set_storage(None)
        with pytest.raises(ExportsOffError):
            planning.check_export(funded, ExportOptions())
        with pytest.raises(ExportsOffError):
            planning.create_export(funded, ExportOptions())

    def test_one_at_a_time(self, funded, two_apps):
        planning.create_export(funded, ExportOptions())
        with pytest.raises(ExportInProgressError):
            planning.check_export(funded, ExportOptions())
        with pytest.raises(ExportInProgressError):
            planning.create_export(funded, ExportOptions())

    def test_the_constraint_decides_a_race(self, funded, two_apps, monkeypatch):
        planning.create_export(funded, ExportOptions())
        monkeypatch.setattr(planning, '_refuse_early', lambda user: None)
        # The second insert hits the partial unique constraint.
        with pytest.raises(ExportInProgressError):
            planning.create_export(funded, ExportOptions())
        assert AccountExport.objects.filter(status=ExportStatus.BUILDING).count() == 1

    def test_two_exports_can_follow_one_another(self, funded, two_apps):
        first = planning.create_export(funded, ExportOptions())
        AccountExport.objects.filter(pk=first.pk).update(status=ExportStatus.READY)
        planning.create_export(funded, ExportOptions())
        assert AccountExport.objects.count() == 2

    def test_a_different_cost_is_refused_with_the_real_one_and_nothing_charged(
        self, funded, two_apps
    ):
        with pytest.raises(ExportCostChangedError) as raised:
            planning.create_export(funded, files_options('one'), expected_cost=1)
        assert raised.value.quote == 6
        assert not AccountExport.objects.exists() and get_balance(funded) == 1000
        # `None` accepts whatever it is, for a caller with no one to ask.
        planning.create_export(funded, files_options('one'), expected_cost=None)
        assert get_balance(funded) == 994

    def test_a_balance_that_cannot_pay_is_refused_before_anything_is_written(self, user, two_apps):
        add_credits(user, 10, description='x', source='t')
        with pytest.raises(NotEnoughCreditsError):
            planning.check_export(user, files_options('one', 'two'), expected_cost=11)
        with pytest.raises(NotEnoughCreditsError):
            planning.create_export(user, files_options('one', 'two'), expected_cost=11)
        assert not AccountExport.objects.exists() and get_balance(user) == 10

    def test_a_file_added_after_the_user_confirmed_changes_the_cost_so_nothing_is_charged(
        self, funded, bucket, only_core_exporters
    ):
        files = [FakeFile('a', 'a', b'1')]
        shop = make_files_exporter('shop', bucket, files, price=2)
        with registry.registered(*only_core_exporters, shop):
            options = files_options('shop')
            prepared = planning.check_export(funded, options, expected_cost=2)
            files.append(FakeFile('b', 'b', b'2', key='shop/b'))
            bucket.put('shop/b', b'2')
            with pytest.raises(ExportCostChangedError) as raised:
                planning.create_export(funded, options, expected_cost=2, prepared=prepared)
        assert raised.value.quote == 4
        assert not AccountExport.objects.exists() and get_balance(funded) == 1000

    def test_a_free_change_is_planned_again_and_used(self, funded, bucket, only_core_exporters):
        files = [FakeFile('a', 'a', b'1')]
        shop = make_files_exporter('shop', bucket, files, price=0)
        with registry.registered(*only_core_exporters, shop):
            options = files_options('shop')
            prepared = planning.prepare_export(funded, options)
            files.append(FakeFile('b', 'b', b'2', key='shop/b'))
            bucket.put('shop/b', b'2')
            export = planning.create_export(funded, options, expected_cost=0, prepared=prepared)
        assert export.file_count == 2 and export.items.count() == 2


class TestCharging:
    def test_each_app_charges_its_own_files_at_its_own_price_in_the_ledger(self, funded, two_apps):
        export = planning.create_export(funded, files_options('one', 'two'), expected_cost=11)
        assert export.charged_credits == 11 and export.price_per_file == 0
        assert export.charges == {
            'one': {'files': 2, 'price_per_file': 3, 'credits': 6},
            'two': {'files': 1, 'price_per_file': 5, 'credits': 5},
        }
        ledger = {
            tx.source: (tx.amount, tx.description)
            for tx in CreditTransaction.objects.filter(user=funded, amount__lt=0)
        }
        assert ledger == {
            'one': (-6, 'Data export: 2 One file(s)'),
            'two': (-5, 'Data export: 1 Two file(s)'),
        }

    def test_a_free_app_charges_nothing_and_writes_no_ledger_line(
        self, funded, bucket, only_core_exporters
    ):
        free = make_files_exporter('free', bucket, [FakeFile('a', 'a', b'1')], price=0)
        with registry.registered(*only_core_exporters, free):
            export = planning.create_export(funded, files_options('free'))
        assert export.charges == {} and export.charged_credits == 0
        assert not CreditTransaction.objects.filter(user=funded, amount__lt=0).exists()

    def test_it_is_all_or_nothing_across_apps(self, funded, bucket, only_core_exporters):
        one = make_files_exporter('one', bucket, [FakeFile('a', 'a', b'1')], price=3)

        def refuse(user, credits, description):
            raise InsufficientCreditsError('Insufficient credits')

        two = replace(
            make_files_exporter('two', bucket, [FakeFile('b', 'b', b'2')], price=5), charge=refuse
        )
        with registry.registered(*only_core_exporters, one, two):
            with pytest.raises(NotEnoughCreditsError):
                planning.create_export(funded, files_options('one', 'two'))
        # The first app's charge went back with the rolled-back transaction, and nothing was made.
        assert get_balance(funded) == 1000
        assert not CreditTransaction.objects.filter(user=funded, amount__lt=0).exists()
        assert not AccountExport.objects.exists() and not AccountExportItem.objects.exists()
        assert not AccountExportPart.objects.exists()

    def test_another_failure_of_a_charge_is_not_swallowed_and_changes_nothing(
        self, funded, bucket, only_core_exporters
    ):
        def explode(user, credits, description):
            raise RuntimeError('ledger down')

        shop = replace(
            make_files_exporter('shop', bucket, [FakeFile('a', 'a', b'1')], price=2), charge=explode
        )
        with registry.registered(*only_core_exporters, shop):
            with pytest.raises(RuntimeError, match='ledger down'):
                planning.create_export(funded, files_options('shop'))
        assert not AccountExport.objects.exists()

    def test_the_rows_are_written_with_the_plan(self, funded, two_apps):
        export = planning.create_export(funded, files_options('one', 'two'))
        assert export.file_count == 3 and export.total_bytes == 60 and export.part_count == 1
        assert export.status == ExportStatus.BUILDING
        assert export.options['apps'] == ['one', 'two'] and export.options['files'] is True
        items = {item.ref: item for item in export.items.all()}
        assert items['c'].app == 'two' and items['c'].file_key == 'two/c'
        assert items['c'].path == 'two/files/c.txt' and items['c'].size_bytes == 30
        assert items['c'].kind == 'current' and items['c'].sha256 == ''
        part = export.parts.get()
        assert part.key == f'transfers/account-exports/{funded.pk}/{export.pk}/part-01.zip'
        assert part.file_count == 3 and part.built_at is None

    def test_the_build_is_queued_on_commit(
        self, funded, two_apps, django_capture_on_commit_callbacks
    ):
        with django_capture_on_commit_callbacks() as callbacks:
            planning.create_export(funded, ExportOptions())
        assert len(callbacks) == 1


class TestModels:
    @pytest.mark.parametrize(
        ('model', 'names'),
        [
            (
                AccountExport,
                [
                    'status',
                    'file_count',
                    'total_bytes',
                    'part_count',
                    'price_per_file',
                    'charged_credits',
                    'refunded_credits',
                    'skipped_count',
                    'attempts',
                    'last_error',
                    'options',
                    'charges',
                ],
            ),
            (AccountExportPart, ['size_bytes', 'file_count']),
            (AccountExportItem, ['size_bytes', 'skipped', 'app', 'kind', 'ref', 'sha256']),
            (CoreSettings, ['account_export_part_bytes', 'account_export_retention_days']),
        ],
    )
    def test_every_new_column_has_a_database_default(self, model, names):
        from django.db.models import NOT_PROVIDED

        for name in names:
            assert model._meta.get_field(name).db_default is not NOT_PROVIDED, name

    def test_one_building_export_per_user_is_a_database_constraint(self, funded):
        AccountExport.objects.create(user=funded)
        with pytest.raises(IntegrityError):
            AccountExport.objects.create(user=funded)

    def test_the_settings_bounds(self):
        from django.core.exceptions import ValidationError

        row = CoreSettings.load()
        for field, bad in (
            ('account_export_part_bytes', 1024),
            ('account_export_part_bytes', 1024**3 + 1),
            ('account_export_retention_days', 0),
            ('account_export_retention_days', 31),
        ):
            with pytest.raises(ValidationError):
                CoreSettings._meta.get_field(field).run_validators(bad)  # ty: ignore[missing-attribute]
        assert row.account_export_retention_days == 7
        assert row.account_export_part_bytes == 1024**3
