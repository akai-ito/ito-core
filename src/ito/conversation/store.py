import json
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, Row, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as insert_or

from ito.conversation.models import (
    Ask,
    AskChange,
    AskState,
    Message,
    MessageAppend,
    MessagePut,
    MessagesRead,
    NewMessage,
    Outcome,
    Role,
    StartedBy,
    Step,
    StepChange,
    StepState,
    Thread,
    ThreadChange,
    ThreadsRead,
    ThreadState,
    Turn,
    TurnChange,
    TurnState,
    main,
)
from ito.conversation.tables import asks, messages, steps, threads, turns
from ito.core.problems import NotFoundError
from ito.engine.events import Input, MessageKind, StepKind, StepStarted, StepUpdated
from ito.files import store as files_store
from ito.files.models import Attachment, AttachmentKind
from ito.store.database import Tx, cursor

page = 50


def _thread(row: Row[tuple[object, ...]]) -> Thread:
    return Thread(
        id=row.id, title=row.title, state=ThreadState(row.state), started_at=row.started_at
    )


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


def _ask(row: Row[tuple[object, ...]]) -> Ask:
    return Ask(
        id=row.id,
        thread=row.thread,
        turn=row.turn,
        question=row.question,
        options=tuple(json.loads(row.options)),
        state=AskState(row.state),
        answer=row.answer,
        at=row.at,
    )


def _put_ask(tx: Tx, id_: str) -> Ask:
    ask = _ask(tx.execute(select(asks).where(asks.c.id == id_)).one())
    tx.change(AskChange(**tx.stamp(), key=ask.id, value=ask))
    return ask


def open_ask(tx: Tx, id_: str, turn: str, question: str, options: Sequence[str]) -> Ask:
    thread = tx.execute(select(turns.c.thread).where(turns.c.id == turn)).scalar_one()
    tx.execute(
        insert(asks).values(
            id=id_,
            thread=thread,
            turn=turn,
            question=question,
            options=json.dumps(list(options)),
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
    start_thread(tx, id_, title)
    for message in moved:
        position = _position(tx, id_)
        tx.execute(
            update(messages).where(messages.c.id == message).values(thread=id_, position=position)
        )
        _put_message(tx, message)
    return _put_thread(tx, id_)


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
    tx.execute(insert_or(threads).values(**values, next_position=1).on_conflict_do_nothing())


def interrupt_unfinished(tx: Tx) -> None:
    # Why: a turn still running when the server stopped can't go on, so it ends, and says why.
    running = tx.execute(select(turns.c.id).where(turns.c.state != TurnState.ENDED)).scalars()
    for turn in list(running):
        end_turn(tx, turn, Outcome.INTERRUPTED, None)
    waiting = tx.execute(select(asks.c.id).where(asks.c.state == AskState.OPEN)).scalars()
    for ask in list(waiting):
        settle_ask(tx, ask, None)


def start_thread(tx: Tx, id_: str, title: str) -> Thread:
    values = {"id": id_, "title": title, "state": ThreadState.OPEN, "started_at": tx.now}
    tx.execute(insert(threads).values(**values, next_position=1))
    return _put_thread(tx, id_)


def edit_thread(tx: Tx, id_: str, state: ThreadState) -> Thread | None:
    if tx.execute(update(threads).where(threads.c.id == id_).values(state=state)).rowcount == 0:
        return None
    return _put_thread(tx, id_)


def receive(tx: Tx, new: NewMessage, start: str | None) -> tuple[Message, bool] | None:
    # Why: the app makes the id, so a message id already known is the same message sent again.
    known = tx.execute(select(messages).where(messages.c.id == new.id)).first()
    if known is not None:
        return _message(known), False
    if tx.execute(select(threads.c.id).where(threads.c.id == new.thread)).first() is None:
        return None
    if missing := files_store.missing(tx.connection, new.attachments):
        message = f"There's no attachment {', '.join(missing)}: send it first."
        raise NotFoundError(message)
    position = _position(tx, new.thread)
    if start is not None:
        _insert_turn(tx, start, new.thread, [new.id], StartedBy.YOU)
    tx.execute(
        insert(messages).values(
            id=new.id,
            thread=new.thread,
            turn=start,
            role=Role.YOU,
            text=new.text,
            at=tx.now,
            position=position,
        )
    )
    files_store.link(tx, new.id, new.attachments)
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
    return _put_message(tx, id_)


def append_text(tx: Tx, message: str, text: str) -> None:
    offset = tx.execute(select(func.length(messages.c.text)).where(messages.c.id == message))
    at = int(offset.scalar_one())
    tx.execute(update(messages).where(messages.c.id == message).values(text=messages.c.text + text))
    tx.change(MessageAppend(**tx.stamp(), key=message, offset=at, text=text))


def end_text(tx: Tx, message: str, outcome: Outcome) -> Message:
    tx.execute(update(messages).where(messages.c.id == message).values(outcome=outcome))
    return _put_message(tx, message)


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
        start_thread(tx, *new_thread)
        thread = new_thread[0]
    elif tx.execute(select(threads.c.id).where(threads.c.id == thread)).first() is None:
        return None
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
    end_turn(tx, turn, Outcome.COMPLETED, None)
    return posted


def hear(tx: Tx, thread: str) -> list[Message]:
    heard = tx.execute(select(threads.c.heard).where(threads.c.id == thread)).scalar_one()
    unheard = (
        (messages.c.thread == thread)
        & (messages.c.position >= heard)
        & (turns.c.started_by != StartedBy.YOU)
    )
    rows = tx.execute(
        select(messages)
        .join(turns, turns.c.id == messages.c.turn)
        .where(unheard)
        .order_by(messages.c.position)
    )
    found = [_message(row) for row in rows]
    tx.execute(update(threads).where(threads.c.id == thread).values(heard=threads.c.next_position))
    return found


def last_reply(connection: Connection, turn: str) -> Message | None:
    replies = (messages.c.turn == turn) & (messages.c.kind == MessageKind.REPLY)
    query = select(messages).where(replies).order_by(messages.c.position.desc()).limit(1)
    row = connection.execute(query).first()
    return None if row is None else _message(row)


def read_thread(connection: Connection, id_: str) -> Thread | None:
    row = connection.execute(select(threads).where(threads.c.id == id_)).first()
    return None if row is None else _thread(row)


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
    rows = connection.execute(select(messages.c.id, messages.c.text).where(messages.c.id.in_(ids)))
    texts = {row.id: row.text for row in rows}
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


def read_threads(connection: Connection) -> ThreadsRead:
    rows = connection.execute(select(threads).order_by(threads.c.started_at, threads.c.id))
    return ThreadsRead(threads=tuple(_thread(row) for row in rows), cursor=cursor(connection))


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
