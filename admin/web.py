#!python
"""
The website (`apps/web`, issue #450).
"""

import sys

import typer

from . import PROJECT_ROOT
from .utils import DryAnnotation, run

app = typer.Typer(
    help=__doc__,
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode='markdown',
)


@app.command(name='css')
def web_css(
    watch: bool = typer.Option(False, '--watch', help='Keep rebuilding when a template changes.'),
    dry: DryAnnotation = False,
):
    """
    Build the website's stylesheet, `apps/web/static/web/css/web.css`.

    It is generated, not committed (the Dockerfile builds it for the image), so build it once after
    checking out and again after changing a template or `apps/web/css/input.css`. It uses Tailwind
    CSS's standalone executable, downloaded once into `~/.cache/ziptrigo` and checked against a
    pinned SHA-256 (see `apps/web/build_css.py`).
    """
    command = [sys.executable, 'apps/web/build_css.py']
    if watch:
        command.append('--watch')
    run(*command, dry=dry, cwd=PROJECT_ROOT)
