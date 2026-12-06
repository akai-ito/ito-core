import json
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import (
    ColumnElement,
    Connection,
    Row,
    and_,
    bindparam,
    func,
    insert,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.sqlite import insert as insert_or

from ito.conversation.models import (
    Ask,
    AskChange,
    AskOption,
    AskState,
    Message,
    MessageAppend,
    MessagePut,
    MessagesRead,
    NewMessage,
    Outcome,
    Quote,
    Role,
    Shared,
    StartedBy,
    Step,
    StepChange,
    StepState,
    Thread,
    ThreadChange,
    ThreadDone,
    ThreadNews,
    ThreadsRead,
    ThreadState,
    Turn,
    TurnChange,
    TurnState,
    main,
)
from ito.conversation.tables import asks, messages, steps, threads, turns
from ito.core.models import Model
from ito.core.problems import ConflictError, NotFoundError
from ito.core.text import first_line
from ito.desk.tables import done
from ito.engine.events import Input, MessageKind, StepKind, StepStarted, StepUpdated
from ito.files import store as files_store
from ito.files.models import Attachment, AttachmentKind
from ito.store.database import Tx, cursor

page = 50
title_words = 5


def _thread(row: Row[tuple[object, ...]]) -> Thread:
    news = (
        None
        if row.news_message is None
        else ThreadNews(message=row.news_message, text=row.news_text, at=row.news_at)
    )
    return Thread(
        id=row.id,
        title=row.title,
        state=ThreadState(row.state),
        started_at=row.started_at,
        by=Role(row.by),
        position=row.position,
        replies=row.replies,
        last_at=row.last_at or row.started_at,
        done=None if row.done_at is None else ThreadDone(at=row.done_at, by=Role(row.done_by)),
        picture=row.picture,
        page=row.page,
        anchor=row.anchor,
        result=row.result,
        news=news,
    )


def line_of(text: str, attachments: Sequence[Attachment] = ()) -> str:
    if line := first_line(text):
        return line
    if any(a.kind is AttachmentKind.IMAGE for a in attachments):
        return "A photo"
    return "A file" if attachments else "A message"


def first_words(text: str, attachments: Sequence[Attachment] = ()) -> str:
    return " ".join(line_of(text, attachments).rstrip("…").split()[:title_words])


def _message(row: Row[tuple[object, ...]]) -> Message:
    return Message(
        id=row.id,
        thread=row.thread,
        turn=row.turn,
        role=Role(row.role),
        kind=None if row.kind is None else MessageKind(row.kind),
        text=row.text,
        at=row.at,
        position=row.position,
        outcome=None if row.outcome is None else Outcome(row.outcome),
        quotes=(
            None
            if row.quotes_message is None
            else Quote(message=row.quotes_message, text=row.quotes_text)
        ),
        done=row.done,
        share=None if row.share is None else Shared.model_validate_json(row.share),
    )


def _turn(row: Row[tuple[object, ...]]) -> Turn:
    return Turn(
        id=row.id,
        thread=row.thread,
        started_by=StartedBy(row.started_by),
        inputs=tuple(json.loads(row.inputs)),
        state=TurnState(row.state),
        status=row.status,
        outcome=None if row.outcome is None else Outcome(row.outcome),
        error=row.error,
        started_at=row.started_at,
        ended_at=row.ended_at,
    )


def _step(row: Row[tuple[object, ...]]) -> Step:
    return Step(
        id=row.id,
        thread=row.thread,
        turn=row.turn,
        kind=StepKind(row.kind),
        title=row.title,
        detail=row.detail,
        facts=json.loads(row.facts),
        state=StepState(row.state),
        position=row.position,
        at=row.at,
    )


def _position(tx: Tx, thread: str) -> int:
    taken = tx.execute(
        update(threads)
        .where(threads.c.id == thread)
        .values(next_position=threads.c.next_position + 1)
        .returning(threads.c.next_position)
    ).scalar_one()
    return int(taken) - 1


def _ask(connection: Connection, row: Row[tuple[object, ...]]) -> Ask:
    return Ask(
        id=row.id,
        thread=row.thread,
        turn=row.turn,
        question=row.question,
        options=tuple(AskOption.model_validate(o) for o in json.loads(row.options)),
        preview=row.preview,
        attachments=tuple(files_store.of_ids(connection, json.loads(row.attachments))),
        allows_text=row.allows_text,
        state=AskState(row.state),
        answer=row.answer,
        at=row.at,
    )


def _put_ask(tx: Tx, id_: str) -> Ask:
    ask = _ask(tx.connection, tx.execute(select(asks).where(asks.c.id == id_)).one())
    tx.change(AskChange(**tx.stamp(), key=ask.id, value=ask))
    return ask


class Asking(Model):
    question: str
    options: tuple[AskOption, ...]
    preview: str | None = None
    attachments: tuple[str, ...] = ()
    allows_text: bool = True


def open_ask(tx: Tx, id_: str, turn: str, asking: Asking) -> Ask:
    thread = tx.execute(select(turns.c.thread).where(turns.c.id == turn)).scalar_one()
    if missing := files_store.missing(tx.connection, asking.attachments):
        message = f"There's no attachment {', '.join(missing)}."
        raise NotFoundError(message)
    tx.execute(
        insert(asks).values(
            id=id_,
            thread=thread,
            turn=turn,
            question=asking.question,
            options=json.dumps([o.model_dump() for o in asking.options]),
            preview=asking.preview,
            attachments=json.dumps(list(asking.attachments)),
            allows_text=asking.allows_text,
            state=AskState.OPEN,
            at=tx.now,
        )
    )
    return _put_ask(tx, id_)


def settle_ask(tx: Tx, id_: str, answer: str | None) -> Ask:
    state = AskState.CANCELLED if answer is None else AskState.ANSWERED
    tx.execute(update(asks).where(asks.c.id == id_).values(state=state, answer=answer))
    return _put_ask(tx, id_)


def branch(tx: Tx, id_: str, title: str, moved: Sequence[str]) -> Thread:
    start_thread(tx, id_, title, by=Role.KUMO)
    for message in moved:
        _move(tx, message, id_)
    return _put_thread(tx, id_)


def _move(tx: Tx, id_: str, thread: str) -> None:
    row = _row(tx, id_)
    if _counts(row):
        left = update(threads).where(threads.c.id == row.thread)
        tx.execute(left.values(replies=func.max(threads.c.replies - 1, 0)))
        if row.thread != main:
            _put_thread(tx, row.thread)
    tx.execute(
        update(messages)
        .where(messages.c.id == id_)
        .values(thread=thread, position=_position(tx, thread), moved_from=row.thread)
    )
    _put_message(tx, id_)
    _held(tx, id_, moved=True)


def _put_message(tx: Tx, id_: str) -> Message:
    message = _message(tx.execute(select(messages).where(messages.c.id == id_)).one())
    message = _attached(tx.connection, [message])[0]
    tx.change(MessagePut(**tx.stamp(), key=message.id, value=message))
    return message


def _attached(connection: Connection, found: list[Message]) -> list[Message]:
    by_message = files_store.of_messages(connection, [m.id for m in found])
    return [
        m.model_copy(update={"attachments": tuple(by_message[m.id])}) if m.id in by_message else m
        for m in found
    ]


def _put_turn(tx: Tx, id_: str) -> Turn:
    turn = _turn(tx.execute(select(turns).where(turns.c.id == id_)).one())
    tx.change(TurnChange(**tx.stamp(), key=turn.id, value=turn))
    return turn


def _put_step(tx: Tx, id_: str) -> Step:
    step = _step(tx.execute(select(steps).where(steps.c.id == id_)).one())
    tx.change(StepChange(**tx.stamp(), key=step.id, value=step))
    return step


def _put_thread(tx: Tx, id_: str) -> Thread:
    thread = _thread(tx.execute(select(threads).where(threads.c.id == id_)).one())
    tx.change(ThreadChange(**tx.stamp(), key=thread.id, value=thread))
    return thread


def ensure_main(tx: Tx) -> None:
    values = {"id": main, "title": "Kumo", "state": ThreadState.OPEN, "started_at": tx.now}
    values |= {"by": Role.KUMO, "last_at": tx.now}
    tx.execute(insert_or(threads).values(**values, next_position=1).on_conflict_do_nothing())


def _latest_in_main(tx: Tx) -> int:
    taken = select(threads.c.next_position).where(threads.c.id == main)
    return max(int(tx.execute(taken).scalar_one_or_none() or 1) - 1, 0)


def came_from(connection: Connection, thread: str | None) -> int | None:
    # Why: what Kumo makes points back at the main-chat message it answered: from the main chat,
    # the last thing you said there; from a side thread, the thread's line; from work, nothing.
    if thread is None:
        return None
    if thread != main:
        found = select(threads.c.position).where(threads.c.id == thread)
        return connection.execute(found).scalar_one_or_none()
    said = (
        select(messages.c.position)
        .where((messages.c.thread == main) & (messages.c.role == Role.YOU))
        .order_by(messages.c.position.desc())
        .limit(1)
    )
    return connection.execute(said).scalar_one_or_none()


def _counts(row: Row[tuple[object, ...]]) -> bool:
    return row.role == Role.YOU or row.kind != MessageKind.NOTE


def _held(tx: Tx, message: str, *, moved: bool = False) -> None:
    # Why: a thread's count, latest time, picture, news and state follow its messages as they
    # come, in the same transaction, so nothing counts them on a read.
    row = _row(tx, message)
    if not _counts(row):
        return
    thread = tx.execute(select(threads).where(threads.c.id == row.thread)).one()
    attached = files_store.of_messages(tx.connection, [message]).get(message, [])
    values: dict[str, object] = {"replies": threads.c.replies + 1}
    if thread.last_at is None or row.at > thread.last_at:
        values["last_at"] = row.at
    photo = next((a.id for a in attached if a.kind is AttachmentKind.IMAGE), None)
    if thread.picture is None and photo is not None:
        values["picture"] = photo
    if not moved and row.role == Role.YOU:
        values |= {"state": ThreadState.OPEN, "done_at": None, "done_by": None, **_no_news}
    elif not moved and row.outcome == Outcome.COMPLETED and row.text.strip() and row.thread != main:
        text = line_of(row.text, attached)
        values |= {"news_message": message, "news_text": text, "news_at": row.at}
    tx.execute(update(threads).where(threads.c.id == row.thread).values(**values))
    if row.thread != main:
        _put_thread(tx, row.thread)


def holds_page(tx: Tx, thread: str) -> None:
    held = (threads.c.id == thread) & (threads.c.id != main) & threads.c.page.is_(False)
    if tx.execute(update(threads).where(held).values(page=True)).rowcount:
        _put_thread(tx, thread)


def interrupt_unfinished(tx: Tx) -> None:
    # Why: a turn still running when the server stopped can't go on, so it ends, and says why.
    running = tx.execute(select(turns.c.id).where(turns.c.state != TurnState.ENDED)).scalars()
    for turn in list(running):
        end_turn(tx, turn, Outcome.INTERRUPTED, None)
    waiting = tx.execute(select(asks.c.id).where(asks.c.state == AskState.OPEN)).scalars()
    for ask in list(waiting):
        settle_ask(tx, ask, None)


def _insert_thread(
    tx: Tx, id_: str, title: str, by: Role, anchor: str | None = None, *, named: bool = True
) -> None:
    position = _latest_in_main(tx)
    if anchor is not None:
        found = select(messages.c.position).where(messages.c.id == anchor)
        position = tx.execute(found).scalar_one()
    values = {"id": id_, "title": title, "state": ThreadState.OPEN, "started_at": tx.now}
    values |= {"by": by, "position": position, "last_at": tx.now, "anchor": anchor}
    tx.execute(insert(threads).values(**values, next_position=1, named=named))


def start_thread(tx: Tx, id_: str, title: str, *, by: Role) -> Thread:
    _insert_thread(tx, id_, title, by)
    return _put_thread(tx, id_)


def edit_thread(
    tx: Tx,
    id_: str,
    state: ThreadState | None = None,
    *,
    by: Role,
    title: str | None = None,
    result: str | None = None,
) -> Thread | None:
    values: dict[str, object] = {} if result is None else {"result": result}
    if title is not None:
        values |= {"title": title, "named": True}
    found = tx.execute(select(threads.c.state).where(threads.c.id == id_)).first()
    if found is None:
        return None
    if state is not None and state != found.state:
        done = state is ThreadState.DONE
        values |= {
            "state": state,
            "done_at": tx.now if done else None,
            "done_by": by if done else None,
        }
    if values:
        tx.execute(update(threads).where(threads.c.id == id_).values(**values))
    return _put_thread(tx, id_)


def see_thread(tx: Tx, id_: str) -> Thread | None:
    found = tx.execute(select(threads.c.news_message).where(threads.c.id == id_)).first()
    if found is None:
        return None
    if found.news_message is None:
        return read_thread(tx.connection, id_)
    tx.execute(update(threads).where(threads.c.id == id_).values(**_no_news))
    return _put_thread(tx, id_)


_no_news = {"news_message": None, "news_text": None, "news_at": None}


# Why: where a message you send goes is read before its thread's lane is taken: a thread, or
# none yet when it starts one, and what it quotes.
class Placement(Model):
    thread: str | None
    anchor: str | None = None
    quotes: Quote | None = None


def place(connection: Connection, new: NewMessage) -> Placement:
    known = select(messages.c.thread).where(messages.c.id == new.id)
    if (thread := connection.execute(known).scalar_one_or_none()) is not None:
        return Placement(thread=thread)
    if new.reply_to is None:
        return Placement(thread=None if new.new_thread else new.thread)
    target = connection.execute(select(messages).where(messages.c.id == new.reply_to)).first()
    if target is None:
        message = f"There's no message {new.reply_to} to reply to."
        raise NotFoundError(message)
    if target.thread != main:
        attached = files_store.of_messages(connection, [target.id]).get(target.id, [])
        quote = Quote(message=target.id, text=line_of(target.text, attached))
        return Placement(thread=target.thread, quotes=quote)
    anchored = select(threads.c.id).where(threads.c.anchor == target.id).limit(1)
    if (thread := connection.execute(anchored).scalar_one_or_none()) is not None:
        return Placement(thread=thread)
    return Placement(thread=None, anchor=target.id)


def move_message(tx: Tx, id_: str, thread: str) -> Message | None:
    row = tx.execute(select(messages.c.thread).where(messages.c.id == id_)).first()
    if row is None:
        return None
    if tx.execute(select(threads.c.id).where(threads.c.id == thread)).first() is None:
        message = f"There's no thread {thread}."
        raise NotFoundError(message)
    anchored = select(threads.c.id).where(threads.c.anchor == id_).limit(1)
    if tx.execute(anchored).first() is not None:
        message = "A thread hangs from this message, so it stays in the main chat."
        raise ConflictError(message)
    if row.thread != thread:
        _move(tx, id_, thread)
    return _attached(tx.connection, [_message(_row(tx, id_))])[0]


def _row(tx: Tx, id_: str) -> Row[tuple[object, ...]]:
    return tx.execute(select(messages).where(messages.c.id == id_)).one()


class Destination(Model):
    thread: str
    starts: bool = False
    anchor: str | None = None
    quotes: Quote | None = None
    share: Shared | None = None


def receive(
    tx: Tx, new: NewMessage, start: str | None, to: Destination
) -> tuple[Message, bool] | None:
    # Why: the app makes the id, so a message id already known is the same message sent again.
    known = tx.execute(select(messages).where(messages.c.id == new.id)).first()
    if known is not None:
        return _message(known), False
    thread = to.thread
    if to.starts:
        attached = files_store.of_ids(tx.connection, new.attachments)
        title = first_words(new.text, attached)
        _insert_thread(tx, thread, title, Role.YOU, to.anchor, named=False)
    elif tx.execute(select(threads.c.id).where(threads.c.id == thread)).first() is None:
        return None
    if missing := files_store.missing(tx.connection, new.attachments):
        message = f"There's no attachment {', '.join(missing)}: send it first."
        raise NotFoundError(message)
    position = _position(tx, thread)
    if start is not None:
        _insert_turn(tx, start, thread, [new.id], StartedBy.YOU)
    quotes = to.quotes
    tx.execute(
        insert(messages).values(
            id=new.id,
            thread=thread,
            turn=start,
            role=Role.YOU,
            text=new.text,
            at=tx.now,
            position=position,
            quotes_message=None if quotes is None else quotes.message,
            quotes_text=None if quotes is None else quotes.text,
            done=new.done,
            share=None if to.share is None else to.share.model_dump_json(),
        )
    )
    files_store.link(tx, new.id, new.attachments)
    _held(tx, new.id)
    message = _put_message(tx, new.id)
    if start is not None:
        _put_turn(tx, start)
    return message, True


def _insert_turn(tx: Tx, id_: str, thread: str, inputs: Sequence[str], by: StartedBy) -> None:
    tx.execute(
        insert(turns).values(
            id=id_,
            thread=thread,
            started_by=by,
            inputs=json.dumps(list(inputs)),
            state=TurnState.RUNNING,
            started_at=tx.now,
        )
    )


def start_turn(tx: Tx, id_: str, thread: str, inputs: Sequence[str], by: StartedBy) -> Turn:
    _insert_turn(tx, id_, thread, inputs, by)
    for message in inputs:
        tx.execute(update(messages).where(messages.c.id == message).values(turn=id_))
        _put_message(tx, message)
    return _put_turn(tx, id_)


def join_turn(tx: Tx, turn: str, message: str) -> Turn:
    inputs = json.loads(tx.execute(select(turns.c.inputs).where(turns.c.id == turn)).scalar_one())
    tx.execute(
        update(turns).where(turns.c.id == turn).values(inputs=json.dumps([*inputs, message]))
    )
    tx.execute(update(messages).where(messages.c.id == message).values(turn=turn))
    _put_message(tx, message)
    return _put_turn(tx, turn)


def set_status(tx: Tx, turn: str, label: str) -> None:
    tx.execute(update(turns).where(turns.c.id == turn).values(status=label))
    _put_turn(tx, turn)


def stopping(tx: Tx, turn: str) -> Turn | None:
    running = (turns.c.id == turn) & (turns.c.state == TurnState.RUNNING)
    if tx.execute(update(turns).where(running).values(state=TurnState.STOPPING)).rowcount == 0:
        return None
    return _put_turn(tx, turn)


def end_turn(tx: Tx, turn: str, outcome: Outcome, error: str | None) -> Turn:
    open_messages = (messages.c.turn == turn) & (messages.c.role == Role.KUMO)
    unfinished = tx.execute(
        select(messages.c.id).where(open_messages & messages.c.outcome.is_(None))
    ).scalars()
    for message in list(unfinished):
        end_text(tx, message, outcome)
    left = StepState.DONE if outcome is Outcome.COMPLETED else StepState.FAILED
    running = tx.execute(
        select(steps.c.id).where((steps.c.turn == turn) & (steps.c.state == StepState.RUNNING))
    ).scalars()
    for step in list(running):
        tx.execute(update(steps).where(steps.c.id == step).values(state=left))
        _put_step(tx, step)
    tx.execute(
        update(turns)
        .where(turns.c.id == turn)
        .values(state=TurnState.ENDED, status=None, outcome=outcome, error=error, ended_at=tx.now)
    )
    return _put_turn(tx, turn)


def start_text(tx: Tx, id_: str, turn: str, thread: str, kind: MessageKind) -> Message:
    tx.execute(
        insert(messages).values(
            id=id_,
            thread=thread,
            turn=turn,
            role=Role.KUMO,
            kind=kind,
            text="",
            at=tx.now,
            position=_position(tx, thread),
        )
    )
    return _put_message(tx, id_)


def say(tx: Tx, id_: str, turn: str, thread: str, text: str, attachments: Sequence[str]) -> Message:
    tx.execute(
        insert(messages).values(
            id=id_,
            thread=thread,
            turn=turn,
            role=Role.KUMO,
            kind=MessageKind.REPLY,
            text=text,
            at=tx.now,
            position=_position(tx, thread),
            outcome=Outcome.COMPLETED,
        )
    )
    files_store.link(tx, id_, attachments)
    said = _put_message(tx, id_)
    _held(tx, id_)
    return said


def append_text(tx: Tx, message: str, text: str) -> None:
    offset = tx.execute(select(func.length(messages.c.text)).where(messages.c.id == message))
    at = int(offset.scalar_one())
    tx.execute(update(messages).where(messages.c.id == message).values(text=messages.c.text + text))
    tx.change(MessageAppend(**tx.stamp(), key=message, offset=at, text=text))


def end_text(tx: Tx, message: str, outcome: Outcome) -> Message:
    tx.execute(update(messages).where(messages.c.id == message).values(outcome=outcome))
    ended = _put_message(tx, message)
    _held(tx, message)
    return ended


def start_step(tx: Tx, id_: str, turn: str, thread: str, started: StepStarted) -> Step:
    tx.execute(
        insert(steps).values(
            id=id_,
            thread=thread,
            turn=turn,
            kind=started.kind,
            title=started.title,
            detail=started.detail,
            facts=json.dumps(started.facts),
            state=StepState.RUNNING,
            position=_position(tx, thread),
            at=tx.now,
        )
    )
    return _put_step(tx, id_)


def update_step(tx: Tx, id_: str, updated: StepUpdated) -> None:
    facts = json.loads(tx.execute(select(steps.c.facts).where(steps.c.id == id_)).scalar_one())
    values = {"facts": json.dumps(facts | updated.facts)}
    if updated.detail is not None:
        values["detail"] = updated.detail
    tx.execute(update(steps).where(steps.c.id == id_).values(**values))
    _put_step(tx, id_)


def end_step(tx: Tx, id_: str, *, failed: bool) -> None:
    state = StepState.FAILED if failed else StepState.DONE
    tx.execute(update(steps).where(steps.c.id == id_).values(state=state))
    _put_step(tx, id_)


def post(
    tx: Tx,
    ids: tuple[str, str],
    thread: str,
    text: str,
    by: StartedBy,
    new_thread: tuple[str, str] | None,
) -> Message | None:
    turn, message = ids
    if new_thread is not None:
        _insert_thread(tx, *new_thread, Role.KUMO)
        thread = new_thread[0]
    elif tx.execute(select(threads.c.id).where(threads.c.id == thread)).first() is None:
        return None
    elif thread != main:
        # Why: Kumo coming back to a thread with something new moves its line to the chat's end.
        back = update(threads).where(threads.c.id == thread)
        tx.execute(back.values(position=_latest_in_main(tx)))
    _insert_turn(tx, turn, thread, [], by)
    tx.execute(
        insert(messages).values(
            id=message,
            thread=thread,
            turn=turn,
            role=Role.KUMO,
            kind=MessageKind.REPLY,
            text=text,
            at=tx.now,
            position=_position(tx, thread),
            outcome=Outcome.COMPLETED,
        )
    )
    posted = _put_message(tx, message)
    _held(tx, message)
    end_turn(tx, turn, Outcome.COMPLETED, None)
    return posted


def hear(tx: Tx, thread: str) -> tuple[list[Message], list[Message]]:
    heard = tx.execute(select(threads.c.heard).where(threads.c.id == thread)).scalar_one()
    since = (messages.c.thread == thread) & (messages.c.position >= heard)
    unheard = since & (turns.c.started_by != StartedBy.YOU) & messages.c.moved_from.is_(None)
    rows = tx.execute(
        select(messages)
        .join(turns, turns.c.id == messages.c.turn)
        .where(unheard)
        .order_by(messages.c.position)
    )
    posts = [_message(row) for row in rows]
    moved = since & messages.c.moved_from.is_not(None)
    rows = tx.execute(select(messages).where(moved).order_by(messages.c.position))
    moved_in = [_message(row) for row in rows]
    tx.execute(update(threads).where(threads.c.id == thread).values(heard=threads.c.next_position))
    return posts, moved_in


def last_reply(connection: Connection, turn: str) -> Message | None:
    replies = (messages.c.turn == turn) & (messages.c.kind == MessageKind.REPLY)
    query = select(messages).where(replies).order_by(messages.c.position.desc()).limit(1)
    row = connection.execute(query).first()
    return None if row is None else _message(row)


def read_thread(connection: Connection, id_: str) -> Thread | None:
    row = connection.execute(select(threads).where(threads.c.id == id_)).first()
    return None if row is None else _thread(row)


def find_messages(connection: Connection, query: str, limit: int) -> list[Message]:
    terms = [w for w in "".join(c if c.isalnum() else " " for c in query).split() if len(w) > 1]
    if not terms:
        return []
    rows = connection.execute(
        text(
            "SELECT m.* FROM message_search s JOIN messages m ON m.rowid = s.rowid "
            "WHERE message_search MATCH :match ORDER BY rank LIMIT :limit"
        ),
        {"match": " AND ".join(f'"{w}"' for w in terms), "limit": limit},
    )
    return [_message(row) for row in rows]


def lines_since(connection: Connection, since: datetime, limit: int = 200) -> list[Message]:
    query = (
        select(messages)
        .where(messages.c.at >= since)
        .where((messages.c.role == Role.YOU) | (messages.c.kind == MessageKind.REPLY))
        .order_by(messages.c.at.desc())
        .limit(limit)
    )
    return [_message(row) for row in reversed(list(connection.execute(query)))]


def today_lines(connection: Connection, since: datetime, limit: int = 40) -> list[Message]:
    query = (
        select(messages)
        .where((messages.c.thread == main) & (messages.c.at >= since))
        .where((messages.c.role == Role.YOU) | (messages.c.kind == MessageKind.REPLY))
        .order_by(messages.c.position.desc())
        .limit(limit)
    )
    return [_message(row) for row in reversed(list(connection.execute(query)))]


def read_inputs(connection: Connection, ids: Sequence[str]) -> list[Input]:
    rows = list(
        connection.execute(
            select(
                messages.c.id,
                messages.c.text,
                messages.c.quotes_text,
                messages.c.done,
                messages.c.share,
            ).where(messages.c.id.in_(ids))
        )
    )
    entries = [row.done for row in rows if row.done is not None]
    found = connection.execute(select(done.c.id, done.c.text).where(done.c.id.in_(entries)))
    done_texts: dict[str, str] = {row.id: row.text for row in found}
    texts = {
        row.id: _with_context(_said(row.text, row.share), row.quotes_text, row.done, done_texts)
        for row in rows
    }
    attached = files_store.of_messages(connection, list(texts))
    inputs: list[Input] = []
    for id_ in ids:
        if id_ not in texts:
            continue
        given = attached.get(id_, [])
        paths = dict(files_store.paths_of_ids(connection, [a.id for a in given]))
        notes = [
            _attachment_note(a, paths.get(a.id, ""))
            for a in given
            if a.kind is not AttachmentKind.IMAGE
        ]
        images = tuple(
            paths[a.id] for a in given if a.kind is AttachmentKind.IMAGE and a.id in paths
        )
        text = "\n\n".join(part for part in [texts[id_], *notes] if part)
        inputs.append(Input(message=id_, text=text or "(a photo)", images=images))
    return inputs


def _said(text: str, share: str | None) -> str:
    # Why: a share reaches Kumo whole, link and text and note, as main told it.
    if share is None:
        return text
    shared = Shared.model_validate_json(share)
    lines = ["(Shared from their phone's share sheet.)"]
    if (link := shared.link) is not None:
        lines.append(f"Link: {link.url}")
        lines += [part for part in (link.site, link.title, link.description) if part]
    if shared.text is not None:
        lines += ["Text they shared:", *(f"> {line}" for line in shared.text.splitlines())]
    if text.strip():
        lines.append(f"Their note: {text}")
    return "\n".join(lines)


def _with_context(said: str, quotes: str | None, entry: str | None, texts: dict[str, str]) -> str:
    if quotes is not None:
        said = f'(Replying to: "{quotes}")\n\n{said}'
    if entry is not None:
        about = texts.get(entry, "an entry no longer kept")
        said = f'(About this entry in your Done list: "{about}")\n\n{said}'
    return said


def _attachment_note(attachment: Attachment, path: str) -> str:
    if attachment.kind is AttachmentKind.RECORDING:
        return (
            f"(They sent a voice recording, {attachment.name}. It's kept but can't be heard or "
            "transcribed: voice is off until it's rebuilt. Say so if it matters.)"
        )
    return f"(They attached {attachment.name}: it's in your workspace at {path}.)"


def open_sides(connection: Connection) -> list[Thread]:
    open_threads = (threads.c.id != main) & (threads.c.state == ThreadState.OPEN)
    sides = connection.execute(select(threads).where(open_threads).order_by(threads.c.started_at))
    return [_thread(row) for row in sides]


def read_turn(connection: Connection, id_: str) -> Turn | None:
    row = connection.execute(select(turns).where(turns.c.id == id_)).first()
    return None if row is None else _turn(row)


def _matching(words: Sequence[str]) -> list[ColumnElement[bool]]:
    # Why: every word must be in the thread's name, its line or one of its messages, which the
    # message index finds without reading each thread's messages.
    found: list[ColumnElement[bool]] = []
    for word in words:
        named = func.lower(threads.c.title + " " + func.coalesce(threads.c.result, ""))
        said = text(
            "SELECT m.thread FROM message_search s JOIN messages m ON m.rowid = s.rowid "
            "WHERE message_search MATCH :word"
        ).bindparams(bindparam("word", f'"{word}"', unique=True))
        found.append(or_(named.contains(word), threads.c.id.in_(said)))
    return found


def read_threads(
    connection: Connection, query: str = "", before: str | None = None, limit: int = page
) -> ThreadsRead | None:
    words = [w for w in "".join(c if c.isalnum() else " " for c in query.lower()).split() if w]
    matching = and_(*_matching(words)) if words else None
    shown: list[Thread] = []
    done = threads.c.state == ThreadState.DONE
    if matching is not None:
        done &= matching
    if before is None:
        open_ = select(threads).where(threads.c.state == ThreadState.OPEN)
        if matching is not None:
            open_ = open_.where(matching)
        rows = connection.execute(open_.order_by(threads.c.started_at, threads.c.id))
        shown.extend(_thread(row) for row in rows)
    else:
        after = connection.execute(select(threads).where(threads.c.id == before)).first()
        if after is None:
            return None
        done &= (threads.c.started_at < after.started_at) | (
            (threads.c.started_at == after.started_at) & (threads.c.id < after.id)
        )
    newest = threads.c.started_at.desc(), threads.c.id.desc()
    rows = list(connection.execute(select(threads).where(done).order_by(*newest).limit(limit + 1)))
    shown.extend(_thread(row) for row in rows[:limit])
    return ThreadsRead(threads=tuple(shown), more=len(rows) > limit, cursor=cursor(connection))


def unnamed(connection: Connection, thread: str) -> tuple[Thread, Message | None] | None:
    row = connection.execute(select(threads).where(threads.c.id == thread)).first()
    if row is None or row.named:
        return None
    anchor = None
    if row.anchor is not None:
        found = connection.execute(select(messages).where(messages.c.id == row.anchor)).first()
        anchor = None if found is None else _message(found)
    return _thread(row), anchor


def name_thread(tx: Tx, id_: str, title: str) -> Thread | None:
    unnamed_here = (threads.c.id == id_) & threads.c.named.is_(False)
    if tx.execute(update(threads).where(unnamed_here).values(title=title, named=True)).rowcount:
        return _put_thread(tx, id_)
    return None


def anchor_of(connection: Connection, thread: Thread) -> Message | None:
    if thread.anchor is None:
        return None
    row = connection.execute(select(messages).where(messages.c.id == thread.anchor)).first()
    return None if row is None else _message(row)


def read_messages(
    connection: Connection, thread: str, before: int | None, limit: int = page
) -> MessagesRead | None:
    if connection.execute(select(threads.c.id).where(threads.c.id == thread)).first() is None:
        return None
    query = select(messages).where(messages.c.thread == thread)
    if before is not None:
        query = query.where(messages.c.position < before)
    rows = list(connection.execute(query.order_by(messages.c.position.desc()).limit(limit + 1)))
    found = _attached(connection, [_message(row) for row in reversed(rows[:limit])])
    lowest = found[0].position if found else 0
    in_page = (steps.c.thread == thread) & (steps.c.position >= lowest)
    if before is not None:
        in_page &= steps.c.position < before
    found_steps = [_step(row) for row in connection.execute(select(steps).where(in_page))]
    turn_ids = {m.turn for m in found if m.turn} | {s.turn for s in found_steps}
    found_turns = [
        _turn(row) for row in connection.execute(select(turns).where(turns.c.id.in_(turn_ids)))
    ]
    return MessagesRead(
        messages=tuple(found),
        turns=tuple(sorted(found_turns, key=lambda turn: turn.started_at)),
        steps=tuple(sorted(found_steps, key=lambda step: step.position)),
        more=len(rows) > limit,
        cursor=cursor(connection),
    )
