"""Getting started: Kumo's first talk with you and its first read of your recent mail."""

from collections.abc import Callable
from email.message import EmailMessage
from typing import Any

import pytest
from pydantic import JsonValue
from support.changes import turn_ended
from support.engine import Call, reply
from support.server import Scenario

icloud = {"apple_id": "mira@icloud.example", "app_password": "abcd-efgh-ijkl-mnop", "name": "Mira"}

errand: dict[str, JsonValue] = {
    "about": "The Lisbon trip in January",
    "status": "Flight booked",
    "timeline": [{"id": "e1", "at": "2026-12-01", "text": "Flight booked"}],
    "todo": [{"id": "t1", "text": "Book somewhere to stay", "done": False}],
}


def a_mail(sender: str, to: str, subject: str, text: str) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = "Tue, 01 Dec 2026 09:30:00 +0000"
    message["Message-ID"] = f"<{subject.lower().replace(' ', '-')}@example.com>"
    message.set_content(text)
    return bytes(message)


def onboarding_is(state: str) -> Callable[[dict[str, Any]], bool]:
    def matches(change: dict[str, Any]) -> bool:
        return change["kind"] == "onboarding" and change["value"]["state"] == state

    return matches


def corrected(change: dict[str, Any]) -> bool:
    proposal = change["value"].get("proposal") if change["kind"] == "onboarding" else None
    return proposal is not None and any(b["answer"] == "corrected" for b in proposal["beliefs"])


@pytest.mark.new_server
async def test_you_get_started(scenario: Scenario) -> None:
    """You get started on a new server.

    As you open the app, Kumo asks its first question. You connect iCloud, and Kumo reads your
    last 90 days of mail: it puts your flight on the calendar, starts the trip in motion, and
    learns how you write from what you sent. It shows what it found, and you finish.
    """
    server = scenario.server
    engine = server.engine
    server.mail.deliver(
        a_mail(
            "Halcyon Air <trips@halcyon.example>",
            "mira@icloud.example",
            "Your flight to Lisbon",
            "Flight HA 412 on 12 January 2027 at 08:10.",
        )
    )
    server.mail.deliver(
        a_mail(
            "Mira <mira@icloud.example>",
            "Leo <leo@example.com>",
            "Saturday",
            "Hey Leo, up for a run at 8? M",
        ),
        "Sent Messages",
    )
    engine.next_work(
        Call(tool="post", arguments={"text": "What would make the next month a good one?"}),
        *reply("Asked."),
    )
    engine.next_work(
        Call(
            tool="add_event",
            arguments={
                "title": "Flight to Lisbon",
                "start": "2027-01-12T08:10:00Z",
                "end": "2027-01-12T10:40:00Z",
                "note": "From Halcyon Air's booking mail",
            },
        ),
        Call(
            tool="start_motion",
            arguments={
                "kind": "other",
                "title": "Lisbon in January",
                "summary": "Flight booked; nowhere to stay yet",
                "salience": "normal",
                "content": errand,
                "note": "A booking in their mail",
            },
        ),
        *reply("Caught up."),
    )
    engine.next_work(*reply("Noted how you write."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await changes.until(turn_ended)
        assert (
            await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        ).status_code == 200
        ready = (await changes.until(onboarding_is("ready")))[-1]["value"]
        assert [item["title"] for item in ready["proposal"]["added"]] == ["Flight to Lisbon"]
        assert len(ready["proposal"]["motions"]) == 1
        await phone.get("/v1/onboarding")
        await phone.post("/v1/onboarding/done")
        await changes.until(onboarding_is("done"))
    assert "last 90 days" in engine.worked[1][1]
    assert "Your flight to Lisbon" in engine.worked[1][1]
    assert "Hey Leo" in engine.worked[2][1]


async def test_you_run_getting_started_again(scenario: Scenario) -> None:
    """You run getting started again.

    Nothing is reset. Kumo asks what's changed lately and, with no new mail to read, names what
    it believes about you from memory. You confirm one and correct the other; Kumo fixes its
    page, and the belief shows as corrected.
    """
    engine = scenario.server.engine
    engine.next_work(
        Call(tool="post", arguments={"text": "What's changed lately?"}), *reply("Asked.")
    )
    engine.next_work(
        Call(
            tool="believe",
            arguments={"text": "You're settling in at Northwind.", "page": "memory:now"},
        ),
        Call(
            tool="believe",
            arguments={"text": "You run with Leo on Saturdays.", "page": "memory:people/leo"},
        ),
        *reply("Named two."),
    )
    engine.next_work(*reply("Fixed Leo's page."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        assert (await phone.post("/v1/onboarding/replay")).json()["state"] == "reading"
        ready = (await changes.until(onboarding_is("ready")))[-1]["value"]
        first, second = ready["proposal"]["beliefs"]
        await phone.post(f"/v1/onboarding/beliefs/{first['id']}", json={})
        correction = {"correction": "Sundays now."}
        await phone.post(f"/v1/onboarding/beliefs/{second['id']}", json=correction)
        await changes.until(corrected)
        missing = await phone.post("/v1/onboarding/beliefs/b_99", json={})
        assert missing.status_code == 404
        await phone.post("/v1/onboarding/done")
        await changes.until(onboarding_is("done"))
    assert "Sundays now." in engine.worked[-1][1]
