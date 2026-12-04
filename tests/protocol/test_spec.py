"""The OpenAPI document the server generates: valid, and the one committed for the app."""

import json
from pathlib import Path

from openapi_spec_validator import validate

from ito.http.app import spec_json

committed = Path(__file__).parents[2] / "protocol" / "openapi.json"


def test_the_generated_spec_is_valid_openapi() -> None:
    validate(json.loads(spec_json()))


def test_the_committed_spec_is_current() -> None:
    assert committed.read_text() == spec_json(), "run uv run tools/spec.py and commit the result"
