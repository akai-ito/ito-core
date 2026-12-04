"""The `ito` command."""

import typer

from ito import __version__

app = typer.Typer(
    name="ito",
    help="Ito's server, and the commands that look after it.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def ito() -> None:
    """Keep `ito <command>` a group of commands, even while there's only one."""


@app.command()
def version() -> None:
    """Print the version of Ito installed here."""
    typer.echo(__version__)


def main() -> None:
    app()
