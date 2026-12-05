"""Options, markers and the fixtures scenarios use."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from support.fakes import FakeClock
from support.golden import Spec, Transcript, about, check, transcript_path
from support.server import Running, Scenario, running

from ito import __version__
from ito.http.routes import protocol

transcripts = Path(__file__).parents[1] / "protocol" / "transcripts"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--update-transcripts",
        action="store_true",
        help="write what each scenario recorded over its committed transcript, not compare",
    )


@pytest.fixture
async def ito(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Running]:
    """Start the real server on a local port, its data in a temporary folder, its clock fake.

    A test marked `new_server` starts before getting started is done, as a new install does.
    """
    onboarded = request.node.get_closest_marker("new_server") is None
    async with running(tmp_path / "ito", FakeClock(), onboarded=onboarded) as server:
        yield server


@pytest.fixture
async def scenario(request: pytest.FixtureRequest, ito: Running) -> AsyncIterator[Scenario]:
    """Record what crosses the wire, then compare it with the committed transcript."""
    placeholders = {protocol: "{protocol}", __version__: "{version}"}
    transcript = Transcript(
        about(request.node, request.function), Spec(ito.spec, "Change"), ito.clock.ms, placeholders
    )
    yield Scenario(ito, transcript)
    update = bool(request.config.getoption("--update-transcripts"))
    check(transcript.recording(), transcript_path(transcripts, request.node), update=update)
