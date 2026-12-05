import asyncio
import io
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

import segno
import typer
import uvicorn

from ito import __version__
from ito.cli import groups
from ito.convert import convert as carry
from ito.core import logs
from ito.core.clock import SystemClock
from ito.core.config import Config
from ito.core.ids import RandomIds
from ito.demo import DemoEngine
from ito.demo import seed as seed_demo
from ito.engine.codex import CodexEngine
from ito.health.issues import Issues
from ito.http import auth, pairing
from ito.http.app import create_app
from ito.memory.backup import Backups
from ito.memory.thread import Thread
from ito.store.database import Store

app = typer.Typer(
    name="ito",
    help="Ito's server, and the commands that look after it.",
    no_args_is_help=True,
    add_completion=False,
)
token = typer.Typer(help="The tokens apps connect with.", no_args_is_help=True)
app.add_typer(token, name="token")
memory = typer.Typer(help="Memory's backup.", no_args_is_help=True)
app.add_typer(memory, name="memory")


@app.callback()
def ito() -> None:
    """Keep `ito <command>` a group of commands."""


@app.command()
def version() -> None:
    """Print the version of Ito installed here."""
    typer.echo(__version__)


@app.command()
def serve(
    engine: Annotated[
        str, typer.Option(help="codex, or demo for scripted replies (the app's screenshots).")
    ] = "codex",
    seed: Annotated[
        str | None, typer.Option(help="fictional fills an empty server with made-up data.")
    ] = None,
) -> None:
    """Run the server, on ITO_HOST:ITO_PORT with its data in ITO_HOME."""
    config = Config()
    listener = logs.start(config.logs)
    clock = SystemClock()
    try:
        store = Store(config.database, clock)
        chosen = DemoEngine() if engine == "demo" else CodexEngine(config.home, store)
        opened = seed_demo if seed == "fictional" else None
        server = create_app(config, clock, store, chosen, RandomIds(), opened=opened)
        uvicorn.run(server, host=config.host, port=config.port, log_config=None)
    finally:
        listener.stop()


@app.command()
def convert(
    source: Annotated[
        Path | None, typer.Option(help="The old server's database; ~/.ito/ito.db.")
    ] = None,
) -> None:
    """Carry everything from the old server's database into a new one; the old file is untouched.

    Memory, Codex's home and the workspace stay where they are and are used as they are.
    """
    config = Config()
    old = source or config.home / "ito.db"
    if not old.exists():
        typer.echo(f"There's no old database at {old}.")
        raise typer.Exit(2)
    if config.database.exists():
        typer.echo(f"{config.database} exists already: move it aside first, nothing was changed.")
        raise typer.Exit(2)
    report = asyncio.run(carry(old, config.home))
    for what, count in sorted(report.carried.items()):
        typer.echo(f"{what}: {count}")
    for what, reasons in sorted(report.skipped.items()):
        typer.echo(f"{what}: {len(reasons)} left behind, such as {reasons[0]}")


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


async def _backups(config: Config, store: Store) -> Backups:
    clock = SystemClock()
    thread = Thread(config.home / "thread", clock)
    backups = Backups(thread, clock, Issues(store, clock), store, config)
    await thread.open()
    await backups.open()
    return backups


@memory.command("backup")
def memory_backup(
    url: Annotated[
        str, typer.Argument(help="A private git remote, such as git@github.com:you/thread.git.")
    ],
) -> None:
    """Back memory up to a private git remote, with this machine's git credentials.

    The server pushes to it after each change. Settings, Memory, backs up through GitHub instead.
    """
    config = Config()

    async def go() -> None:
        store = Store(config.database, SystemClock(), readers=1)
        await store.open()
        backups = await _backups(config, store)
        try:
            await backups.set(url)
            await backups.push()
            shown = await backups.read()
        finally:
            await backups.close()
            await store.close()
        typer.echo(shown.problem or f"Memory is backed up to {url}.")

    asyncio.run(go())


@memory.command("pull")
def memory_pull() -> None:
    """Bring memory up to date from its backup, such as on a new machine."""
    config = Config()

    async def go() -> str:
        store = Store(config.database, SystemClock(), readers=1)
        await store.open()
        backups = await _backups(config, store)
        try:
            return await backups.pull()
        finally:
            await backups.close()
            await store.close()

    typer.echo(asyncio.run(go()))


def _tailnet_address() -> str | None:
    tailscale = shutil.which("tailscale")
    if tailscale is None:
        return None
    try:
        found = subprocess.run(
            [tailscale, "status", "--json"], capture_output=True, text=True, timeout=5, check=True
        )
        name = json.loads(found.stdout).get("Self", {}).get("DNSName", "")
    except OSError, subprocess.SubprocessError, ValueError:
        return None
    return f"https://{str(name).rstrip('.')}:8443" if name else None


@app.command("pair")
def pair_app(
    address: Annotated[
        str | None,
        typer.Option(help="The address the phone reaches the server at; else the tailnet's."),
    ] = None,
) -> None:
    """Show a QR code for Ito on your phone to pair with; it works once, for five minutes."""
    config = Config()
    reach = address or _tailnet_address()
    if reach is None:
        typer.echo(
            "Couldn't find this machine's tailnet address. Pass it: "
            "ito pair --address https://<machine>.<tailnet>.ts.net:8443",
            err=True,
        )
        raise typer.Exit(1)
    code = pairing.new_code()

    async def wait() -> str | None:
        store = Store(config.database, SystemClock(), readers=1)
        await store.open()
        try:
            await store.write(pairing.offer, code)
            link = f"ito://pair?address={quote(reach, safe='')}&code={pairing.shown(code)}"
            qr = segno.make(link, error="m")
            text = io.StringIO()
            qr.terminal(out=text, compact=True)
            typer.echo(text.getvalue())
            typer.echo(
                f"Scan this with Ito, or type the address {reach} and the code "
                f"{pairing.shown(code)}. The code works once, for five minutes."
            )
            while True:
                found = await store.read(pairing.paired, code)
                if found is None or found[0] <= datetime.now(UTC):
                    await store.write(pairing.withdraw, code)
                    return None
                if found[1] is not None:
                    return found[1]
                await asyncio.sleep(1)
        finally:
            await store.close()

    device = asyncio.run(wait())
    if device is None:
        typer.echo("The code ran out. Run ito pair again for a new one.", err=True)
        raise typer.Exit(1)
    typer.echo(f"Paired {device}.")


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
