"""Building an account export (issue #416): what the zips hold and how the build goes."""

import io
import json
import zipfile
from dataclasses import replace

import pytest
from openpyxl import load_workbook

from apps.billing.models import CreditTransaction
from apps.billing.services import get_balance
from apps.core import account_export as registry
from apps.core import account_export_schema as s
from apps.core.models import AccountExport, Notification
from apps.core.models.exports import ExportStatus
from apps.core.services.account_export import lifecycle

from .support import FakeFile, build_all, make_files_exporter, read_export, sha256, start

pytestmark = [pytest.mark.django_db]


class TestDataOnly:
    def test_one_zip_with_the_manifest_the_readme_and_every_apps_folder(
        self, funded, bucket, only_core_exporters
    ):
        export = start(funded)
        assert export.part_count == 1 and export.file_count == 0 and export.charged_credits == 0
        build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        built = read_export(bucket, export)
        assert {'manifest.json', 'README.txt'} <= set(built.names)
        folders = {name.split('/')[0] for name in built.names if '/' in name}
        assert folders == {'account', 'billing', 'notifications', 'feedback'}
        assert 'account/profile.json' in built.names
        assert 'account/schemas/profile.schema.json' in built.names
        assert 'billing/transactions.json' in built.names
        assert not [name for name in built.names if name.endswith('.xlsx')]

    def test_the_zip_is_named_in_the_owners_zone_and_is_a_valid_archive(
        self, funded, bucket, only_core_exporters
    ):
        funded.timezone = 'Pacific/Auckland'
        funded.save()
        export = start(funded)
        build_all(export)
        export.refresh_from_db()
        url, part = lifecycle.part_download(export, 1)
        assert url.startswith('https://fake-s3.test/transfers/account-exports/')
        assert bucket.get_urls[-1]['filename'].startswith('ziptrigo-data-')
        assert bucket.get_urls[-1]['filename'].endswith('.zip')
        with zipfile.ZipFile(io.BytesIO(bucket.objects[part.key])) as archive:
            assert archive.testzip() is None

    def test_the_manifest_lists_each_data_file_with_its_checksum_and_each_apps_time(
        self, funded, bucket, only_core_exporters
    ):
        export = start(funded)
        build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        manifest = built.manifest
        assert manifest['schema_version'] == registry.SCHEMA_VERSION
        assert manifest['user'] == {'id': str(funded.pk), 'email': funded.email}
        assert manifest['options']['formats'] == ['json']
        assert manifest['options']['files'] is None
        assert set(manifest['apps']) == {'account', 'billing', 'notifications', 'feedback'}
        for report in manifest['apps'].values():
            assert report['status'] == 'ok' and report['as_of']
        listed = {entry['path']: entry for entry in manifest['files']}
        assert listed['account/profile.json']['sha256'] == sha256(
            built.names['account/profile.json']
        )
        assert listed['account/profile.json']['size_bytes'] == len(
            built.names['account/profile.json']
        )
        # Every data file (not the manifest or README) is listed, and nothing else is.
        assert set(listed) == {
            name for name in built.names if name not in ('manifest.json', 'README.txt')
        }
        assert manifest['file_count'] == len(manifest['files'])
        assert manifest['parts'] == [{'number': 1, 'name': lifecycle.part_name(export, 1)}]

    def test_the_readme_says_what_is_in_it_and_what_is_held_back(
        self, funded, bucket, only_core_exporters
    ):
        export = start(funded)
        build_all(export)
        export.refresh_from_db()
        text = read_export(bucket, export).text('README.txt')
        assert 'Treat this export like a password' in text
        assert 'HELD BUT NOT EXPORTED' in text
        assert 'Your password' in text
        assert 'hashed' in text  # the abuse counters
        assert 'fingerprint' in text  # KnownEmail
        assert 'Account: your password hash' in text  # an app's own line

    def test_the_owner_is_told_in_app_and_by_email(
        self, funded, bucket, only_core_exporters, django_capture_on_commit_callbacks, mailoutbox
    ):
        with django_capture_on_commit_callbacks(execute=False) as queued:
            export = start(funded)
        assert queued  # the first part is queued on commit
        with django_capture_on_commit_callbacks(execute=True):
            build_all(export)
        notice = Notification.objects.get(user=funded, key=f'core_export:{export.pk}')
        assert notice.source == 'core'
        assert notice.title == 'Your data export is ready'
        assert notice.url == f'/account/export/{export.pk}/'
        assert '1 zip file' in notice.body and 'Available until' in notice.body


class TestFormats:
    def test_json_and_xlsx_hold_the_same_records(self, funded, bucket, only_core_exporters):
        CreditTransaction.objects.filter(user=funded).delete()
        funded.name = '=HYPERLINK("http://x","click")'
        funded.save()
        export = start(funded, json=True, xlsx=True)
        build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        workbook = load_workbook(io.BytesIO(built.names['account/account.xlsx']))
        assert workbook.sheetnames == [
            'profile',
            'delegations_given',
            'delegations_received',
            'delegation_log',
        ]
        sheet = workbook['profile']
        header = [cell.value for cell in sheet[1]]
        profile = built.json('account/profile.json')
        assert header == list(built.json('account/schemas/profile.schema.json')['properties'])
        row = dict(zip(header, [cell.value for cell in sheet[2]], strict=True))
        assert row['email'] == funded.email
        assert row['hidden_apps'] in ('', None)  # a list flattened into text
        # The formula guard: read as text, kept as typed (never a formula).
        name_cell = sheet[2][header.index('name')]
        assert name_cell.data_type == 's' and name_cell.value == funded.name
        assert profile['name'] == funded.name
        billing = load_workbook(io.BytesIO(built.names['billing/billing.xlsx']))
        assert billing.sheetnames == [
            'account',
            'transactions',
            'promo_redemptions',
            'welcome_credit',
        ]

    def test_xlsx_only_has_no_json_records_but_has_the_schemas(
        self, funded, bucket, only_core_exporters
    ):
        export = start(funded, json=False, xlsx=True)
        build_all(export)
        export.refresh_from_db()
        names = read_export(bucket, export).names
        assert not [
            name
            for name in names
            if name.endswith('.json') and '/schemas/' not in name and name != 'manifest.json'
        ]
        assert 'account/account.xlsx' in names
        assert 'account/schemas/profile.schema.json' in names

    def test_a_single_record_type_is_an_object_and_a_list_one_an_array(
        self, user, bucket, only_core_exporters
    ):
        export = start(user)
        build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        assert isinstance(built.json('account/profile.json'), dict)
        assert built.json('billing/transactions.json') == []
        assert built.json('notifications/notifications.json') == []
        assert built.json('billing/welcome_credit.json') is None

    def test_a_nested_value_becomes_its_json_text_in_the_sheet(self, funded, bucket):
        def records(context):
            yield {'id': 'a', 'tags': ['x', 'y'], 'nested': {'k': [1, 2]}}

        from apps.core import account_export_schema as s

        exporter = registry.AccountExporter(
            label='nest',
            name='Nest',
            record_types=(
                registry.RecordType(
                    name='things',
                    schema=s.obj(
                        {
                            'id': s.string(),
                            'tags': s.array(s.string()),
                            'nested': s.obj({'k': s.array(s.integer())}),
                        }
                    ),
                    records=records,
                ),
            ),
        )
        with registry.registered(exporter):
            export = start(funded, json=True, xlsx=True)
            build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        sheet = load_workbook(io.BytesIO(built.names['nest/nest.xlsx']))['things']
        assert [cell.value for cell in sheet[2]] == ['a', 'x, y', '{"k": [1, 2]}']
        assert built.json('nest/things.json') == [
            {'id': 'a', 'tags': ['x', 'y'], 'nested': {'k': [1, 2]}}
        ]


class TestEachAppIsIsolated:
    def test_a_record_type_that_raises_is_left_out_and_reported_without_failing_the_others(
        self, funded, bucket, only_core_exporters, caplog
    ):
        from apps.core import account_export_schema as s

        def broken(context):
            yield {'id': 'one'}
            raise RuntimeError('boom')

        def fine(context):
            yield {'id': 'ok'}

        schema = s.obj({'id': s.string()})
        shaky = registry.AccountExporter(
            label='shaky',
            name='Shaky',
            record_types=(
                registry.RecordType(name='broken', schema=schema, records=broken),
                registry.RecordType(name='fine', schema=schema, records=fine),
            ),
        )
        with registry.registered(*only_core_exporters, shaky):
            export = start(funded, json=True, xlsx=True)
            build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        built = read_export(bucket, export)
        assert 'shaky/broken.json' not in built.names  # nothing of it, not even half
        assert built.json('shaky/fine.json') == [{'id': 'ok'}]
        report = built.manifest['apps']['shaky']
        assert report['status'] == 'partial'
        assert report['records']['broken'] == {'status': 'failed'}
        assert report['records']['fine']['count'] == 1
        assert 'Shaky: "broken" could not be exported' in built.text('README.txt')
        assert built.manifest['apps']['account']['status'] == 'ok'
        assert load_workbook(io.BytesIO(built.names['shaky/shaky.xlsx'])).sheetnames == ['fine']
        assert 'boom' in caplog.text

    def test_an_extra_file_is_written_into_the_apps_folder(self, funded, bucket):
        exporter = registry.AccountExporter(
            label='notes_like',
            name='Notes like',
            extra_files=lambda context: [
                registry.ExtraFile('md/../My note.md', [b'# Hello\n', b'body']),
                registry.ExtraFile('plain.txt', b'bytes'),
            ],
        )
        with registry.registered(exporter):
            export = start(funded)
            build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        assert built.names['notes_like/md/My note.md'] == b'# Hello\nbody'
        assert built.names['notes_like/plain.txt'] == b'bytes'
        assert built.manifest['apps']['notes_like']['extra_files'] == 2

    def test_no_two_entries_of_the_zip_share_a_name_whatever_an_app_calls_its_files(
        self, funded, bucket, only_core_exporters
    ):
        """Generated names (`<name>.json`, `schemas/...`, `<label>.xlsx`) and an app's extra files
        and stored files can't collide: stored files are under `files/`, and an extra file's name
        that is already taken in the zip is numbered (extractors silently overwrite a duplicate)."""
        stored = [FakeFile('1', 'a.txt', b'stored'), FakeFile('2', 'tasks.json', b'stored-2')]
        clash = make_files_exporter('clash', bucket, stored, price=0)
        clash = replace(
            clash,
            record_types=(
                *clash.record_types,
                registry.RecordType(
                    name='tasks',
                    schema=s.obj({'id': s.string()}),
                    records=lambda c: [{'id': 'x'}],
                ),
            ),
            extra_files=lambda context: [
                registry.ExtraFile('tasks.json', b'extra-1'),
                registry.ExtraFile('schemas/tasks.schema.json', b'extra-2'),
                registry.ExtraFile('CLASH.xlsx', b'extra-3'),
                registry.ExtraFile('files/a.txt', b'extra-4'),
                registry.ExtraFile('dup.md', b'extra-5'),
                registry.ExtraFile('DUP.md', b'extra-6'),
                registry.ExtraFile('manifest.json', b'extra-7'),
            ],
        )
        with registry.registered(*only_core_exporters, clash):
            export = start(funded, files=True, apps=('clash',), xlsx=True)
            build_all(export)
        export.refresh_from_db()
        names = []
        for part in export.parts.order_by('number'):
            with zipfile.ZipFile(io.BytesIO(bucket.objects[part.key])) as archive:
                names += archive.namelist()
        assert len(names) == len({name.casefold() for name in names}), sorted(names)
        built = read_export(bucket, export)
        # The generated files kept their names and content; the extras were numbered.
        assert built.json('clash/tasks.json') == [{'id': 'x'}]
        assert built.names['clash/files/a.txt'] == b'stored'
        assert built.names['clash/files/tasks.json'] == b'stored-2'
        assert built.names['clash/tasks (1).json'] == b'extra-1'
        assert built.names['clash/schemas/tasks.schema (1).json'] == b'extra-2'
        assert built.names['clash/CLASH (1).xlsx'] == b'extra-3'
        assert built.names['clash/files/a (1).txt'] == b'extra-4'
        assert {built.names['clash/dup.md'], built.names['clash/DUP (1).md']} == {
            b'extra-5',
            b'extra-6',
        }
        assert built.names['clash/manifest.json'] == b'extra-7'  # the app's own folder
        assert built.manifest['file_count'] == len(built.manifest['files'])
        assert len({entry['path'].casefold() for entry in built.manifest['files']}) == len(
            built.manifest['files']
        )


class TestFiles:
    @pytest.fixture
    def shop(self, bucket):
        files = [
            FakeFile('r1', 'Acme/receipt.pdf', b'A' * 30),
            FakeFile('r2', 'Acme/receipt.pdf', b'B' * 40),  # the same path
            FakeFile('r3', 'ACME/Receipt.pdf', b'C' * 10),  # the same, ignoring case
            FakeFile('r4', '../../etc/passwd', b'D' * 5),  # an attempt to climb out
            FakeFile('o1', 'Acme/old.pdf', b'OLD', kind='original'),
        ]
        return make_files_exporter('shop', bucket, files, price=2)

    def test_files_are_copied_under_the_apps_folder_with_unique_safe_paths(
        self, funded, bucket, shop, only_core_exporters
    ):
        with registry.registered(*only_core_exporters, shop):
            export = start(funded, files=True, current=True, originals=True, apps=('shop',))
            assert export.file_count == 5 and export.charged_credits == 10
            build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        files = [
            name
            for name in built.names
            if name.startswith('shop/') and name.count('/') >= 2 and '/schemas/' not in name
        ]
        assert len(files) == 5
        assert all(name.startswith('shop/files/') for name in files)
        assert all('..' not in name for name in files)
        assert len({name.casefold() for name in files}) == 5  # unique ignoring case
        # The records find each file's path.
        listing = built.json('shop/files.json')
        paths = {item['ref']: item['path'] for item in listing}
        assert all(path for path in paths.values())
        for item in listing:
            assert f'shop/{item["path"]}' in built.names
        assert built.names[f'shop/{paths["r1"]}'] == b'A' * 30
        assert built.names[f'shop/{paths["o1"]}'] == b'OLD'

    def test_the_manifest_checksums_every_file_of_every_zip(
        self, funded, bucket, shop, only_core_exporters
    ):
        with registry.registered(*only_core_exporters, shop):
            export = start(funded, files=True, apps=('shop',))
            build_all(export)
        export.refresh_from_db()
        built = read_export(bucket, export)
        listed = {entry['path']: entry for entry in built.manifest['files']}
        stored = [
            entry
            for entry in built.manifest['files']
            if entry['app'] == 'shop' and entry['kind'] == 'current'
        ]
        assert len(stored) == 4
        for entry in stored:
            assert entry['sha256'] == sha256(built.names[entry['path']])
            assert entry['size_bytes'] == len(built.names[entry['path']])
        assert listed['account/profile.json']['kind'] == 'data'
        assert built.manifest['apps']['shop']['files'] == {'count': 4, 'skipped': 0}

    def test_current_and_originals_are_chosen_separately(
        self, funded, bucket, shop, only_core_exporters
    ):
        with registry.registered(*only_core_exporters, shop):
            only_originals = start(
                funded, files=True, current=False, originals=True, apps=('shop',)
            )
        assert only_originals.file_count == 1
        assert only_originals.items.get().kind == 'original'

    def test_only_the_ticked_apps_files_are_included_and_charged(
        self, funded, bucket, only_core_exporters
    ):
        one = make_files_exporter('one', bucket, [FakeFile('a', 'a.txt', b'1')], price=3)
        two = make_files_exporter('two', bucket, [FakeFile('b', 'b.txt', b'2')], price=5)
        balance = get_balance(funded)
        with registry.registered(*only_core_exporters, one, two):
            export = start(funded, files=True, apps=('two',))
        assert export.charges == {'two': {'files': 1, 'price_per_file': 5, 'credits': 5}}
        assert export.charged_credits == 5 and get_balance(funded) == balance - 5
        assert [item.app for item in export.items.all()] == ['two']
        spent = CreditTransaction.objects.filter(user=funded, amount__lt=0)
        assert [(tx.source, tx.amount) for tx in spent] == [('two', -5)]

    def test_parts_are_packed_by_size_and_part_one_is_built_last(
        self, funded, bucket, only_core_exporters, monkeypatch
    ):
        from apps.core.models import CoreSettings

        CoreSettings.objects.update_or_create(pk=1, defaults={'account_export_part_bytes': 100})
        files = [FakeFile(f'f{n}', f'f{n}.bin', bytes([n]) * 60) for n in range(1, 4)]
        shop = make_files_exporter('shop', bucket, files, price=0)
        order: list[int] = []
        original = lifecycle.engine.write_part

        def spy(kind, export, part):
            order.append(part.number)
            return original(kind, export, part)

        monkeypatch.setattr(lifecycle.engine, 'write_part', spy)
        with registry.registered(*only_core_exporters, shop):
            export = start(funded, files=True, apps=('shop',))
            assert export.part_count == 3
            build_all(export)
        export.refresh_from_db()
        assert order == [2, 3, 1]
        built = read_export(bucket, export)
        parts_of = {
            entry['path']: entry['part']
            for entry in built.manifest['files']
            if entry['app'] == 'shop' and entry['kind'] == 'current'
        }
        assert sorted(parts_of.values()) == [1, 2, 3]
        assert (
            'manifest.json'
            in zipfile.ZipFile(
                io.BytesIO(bucket.objects[export.parts.get(number=1).key])
            ).namelist()
        )
        assert (
            'manifest.json'
            not in zipfile.ZipFile(
                io.BytesIO(bucket.objects[export.parts.get(number=2).key])
            ).namelist()
        )
        assert 'came in 3 zip files' in built.text('README.txt')

    def test_a_file_that_vanished_is_skipped_and_its_apps_price_is_refunded(
        self, funded, bucket, only_core_exporters
    ):
        one = make_files_exporter(
            'one', bucket, [FakeFile('a', 'a.txt', b'1'), FakeFile('b', 'b.txt', b'2')], price=3
        )
        two = make_files_exporter('two', bucket, [FakeFile('c', 'c.txt', b'3')], price=5)
        with registry.registered(*only_core_exporters, one, two):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('one', 'two'))
            assert export.charged_credits == 11 and get_balance(funded) == balance - 11
            del bucket.objects['one/b']
            del bucket.objects['two/c']
            build_all(export)
        export.refresh_from_db()
        assert export.status == ExportStatus.READY
        assert export.skipped_count == 2 and export.refunded_credits == 3 + 5
        assert get_balance(funded) == balance - 3
        refunds = {
            tx.source: tx.amount
            for tx in CreditTransaction.objects.filter(user=funded, type='refund')
        }
        assert refunds == {'one': 3, 'two': 5}
        built = read_export(bucket, export)
        assert built.manifest['apps']['one']['files'] == {'count': 1, 'skipped': 1}
        listing = {item['ref']: item['path'] for item in built.json('one/files.json')}
        assert listing['a'] and listing['b'] is None  # the skipped file has no path

    def test_an_app_whose_storage_is_gone_since_it_was_planned_is_skipped_and_refunded(
        self, funded, bucket, only_core_exporters
    ):
        state = {'on': True}
        shop = make_files_exporter('shop', bucket, [FakeFile('a', 'a.txt', b'1')], price=4)
        shop = replace(shop, storage=lambda: bucket if state['on'] else None)
        with registry.registered(*only_core_exporters, shop):
            export = start(funded, files=True, apps=('shop',))
            state['on'] = False
            build_all(export)
        export.refresh_from_db()
        assert export.skipped_count == 1 and export.refunded_credits == 4

    def test_an_app_whose_storage_is_not_set_up_is_left_out_and_the_readme_says_so(
        self, funded, bucket, only_core_exporters
    ):
        down = make_files_exporter(
            'down', bucket, [FakeFile('a', 'a.txt', b'1')], price=4, available=False, name='Down'
        )
        with registry.registered(*only_core_exporters, down):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('down',))
            build_all(export)
        export.refresh_from_db()
        assert export.file_count == 0 and export.charged_credits == 0
        assert get_balance(funded) == balance
        assert export.options['unavailable'] == ['down']
        built = read_export(bucket, export)
        assert 'The files of Down' in built.text('README.txt')
        assert built.manifest['apps']['down']['files'] == {'status': 'unavailable'}

    def test_an_apps_warning_is_in_the_readme_only_when_its_files_are_ticked(
        self, funded, bucket, only_core_exporters
    ):
        shop = make_files_exporter(
            'shop',
            bucket,
            [FakeFile('a', 'a.pdf', b'1')],
            warning='These files hold full taxpayer IDs.',
        )
        with registry.registered(*only_core_exporters, shop):
            with_files = start(funded, files=True, apps=('shop',))
            build_all(with_files)
            AccountExport.objects.filter(pk=with_files.pk).update(status=ExportStatus.DELETED)
            without = start(funded)
            build_all(without)
        with_files.refresh_from_db()
        without.refresh_from_db()
        assert 'full taxpayer IDs' in read_export(bucket, with_files).text('README.txt')
        assert 'full taxpayer IDs' not in read_export(bucket, without).text('README.txt')

    def test_the_trash_is_flagged_by_the_apps_records_not_dropped_by_core(self, funded, bucket):
        from apps.core import account_export_schema as s

        exporter = registry.AccountExporter(
            label='binny',
            name='Binny',
            record_types=(
                registry.RecordType(
                    name='things',
                    schema=s.obj({'id': s.string(), 'deleted_at': s.datetime(nullable=True)}),
                    records=lambda c: [
                        {'id': 'a', 'deleted_at': None},
                        {'id': 'b', 'deleted_at': '2026-12-01T00:00:00+00:00'},
                    ],
                ),
            ),
        )
        with registry.registered(exporter):
            export = start(funded)
            build_all(export)
        export.refresh_from_db()
        assert len(read_export(bucket, export).json('binny/things.json')) == 2


class TestFailure:
    def test_a_build_that_keeps_failing_is_refunded_in_full_and_the_owner_told(
        self, funded, bucket, only_core_exporters
    ):
        one = make_files_exporter('one', bucket, [FakeFile('a', 'a.txt', b'1')], price=3)
        two = make_files_exporter('two', bucket, [FakeFile('b', 'b.txt', b'2')], price=5)
        with registry.registered(*only_core_exporters, one, two):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('one', 'two'))
            bucket.failing_uploads = True
            for _ in range(5):
                if export.status != ExportStatus.BUILDING:
                    break
                AccountExport.objects.filter(pk=export.pk).update(lease_until=None)
                lifecycle.build_part.call(str(export.pk), lifecycle.next_part_to_build(export))
                export.refresh_from_db()
        assert export.status == ExportStatus.FAILED
        assert export.refunded_credits == 8 and get_balance(funded) == balance
        refunds = {
            tx.source: tx.amount
            for tx in CreditTransaction.objects.filter(user=funded, type='refund')
        }
        assert refunds == {'one': 3, 'two': 5}
        notice = Notification.objects.get(user=funded, key=f'core_export:{export.pk}')
        assert notice.title == 'Your data export could not be prepared'
        assert '8 credits you paid were refunded' in notice.body
        assert not export.items.exists() and not export.parts.exists()

    def test_an_exporter_that_is_gone_still_gets_its_credits_back_through_billing(
        self, funded, bucket, only_core_exporters
    ):
        """An app removed or renamed while its export was building can't refund by itself: billing's
        own refund hook gives the credits back with the app's source, none are swallowed."""
        one = make_files_exporter('one', bucket, [FakeFile('a', 'a.txt', b'1')], price=3)
        with registry.registered(*only_core_exporters, one):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('one',))
        assert get_balance(funded) == balance - 3
        with registry.registered(*only_core_exporters):  # `one` is no longer registered
            assert lifecycle.fail_export(export.pk, 'gone') is True
        export.refresh_from_db()
        assert export.status == ExportStatus.FAILED and export.refunded_credits == 3
        assert get_balance(funded) == balance
        refund = CreditTransaction.objects.get(user=funded, type='refund')
        assert refund.source == 'one' and refund.amount == 3

    def test_with_no_refund_hook_at_all_it_logs_an_error_and_says_nothing_was_refunded(
        self, funded, only_core_exporters, monkeypatch, caplog
    ):
        monkeypatch.setattr(registry, '_credits', None)
        assert lifecycle._refund_app(funded, 'ghost', 4, 'x') == 0
        assert 'Cannot refund 4 credits' in caplog.text and 'ghost' in caplog.text

    def test_a_skipped_file_of_a_gone_exporter_is_refunded_too(
        self, funded, bucket, only_core_exporters
    ):
        one = make_files_exporter('one', bucket, [FakeFile('a', 'a.txt', b'1')], price=3)
        with registry.registered(*only_core_exporters, one):
            balance = get_balance(funded)
            export = start(funded, files=True, apps=('one',))
            export.items.update(skipped=True)
        with registry.registered(*only_core_exporters):
            assert lifecycle._refund_skipped(export) == 3
        assert get_balance(funded) == balance
        assert CreditTransaction.objects.get(user=funded, type='refund').source == 'one'

    def test_an_apps_storage_is_asked_once_per_zip_not_once_per_file(
        self, funded, bucket, only_core_exporters
    ):
        files = [FakeFile(str(n), f'f{n}.txt', b'x') for n in range(5)]
        shop = make_files_exporter('shop', bucket, files, price=0)
        asked = []

        def storage():
            asked.append(1)
            return bucket

        shop = replace(shop, storage=storage)
        with registry.registered(*only_core_exporters, shop):
            export = start(funded, files=True, apps=('shop',))
            asked.clear()  # planning asks too
            build_all(export)
        assert len(asked) == 1 and export.items.count() == 5

    def test_resume_stalled_requeues_a_build_nobody_is_working_on(
        self, funded, bucket, only_core_exporters
    ):
        from datetime import timedelta

        from django.utils import timezone

        export = start(funded)
        AccountExport.objects.filter(pk=export.pk).update(
            progress_at=timezone.now() - timedelta(minutes=10)
        )
        assert lifecycle.resume_stalled() == 1
        export.refresh_from_db()
        assert export.status == ExportStatus.READY  # the immediate backend ran it


class TestEndingAndRetention:
    def test_an_expired_export_loses_its_zips_and_a_deleted_one_too(
        self, funded, bucket, only_core_exporters
    ):
        from datetime import timedelta

        from django.utils import timezone

        first = start(funded)
        build_all(first)
        first.refresh_from_db()
        assert bucket.keys('transfers/account-exports/')
        AccountExport.objects.filter(pk=first.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert lifecycle.expire_exports() == 1
        first.refresh_from_db()
        assert first.status == ExportStatus.EXPIRED
        assert not bucket.keys('transfers/account-exports/')
        assert not first.parts.exists()

        second = start(funded)
        build_all(second)
        second.refresh_from_db()
        assert lifecycle.delete_export(second)
        assert not bucket.keys('transfers/account-exports/')

    def test_the_retention_is_the_settings_days(self, funded, bucket, only_core_exporters):
        from apps.core.models import CoreSettings

        CoreSettings.objects.update_or_create(pk=1, defaults={'account_export_retention_days': 3})
        export = start(funded)
        build_all(export)
        export.refresh_from_db()
        assert 2.9 < (export.expires_at - export.ready_at).total_seconds() / 86400 < 3.1

    def test_the_keys_are_under_the_registered_prefix_and_the_user(
        self, funded, bucket, only_core_exporters
    ):
        export = start(funded)
        assert export.parts.get().key == (
            f'transfers/account-exports/{funded.pk}/{export.pk}/part-01.zip'
        )


def test_json_is_utf8_not_ascii_escaped(funded, bucket, only_core_exporters):
    funded.name = 'José Ação 日本'
    funded.save()
    export = start(funded)
    build_all(export)
    export.refresh_from_db()
    raw = read_export(bucket, export).names['account/profile.json']
    assert 'José Ação 日本'.encode() in raw
    assert json.loads(raw)['name'] == 'José Ação 日本'
