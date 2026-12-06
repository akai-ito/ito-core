"""Mail: Kumo reads new mail as it comes, files it, drafts replies, and sends when you let it."""

import asyncio
from datetime import timedelta
from email.message import EmailMessage

from pydantic import JsonValue
from support.changes import is_kind
from support.engine import Call, reply
from support.server import Scenario

icloud = {"apple_id": "mira@icloud.example", "app_password": "abcd-efgh-ijkl-mnop", "name": "Mira"}


def a_mail(sender: str, subject: str, text: str, to: str = "mira@icloud.example") -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = "Fri, 04 Dec 2026 09:30:00 +0000"
    message["Message-ID"] = f"<{subject.lower().replace(' ', '-')}@example.com>"
    message.set_content(text)
    return bytes(message)


async def test_kumo_files_new_mail_and_you_undo_it(scenario: Scenario) -> None:
    """Kumo files new mail, and you undo it.

    You connect iCloud: its fields say what's saved, never the password itself. A newsletter
    arrives; Kumo reads it in the background and files it in Newsletters, which Done records with
    Undo. You tap Undo, and it's back in the inbox.
    """
    server = scenario.server
    server.engine.next_work(
        Call(
            tool="mail_file",
            arguments={
                "message_id": ["<kestrel-weekly@example.com>"],
                "into": "Newsletters",
                "reason": "A newsletter, nothing to do",
            },
            door="cli",
        ),
        *reply("Filed one newsletter."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        connected = await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        fields = {f["key"]: f for f in connected.json()["fields"]}
        assert (fields["apple_id"]["value"], fields["apple_id"]["set"]) == (
            icloud["apple_id"],
            True,
        )
        assert (fields["app_password"]["value"], fields["app_password"]["set"]) == (None, True)
        server.mail.deliver(a_mail("Kestrel <news@kestrel.example>", "Kestrel weekly", "Hi!"))
        server.clock.advance(timedelta(minutes=1))
        filed = await changes.until(is_kind("done"))
        entry = filed[-1]["value"]
        assert entry["undo"] is True
        await phone.post(f"/v1/done/{entry['id']}/undo")
    assert len(server.mail.folders["INBOX"]) == 1
    assert "Kestrel weekly" in server.engine.worked[-1][1]


async def test_you_send_a_draft_kumo_wrote(scenario: Scenario) -> None:
    """You send a draft Kumo wrote.

    Clara writes to your alias and copies you. Kumo drafts a reply from the address it went to,
    never to your own addresses. You tap Send on the Desk: it waits two minutes, then goes, and a
    copy is kept in Sent.
    """
    server = scenario.server
    asks = a_mail(
        "Clara Voss <clara@northwind.example>",
        "Coffee next week",
        "Coffee on Tuesday?",
        to="mira@icloud.example, Sam <sam@halcyon.example>",
    )
    draft: dict[str, JsonValue] = {
        "reply_to": "<coffee-next-week@example.com>",
        "body": "Tuesday works. Mira",
    }
    server.engine.next_work(
        Call(tool="mail_draft", arguments=draft, door="cli"), *reply("Drafted.")
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        server.mail.deliver(asks)
        server.clock.advance(timedelta(minutes=1))
        card = (await changes.until(is_kind("card")))[-1]["value"]
        assert (
            card["detail"]["to"]
            == "Clara Voss <clara@northwind.example>, Sam <sam@halcyon.example>"
        )
        await phone.post(f"/v1/cards/{card['id']}/answer", json={"option": "Send"})
        await changes.until(
            lambda change: (
                change["kind"] == "done" and change["value"]["text"].startswith("Sending")
            )
        )
        await changes.until(is_kind("card", "delete"))
        server.clock.advance(timedelta(minutes=2))
        await changes.until(
            lambda change: change["kind"] == "done" and change["value"]["text"].startswith("Sent")
        )
    sent = server.mail.sent[-1]
    assert sent["Subject"] == "Re: Coffee next week"
    assert len(server.mail.folders["Sent Messages"]) == 1
    assert not server.mail.folders["Drafts"]


async def test_auto_send_is_off_until_you_turn_it_on(scenario: Scenario) -> None:
    """Auto-send is off until you turn it on.

    Kumo tries to send a booking confirmation: refused, since auto-send is off. You turn it on,
    and it sends, after two minutes in which you could undo it.
    """
    server = scenario.server
    send: dict[str, JsonValue] = {
        "to": ["bookings@halcyon.example"],
        "subject": "Table for two",
        "body": "Saturday at eight, please. Mira",
    }
    server.engine.next_work(Call(tool="mail_send", arguments=send, door="cli"), *reply("Refused."))
    server.engine.next_work(Call(tool="mail_send", arguments=send, door="cli"), *reply("Sent."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        await server.kumo.background.work("Book Saturday.")
        assert "Auto-send is off" in server.engine.called[-1][1]
        settings = (await phone.get("/v1/settings")).json()["settings"]
        await phone.put("/v1/settings", json=settings | {"auto_send": True})
        await server.kumo.background.work("Book Saturday.")
        server.clock.advance(timedelta(minutes=2))
        await changes.until(
            lambda change: change["kind"] == "done" and change["value"]["text"].startswith("Sent")
        )
    assert server.mail.sent[-1]["To"] == "bookings@halcyon.example"


async def test_you_sign_in_to_outlook(scenario: Scenario) -> None:
    """You sign in to Outlook.

    Outlook connects with a Microsoft sign-in: the phone shows a code, you approve it, and Outlook
    turns on. New mail arrives and Kumo reads it. An hour on, the sign-in is renewed by itself
    before the next look, and the new pair is kept.
    """
    server = scenario.server
    server.engine.next_work(*reply("Nothing needed."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        values = {"address": "mira@outlook.example", "name": "Mira"}
        code = (
            await phone.post("/v1/capabilities/outlook/connect", json={"values": values})
        ).json()
        assert code["code"] == "WDJB-MJHT"
        server.microsoft.approved = True
        server.clock.advance(timedelta(seconds=2))
        await changes.until(
            lambda change: change["kind"] == "capability" and change["value"]["state"] == "on"
        )
        server.mail.deliver(a_mail("Clara Voss <clara@northwind.example>", "Lunch", "Thursday?"))
        server.clock.advance(timedelta(minutes=1))
        async with asyncio.timeout(5):
            await server.engine.working.wait()
        server.clock.advance(timedelta(hours=2))
        await changes.until(
            lambda change: change["kind"] == "capability" and change["value"]["state"] == "on"
        )
    assert server.microsoft.issued == 2
    assert "Lunch" in server.engine.worked[-1][1]
