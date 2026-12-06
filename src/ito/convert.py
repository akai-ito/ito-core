import json
import shutil
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import cast, get_args

from pydantic import JsonValue, ValidationError
from sqlalchemy import insert, update

from ito.access.tables import access
from ito.capabilities.device import Token
from ito.capabilities.tables import capabilities
from ito.conversation.models import main
from ito.conversation.tables import messages, steps, threads, turns
from ito.core.models import Model
from ito.desk.tables import cards, desk_line, done
from ito.dream.models import Dream
from ito.dream.tables import day_notes, dreams
from ito.files.store import kind_of
from ito.files.tables import attachments, message_attachments
from ito.http.tables import tokens
from ito.made.tables import made
from ito.mail.accounts import account_for
from ito.mail.store import save_account
from ito.memory.tables import memory_backup
from ito.motion.tables import motion_versions, motions
from ito.onboarding.onboarding import finished
from ito.places.tables import places, points, visits
from ito.push.tables import devices
from ito.settings.tables import settings
from ito.store.database import Tx
from ito.understanding.models import Question, Track
from ito.understanding.tables import questions, tracks
from ito.wakeups.models import WakeUp
from ito.wakeups.tables import wake_ups

type Row = dict[str, object]
type Body = dict[str, JsonValue]


class Report(Model):
    """What came across from the old database, and what didn't, with why."""

    carried: dict[str, int]
    skipped: dict[str, list[str]]


def _rows(old: sqlite3.Connection, table: str, order: str = "rowid") -> list[Row]:
    try:
        cursor = old.execute(f"SELECT * FROM {table} ORDER BY {order}")
    except sqlite3.OperationalError:
        return []
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _body(row: Row) -> Body:
    text = row.get("body")
    loaded: object = json.loads(str(text)) if text else {}
    return cast("Body", loaded) if isinstance(loaded, dict) else {}


def _lenient[M: Model](model: type[M], body: Body) -> M:
    # Why: the old bodies leave out what's empty; here an optional field left out reads as none.
    filled = dict(body)
    for name, field in model.model_fields.items():
        if name not in filled and type(None) in get_args(field.annotation):
            filled[name] = None
    return model.model_validate(filled, strict=False)


def _when(value: object) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, UTC)
    return datetime.fromisoformat(str(value))


class Converter:
    def __init__(self, old: sqlite3.Connection, old_home: Path, new_home: Path) -> None:
        self._old = old
        self._old_home = old_home
        self._new_home = new_home
        self.carried: dict[str, int] = {}
        # Why: the old server numbered every message in one sequence; what Kumo made points at
        # one, so each message's new thread and position is kept, by its old position.
        self._positions: dict[int, tuple[str, int]] = {}
        self.skipped: dict[str, list[str]] = {}
        self._settings = {str(r["key"]): str(r["value"]) for r in _rows(old, "settings", "key")}

    def _count(self, what: str, n: int = 1) -> None:
        self.carried[what] = self.carried.get(what, 0) + n

    def _skip(self, what: str, why: str) -> None:
        self.skipped.setdefault(what, []).append(why)

    def _each(self, what: str, rows: list[Row], put: Callable[[Row], None]) -> None:
        for row in rows:
            try:
                put(row)
                self._count(what)
            except (ValueError, KeyError, TypeError, ValidationError) as wrong:
                self._skip(what, f"{row.get('id', '?')}: {type(wrong).__name__} {wrong}"[:200])

    def run(self, tx: Tx) -> None:
        self._settings_and_access(tx)
        self._tokens_and_devices(tx)
        self._conversation(tx)
        self._attachments(tx)
        self._kumo(tx)
        self._places(tx)
        self._accounts(tx)
        self._outlook(tx)
        self._memory_backup(tx)
        self._onboarding(tx)

    def _settings_and_access(self, tx: Tx) -> None:
        zone = "UTC"
        for table in ("location_points", "location_visits"):
            latest = _rows(self._old, table, "rowid DESC LIMIT 1")
            if latest and latest[0].get("time_zone"):
                zone = str(latest[0]["time_zone"])
                break
        dream_at = self._settings.get("dream_time", "04:00")
        tx.execute(
            insert(settings).values(
                id=1,
                lead_name=self._settings.get("lead_name", "Kumo"),
                time_zone=zone,
                model=self._settings.get("agent_model") or None,
                effort=self._settings.get("agent_effort") or None,
                notifications="{}",
                auto_send=False,
                compact_allowed=True,
                compact_limit=None,
                dream_at=dream_at if len(dream_at) == len("04:00") else "04:00",
            )
        )
        self._count("settings")
        saved = json.loads(self._settings.get("access", "{}") or "{}")
        if isinstance(saved, dict) and cast("Body", saved).get("mode") == "full":
            since = cast("Body", saved).get("since")
            tx.execute(
                insert(access).values(
                    id=1, mode="full", since=None if since is None else _when(since)
                )
            )
            self._count("access")

    def _tokens_and_devices(self, tx: Tx) -> None:
        def token(row: Row) -> None:
            # Why: tokens are kept by the same SHA-256 hash, so every app stays signed in.
            tx.execute(
                insert(tokens).values(
                    hash=row["hash"], name=row["device_name"], created_at=_when(row["created_at"])
                )
            )

        def device(row: Row) -> None:
            tx.execute(
                insert(devices).values(
                    id=row["id"],
                    token=str(row["apns_token"]).lower(),
                    environment=row["environment"],
                    registered_at=_when(row["registered_at"]),
                )
            )

        self._each("tokens", _rows(self._old, "tokens", "created_at"), token)
        self._each("devices", _rows(self._old, "devices", "registered_at"), device)

    def _conversation(self, tx: Tx) -> None:
        positions: dict[str, int] = {main: 1}
        first = _rows(self._old, "messages", "position LIMIT 1")
        began = _when(first[0]["at"]) if first else tx.now
        tx.execute(
            insert(threads).values(
                id=main, title="Kumo", state="open", started_at=began, next_position=1, heard=0
            )
        )

        def thread(row: Row) -> None:
            body = _body(row)
            positions[str(row["id"])] = 1
            tx.execute(
                insert(threads).values(
                    id=row["id"],
                    title=str(body.get("title") or "A side thread"),
                    state="done" if row["state"] == "done" else "open",
                    started_at=_when(row["started_at"]),
                    next_position=1,
                    heard=0,
                )
            )

        self._each("threads", _rows(self._old, "threads", "position"), thread)
        turn_threads: dict[str, str] = {}
        first_at: dict[str, datetime] = {}

        def message(row: Row) -> None:
            where = str(row.get("thread") or main)
            where = where if where in positions else main
            position = positions[where]
            positions[where] += 1
            at = _when(row["at"])
            turn = row.get("turn")
            if isinstance(turn, str):
                turn_threads.setdefault(turn, where)
                first_at.setdefault(turn, at)
            self._positions[int(cast("int", row["position"]))] = (where, position)
            kumo = row["role"] != "user"
            kind = None
            if kumo:
                kind = "note" if row.get("kind") == "note" else "reply"
            tx.execute(
                insert(messages).values(
                    id=row["id"],
                    thread=where,
                    turn=turn,
                    role="kumo" if kumo else "you",
                    kind=kind,
                    text=row["text"],
                    at=at,
                    position=position,
                    outcome=_outcome(row.get("outcome")) if kumo else None,
                )
            )

        self._each("messages", _rows(self._old, "messages", "position"), message)

        def turn(row: Row) -> None:
            id_ = str(row["id"])
            where = str(row.get("thread") or turn_threads.get(id_) or main)
            where = where if where in positions else main
            started = first_at.get(id_, tx.now)
            tx.execute(
                insert(turns).values(
                    id=id_,
                    thread=where,
                    started_by="you",
                    inputs=row.get("inputs") or "[]",
                    state="ended",
                    status=None,
                    outcome=_outcome(row.get("outcome")) or "completed",
                    error=_error(row.get("error")),
                    started_at=started,
                    ended_at=started,
                )
            )

        self._each("turns", _rows(self._old, "turns", "position"), turn)
        known_turns = set(turn_threads) | {str(r["id"]) for r in _rows(self._old, "turns")}

        def step(row: Row) -> None:
            body = _body(row)
            id_turn = str(row["turn"])
            if id_turn not in known_turns:
                message_text = "its turn is gone"
                raise ValueError(message_text)
            where = turn_threads.get(id_turn, main)
            position = positions[where]
            positions[where] += 1
            kinds = {
                "thinking",
                "web_search",
                "command",
                "file_change",
                "tool",
                "plan",
                "wait",
                "image_view",
                "compacting",
            }
            kind = str(body.get("kind", "tool"))
            tx.execute(
                insert(steps).values(
                    id=row["id"],
                    thread=where,
                    turn=id_turn,
                    kind=kind if kind in kinds else "tool",
                    title=str(body.get("title") or "A step"),
                    detail=str(body.get("detail") or body.get("summary") or "") or None,
                    facts="{}",
                    state="failed" if row.get("outcome") == "failed" else "done",
                    position=position,
                    at=_when(body.get("at") or tx.now.isoformat()),
                )
            )

        self._each("steps", _rows(self._old, "steps", "position"), step)
        for where, next_position in positions.items():
            tx.execute(
                update(threads)
                .where(threads.c.id == where)
                .values(next_position=next_position, heard=next_position)
            )

    def _attachments(self, tx: Tx) -> None:
        workspace = self._new_home / "workspace"

        def attachment(row: Row) -> None:
            body = _body(row)
            id_ = str(row["id"])
            name = Path(str(body.get("name") or id_)).name
            source = self._old_home / "attachments" / Path(id_).name
            target = workspace / "uploads" / id_ / name
            if not source.exists():
                message_text = "its bytes aren't on disk"
                raise ValueError(message_text)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            media = str(body.get("media_type") or "application/octet-stream")
            tx.execute(
                insert(attachments).values(
                    id=id_,
                    name=name,
                    media_type=media,
                    kind=kind_of(media),
                    size=target.stat().st_size,
                    at=_when(row["at"]),
                    path=f"uploads/{id_}/{name}",
                )
            )
            if row.get("message"):
                tx.execute(
                    insert(message_attachments).values(
                        message=row["message"], attachment=id_, position=0
                    )
                )

        self._each("attachments", _rows(self._old, "attachments", "at"), attachment)

    def _kumo(self, tx: Tx) -> None:
        def wake_up(row: Row) -> None:
            found = _lenient(WakeUp, _body(row) | {"id": str(row["id"])})
            tx.execute(
                insert(wake_ups).values(id=found.id, at=found.at, body=found.model_dump_json())
            )

        def entry(row: Row) -> None:
            body = _body(row)
            refs = {k: body[k] for k in ("motion", "track", "dream") if body.get(k)}
            mail = body.get("mail")
            if isinstance(mail, dict):
                refs["mail"] = {
                    "account": mail.get("account", ""),
                    "message_id": mail.get("message_id", ""),
                    "sender": mail.get("from"),
                    "subject": mail.get("subject"),
                }
            tx.execute(
                insert(done).values(
                    id=row["id"],
                    at=_when(row["at"]),
                    text=str(body.get("text", ""))[:200],
                    reason=body.get("reason"),
                    quiet=bool(body.get("quiet", False)),
                    undo=None,
                    refs=json.dumps(refs),
                )
            )

        self._each("wake-ups", _rows(self._old, "wake_ups", "at"), wake_up)
        self._each("done", _rows(self._old, "done", "at"), entry)
        desk = _rows(self._old, "desk")
        if desk:
            body = _body(desk[0])
            line = body.get("line")
            if isinstance(line, dict) and line.get("text"):
                tx.execute(
                    insert(desk_line).values(
                        id=1,
                        text=line["text"],
                        mood=line.get("mood", "calm"),
                        at=_when(line.get("at") or tx.now.isoformat()),
                    )
                )
                self._count("desk line")
            waiting = body.get("waiting")
            for card in waiting if isinstance(waiting, list) else []:
                if isinstance(card, dict):
                    self._card(tx, cast("Body", card))
        self._each("tracks", _rows(self._old, "tracks", "position"), lambda r: self._track(tx, r))
        self._each(
            "questions", _rows(self._old, "questions", "position"), lambda r: self._question(tx, r)
        )
        self._each("dreams", _rows(self._old, "dreams", "started_at"), lambda r: self._dream(tx, r))
        self._each("day notes", _rows(self._old, "day_notes", "at"), lambda r: self._note(tx, r))
        self._each(
            "motions", _rows(self._old, "motions", "position"), lambda r: self._motion(tx, r)
        )
        self._each("made", _rows(self._old, "made", "position"), lambda r: self._made(tx, r))

    def _card(self, tx: Tx, card: Body) -> None:
        try:
            kind = str(card["kind"])
            stored: Body = {
                "title": card.get("title") or "A card",
                "options": card.get("options") or [],
                "allows_text": bool(card.get("allows_text")),
                "motion": card.get("motion"),
            }
            for part in ("question", "offer"):
                given = card.get(part)
                if isinstance(given, dict):
                    stored["text"] = given.get("text")
            times = card.get("times")
            if isinstance(times, dict):
                stored["purpose"] = times.get("purpose")
                stored["slots"] = times.get("slots") or []
            for part in ("draft", "invite", "commit"):
                given = card.get(part)
                if isinstance(given, dict):
                    stored["detail"] = given
            until = card.get("until")
            tx.execute(
                insert(cards).values(
                    id=card["id"],
                    kind=kind,
                    at=_when(card["at"]),
                    until=None if until is None else _when(until),
                    changed_at=None,
                    state="waiting",
                    answer=None,
                    body=json.dumps({k: v for k, v in stored.items() if v is not None}),
                )
            )
            self._count("cards")
        except (KeyError, ValueError, TypeError) as wrong:
            self._skip("cards", f"{card.get('id', '?')}: {wrong}")

    def _track(self, tx: Tx, row: Row) -> None:
        track = _lenient(Track, _body(row) | {"evidence": []})
        tx.execute(
            insert(tracks).values(
                id=track.id, name=track.name, since=track.since, body=track.model_dump_json()
            )
        )

    def _question(self, tx: Tx, row: Row) -> None:
        body = _body(row)
        body.setdefault("options", [])
        body.setdefault("changed_at", body.get("asked_at"))
        found = _lenient(Question, body)
        tx.execute(
            insert(questions).values(
                id=found.id,
                state=found.state,
                changed_at=found.changed_at,
                body=found.model_dump_json(),
            )
        )

    def _dream(self, tx: Tx, row: Row) -> None:
        body = _body(row)
        lines = [
            {k: line.get(k) for k in ("group", "text", "page", "wake_up", "event", "message")}
            for line in cast("list[object]", body.get("lines") or [])
            if isinstance(line, dict)
            for line in [cast("Body", line)]
        ]
        given: Body = {"lines": cast("list[JsonValue]", lines), "steps": []}
        found = _lenient(Dream, body | given | {"trigger": body.get("trigger", "scheduled")})
        tx.execute(
            insert(dreams).values(
                id=found.id,
                day=found.day.isoformat(),
                trigger=found.trigger,
                started_at=found.started_at,
                body=found.model_dump_json(),
            )
        )

    def _note(self, tx: Tx, row: Row) -> None:
        body = _body(row)
        tx.execute(
            insert(day_notes).values(
                id=f"n_{row['id']}",
                day=row["day"],
                at=_when(row["at"]),
                text=str(body.get("text", "")),
                yours=bool(body.get("yours", False)),
            )
        )

    def _motion(self, tx: Tx, row: Row) -> None:
        body = _body(row)
        id_ = str(row["id"])
        content_file = self._old_home / "thread" / "motion" / id_ / "content.json"
        content: object = json.loads(content_file.read_text()) if content_file.exists() else {}
        card = {k: body.get(k) for k in ("title", "summary", "pinned", "salience")}
        states = [r for r in _rows(self._old, "motion_states") if r.get("motion") == id_]
        state = str(states[0]["state"]) if states else "{}"
        values = {
            "id": id_,
            "kind": str(body.get("kind", "other")),
            "card": json.dumps(card),
            "content": json.dumps(content),
            "state": state,
            "status": "done" if row["status"] == "done" else "active",
            "version": int(cast("int", body.get("version") or 1)),
            "started_at": _when(body.get("started_at") or row["changed_at"]),
            "changed_at": _when(row["changed_at"]),
            "done_at": None if not body.get("done_at") else _when(body["done_at"]),
            "outcome": body.get("outcome"),
            "merged_into": body.get("merged_into"),
            "position": self._main_position(body.get("position")),
        }
        tx.execute(insert(motions).values(**values))
        tx.execute(
            insert(motion_versions).values(
                motion=id_,
                version=values["version"],
                at=values["changed_at"],
                note="Carried from the old server",
                kind=values["kind"],
                card=values["card"],
                content=values["content"],
            )
        )

    def _made(self, tx: Tx, row: Row) -> None:
        body = _body(row)
        id_ = str(row["id"])
        contents = [
            r for r in _rows(self._old, "made_contents", "version DESC") if r.get("made") == id_
        ]
        states = [r for r in _rows(self._old, "made_states") if r.get("made") == id_]
        card = {k: body.get(k) for k in ("title", "summary", "cover", "for_day")}
        # Why: the old server kept each tick as when you ticked it, as {"ticks": {item: time}}.
        state: object = json.loads(str(states[0]["state"])) if states else {}
        old_ticks = cast("Body", state).get("ticks") if isinstance(state, dict) else None
        ticked = cast("Body", old_ticks) if isinstance(old_ticks, dict) else {}
        ticked_at = {str(k): _when(v).isoformat() for k, v in ticked.items() if isinstance(v, str)}
        tx.execute(
            insert(made).values(
                id=id_,
                card=json.dumps(card),
                content=str(contents[0]["content"]) if contents else '{"sections": []}',
                ticks=json.dumps(dict.fromkeys(ticked_at, True)),
                ticked_at=json.dumps(ticked_at),
                version=int(cast("int", body.get("version") or 1)),
                made_at=_when(body.get("made_at") or row["changed_at"]),
                changed_at=_when(row["changed_at"]),
                thread=body.get("thread"),
                position=self._main_position(body.get("position")),
            )
        )

    def _main_position(self, old: object) -> int | None:
        where, position = self._positions.get(old, ("", 0)) if isinstance(old, int) else ("", 0)
        return position if where == main else None

    def _places(self, tx: Tx) -> None:
        def place(row: Row) -> None:
            body = _body(row)
            kind = str(body.get("kind") or "unknown")
            tx.execute(
                insert(places).values(
                    id=row["id"],
                    name=body.get("name"),
                    named_by=body.get("named_by"),
                    apple_name=body.get("apple_name"),
                    guess=json.dumps(body["guess"])
                    if isinstance(body.get("guess"), dict)
                    else None,
                    kind=kind,
                    home=kind == "home",
                    latitude=float(cast("float", body["latitude"])),
                    longitude=float(cast("float", body["longitude"])),
                    radius=int(cast("int", body.get("radius") or 75)),
                    locality=body.get("locality"),
                    country=body.get("country"),
                    country_code=body.get("country_code"),
                    hidden=False,
                )
            )

        def point(row: Row) -> None:
            tx.execute(
                insert(points).values(
                    at=_when(row["at"]),
                    latitude=row["latitude"],
                    longitude=row["longitude"],
                    accuracy=row["accuracy"],
                    source="photo" if row.get("source") == "photo" else "phone",
                )
            )

        def visit(row: Row) -> None:
            tx.execute(
                insert(visits).values(
                    id=f"v_{row['id']}",
                    place=row.get("place"),
                    candidates="[]",
                    arrived_at=_when(row["arrived_at"]),
                    departed_at=None
                    if row.get("departed_at") is None
                    else _when(row["departed_at"]),
                    latitude=row["latitude"],
                    longitude=row["longitude"],
                    accuracy=row["accuracy"],
                )
            )

        self._each("places", _rows(self._old, "places", "id"), place)
        self._each("points", _rows(self._old, "location_points", "at"), point)
        self._each("visits", _rows(self._old, "location_visits", "arrived_at"), visit)

    def _accounts(self, tx: Tx) -> None:
        for provider in ("icloud", "gmail"):
            values = json.loads(self._settings.get(f"capability:{provider}:values", "{}") or "{}")
            switched = self._settings.get(f"capability:{provider}:on", "false")
            if not isinstance(values, dict) or switched not in {"true", "1"}:
                continue
            given = {str(k): str(v) for k, v in cast("Body", values).items()}
            if not given.get("app_password"):
                continue
            tx.execute(
                insert(capabilities).values(
                    id=provider, state="on", values=json.dumps(given), detail=None, since=tx.now
                )
            )
            save_account(tx, account_for(provider, given))
            self._count("accounts")

    def _outlook(self, tx: Tx) -> None:
        values = json.loads(self._settings.get("capability:outlook:values", "{}") or "{}")
        switched = self._settings.get("capability:outlook:on", "false")
        if not isinstance(values, dict) or switched not in {"true", "1"}:
            return
        found = cast("Body", values)
        token = _token(found.get("token"))
        address = found.get("address")
        if token is None or not isinstance(address, str) or not address:
            self._skip("accounts", "outlook: no address or sign-in to carry")
            return
        given = {"address": address, "token": token}
        if isinstance(name := found.get("name"), str) and name:
            given["name"] = name
        tx.execute(
            insert(capabilities).values(
                id="outlook", state="on", values=json.dumps(given), detail=None, since=tx.now
            )
        )
        save_account(tx, account_for("outlook", given))
        self._count("accounts")

    def _memory_backup(self, tx: Tx) -> None:
        link = json.loads(self._settings.get("memory_backup", "{}") or "{}")
        token = _token(self._settings.get("memory_backup_token"))
        pushed = self._settings.get("memory_pushed_at") or None
        values: dict[str, object] = {"pushed_at": None if pushed is None else _when(pushed)}
        if isinstance(link, dict) and token is not None:
            found = cast("Body", link)
            login, user, repository = found.get("login"), found.get("user"), found.get("repository")
            if isinstance(login, str) and isinstance(user, int):
                values |= {
                    "login": login,
                    "user_id": user,
                    "repository_id": repository if isinstance(repository, int) else None,
                    "created": found.get("created") is True,
                    "is_on": found.get("isOn") is True,
                    "token": token,
                }
        if pushed is not None or "login" in values:
            tx.execute(insert(memory_backup).values(id=1, **values))
            self._count("memory backup")

    def _onboarding(self, tx: Tx) -> None:
        stored = json.loads(self._settings.get("onboarding", "{}") or "{}")
        listed = json.loads(self._settings.get("onboarding_read", "[]") or "[]")
        accounts = tuple(
            str(a) for a in cast("list[object]", listed if isinstance(listed, list) else [])
        )
        if isinstance(stored, dict) and cast("Body", stored).get("state") == "done":
            finished(tx, accounts)
            self._count("onboarding")


def _token(text: object) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        found: object = json.loads(text)
    except json.JSONDecodeError:
        return Token(access=text).stored()
    if not isinstance(found, dict):
        return None
    given = cast("Body", found)
    access, refresh, expires = (
        given.get("access_token"),
        given.get("refresh_token"),
        given.get("expires_at"),
    )
    if not isinstance(access, str) or not access:
        return None
    return Token(
        access=access,
        refresh=refresh if isinstance(refresh, str) and refresh else None,
        expires_at=_when(expires) if isinstance(expires, int | float) else None,
    ).stored()


def _outcome(value: object) -> str | None:
    known = {"completed", "stopped", "interrupted", "failed"}
    return str(value) if value in known else None


def _error(value: object) -> str | None:
    if not value:
        return None
    try:
        loaded = json.loads(str(value))
    except json.JSONDecodeError:
        return str(value)
    return (
        str(cast("Body", loaded).get("message", value)) if isinstance(loaded, dict) else str(value)
    )


async def convert(old_path: Path, home: Path) -> Report:
    from ito.core.clock import SystemClock
    from ito.store.database import Store

    old = sqlite3.connect(f"file:{old_path}?mode=ro", uri=True, check_same_thread=False)
    try:
        converter = Converter(old, old_path.parent, home)
        store = Store(home / "ito.sqlite3", SystemClock())
        await store.open()
        try:
            await store.write(converter.run)
        finally:
            await store.close()
    finally:
        old.close()
    return Report(carried=converter.carried, skipped=converter.skipped)
