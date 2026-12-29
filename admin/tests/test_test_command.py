"""Unit tests for `admin/test.py` (`inv test unit`): how the pytest command is assembled. `run` is
mocked, so nothing is started."""

import pytest
from typer.testing import CliRunner

from admin import test as test_commands

pytestmark = pytest.mark.unit

runner = CliRunner()


@pytest.fixture
def run(monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append(list(args))

    monkeypatch.setattr(test_commands, 'run', fake)
    return calls


@pytest.mark.parametrize(
    ('arguments', 'command'),
    [
        ([], ['pytest', '-n', 'auto', '--dist', 'loadfile']),
        (['--serial'], ['pytest']),
        (['--workers', '4'], ['pytest', '-n', '4', '--dist', 'loadfile']),
        (['--create-db'], ['pytest', '-n', 'auto', '--dist', 'loadfile', '--create-db']),
        (
            ['billing', 'qr_code'],
            ['pytest', '-n', 'auto', '--dist', 'loadfile', 'apps/billing', 'apps/qr_code'],
        ),
    ],
)
def test_the_pytest_command(run, arguments, command):
    result = runner.invoke(test_commands.app, ['unit', *arguments])

    assert result.exit_code == 0, result.output
    assert run == [command]


def test_serial_and_workers_together_are_refused(run):
    result = runner.invoke(test_commands.app, ['unit', '--serial', '--workers', '4'])

    assert result.exit_code != 0
    assert run == []
