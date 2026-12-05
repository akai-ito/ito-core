import asyncio

import typer
import uvicorn

from ito import __version__
from ito.cli import groups
from ito.core import logs
from ito.core.clock import SystemClock
from ito.core.config import Config
from ito.core.ids import RandomIds
from ito.engine.codex import CodexEngine
from ito.http import auth
from ito.http.app import create_app
from ito.store.database import Store

app = typer.Typer(
    name="ito",
    help="Ito's server, and the commands that look after it.",
    no_args_is_help=True,
    add_completion=False,
)
token = typer.Typer(help="The tokens apps connect with.", no_args_is_help=True)
app.add_typer(token, name="token")


@app.callback()
def ito() -> None:
    """Keep `ito <command>` a group of commands."""


@app.command()
def version() -> None:
    """Print the version of Ito installed here."""
    typer.echo(__version__)


@app.command()
def serve() -> None:
    """Run the server, on ITO_HOST:ITO_PORT with its data in ITO_HOME."""
    config = Config()
    listener = logs.start(config.logs)
    clock = SystemClock()
    try:
        store = Store(config.database, clock)
        engine = CodexEngine(config.home, store)
        server = create_app(config, clock, store, engine, RandomIds())
        uvicorn.run(server, host=config.host, port=config.port, log_config=None)
    finally:
        listener.stop()


@app.command()
def login() -> None:
    """Sign Ito's Codex in to your ChatGPT account, with a code to enter on another device."""
    config = Config()

    async def sign_in() -> None:
        clock = SystemClock()
        engine = CodexEngine(config.home, Store(config.database, clock, readers=1))
        try:
            await engine.login(typer.echo)
        finally:
            await engine.close()

    asyncio.run(sign_in())


@token.command("new")
def new_token(name: str = typer.Option("app", help="What the token is for.")) -> None:
    """Make a token for an app and print it, once; only its hash is kept."""
    config = Config()
    clock = SystemClock()
    secret = auth.new_token()

    async def save() -> None:
        store = Store(config.database, clock, readers=1)
        await store.open()
        try:
            await store.write(auth.add, secret, name)
        finally:
            await store.close()

    asyncio.run(save())
    typer.echo(secret)


def _group(name: str, about: str) -> None:
    @app.command(
        name=name,
        help=about,
        context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
        add_help_option=False,
    )
    def command(
        context: typer.Context,
        operation: str | None = typer.Argument(None, help="Leave out to list the commands."),
    ) -> None:
        groups.run(name, operation, list(context.args))


for _name, _about in groups.groups.items():
    _group(_name, _about)


def main() -> None:
    app()
