"""The system checks for the single-host settings (issue #430)."""

from datetime import date

import pytest

from apps.core import host_checks

pytestmark = [pytest.mark.unit]


@pytest.fixture
def ok(settings):
    settings.BASE_URL = 'https://ziptrigo.com'
    settings.LEGACY_BASE_URLS = ['https://app.ziptrigo.com']
    settings.HOST_MOVED_ON = date(2027, 1, 5)
    settings.LEGACY_HOST_UNTIL = date(2027, 4, 5)
    settings.WEBSITE_ROOT_ACCEL_PATH = '/_website/'
    return settings


def ids() -> list[str]:
    return [warning.id for warning in host_checks.check_host_settings()]


def test_a_good_configuration_and_an_empty_one_are_quiet(ok, settings):
    assert ids() == []

    settings.LEGACY_BASE_URLS = []
    settings.HOST_MOVED_ON = settings.LEGACY_HOST_UNTIL = None
    settings.WEBSITE_ROOT_ACCEL_PATH = ''
    assert ids() == []


@pytest.mark.parametrize(
    'entry', ['app.ziptrigo.com', 'ftp://app.ziptrigo.com', 'https://', 'https://a.test/x?y=1']
)
def test_a_legacy_entry_that_is_not_scheme_and_host_is_flagged(ok, entry):
    ok.LEGACY_BASE_URLS = [entry]

    assert ids() == ['core.W025']


def test_a_trailing_slash_is_fine(ok):
    ok.LEGACY_BASE_URLS = ['https://app.ziptrigo.com/']

    assert ids() == []


def test_a_legacy_entry_equal_to_base_url_is_flagged(ok):
    ok.LEGACY_BASE_URLS = ['https://app.ziptrigo.com', 'http://ZipTrigo.com']

    assert ids() == ['core.W026']


@pytest.mark.parametrize('missing', ['HOST_MOVED_ON', 'LEGACY_HOST_UNTIL'])
def test_only_one_date_is_flagged(ok, missing):
    setattr(ok, missing, None)

    assert ids() == ['core.W027']


def test_moved_after_until_is_flagged(ok):
    ok.HOST_MOVED_ON = date(2027, 5, 1)

    assert ids() == ['core.W028']


def test_an_accel_path_must_start_with_a_slash(ok):
    ok.WEBSITE_ROOT_ACCEL_PATH = '_website/'

    assert ids() == ['core.W029']


def test_the_checks_are_registered():
    from django.core.checks import registry

    assert host_checks.check_host_settings in registry.registry.registered_checks
