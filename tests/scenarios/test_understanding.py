"""Understanding you: Kumo's learning tracks, and the questions it asks you to explain."""

from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

from ito.understanding.models import Stage


async def test_you_answer_a_question_kumo_asked(scenario: Scenario) -> None:
    """You answer a question Kumo asked.

    Kumo is learning how you like your weekends, so it opens a track and leaves a question in
    Understanding you, with options. You pick one; Kumo files what it learnt, in the background.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(tool="open_track", arguments={"name": "Planning weekends"}),
        Call(
            tool="add_question",
            arguments={
                "track": "tr_1",
                "understood": "You like at least one slow morning at the weekend",
                "missing": "What makes a weekend feel restful to you",
                "why": "So I plan Saturdays you come back from rested",
                "options": ["Time outdoors", "Nothing planned", "Seeing friends"],
            },
        ),
        *reply("I left you a question."),
    )
    engine.next_work(*reply("Filed it on How to help you, under Weekends."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Plan my weekend"})
        await changes.until(turn_ended)
        await phone.get("/v1/understanding")
        answer = {"picked": ["Time outdoors"], "text": "A long walk, then nothing."}
        await phone.post("/v1/understanding/questions/q_1/answer", json=answer)
        filed = await changes.until(
            lambda change: change["kind"] == "question" and change["value"]["filed"] is not None
        )
    assert filed[-1]["value"]["filed"] == "Filed it on How to help you, under Weekends."


async def test_a_correction_steps_a_track_back(scenario: Scenario) -> None:
    """A correction steps a track back.

    Kumo, trusted at sorting mail, records that it binned a newsletter. You say that was wrong:
    the track steps back to spot checks, so Kumo shows its calls again for a while.
    """
    understanding = scenario.server.kumo.understanding
    track = await understanding.open_track("Sorting mail", None)
    await understanding.move(track.id, Stage.TRUSTED, "Weeks without a correction")
    engine = scenario.server.engine
    engine.next_work(
        Call(
            tool="done", arguments={"text": "Binned the Quillfield newsletter", "track": track.id}
        ),
        *reply("Binned one newsletter."),
    )
    engine.next_work(*reply("I'll keep Quillfield Dental's mail from now on."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await scenario.server.kumo.background.work("Sort new mail.")
        entry = (await changes.until(is_kind("done")))[-1]["key"]
        said = {"text": "That's my dentist, keep it"}
        await phone.post(f"/v1/done/{entry}/wrong", json=said)
        stepped = await changes.until(
            lambda change: change["kind"] == "track" and change["value"]["corrected"] == 1
        )
    assert stepped[-1]["value"]["stage"] == "spot_checks"
