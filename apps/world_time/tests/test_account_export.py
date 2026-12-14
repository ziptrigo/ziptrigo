"""World Time's part of "Download your data" (issue #416): tabs, locations and shared events,
built through the real engine against the fake bucket. Nothing is created for a user who never
opened World Time."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.core import account_export as registry
from apps.core.tests.account_export.app_support import (  # noqa: F401
    all_text,
    assert_matches_schemas,
    bucket,
    build_export,
    built,
    export_bucket,
)

from ..models import Event, Location, Tab, WorldTimeAccount
from .factories import make_event, make_location, make_tab, make_user

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def stocked(user):
    team = make_tab(user, 'Team')
    lisbon = make_location(team, 'Lisbon', 'Europe/Lisbon', country='Portugal', country_code='PT')
    portland = make_location(
        team,
        'Portland',
        'America/Los_Angeles',
        geoname_id=5746545,
        region='Oregon',
        country='United States',
        country_code='US',
        label='Portland office',
    )
    family = make_tab(user, 'Family')
    make_location(family, 'UTC', 'UTC')
    soon = make_event(
        user,
        'Planning call',
        timezone.now() + timedelta(days=2),
        timezone.now() + timedelta(days=2, hours=1),
        code='secretcode-1234567890',
        locations=[
            {
                'name': 'Portland office',
                'detail': 'Portland, Oregon, United States',
                'timezone': 'America/Los_Angeles',
                'home': True,
            },
            {'name': 'Lisbon', 'detail': 'Portugal', 'timezone': 'Europe/Lisbon', 'home': False},
        ],
    )
    over = make_event(
        user,
        'Old call',
        timezone.now() - timedelta(days=3),
        timezone.now() - timedelta(days=3) + timedelta(hours=1),
    )
    return {
        'team': team,
        'family': family,
        'lisbon': lisbon,
        'portland': portland,
        'soon': soon,
        'over': over,
    }


class TestRecords:
    def test_tabs_come_in_the_users_order(self, user, bucket, stocked):
        rows = built(user, bucket, 'world_time').json('world_time/tabs.json')
        assert [(r['name'], r['position'], r['location_count']) for r in rows] == [
            ('Team', 0, 2),
            ('Family', 1, 1),
        ]
        assert rows[0]['id'] == str(stocked['team'].pk)

    def test_a_location_keeps_its_own_copy_and_label(self, user, bucket, stocked):
        rows = {
            r['name']: r
            for r in built(user, bucket, 'world_time').json('world_time/locations.json')
        }
        assert set(rows) == {'Lisbon', 'Portland', 'UTC'}
        portland = rows['Portland']
        assert portland['id'] == str(stocked['portland'].pk)
        assert portland['tab_id'] == str(stocked['team'].pk) and portland['tab'] == 'Team'
        assert (portland['label'], portland['title']) == ('Portland office', 'Portland office')
        assert (portland['region'], portland['country'], portland['country_code']) == (
            'Oregon',
            'United States',
            'US',
        )
        assert portland['timezone'] == 'America/Los_Angeles' and portland['geoname_id'] == 5746545
        assert portland['home'] is False and rows['Lisbon']['home'] is True
        assert rows['Lisbon']['geoname_id'] is None and rows['Lisbon']['title'] == 'Lisbon'

    def test_an_event_has_its_address_in_full_and_the_places_it_shows(self, user, bucket, stocked):
        rows = {
            r['title']: r for r in built(user, bucket, 'world_time').json('world_time/events.json')
        }
        assert set(rows) == {'Planning call', 'Old call'}
        soon = rows['Planning call']
        assert soon['code'] == 'secretcode-1234567890'
        assert soon['url'].endswith('/w/secretcode-1234567890')
        assert soon['ended'] is False and rows['Old call']['ended'] is True
        assert soon['locations'] == [
            {
                'name': 'Portland office',
                'detail': 'Portland, Oregon, United States',
                'timezone': 'America/Los_Angeles',
                'home': True,
            },
            {'name': 'Lisbon', 'detail': 'Portugal', 'timezone': 'Europe/Lisbon', 'home': False},
        ]
        assert soon['starts_at'] and soon['ends_at'] and soon['created_at']

    def test_a_damaged_snapshot_is_tolerated_like_the_public_page_does(self, user, bucket):
        make_event(
            user,
            'Odd',
            timezone.now(),
            timezone.now() + timedelta(hours=1),
            locations=['junk', {'name': 'No zone'}, {'name': 'Ok', 'timezone': 'UTC', 'home': 1}],
        )
        (row,) = built(user, bucket, 'world_time').json('world_time/events.json')
        assert row['locations'] == [{'name': 'Ok', 'detail': '', 'timezone': 'UTC', 'home': True}]

    def test_other_users_data_is_not_in_it(self, user, bucket, stocked):
        other = make_user()
        theirs = make_tab(other, 'THEIR TAB')
        make_location(theirs, 'THEIR PLACE', 'Europe/Paris')
        make_event(
            other,
            'THEIR EVENT',
            timezone.now(),
            timezone.now() + timedelta(hours=1),
            code='THEIRCODE',
        )
        assert 'THEIR' not in all_text(built(user, bucket, 'world_time'), 'world_time')

    def test_a_user_who_never_opened_it_gets_empty_files_and_no_account(self, user, bucket):
        zipped = built(user, bucket, 'world_time')
        for name in ('tabs', 'locations', 'events'):
            assert zipped.json(f'world_time/{name}.json') == []
        assert not Tab.objects.filter(user=user).exists()
        assert not WorldTimeAccount.objects.filter(user=user).exists()

    def test_every_file_matches_its_schema(self, user, bucket, stocked):
        zipped = built(user, bucket, 'world_time', json=True, xlsx=True)
        assert assert_matches_schemas(zipped, 'world_time') == 3
        assert 'world_time/world_time.xlsx' in zipped.names

    def test_it_has_no_files_and_no_price(self):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'world_time']
        assert exporter.has_files is False and exporter.extra_files is None

    def test_the_export_finishes_ready_and_names_what_is_held_back(self, user, bucket, stocked):
        export, zipped = build_export(user, bucket, 'world_time')
        assert export.status == 'ready'
        assert 'list of cities' in zipped.text('README.txt')

    def test_the_number_of_queries_does_not_grow_with_the_data(self, user, stocked):
        (exporter,) = [e for e in registry.get_exporters() if e.label == 'world_time']
        context = registry.ExportContext(user=user, export_id='x', as_of=timezone.now())

        def count() -> int:
            total = 0
            for record_type in exporter.record_types:
                with CaptureQueriesContext(connection) as captured:
                    list(record_type.records(context))
                total += len(captured)
            return total

        few = count()
        for number in range(10):
            tab = make_tab(user, f'Tab {number}')
            for place in range(3):
                make_location(tab, f'Place {place}', 'Europe/Paris', geoname_id=100 + place)
            make_event(user, f'E{number}', timezone.now(), timezone.now() + timedelta(hours=1))
        assert count() == few
        assert Location.objects.filter(tab__user=user).count() == 33
        assert Event.objects.filter(user=user).count() == 12
