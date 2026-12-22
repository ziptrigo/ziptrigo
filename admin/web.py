#!python
"""
The website (`apps/web`, issue #450) and the compiled stylesheets.
"""

import sys
from enum import StrEnum

import typer

from . import PROJECT_ROOT
from .utils import DryAnnotation, run

app = typer.Typer(
    help=__doc__,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode='markdown',
)


class Stylesheet(StrEnum):
    """The targets of `apps/web/build_css.py`."""

    WEB = 'web'
    SECURE = 'secure'


@app.command(name='css')
def web_css(
    target: Stylesheet | None = typer.Option(None, '--target', help='Only this one.'),
    watch: bool = typer.Option(
        False,
        '--watch',
        help='Keep rebuilding when a template changes (one target: `web` if none).',
    ),
    dry: DryAnnotation = False,
):
    """
    Build the compiled stylesheets: the website's (`apps/web/static/web/css/web.css`) and the one of
    the pages that load nothing from another site (`apps/core/static/core/css/secure.css`).

    They are generated, not committed (the Dockerfile builds them for the image), so build them once
    after checking out and again after changing a template, `apps/web/css/input.css` or
    `apps/core/css/secure.css`. It uses Tailwind
    CSS's standalone executable, downloaded once into `~/.cache/ziptrigo` and checked against a
    pinned SHA-256 (see `apps/web/build_css.py`).
    """
    command = [sys.executable, 'apps/web/build_css.py']
    if watch and target is None:
        target = Stylesheet.WEB
    if target is not None:
        command += ['--target', target.value]
    if watch:
        command.append('--watch')
    run(*command, dry=dry, cwd=PROJECT_ROOT)
