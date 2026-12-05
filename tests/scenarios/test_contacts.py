"""Contacts: iCloud Contacts hold the facts about people; Kumo keeps them true, asking first."""

from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

icloud = {"apple_id": "mira@icloud.example", "app_password": "abcd-efgh-ijkl-mnop"}


def card(uid: str, name: str, email: str) -> str:
    return (
        f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nFN:{name}\r\nN:{name.rsplit(maxsplit=1)[-1]};"
        f"{name.split(maxsplit=1)[0]};;;\r\nEMAIL;TYPE=WORK:{email}\r\nEND:VCARD\r\n"
    )


async def test_kumo_keeps_a_card_true_and_asks_before_a_merge(scenario: Scenario) -> None:
    """Kumo keeps a card true, and asks before a merge.

    Clara has two cards. Kumo adds her new phone to the first, recorded in Done with Undo, and
    proposes merging the two on the Desk. You tap Merge: one card is left, with both emails.
    """
    server = scenario.server
    server.calendars.add_card("clara.vcf", card("CLARA1", "Clara Voss", "clara@northwind.example"))
    server.calendars.add_card("clara2.vcf", card("CLARA2", "Clara Voss", "clara@halcyon.example"))
    server.engine.next_turn(
        Call(tool="contacts_search", arguments={"query": "Clara"}, door="cli"),
        Call(
            tool="contacts_update",
            arguments={
                "uid": "CLARA1",
                "phone": ["mobile: +44 7700 900123"],
                "reason": "She gave it in the chat",
            },
            door="cli",
        ),
        Call(
            tool="contacts_merge",
            arguments={"uid": ["CLARA1", "CLARA2"], "reason": "Both are Clara Voss"},
            door="cli",
        ),
        *reply("Updated Clara's card."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Clara's new number is…"})
        asked = (await changes.until(is_kind("card")))[-1]["value"]
        await changes.until(turn_ended)
        await phone.post(f"/v1/cards/{asked['id']}/answer", json={"option": "Merge"})
        await changes.until(
            lambda change: change["kind"] == "done" and "Merged" in change["value"]["text"]
        )
    assert "CLARA1" in server.engine.called[0][1]
    assert list(server.calendars.cards) == ["clara.vcf"]
    merged = server.calendars.cards["clara.vcf"][0]
    assert "clara@halcyon.example" in merged
    assert "+44 7700 900123" in merged
