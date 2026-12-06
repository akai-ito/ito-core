import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import Connection, insert, select, update

from ito.background.runs import Done
from ito.core import prompts
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError
from ito.store.database import Store, Tx, cursor
from ito.understanding.models import (
    Answered,
    Evidence,
    EvidenceKind,
    Question,
    QuestionAnswer,
    QuestionChange,
    QuestionState,
    Stage,
    Track,
    TrackChange,
    UnderstandingRead,
)
from ito.understanding.tables import questions, tracks

log = logging.getLogger(__name__)
kept_evidence = 30
shown_questions = 40


def _track(connection: Connection, id_: str) -> Track | None:
    row = connection.execute(select(tracks.c.body).where(tracks.c.id == id_)).first()
    return None if row is None else Track.model_validate_json(row.body, strict=False)


def _question(connection: Connection, id_: str) -> Question | None:
    row = connection.execute(select(questions.c.body).where(questions.c.id == id_)).first()
    return None if row is None else Question.model_validate_json(row.body, strict=False)


def _save_track(tx: Tx, track: Track, *, new: bool) -> Track:
    if new:
        tx.execute(
            insert(tracks).values(
                id=track.id, name=track.name, since=track.since, body=track.model_dump_json()
            )
        )
    else:
        tx.execute(
            update(tracks).where(tracks.c.id == track.id).values(body=track.model_dump_json())
        )
    tx.change(TrackChange(**tx.stamp(), key=track.id, value=track))
    return track


def _save_question(tx: Tx, question: Question, *, new: bool) -> Question:
    values = {
        "state": question.state,
        "changed_at": question.changed_at,
        "body": question.model_dump_json(),
    }
    if new:
        tx.execute(insert(questions).values(id=question.id, **values))
    else:
        tx.execute(update(questions).where(questions.c.id == question.id).values(**values))
    tx.change(QuestionChange(**tx.stamp(), key=question.id, value=question))
    return question


def read(connection: Connection) -> UnderstandingRead:
    found_tracks = [
        Track.model_validate_json(r.body, strict=False)
        for r in connection.execute(select(tracks.c.body).order_by(tracks.c.since))
    ]
    found = [
        Question.model_validate_json(r.body, strict=False)
        for r in connection.execute(
            select(questions.c.body)
            .where(questions.c.state != QuestionState.DROPPED)
            .order_by(questions.c.changed_at.desc())
            .limit(shown_questions)
        )
    ]
    return UnderstandingRead(
        tracks=tuple(found_tracks), questions=tuple(found), cursor=cursor(connection)
    )


def _by_name(connection: Connection, name: str) -> Track | None:
    row = connection.execute(select(tracks.c.id).where(tracks.c.name == name)).first()
    return None if row is None else _track(connection, row.id)


def _stepped_back(stage: Stage) -> Stage:
    return Stage.LEARNING if stage is not Stage.TRUSTED else Stage.SPOT_CHECKS


class Understanding:
    def __init__(self, db: Store, clock: Clock, ids: Ids) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self.work: Callable[[str], Awaitable[Done]] | None = None
        self._filing: set[asyncio.Task[None]] = set()

    async def track(self, id_: str) -> Track:
        found = await self._store.read(_track, id_)
        if found is None:
            message = f"There's no track {id_}."
            raise NotFoundError(message)
        return found

    async def exists(self, id_: str) -> bool:
        return await self._store.read(_track, id_) is not None

    async def open_track(self, name: str, note: str | None) -> Track:
        shown = " ".join(name.split())
        if not shown:
            message = "Name the track."
            raise InvalidError(message)
        if (known := await self._store.read(_by_name, shown)) is not None:
            message = f"There's already a track {known.name} ({known.id})."
            raise ConflictError(message)
        made = Track(
            id=self._ids.new("tr"),
            name=shown,
            stage=Stage.LEARNING,
            since=self._clock.now(),
            note=note,
            confirmed=0,
            corrected=0,
            evidence=(),
        )
        return await self._store.write(_save_track, made, new=True)

    async def _evidence(
        self,
        id_: str,
        kind: EvidenceKind,
        text: str,
        stage: Stage | None = None,
        done: str | None = None,
        question: str | None = None,
    ) -> Track:
        track = await self.track(id_)
        moved = stage or track.stage
        if kind is EvidenceKind.CORRECTED:
            moved = _stepped_back(track.stage)
        noted = Evidence(
            at=self._clock.now(), kind=kind, text=text, stage=moved, done=done, question=question
        )
        changed = track.model_copy(
            update={
                "stage": moved,
                "since": track.since if moved is track.stage else self._clock.now(),
                "confirmed": track.confirmed + (kind is EvidenceKind.CONFIRMED),
                "corrected": track.corrected + (kind is EvidenceKind.CORRECTED),
                "evidence": (noted, *track.evidence)[:kept_evidence],
            }
        )
        return await self._store.write(_save_track, changed, new=False)

    async def move(self, id_: str, stage: Stage, why: str) -> Track:
        return await self._evidence(id_, EvidenceKind.MOVED, why, stage)

    async def note(self, id_: str, kind: EvidenceKind, text: str, done: str | None) -> Track:
        if kind not in {EvidenceKind.CONFIRMED, EvidenceKind.CORRECTED}:
            message = "Note a confirmation or a correction."
            raise InvalidError(message)
        return await self._evidence(id_, kind, text, done=done)

    async def ask(
        self, track: str | None, understood: str, missing: str, why: str, options: list[str]
    ) -> Question:
        if track is not None:
            await self.track(track)
        now = self._clock.now()
        made = Question(
            id=self._ids.new("q"),
            track=track,
            state=QuestionState.OPEN,
            understood=understood,
            missing=missing,
            why=why,
            options=tuple(options),
            asked_at=now,
            changed_at=now,
            later_at=None,
            answer=None,
            filed=None,
            note=None,
        )
        return await self._store.write(_save_question, made, new=True)

    async def _found(self, id_: str) -> Question:
        found = await self._store.read(_question, id_)
        if found is None:
            message = f"There's no question {id_}."
            raise NotFoundError(message)
        return found

    async def _change(self, question: Question, **updates: object) -> Question:
        changed = question.model_copy(update={**updates, "changed_at": self._clock.now()})
        return await self._store.write(_save_question, changed, new=False)

    async def settle(self, id_: str, note: str) -> Question:
        question = await self._found(id_)
        if question.state is not QuestionState.OPEN:
            message = f"{id_} isn't open."
            raise ConflictError(message)
        return await self._change(question, state=QuestionState.SETTLED, note=note)

    async def drop(self, id_: str, why: str) -> Question:
        question = await self._found(id_)
        return await self._change(question, state=QuestionState.DROPPED, note=why)

    async def not_now(self, id_: str) -> Question:
        question = await self._found(id_)
        return await self._change(question, later_at=self._clock.now())

    async def answer(self, id_: str, given: QuestionAnswer) -> Question:
        question = await self._found(id_)
        if question.state is not QuestionState.OPEN:
            message = "That question is already answered or settled."
            raise ConflictError(message)
        if not (given.picked or given.text or given.none_fit or given.not_sure):
            message = "Pick an option, write something, or say none fit or you're not sure."
            raise InvalidError(message)
        answered = Answered(**given.model_dump(), at=self._clock.now())
        changed = await self._change(question, state=QuestionState.ANSWERED, answer=answered)
        if question.track is not None:
            said = given.text or ", ".join(given.picked) or "none fit"
            await self._evidence(question.track, EvidenceKind.ANSWERED, said, question=question.id)
        task = asyncio.create_task(self._file(changed))
        self._filing.add(task)
        task.add_done_callback(self._filing.discard)
        return changed

    async def _file(self, question: Question) -> None:
        if self.work is None:
            return
        prompt = prompts.render("question-answered.md.jinja", question=question)
        try:
            done = await self.work(prompt)
        except Exception:
            log.exception("An answer in Understanding you couldn't be filed")
            return
        lines = [line.strip() for line in done.text.splitlines() if line.strip()]
        current = await self._found(question.id)
        await self._change(current, filed=lines[-1][:200] if lines else None)

    async def describe(self, track: str | None) -> str:
        found = await self._store.read(read)
        listed = [q for q in found.questions if track is None or q.track == track]
        if not listed:
            return "No questions wait in Understanding you."
        return prompts.render("questions.md.jinja", questions=listed).strip()

    async def in_mind(self) -> str:
        found = await self._store.read(read)
        if not found.tracks:
            return ""
        return prompts.render("tracks.md.jinja", tracks=found.tracks).strip()
