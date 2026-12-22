"""Builds the site's compiled stylesheets with Tailwind CSS:

- `web`, the website's (issue #450): `apps/web/css/input.css` -> `apps/web/static/web/css/web.css`;
- `secure`, the pages that may load nothing from another site (`core/secure.html`, issue #468):
  `apps/core/css/secure.css` -> `apps/core/static/core/css/secure.css`.

Every other page compiles its classes in the browser (the Tailwind Play CDN, `core/base.html`).

Standard library only (and Django-free, like `config/environment.py`), so the Dockerfile's CSS stage
can run it with a bare Python and no project dependencies. It uses Tailwind CSS's standalone
executable, so no Node is needed: the release for this machine is downloaded once into a cache
folder and **its SHA-256 must be the pinned one**, or it is refused. Raising `VERSION` means raising
every checksum with it (they are in the release's `sha256sums.txt`).

    python apps/web/build_css.py [--target web|secure] [--watch] [--output PATH] [--cache-dir DIR]

Without `--target` it builds both.

`inv web css` is the same thing. `TAILWINDCSS_BINARY` names an executable to use instead (nothing
is downloaded; for a machine with no network).
"""

import argparse
import hashlib
import os
import platform
import stat
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
APPS = HERE.parent

#: Tailwind CSS version. The old Nuxt site's `package.json` had `tailwindcss` 4.3.5.
VERSION = '4.3.5'

#: SHA-256 of each release asset, from the release's `sha256sums.txt`.
CHECKSUMS: dict[str, str] = {
    'tailwindcss-linux-x64': ('e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc'),
    'tailwindcss-linux-arm64': ('ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad'),
    'tailwindcss-macos-x64': ('a63702686a3ed048b3135d84a73be49ea9d47f880c9b20e54b3ef60934ad8cdf'),
    'tailwindcss-macos-arm64': ('f3f4f5d1727e2b693b8f1c9a1492b5dd87008c86ea286bee1589cb458e6235fc'),
}

RELEASE_URL = 'https://github.com/tailwindlabs/tailwindcss/releases/download/v{version}/{asset}'
OUTPUT = HERE / 'static' / 'web' / 'css' / 'web.css'
SECURE_OUTPUT = APPS / 'core' / 'static' / 'core' / 'css' / 'secure.css'


@dataclass(frozen=True)
class Target:
    """One stylesheet: what it is compiled from and where it goes."""

    source: Path
    output: Path


TARGETS: dict[str, Target] = {
    'web': Target(HERE / 'css' / 'input.css', OUTPUT),
    'secure': Target(APPS / 'core' / 'css' / 'secure.css', SECURE_OUTPUT),
}
DOWNLOAD_TIMEOUT_SECONDS = 120


class BuildError(Exception):
    """A message for the person running the build: no traceback is useful."""


def asset_name(system: str | None = None, machine: str | None = None) -> str:
    """The release asset for this machine (`tailwindcss-macos-arm64`, ...)."""
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    os_name = {'darwin': 'macos', 'linux': 'linux'}.get(system)
    arch = {'arm64': 'arm64', 'aarch64': 'arm64', 'x86_64': 'x64', 'amd64': 'x64'}.get(machine)
    if not os_name or not arch:
        raise BuildError(
            f'There is no Tailwind CSS executable for {system} {machine}. '
            'Set TAILWINDCSS_BINARY to one.'
        )
    return f'tailwindcss-{os_name}-{arch}'


def default_cache_dir() -> Path:
    base = Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache')
    return base / 'ziptrigo' / 'tailwindcss' / VERSION


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_binary(cache_dir: Path | None = None) -> Path:
    """The Tailwind executable for this machine, downloaded and verified if it is not cached."""
    override = os.environ.get('TAILWINDCSS_BINARY')
    if override:
        return Path(override)

    asset = asset_name()
    expected = CHECKSUMS.get(asset, '')
    if not expected:
        raise BuildError(f'No checksum is pinned for {asset} in apps/web/build_css.py.')

    folder = cache_dir or default_cache_dir()
    binary = folder / asset
    if binary.is_file() and sha256_of(binary) == expected:
        return binary

    folder.mkdir(parents=True, exist_ok=True)
    url = RELEASE_URL.format(version=VERSION, asset=asset)
    print(f'Downloading {url}', file=sys.stderr)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, suffix='.part') as partial:
        partial_path = Path(partial.name)
        try:
            with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:  # noqa: S310
                while chunk := response.read(1 << 20):
                    partial.write(chunk)
        except OSError as error:
            partial_path.unlink(missing_ok=True)
            raise BuildError(f'Could not download {url}: {error}') from error
    actual = sha256_of(partial_path)
    if actual != expected:
        partial_path.unlink(missing_ok=True)
        raise BuildError(f'{asset} has the SHA-256 {actual}, not the pinned {expected}. Refused.')
    partial_path.chmod(partial_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    partial_path.replace(binary)
    return binary


def build(
    name: str = 'web',
    *,
    watch: bool = False,
    output: Path | None = None,
    cache_dir: Path | None = None,
) -> Path:
    """Build one of `TARGETS` (minified; `watch` keeps rebuilding until interrupted)."""
    target = TARGETS[name]
    output = output or target.output
    binary = ensure_binary(cache_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [str(binary), '-i', str(target.source), '-o', str(output), '--minify']
    if watch:
        command.append('--watch')
    try:
        subprocess.run(command, check=True, cwd=HERE)
    except subprocess.CalledProcessError as error:
        raise BuildError(f'Tailwind CSS failed (exit status {error.returncode}).') from error
    except KeyboardInterrupt:
        pass
    return output


def build_missing() -> None:
    """Build the stylesheets that aren't there yet (what the browser tests do: a checkout has none)."""
    for name, target in TARGETS.items():
        if not target.output.exists():
            build(name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--target', choices=sorted(TARGETS), help='only this one (default: all)')
    parser.add_argument('--watch', action='store_true', help='keep rebuilding on changes')
    parser.add_argument('--output', type=Path, default=None)
    parser.add_argument('--cache-dir', type=Path, default=None)
    args = parser.parse_args(argv)
    if args.target is None and (args.watch or args.output):
        parser.error('--watch and --output need --target: they are about one stylesheet.')
    for name in [args.target] if args.target else TARGETS:
        try:
            output = build(name, watch=args.watch, output=args.output, cache_dir=args.cache_dir)
        except BuildError as error:
            print(f'error: {error}', file=sys.stderr)
            return 1
        print(f'Wrote {output}', file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
