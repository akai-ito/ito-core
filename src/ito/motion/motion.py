import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from pydantic import JsonValue

from ito.core import prompts
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError
from ito.core.schemas import problems
from ito.motion import store
from ito.motion.changes import ChangeError, apply, lists_of
from ito.motion.models import Motion, MotionOutcome, MotionStatus, Salience, Tap, WhatChanged
from ito.store.database import Store

type Fields = dict[str, JsonValue]

kinds = ("career", "body", "trip", "project", "learning", "other")
old_kinds = ("training", "pursuit", "occasion", "case")
_definitions = {kind: kind.capitalize() for kind in (*kinds, *old_kinds)}
longest_title = 60


def check_content(kind: str, content: Fields) -> None:
    if kind not in _definitions:
        message = f"{kind} isn't a kind: use {', '.join(kinds)}."
        raise InvalidError(message)
    said = problems(Path(__file__).parent / "motion.schema.json", _definitions[kind], content)
    if said is not None:
        raise InvalidError(said)


def _missing(kind: str, title: str, content: Fields) -> list[str]:
    lists = lists_of(content)
    needs: list[str] = []
    if len(title) > longest_title:
        needs.append(f"a title of {longest_title} characters or fewer, the rest in the summary")
    if kind == "trip":
        if not isinstance(content.get("cover"), dict):
            needs.append("a cover")
        unphotographed = [str(p["id"]) for p in lists.get("places", []) if "photo" not in p]
        if unphotographed:
            needs.append(f"a photo for the places {', '.join(unphotographed)}")
    return needs


class Motions:
    def __init__(self, db: Store, ids: Ids) -> None:
        self._store = db
        self._ids = ids

    async def _found(self, id_: str) -> store.Saved:
        found = await self._store.read(store.find, id_)
        if found is None:
            message = f"There's no thing in motion {id_}."
            raise NotFoundError(message)
        return found

    async def exists(self, id_: str) -> bool:
        return await self._store.read(store.find, id_) is not None

    async def start(
        self,
        kind: str,
        title: str,
        summary: str,
        salience: Salience,
        content: Fields,
        note: str,
        *,
        thread: str | None,
    ) -> Motion:
        if kind not in kinds:
            message = f"Start things in one of {', '.join(kinds)}."
            raise InvalidError(message)
        check_content(kind, content)
        if needs := _missing(kind, title, content):
            message = f"{title} isn't made properly yet: it needs {'; '.join(needs)}."
            raise InvalidError(message)
        card: Fields = {"title": title, "summary": summary, "pinned": True, "salience": salience}
        id_ = self._ids.new("mo")
        return await self._store.write(store.start, id_, kind, card, content, note, thread)

    async def change(
        self,
        id_: str,
        version: int,
        changes: Sequence[Mapping[str, JsonValue]],
        note: str,
        *,
        thread: str | None,
    ) -> Motion:
        found = await self._found(id_)
        if version != found.motion.version:
            message = f"{found.motion.title} has changed since version {version}: read it again."
            raise ConflictError(message)
        try:
            card, content = apply(id_, found.card, found.content, changes)
        except ChangeError as wrong:
            raise InvalidError(str(wrong)) from None
        check_content(found.motion.kind, content)
        state = _without_ticks(found.state, changes)
        return await self._store.write(
            store.save, id_, found.motion.kind, card, content, state, note, thread
        )

    async def reshape(
        self,
        id_: str,
        version: int,
        kind: str,
        content: Fields,
        card: Fields,
        note: str,
        *,
        thread: str | None,
    ) -> Motion:
        found = await self._found(id_)
        if version != found.motion.version:
            message = f"{found.motion.title} has changed since version {version}: read it again."
            raise ConflictError(message)
        check_content(kind, content)
        merged = found.card | {k: v for k, v in card.items() if v is not None}
        return await self._store.write(
            store.save, id_, kind, merged, content, found.state, note, thread
        )

    async def restore(self, id_: str, version: int, note: str, *, thread: str | None) -> Motion:
        found = await self._found(id_)
        old = await self._store.read(store.version_of, id_, version)
        if old is None:
            message = f"{found.motion.title} has no version {version}."
            raise NotFoundError(message)
        kind, card, content = old
        restored = f"Restored {version}: {note}"
        return await self._store.write(
            store.save, id_, kind, card, content, found.state, restored, thread
        )

    async def finish(
        self,
        id_: str,
        outcome: MotionOutcome,
        merged_into: str | None,
        summary: str | None,
        story: Fields | None,
        note: str,
        *,
        thread: str | None,
    ) -> Motion:
        found = await self._found(id_)
        if outcome is MotionOutcome.MERGED and not merged_into:
            message = "Say which thing it merged into."
            raise InvalidError(message)
        card = found.card | ({"summary": summary} if summary else {})
        if story is not None:
            content: Fields = {**found.content, "story": story}
            check_content(found.motion.kind, content)
            await self._store.write(
                store.save, id_, found.motion.kind, card, content, found.state, note, thread
            )
        return await self._store.write(store.finish, id_, outcome, merged_into, card, note, thread)

    async def forget(self, id_: str) -> None:
        if not await self._store.write(store.forget, id_):
            message = f"There's no thing in motion {id_}."
            raise NotFoundError(message)

    async def tap(self, id_: str, given: Tap) -> Motion:
        found = await self._found(id_)
        lists = lists_of(found.content)
        if given.list not in lists or all(i["id"] != given.item for i in lists[given.list]):
            message = f"There's no item {given.item} in {given.list}."
            raise NotFoundError(message)
        state = dict(found.state)
        entries = dict(cast("Fields", state.get(given.list) or {}))
        if given.done is None and given.status is None:
            entries.pop(given.item, None)
        else:
            tapped: Fields = {}
            if given.done is not None:
                tapped["done"] = given.done
            if given.status is not None:
                tapped["status"] = given.status
            entries[given.item] = tapped
        state[given.list] = entries
        return await self._store.write(store.tap, id_, state)

    async def read(self, id_: str, version: int | None = None) -> str:
        found = await self._found(id_)
        if version is not None:
            old = await self._store.read(store.version_of, id_, version)
            if old is None:
                message = f"{found.motion.title} has no version {version}."
                raise NotFoundError(message)
            kind, card, content = old
            return json.dumps({"kind": kind, "card": card, "content": content}, indent=1)
        notes = await self._store.read(store.recent_notes, id_)
        return prompts.render(
            "motion-read.md.jinja",
            motion=found.motion,
            content=json.dumps(found.content, indent=1, ensure_ascii=False),
            state=json.dumps(found.state, ensure_ascii=False) if found.state else None,
            notes=notes,
        )

    async def in_mind(self) -> str:
        things = await self._store.read(store.active)
        if not things:
            return ""
        return prompts.render("motion.md.jinja", things=[t.motion for t in things]).strip()

    async def listed(self) -> list[Motion]:
        return await self._store.read(store.listed)

    async def detail(self, id_: str) -> store.Saved:
        return await self._found(id_)

    async def changes(self, id_: str) -> list[WhatChanged]:
        return await self._store.read(store.changes, id_)


def _without_ticks(state: Fields, changes: Sequence[Mapping[str, JsonValue]]) -> Fields:
    # Why: Kumo setting done is newer than their tick or untick of that item, so it wins.
    touched = {
        str(c["set"])
        for c in changes
        if "set" in c
        and isinstance(c.get("fields"), dict)
        and "done" in cast("Fields", c["fields"])
    }
    if not touched:
        return state
    kept: Fields = {}
    for name, entries in state.items():
        if isinstance(entries, dict):
            kept[name] = {k: v for k, v in entries.items() if k not in touched}
        else:
            kept[name] = entries
    return kept


def is_active(motion: Motion) -> bool:
    return motion.status is MotionStatus.ACTIVE
