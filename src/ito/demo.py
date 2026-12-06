import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta
from typing import cast

from pydantic import JsonValue

from ito.conversation import store as conversation_store
from ito.conversation.models import NewMessage, Role, StartedBy
from ito.desk.models import CardKind, CardOption, NewCard, NewDone, Slot
from ito.engine.events import (
    AgentAbout,
    Effort,
    EngineEvent,
    Input,
    MessageKind,
    ModelOption,
    Progress,
    StepEnded,
    StepKind,
    StepStarted,
    Text,
    TextEnded,
    TextStarted,
    TurnContext,
)
from ito.kumo.services import Kumo
from ito.memory.memory import PageEdit
from ito.places.models import Batch, Placemark, VisitIn
from ito.understanding.models import Stage
from ito.wakeups.models import Repeat, SourceKind, WakeUpSource, Weekday
from ito.wakeups.wakeups import SetWakeUp

_replies = {
    "book": "Booked: a table for two at Orrin's, Saturday at eight. I've put it in your calendar.",
    "plan": "Here's Saturday: a slow morning, the long run at ten, then noodles with Leo at one.",
    "mail": "Three new mails: one from Clara at Northwind that needs you, two I filed.",
}


# Why: the app and its screenshots need a server that answers without an engine account, the same
# way every time; it never stands in for Kumo on a real server.
class DemoEngine:
    async def start(
        self, turn: str, thread: str, inputs: Sequence[Input], context: TurnContext
    ) -> AsyncIterator[EngineEvent]:
        del turn, thread, context
        said = " ".join(i.text for i in inputs).lower()
        reply = next((r for k, r in _replies.items() if k in said), "On it: here's what I'd do.")
        yield Progress(label="Thinking it through")
        yield TextStarted(kind=MessageKind.NOTE)
        yield Text(text="Let me look at your week first.")
        yield TextEnded()
        yield StepStarted(key="s1", kind=StepKind.TOOL, title="Read your calendar")
        await asyncio.sleep(0.4)
        yield StepEnded(key="s1")
        yield TextStarted(kind=MessageKind.REPLY)
        for word in reply.split(" "):
            await asyncio.sleep(0.03)
            yield Text(text=word + " ")
        yield TextEnded()

    async def work(self, run: str, prompt: str, context: TurnContext) -> AsyncIterator[EngineEvent]:
        del run, prompt, context
        yield TextStarted(kind=MessageKind.REPLY)
        yield Text(text="Nothing needed.")
        yield TextEnded()

    async def steer(self, turn: str, given: Input) -> bool:
        del turn, given
        return False

    async def interrupt(self, turn: str) -> None:
        del turn

    async def compact(self, thread: str) -> bool:
        del thread
        return True

    async def models(self) -> Sequence[ModelOption]:
        return (
            ModelOption(
                id="demo",
                name="Demo",
                description="Scripted replies, for the app and its screenshots.",
                efforts=(Effort.LOW, Effort.MEDIUM),
                default_effort=Effort.MEDIUM,
                default=True,
            ),
        )

    def about(self) -> AgentAbout:
        return AgentAbout(model="demo", account=None)

    async def complete(self, prompt: str, schema: dict[str, JsonValue]) -> JsonValue:
        del prompt
        wanted = schema.get("properties")
        keys: set[str] = (
            set(cast("dict[str, JsonValue]", wanted)) if isinstance(wanted, dict) else set()
        )
        answer: dict[str, JsonValue] = {}
        if "line" in keys:
            answer["line"] = "Home and the office, mostly. The gym four times, Leo's on Thursday."
        if "weeks" in keys:
            answer["weeks"] = []
        if "portrait" in keys:
            answer["portrait"] = "You plan in bursts, then want it all to just happen."
        if "helping" in keys:
            answer["helping"] = ["Drafts only. You press send.", "Mornings are for deep work."]
        if "tastes" in keys:
            answer["tastes"] = []
        return answer


async def seed(kumo: Kumo) -> None:
    store = kumo.store
    known = await store.read(conversation_store.read_messages, "main", None)
    if known is not None and known.messages:
        return
    now = kumo.clock.now()
    side = await store.write(
        conversation_store.start_thread, "th_lisbon", "Lisbon in March", by=Role.YOU
    )
    for id_, text in (
        ("demo-1", "Can you plan Saturday?"),
        ("demo-2", "Book dinner with Leo"),
    ):
        await kumo.conversation.send(NewMessage(id=id_, text=text, attachments=[]))
        await asyncio.sleep(1.5)
    await kumo.conversation.send(
        NewMessage(id="demo-3", thread=side.id, text="Flights for the 14th?", attachments=[])
    )
    await kumo.conversation.post(
        "Your 18:10 to Halcyon is cancelled; the 18:40 still runs.", StartedBy.WAKE_UP, urgent=True
    )
    weekly = Repeat(days=[Weekday.SUN], time="18:00")
    for title, what, repeat, asked in (
        ("Look at the week", "Look at the week ahead and say what to prepare", weekly, True),
        ("Ask how the technical went", "Ask how the Halcyon technical went", None, False),
    ):
        await kumo.wake_ups.set(
            SetWakeUp(
                title=title,
                what=what,
                why="Fictional demo data.",
                at=None if repeat else now + timedelta(hours=8),
                repeat=repeat,
                asked=asked,
                source=WakeUpSource(kind=SourceKind.CHAT, title="The demo"),
            )
        )
    await kumo.desk.set_line("Halcyon at two. You've done the work.", "bright")
    await kumo.desk.add_card(
        NewCard(
            kind=CardKind.QUESTION,
            title="Binned a Kestrel newsletter",
            text="Was binning the Kestrel newsletter right?",
            options=(CardOption(label="Yes, bin them"), CardOption(label="No, keep them")),
        )
    )
    await kumo.desk.add_card(
        NewCard(
            kind=CardKind.TIMES,
            title="A first call with Clara",
            purpose="A first call with Clara at Northwind",
            slots=(
                Slot(start=now + timedelta(days=1, hours=1), end=now + timedelta(days=1, hours=2)),
                Slot(start=now + timedelta(days=2, hours=3), end=now + timedelta(days=2, hours=4)),
            ),
        )
    )
    for text, reason in (
        ("Filed two Quillfield Dental receipts", "Receipts go in Receipts"),
        ("Moved Saturday's run to 10:00", "It rains until nine"),
    ):
        await kumo.desk.add_done(NewDone(text=text, reason=reason))
    await kumo.memory.write_page(
        "memory:portrait",
        PageEdit(
            title="Portrait",
            markdown="You build things, run on Saturdays and love noodles.",
            note="Demo",
        ),
    )
    await kumo.memory.write_page(
        "memory:people/leo",
        PageEdit(
            title="Leo",
            gist="Your running partner",
            circle="running club",
            markdown="You run with Leo on Saturdays.",
            note="Demo",
        ),
    )
    await kumo.places.ingest(
        Batch(
            batch="demo",
            samples=[],
            visits=[
                VisitIn(
                    arrived_at=now - timedelta(hours=6),
                    departed_at=now - timedelta(hours=3),
                    latitude=51.5450,
                    longitude=-0.0550,
                    accuracy=20,
                    placemark=Placemark(name="Kestrel Lane", locality="Hackney"),
                ),
                VisitIn(
                    arrived_at=now - timedelta(hours=2),
                    departed_at=now - timedelta(hours=1),
                    latitude=51.5480,
                    longitude=-0.0610,
                    accuracy=20,
                    placemark=Placemark(name="Orrin's", locality="Hackney"),
                ),
            ],
        )
    )
    track = await kumo.understanding.open_track("Planning weekends", "How you like weekends")
    await kumo.understanding.move(track.id, Stage.SPOT_CHECKS, "Four weekends without a correction")
    await kumo.understanding.ask(
        track.id,
        "You like one slow morning at the weekend",
        "What makes a weekend feel restful to you",
        "So I plan Saturdays you come back from rested",
        ["Time outdoors", "Nothing planned", "Seeing friends"],
    )
