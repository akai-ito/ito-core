import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ContentBlock, ImageContent, TextContent
from pydantic import Field, JsonValue

from ito.calendar import tools as calendar_tools
from ito.contacts import tools as contacts_tools
from ito.conversation import store
from ito.conversation.models import AskOption, Role, StartedBy, ThreadState, main
from ito.core import times
from ito.core.problems import ItoError
from ito.desk import store as desk_store
from ito.desk.models import CardAnswer, CardKind, CardOption, NewCard, NewDone, Slot
from ito.dream import tools as dream_tools
from ito.kumo.services import Kumo
from ito.made import tools as made_tools
from ito.mail import tools as mail_tools
from ito.memory import tools as memory_tools
from ito.motion import tools as motion_tools
from ito.onboarding import tools as onboarding_tools
from ito.places import tools as places_tools
from ito.settings.store import current
from ito.tools.callers import Caller, caller_of
from ito.understanding import tools as understanding_tools
from ito.wakeups.models import Repeat, SourceKind, SourceMail, WakeUpEdit, WakeUpSource
from ito.wakeups.wakeups import SetWakeUp


def _caller(kumo: Kumo, context: Context) -> Caller:
    caller = caller_of(kumo.callers, context)
    if caller is None:
        message = "This tool address doesn't belong to a conversation or a piece of work."
        raise ToolError(message)
    return caller


def _thread(kumo: Kumo, context: Context) -> str:
    thread = _caller(kumo, context).thread
    if thread is None:
        message = "This tool is for the chat."
        raise ToolError(message)
    return thread


async def _waiting_now(kumo: Kumo) -> str:
    cards = await kumo.store.read(desk_store.waiting)
    if not cards:
        return "Nothing waits on them now."
    listed = ", ".join(f"{card.title} ({card.id})" for card in cards)
    return f"{len(cards)} wait{'s' if len(cards) == 1 else ''} on them now: {listed}."


# Why: a thread's title stays a few words, to read at a glance in the list.
longest_title = 5

type RepeatInput = Annotated[
    Repeat | None,
    Field(
        description="For one that comes back, such as weekdays at 09:00, on their local clock "
        "wherever they are. left: how many times are left, counting the next, when you know. "
        "until: its last day, YYYY-MM-DD, when you know."
    ),
]


class SourceInput(WakeUpSource):
    account: Annotated[str | None, Field(description="mail: the account.")] = None
    message_id: Annotated[str | None, Field(description="mail: its Message-ID.")] = None
    event_uid: Annotated[str | None, Field(description="calendar: the event's uid.")] = None


def _source(given: SourceInput) -> WakeUpSource:
    mail = None
    if given.kind is SourceKind.MAIL and given.message_id:
        mail = SourceMail(account=given.account, message_id=given.message_id)
    event = given.event_uid if given.kind is SourceKind.CALENDAR else None
    return WakeUpSource(
        kind=given.kind, title=" ".join(given.title.split()), mail=mail, event=event
    )


def _capability_tools(kumo: Kumo, tools: MCPServer) -> None:
    @tools.tool()
    async def capability_operations(capability: str) -> str:
        """List what a capability can do, each operation with what it takes, as JSON."""
        try:
            manifest = kumo.host.operations(capability)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return manifest.model_dump_json()

    @tools.tool()
    async def capability_call(
        capability: str,
        operation: str,
        context: Context,
        params: Annotated[
            dict[str, JsonValue] | None, Field(description="The operation's input.")
        ] = None,
    ) -> CallToolResult:
        """Run one of a capability's operations with its input."""
        caller = _caller(kumo, context)
        try:
            result = await kumo.host.call(capability, operation, params or {}, caller)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        content: list[ContentBlock] = [TextContent(type="text", text=result.text)]
        for path in result.images:
            data = await asyncio.to_thread(Path(path).read_bytes)
            content.append(
                ImageContent(
                    type="image", data=base64.b64encode(data).decode(), mime_type="image/png"
                )
            )
        return CallToolResult(content=content)


def _shared(kumo: Kumo, tools: MCPServer, *, work: bool) -> None:
    _capability_tools(kumo, tools)
    understanding_tools.register(tools, kumo.understanding)
    dream_tools.register(tools, kumo.dreams, kumo.callers, work=work)
    calendar_tools.register(tools, kumo.calendars)
    places_tools.register(tools, kumo.places)

    @tools.tool()
    async def set_wake_up(
        title: Annotated[
            str,
            Field(
                description="What it is in a few plain words, as they'd say it, for their plans: "
                "such as “Ask how the technical went”. No notes to yourself."
            ),
        ],
        what: Annotated[str, Field(description="What you'll do when you wake, in a line.")],
        why: Annotated[
            str,
            Field(description="What you'll want in mind when you wake: why it matters."),
        ],
        asked: Annotated[
            bool, Field(description="True when they asked for it; false when you set it yourself.")
        ],
        source: Annotated[SourceInput, Field(description="Where it came from.")],
        at: Annotated[
            datetime | None,
            Field(
                description="When, as an instant with its offset, such as 2026-11-12T15:30:00Z. "
                "Leave out for a repeating one to start at its next time."
            ),
        ] = None,
        repeat: RepeatInput = None,
        motion: Annotated[
            str | None, Field(description="The thing in motion it's about, by id.")
        ] = None,
    ) -> str:
        """Set a time to wake up and look at something, one-off or repeating.

        At a concrete time you've worked out, such as when the interview ends. When it comes due
        you look first, then message them, move it or drop it. Setting one is quiet: it shows in
        your plans on their Desk by its title, where they can move or cancel it. Something that
        comes round is one wake-up with a repeat, never one per day, with its end when you know
        it; when <wake_ups> already has one for this, move it instead.
        """
        given = SetWakeUp(
            title=title,
            what=what,
            why=why,
            at=at,
            repeat=repeat,
            asked=asked,
            source=_source(source),
            motion=motion,
        )
        try:
            made = await kumo.wake_ups.set(given)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"Set {made.id} for {times.when(made.at, await kumo.zone())}."

    @tools.tool()
    async def move_wake_up(
        wake_up: Annotated[str, Field(description="Its id, such as w_…")],
        at: Annotated[
            datetime | None, Field(description="The new time, an instant with its offset.")
        ] = None,
        repeat: RepeatInput = None,
        one_off: Annotated[bool, Field(description="True to stop it repeating.")] = False,
        title: str | None = None,
        what: str | None = None,
        why: str | None = None,
    ) -> str:
        """Move one of your wake-ups, or change how it repeats, its title or what it's for.

        When life moves, such as the event it's for moving, them travelling, or now being the
        wrong moment. For a repeating one, at moves only its next time.
        """
        edit = WakeUpEdit(at=at, repeat=repeat, one_off=one_off, title=title, what=what, why=why)
        try:
            moved = await kumo.wake_ups.change(wake_up, edit)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"{moved.title} is at {times.when(moved.at, await kumo.zone())} now."

    @tools.tool()
    async def drop_wake_up(
        wake_up: Annotated[str, Field(description="Its id, such as w_…")],
        reason: Annotated[str, Field(description="Why, in a line.")],
    ) -> str:
        """Drop one of your wake-ups by its id, when it's moot or they no longer want it."""
        del reason
        try:
            dropped = await kumo.wake_ups.drop(wake_up)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"Dropped {dropped.title}."

    @tools.tool()
    async def add_card(
        kind: Literal["question", "offer", "times"],
        title: Annotated[str, Field(description="One line, such as “Binned a Revolut mail”.")],
        text: Annotated[
            str | None, Field(description="question and offer: what you ask or offer.")
        ] = None,
        options: list[CardOption] | None = None,
        allows_text: bool = False,
        purpose: Annotated[
            str | None, Field(description="times: such as “A first call with Clara at Northwind”.")
        ] = None,
        slots: list[Slot] | None = None,
        until: Annotated[
            datetime | None,
            Field(
                description="When it stops mattering, as a time with its offset: it leaves the "
                "Desk by itself then. Leave it out for a card that waits however long it takes."
            ),
        ] = None,
    ) -> str:
        """Put a card in Waiting on you on their Desk.

        A `question` when you're not sure, an `offer` of something you'd take on, or `times` for
        them to check against their work calendar.
        """
        card = NewCard(
            kind=CardKind(kind),
            title=title,
            text=text,
            options=tuple(options or ()),
            allows_text=allows_text,
            purpose=purpose,
            slots=tuple(slots or ()),
            until=until,
        )
        added = await kumo.desk.add_card(card)
        return f"Put {added.title} on the Desk as {added.id}. {await _waiting_now(kumo)}"

    @tools.tool()
    async def change_card(
        card: Annotated[str, Field(description="The card's id, such as k_…")],
        title: str | None = None,
        text: str | None = None,
        options: list[CardOption] | None = None,
        allows_text: bool | None = None,
        purpose: str | None = None,
        slots: list[Slot] | None = None,
        until: datetime | None = None,
    ) -> str:
        """Change a question, offer or times card while it waits; give only what changes.

        It keeps its place, marked changed.
        """
        found = await kumo.store.read(desk_store.find_card, card)
        if found is None:
            message = f"No card {card} is waiting on them. {await _waiting_now(kumo)}"
            raise ToolError(message)
        if found.kind not in {CardKind.QUESTION, CardKind.OFFER, CardKind.TIMES}:
            message = f"{found.title} is Ito's own: answer it for them, or clear it."
            raise ToolError(message)
        fresh = NewCard(
            kind=found.kind,
            title=title or found.title,
            text=text if text is not None else found.text,
            options=tuple(options) if options is not None else found.options,
            allows_text=found.allows_text if allows_text is None else allows_text,
            purpose=purpose if purpose is not None else found.purpose,
            slots=tuple(slots) if slots is not None else found.slots,
            until=until if until is not None else found.until,
            motion=found.motion,
        )
        try:
            changed = await kumo.desk.change_card(card, fresh)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"It shows {changed.title} now."

    @tools.tool()
    async def answer_card(
        card: Annotated[str, Field(description="The card's id, such as k_…")],
        option: Annotated[
            str | None, Field(description="The label of the option they chose.")
        ] = None,
        slots: Annotated[
            list[int] | None,
            Field(description="times: the indexes of the times that are clear, from 0."),
        ] = None,
        text: Annotated[
            str | None, Field(description="Their answer in a line, when no option fits.")
        ] = None,
    ) -> str:
        """Answer a card on their Desk for them, once they've settled it with you in the chat.

        Only ever their own answer, never your guess. A draft or an invite is acted on as their
        tap would be; any other card is settled at once and recorded in Done, and acting on it is
        up to you.
        """
        answer = CardAnswer(option=option, slots=slots, text=text)
        try:
            working = await kumo.desk.answer(card, answer, by_kumo=True)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        if working is not None:
            return (
                f"Answered {working.title} for them; it's being acted on as their tap would be, "
                "and leaves the Desk once that's done."
            )
        return (
            "Answered it for them and took it off the Desk. Nothing else acts on it, so do what "
            f"follows yourself. {await _waiting_now(kumo)}"
        )

    @tools.tool()
    async def clear_card(
        card: Annotated[str, Field(description="The card's id, such as k_…")],
        reason: Annotated[str, Field(description="Why it's settled, in a line.")],
    ) -> str:
        """Take a card off Waiting on you once it's settled or can't help any more.

        It's recorded in their Done list with the reason. It only leaves the Desk: nothing is sent
        or deleted.
        """
        try:
            cleared = await kumo.desk.clear(card, " ".join(reason.split()) or None)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return f"Took {cleared.title} off the Desk. {await _waiting_now(kumo)}"

    @tools.tool()
    async def set_desk_line(
        text: Annotated[str, Field(description="A sentence or two, at most 140 characters.")],
        mood: Annotated[
            str, Field(description="One word, such as bright, calm, cosy, focused, drowsy, proud.")
        ],
    ) -> str:
        """Set your line under your face on their Desk, the first thing they read, with your mood.

        Something for them about now, in your own voice: encouragement before something real, a
        thought about their day, a fitting quote, or something fun. Never a status report or a
        count. Change it when its moment passes. Empty text clears it. It never notifies.
        """
        try:
            shown = await kumo.desk.set_line(text, mood)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        return "Cleared your line." if shown is None else "It's at the top of their Desk."

    @tools.tool()
    async def keep_image(
        url: Annotated[str, Field(description="The picture's address on the web.")],
        alt: Annotated[str, Field(description="What it shows, in a few words.")],
        credit: Annotated[str | None, Field(description="Who made it, when it's known.")] = None,
    ) -> str:
        """Keep a picture from the web, so a page or a thing in motion can show it.

        Use a real photo that fits; it's kept on their server, with where it came from.
        """
        try:
            kept = await kumo.files.fetch(url)
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        picture = {"attachment": kept.id, "alt": alt, "source_url": url, "credit": credit}
        return f"Kept it as {kept.id}. Use it as a picture: {json.dumps(picture)}"

    @tools.tool()
    async def read_thread(
        thread: Annotated[str, Field(description="The thread's id; main is the main chat.")],
        before: Annotated[
            int | None, Field(description="A position, for earlier messages.")
        ] = None,
    ) -> str:
        """Read a thread's messages, newest last: what was said there, by them and by you."""
        found = await kumo.store.read(store.read_messages, thread, before)
        if found is None:
            message = f"There's no thread {thread}."
            raise ToolError(message)
        lines = [
            f"[{m.position}] {m.at:%Y-%m-%d %H:%M} {'they' if m.role == 'you' else 'you'}: {m.text}"
            for m in found.messages
            if m.role == "you" or m.kind == "reply"
        ]
        more = "\n(more before: give before with the first position)" if found.more else ""
        return "\n".join(lines) + more or "Nothing said there yet."

    @tools.tool()
    async def update_thread(
        context: Context,
        state: Literal["open", "done"] | None = None,
        result: Annotated[
            str | None,
            Field(
                description="Where it stands or how it ended, in a short line, such as "
                '"Noodles, laab, skewers · £47 for two"; it shows beside it in their threads.',
                max_length=90,
            ),
        ] = None,
        title: Annotated[
            str | None, Field(description="A better name, of one to five words.", max_length=60)
        ] = None,
        thread: Annotated[str | None, Field(description="Left out, the thread you're in.")] = None,
    ) -> str:
        """Keep a side thread up to date: mark it done or open, give its line, or rename it.

        Mark it done once its subject is settled. Its line says where it stands in a few words,
        and shows beside it in their list of threads.
        """
        target = thread or _caller(kumo, context).thread
        if target is None:
            message = "Say which thread."
            raise ToolError(message)
        name = None if title is None else " ".join(title.split())
        if name is not None and not 0 < len(name.split()) <= store.title_words:
            message = "A title is one to five words."
            raise ToolError(message)
        line = None if result is None else " ".join(result.split()) or None
        updated = await kumo.store.write(
            store.edit_thread,
            target,
            None if state is None else ThreadState(state),
            by=Role.KUMO,
            title=name,
            result=line,
        )
        if updated is None:
            message = "There's no such thread."
            raise ToolError(message)
        where = "" if updated.result is None else f": {updated.result}"
        return f"{updated.title} is {updated.state}{where}."


def build_chat(kumo: Kumo) -> MCPServer:
    tools = MCPServer("ito")
    _shared(kumo, tools, work=False)
    conversation = kumo.conversation

    async def ask_in_chat(context: Context, question: str, options: list[str]) -> str | None:
        return await conversation.ask(_thread(kumo, context), question, options)

    memory_tools.register(tools, kumo.memory, ask_in_chat)
    motion_tools.register(
        tools, kumo.motions, ask_in_chat, lambda context: _caller(kumo, context).thread
    )
    made_tools.register(
        tools, kumo.made, ask_in_chat, lambda context: _caller(kumo, context).thread
    )

    @tools.tool()
    async def show_file(
        path: Annotated[str, Field(description="The file in your workspace, such as cv.pdf.")],
        context: Context,
        note: Annotated[str | None, Field(description="A line about it, shown with it.")] = None,
    ) -> str:
        """Show them a file in the chat, such as a PDF you made, to look at before it goes anywhere.

        Each time you show a changed file, that's its next version; the same version can go into
        a mail draft by its path under shown/.
        """
        thread = _thread(kumo, context)
        try:
            shown, attachment, _ = await kumo.files.show(path, note)
            await conversation.say(thread, note or "", [attachment.id])
        except ItoError as failed:
            raise ToolError(failed.title) from failed
        version = len(shown.versions)
        stored = f"shown/{attachment.id}/{attachment.name}"
        return f"Showed {attachment.name} (version {version}); it's at {stored} for a draft."

    @tools.tool()
    async def ask(
        question: Annotated[str, Field(description="One question only they can answer.")],
        options: Annotated[
            list[str | AskOption],
            Field(
                description="Up to six short answers to tap, most likely first: a label, or a "
                "label with a description and, on the one option that goes ahead, acts.",
                max_length=6,
            ),
        ],
        context: Context,
        preview: Annotated[
            str | None,
            Field(description="For an approval: exactly what would happen, such as the draft."),
        ] = None,
        attachments: Annotated[
            list[str] | None,
            Field(description="Attachment ids of pictures that would be made public."),
        ] = None,
        allows_text: Annotated[
            bool, Field(description="Whether they can type their own answer too.")
        ] = True,
    ) -> str:
        """Ask them and wait for their answer: whatever they send next in this thread.

        Before anything consequential, such as booking, buying, sending or deleting, ask for
        their approval with a preview and acts on the option that goes ahead.
        """
        thread = _thread(kumo, context)
        try:
            answer = await conversation.ask(
                thread,
                question,
                options,
                preview=preview,
                attachments=attachments or [],
                allows_text=allows_text,
            )
        except ItoError as problem:
            raise ToolError(problem.title) from problem
        return "They stopped before answering." if answer is None else f"They answered: {answer}"

    @tools.tool()
    async def start_thread(
        title: Annotated[str, Field(description="A short name for the subject.", max_length=80)],
        context: Context,
    ) -> str:
        """Move their message out of the main chat into a side thread of its own, which answers it.

        Call it before you say anything; this turn ends and the side thread takes over.
        """
        thread = _thread(kumo, context)
        try:
            side = await conversation.branch(thread, title)
        except ItoError as problem:
            raise ToolError(problem.title) from problem
        return f'Moved into the side thread "{side.title}" ({side.id}); you answer there.'

    @tools.tool()
    async def compact_conversation(context: Context) -> str:
        """Compact this conversation once this turn ends: older turns become a summary.

        When it has grown long and its early detail no longer matters, before it slows you down.
        """
        thread = _thread(kumo, context)
        settings = await kumo.store.read(current)
        if not settings.compaction.allowed:
            message = "They've turned off compacting in Settings."
            raise ToolError(message)
        kumo.compact_after.add(thread)
        return "It's compacted once this turn ends."

    return tools


def build_cli(kumo: Kumo) -> MCPServer:
    tools = MCPServer("ito-cli")

    _capability_tools(kumo, tools)

    mail_tools.register(tools, kumo.mails)
    contacts_tools.register(tools, kumo.contacts)
    return tools


def build_work(kumo: Kumo) -> MCPServer:
    tools = MCPServer("ito-work")
    _shared(kumo, tools, work=True)
    onboarding_tools.register(tools, kumo.getting_started)
    memory_tools.register(tools, kumo.memory, None)
    motion_tools.register(tools, kumo.motions, None, lambda c: _caller(kumo, c).thread)
    made_tools.register(tools, kumo.made, None, lambda c: _caller(kumo, c).thread)

    @tools.tool()
    async def post(
        text: Annotated[str, Field(description="One or two lines, plain words.")],
        context: Context,
        thread: Annotated[
            str | None, Field(description="The id of the open thread it's about.")
        ] = None,
        new_thread: Annotated[
            str | None,
            Field(description="Start a thread for it with this title, of one to five words."),
        ] = None,
        urgent: Annotated[
            bool,
            Field(
                description="Only for what truly can't wait, such as a same-day change or "
                "something blocked on them with a deadline: it breaks through their Focus."
            ),
        ] = False,
    ) -> str:
        """Message them: it notifies their phone at once.

        One message per thing, in plain words; say nothing when nothing's worth their attention.
        What's about one of their open threads goes in that thread; something new that will need
        its own back-and-forth can start a thread. Everything else goes in the main chat.
        """
        caller = _caller(kumo, context)
        if not text.strip():
            message = "Give the message's text."
            raise ToolError(message)
        if thread and new_thread:
            message = "Post in a thread, or start one: not both."
            raise ToolError(message)
        title = None if new_thread is None else " ".join(new_thread.split())
        if title is not None and len(title.split()) > longest_title:
            message = "A thread's title is one to five words."
            raise ToolError(message)
        by = caller.by if caller.by is not StartedBy.YOU else StartedBy.WORK
        sent = await kumo.post(
            text.strip(), by, urgent=urgent, thread=thread or main, new_thread=title
        )
        if sent is None:
            message = f"There's no thread {thread}."
            raise ToolError(message)
        if caller.run is not None:
            kumo.background.posted(caller.run)
        where = "" if sent.thread == main else f", in {sent.thread}"
        return f"Sent as {sent.id}{where}."

    @tools.tool()
    async def done(
        text: Annotated[str, Field(description="What you did, in a line.")],
        context: Context,
        reason: Annotated[str | None, Field(description="Why, in a line.")] = None,
        track: Annotated[
            str | None, Field(description="The learning track it's in, by id.")
        ] = None,
    ) -> str:
        """Record one thing you did without them, for their Done list, with why in a line.

        So they can see it and tell you when you got it wrong.
        """
        line = " ".join(text.split())
        if not line:
            message = "Say what you did."
            raise ToolError(message)
        if track is not None and not await kumo.understanding.exists(track):
            message = f"There's no track {track}."
            raise ToolError(message)
        run = _caller(kumo, context).run
        dream = None if run is None else kumo.dreams.run_of(run)
        new = NewDone(
            text=line, reason=reason, track=track, dream=None if dream is None else dream.id
        )
        entry = await kumo.desk.add_done(new)
        return f"Recorded {entry.id}."

    return tools
