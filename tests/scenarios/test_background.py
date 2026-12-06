"""Kumo's background work: a usage limit pauses it, and Kumo catches up once after."""

from datetime import UTC, datetime, timedelta

import pytest
from support.changes import is_kind
from support.engine import reply
from support.server import Scenario

from ito.background.runs import PausedError
from ito.engine.events import Failed


async def test_kumo_pauses_at_its_usage_limit_and_catches_up(scenario: Scenario) -> None:
    """Kumo pauses at its usage limit, then catches up.

    Kumo's model reaches its plan's limit during background work. Ito shows Kumo is paused until
    the limit resets; when it does, Kumo catches up once on what it missed and says so in one
    message.
    """
    resets = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    engine = scenario.server.engine
    engine.next_work(Failed(error="You've hit your usage limit.", limited=True, resets_at=resets))
    engine.next_work(*reply("While I was paused, one new mail came: nothing that needs you."))
    background = scenario.server.kumo.background
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        with pytest.raises(PausedError):
            await background.work("Look at new mail.", missed="New mail they got")
        await changes.until(is_kind("issue"))
        await phone.get("/v1/issues")
        scenario.server.clock.advance(timedelta(hours=3))
        await changes.until(is_kind("issue", "delete"))
        await changes.until(lambda change: change["kind"] == "message")
    assert "New mail they got" in engine.worked[-1][1]
