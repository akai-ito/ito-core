"""Write the next migration: what changed between the tables in code and the newest migration.

    uv run tools/migration.py "places keep a category"

Review the generated file before committing it: autogenerate misses some changes (a renamed
column looks like a drop and an add) and SQLite needs batch operations for most alterations.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from ito.store.database import migrate


def main(message: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        engine = create_engine(f"sqlite:///{Path(folder) / 'scratch.db'}")
        with engine.connect() as connection:
            migrate(connection)
            connection.commit()
            config = Config()
            config.set_main_option("script_location", "ito.store:migrations")
            config.attributes["connection"] = connection
            heads = ScriptDirectory.from_config(config).get_heads()
            number = f"{int(heads[0]) + 1:04d}" if heads else "0001"
            script = command.revision(config, message, autogenerate=True, rev_id=number)
        engine.dispose()
    written = [
        revision.path for revision in (script if isinstance(script, list) else [script]) if revision
    ]
    subprocess.run(["ruff", "check", "--fix", "--quiet", *written], check=False)
    subprocess.run(["ruff", "format", "--quiet", *written], check=True)


if __name__ == "__main__":
    main(" ".join(sys.argv[1:]) or "change the schema")
