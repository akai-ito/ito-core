"""Logs: one JSON object per line, written by a background thread so serving never waits on disk."""

import json
import logging
import logging.handlers
import queue
from datetime import UTC, datetime
from pathlib import Path
from typing import override


class JsonLines(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)


def start(directory: Path) -> logging.handlers.QueueListener:
    """Send every log record through a queue to a daily file and stderr; stop the listener on exit.

    The request path only puts a record on a queue; the listener's own thread does the writing.
    """
    directory.mkdir(parents=True, exist_ok=True)
    to_file = logging.handlers.TimedRotatingFileHandler(
        directory / "ito.jsonl", when="midnight", backupCount=30, utc=True, encoding="utf-8"
    )
    to_file.setFormatter(JsonLines())
    to_screen = logging.StreamHandler()
    to_screen.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    records: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    root = logging.getLogger()
    root.handlers[:] = [logging.handlers.QueueHandler(records)]
    root.setLevel(logging.INFO)
    listener = logging.handlers.QueueListener(
        records, to_file, to_screen, respect_handler_level=True
    )
    listener.start()
    return listener
