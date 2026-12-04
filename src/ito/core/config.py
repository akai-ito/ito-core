"""Where Ito keeps its data and how it's reached, from the environment (ITO_HOME, ITO_PORT…)."""

import socket
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    """The server's settings from the environment.

    Not strict like the rest of the models: environment variables are always text, and turning
    ITO_PORT=8787 into a number is the point.
    """

    model_config = SettingsConfigDict(env_prefix="ITO_", frozen=True)

    home: Path = Path.home() / ".ito"
    host: str = "127.0.0.1"
    port: int = 8787
    name: str = socket.gethostname().split(".")[0]

    @property
    def database(self) -> Path:
        # A new file: the TypeScript server's ito.db stays untouched until the one-time converter.
        return self.home / "ito.sqlite3"

    @property
    def logs(self) -> Path:
        return self.home / "logs"
