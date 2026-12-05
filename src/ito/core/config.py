import socket
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


# Why: not strict like the protocol models, since environment variables are always text.
class Config(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ITO_", frozen=True)

    home: Path = Path.home() / ".ito"
    host: str = "127.0.0.1"
    port: int = 8787
    name: str = socket.gethostname().split(".")[0]
    # Why: where Microsoft's and GitHub's sign-ins live; tests point them at stand-ins.
    microsoft: str = "https://login.microsoftonline.com/consumers/oauth2/v2.0"
    github: str = "https://github.com"
    github_api: str = "https://api.github.com"
    weather: str = "https://api.open-meteo.com"

    @property
    def database(self) -> Path:
        # Why: a new file, so the TypeScript server's ito.db stays untouched until the converter.
        return self.home / "ito.sqlite3"

    @property
    def logs(self) -> Path:
        return self.home / "logs"
