"""Schemathesis: generated requests against the real server, checked against the spec.

Valid and invalid requests alike: every answer must match the spec, and none may be a server error.
"""

from collections.abc import Iterator
from pathlib import Path
from zoneinfo import available_timezones

import pytest
import schemathesis
from hypothesis import settings
from hypothesis import strategies as st
from schemathesis.schemas import BaseSchema
from support.server import in_a_thread, token


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with in_a_thread(Path(tmp_path_factory.mktemp("fuzz")) / "ito") as url:
        yield url


@pytest.fixture(scope="module")
def api(served: str) -> BaseSchema:
    return schemathesis.openapi.from_url(f"{served}/openapi.json")


# The spec says a time zone is an IANA name; this is how to make one.
schemathesis.openapi.format("iana-time-zone", st.sampled_from(sorted(available_timezones())))

schema = schemathesis.pytest.from_fixture("api")


# The change stream never ends, so it can't be called and checked like the rest; scenarios cover it.
@schema.exclude(path="/v1/changes").parametrize()
@settings(max_examples=40)
def test_every_answer_matches_the_spec(case: schemathesis.Case) -> None:
    case.call_and_validate(headers={"Authorization": f"Bearer {token}"})
