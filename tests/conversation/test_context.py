"""What Kumo is given at the start of each turn: its instructions, what's in mind, and the time."""

import json

import httpx
from httpx_sse import aconnect_sse
from support.server import Running, token


async def test_kumo_knows_its_name_its_thread_and_the_time(ito: Running) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(base_url=ito.url, headers=headers) as phone:
        await phone.put("/v1/settings", json={"lead_name": "Mira", "time_zone": "Asia/Kolkata"})
        side = (await phone.post("/v1/threads", json={"title": "Job offers"})).json()
        await phone.post("/v1/messages", json={"id": "m-1", "thread": side["id"], "text": "Hi"})
        await phone.post("/v1/messages", json={"id": "m-2", "text": "Hello"})
        ended = 0
        async with aconnect_sse(phone, "GET", "/v1/changes", params={"after": 0}) as events:
            async for event in events.aiter_sse():
                change = json.loads(event.data)
                ended += change["kind"] == "turn" and change["value"]["state"] == "ended"
                if ended == 2:
                    break
    in_side, in_main = ito.engine.contexts
    assert in_side.instructions.startswith("# Mira\n")
    assert '"Job offers"' in in_side.in_mind
    assert "- Job offers" in in_main.in_mind
    assert in_main.now == "<now>Friday 4 December 2026, 14:30, Asia/Kolkata</now>\n"
