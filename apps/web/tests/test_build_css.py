"""The stylesheet builder (`apps/web/build_css.py`): which executable it takes, and that it refuses
one whose checksum is not the pinned one."""

import hashlib
import io

import pytest

from apps.web import build_css

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ('system', 'machine', 'asset'),
    [
        ('Darwin', 'arm64', 'tailwindcss-macos-arm64'),
        ('Darwin', 'x86_64', 'tailwindcss-macos-x64'),
        ('Linux', 'x86_64', 'tailwindcss-linux-x64'),
        ('Linux', 'aarch64', 'tailwindcss-linux-arm64'),
        ('Linux', 'amd64', 'tailwindcss-linux-x64'),
    ],
)
def test_the_asset_for_a_machine(system, machine, asset):
    assert build_css.asset_name(system, machine) == asset


def test_an_unknown_machine_is_an_error_with_a_way_out():
    with pytest.raises(build_css.BuildError, match='TAILWINDCSS_BINARY'):
        build_css.asset_name('Windows', 'AMD64')


def test_every_asset_has_a_pinned_checksum():
    assert set(build_css.CHECKSUMS) == {
        'tailwindcss-linux-x64',
        'tailwindcss-linux-arm64',
        'tailwindcss-macos-x64',
        'tailwindcss-macos-arm64',
    }
    for asset, digest in build_css.CHECKSUMS.items():
        assert len(digest) == 64 and int(digest, 16) >= 0, asset


class _Response:
    """What `urllib.request.urlopen` returns, as far as the builder uses it."""

    def __init__(self, content: bytes):
        self._stream = io.BytesIO(content)

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def fake_download(monkeypatch, tmp_path):
    monkeypatch.delenv('TAILWINDCSS_BINARY', raising=False)
    monkeypatch.setattr(build_css, 'asset_name', lambda *a, **k: 'tailwindcss-linux-x64')
    body = b'#!/bin/sh\necho built\n'

    def serve(content: bytes):
        monkeypatch.setattr(
            build_css.urllib.request, 'urlopen', lambda url, timeout=0: _Response(content)
        )
        return content

    serve(body)
    return body, serve, tmp_path


def test_a_download_with_the_pinned_checksum_is_kept_and_executable(monkeypatch, fake_download):
    body, _serve, folder = fake_download
    monkeypatch.setitem(
        build_css.CHECKSUMS, 'tailwindcss-linux-x64', hashlib.sha256(body).hexdigest()
    )

    binary = build_css.ensure_binary(folder)

    assert binary.read_bytes() == body
    assert binary.stat().st_mode & 0o111
    # A second call uses the cached file and downloads nothing.
    monkeypatch.setattr(
        build_css.urllib.request, 'urlopen', lambda *a, **k: pytest.fail('downloaded again')
    )
    assert build_css.ensure_binary(folder) == binary


def test_a_download_with_another_checksum_is_refused_and_not_kept(monkeypatch, fake_download):
    body, serve, folder = fake_download
    monkeypatch.setitem(
        build_css.CHECKSUMS, 'tailwindcss-linux-x64', hashlib.sha256(body).hexdigest()
    )
    serve(b'something else')

    with pytest.raises(build_css.BuildError, match='Refused'):
        build_css.ensure_binary(folder)

    assert list(folder.iterdir()) == []


def test_a_cached_file_with_another_checksum_is_downloaded_again(monkeypatch, fake_download):
    body, _serve, folder = fake_download
    monkeypatch.setitem(
        build_css.CHECKSUMS, 'tailwindcss-linux-x64', hashlib.sha256(body).hexdigest()
    )
    (folder / 'tailwindcss-linux-x64').write_bytes(b'tampered')

    binary = build_css.ensure_binary(folder)

    assert binary.read_bytes() == body


def test_the_binary_can_be_named_for_an_offline_machine(monkeypatch, tmp_path):
    monkeypatch.setenv('TAILWINDCSS_BINARY', str(tmp_path / 'tw'))

    assert build_css.ensure_binary() == tmp_path / 'tw'


@pytest.fixture
def commands(monkeypatch, tmp_path):
    """The Tailwind commands a build runs, instead of running them."""
    ran: list[list[str]] = []
    monkeypatch.setenv('TAILWINDCSS_BINARY', str(tmp_path / 'tw'))
    monkeypatch.setattr(build_css.subprocess, 'run', lambda command, **kwargs: ran.append(command))
    return ran


def test_every_stylesheet_is_built_unless_one_is_named(commands):
    assert build_css.main([]) == 0
    assert {command[command.index('-o') + 1] for command in commands} == {
        str(target.output) for target in build_css.TARGETS.values()
    }
    commands.clear()
    assert build_css.main(['--target', 'secure']) == 0
    assert [command[2] for command in commands] == [str(build_css.TARGETS['secure'].source)]
    assert all(target.source.is_file() for target in build_css.TARGETS.values())


@pytest.mark.parametrize('option', [['--watch'], ['--output', 'x.css']])
def test_an_option_about_one_stylesheet_needs_to_know_which(commands, option):
    with pytest.raises(SystemExit):
        build_css.main(option)
    assert commands == []
