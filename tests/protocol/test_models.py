"""The generated models accept what the protocol's transcripts say goes over the wire."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from ito.protocol.models import Event

transcripts = Path(__file__).parents[2] / "protocol" / "transcripts"


def events_in(transcript: Path) -> list[dict[str, Any]]:
    # Events the app receives, and those "given" as already in the log before the scenario starts.
    lines = [json.loads(line) for line in transcript.read_text().splitlines()]
    return [
        line.get("event") or line["given"] for line in lines if "event" in line or "given" in line
    ]


@pytest.mark.parametrize("transcript", sorted(transcripts.glob("*.jsonl")), ids=lambda p: p.stem)
def test_every_event_validates_strictly(transcript: Path) -> None:
    # Parsed from JSON text, as off the wire: strict mode still reads ISO times and UUIDs from JSON
    # strings, but refuses a number written as a string.
    for event in events_in(transcript):
        parsed = Event.model_validate_json(json.dumps(event))
        # A union can match the wrong member; each event must land on the one its type names.
        assert parsed.root.type == event["type"]


def test_a_number_written_as_a_string_is_refused() -> None:
    transcript = transcripts / "05-the-reply-streams.jsonl"
    delta = next(event for event in events_in(transcript) if event["type"] == "message.delta")
    Event.model_validate_json(json.dumps(delta))
    with pytest.raises(ValidationError, match="offset"):
        Event.model_validate_json(json.dumps(delta | {"offset": str(delta["offset"])}))
