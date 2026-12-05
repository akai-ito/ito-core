import json
from collections.abc import Awaitable, Callable

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.capabilities.models import (
    CapabilitiesRead,
    Capability,
    CapabilityChange,
    CapabilityState,
    SetupField,
)
from ito.capabilities.tables import capabilities
from ito.core.models import Model
from ito.core.problems import InvalidError, ItoError, NotFoundError
from ito.store.database import Store, Tx, cursor


class Kind(Model):
    id: str
    title: str
    summary: str
    fields: tuple[SetupField, ...]


type Connect = Callable[[dict[str, str]], Awaitable[None]]
type Disconnect = Callable[[], Awaitable[None]]

_password = SetupField(
    key="app_password",
    label="App-specific password",
    secret=True,
    placeholder="abcd-efgh-ijkl-mnop",
)
_name = SetupField(key="name", label="Your name on mail", optional=True, placeholder="Mira Kestrel")
kinds = (
    Kind(
        id="icloud",
        title="iCloud",
        summary="Your iCloud mail, calendar and contacts, with an app-specific password.",
        fields=(SetupField(key="apple_id", label="Apple ID email"), _password, _name),
    ),
    Kind(
        id="browser",
        title="Browser",
        summary="Kumo's own browser, to act on the web for you; you take over when it needs you.",
        fields=(),
    ),
    Kind(
        id="gmail",
        title="Gmail",
        summary="Your Gmail, with an app password.",
        fields=(SetupField(key="address", label="Gmail address"), _password, _name),
    ),
)


def _read(connection: Connection) -> CapabilitiesRead:
    rows = {r.id: r for r in connection.execute(select(capabilities))}
    found = [_capability(kind, rows.get(kind.id)) for kind in kinds]
    return CapabilitiesRead(capabilities=tuple(found), cursor=cursor(connection))


def _capability(kind: Kind, row: object) -> Capability:
    state = CapabilityState(getattr(row, "state", CapabilityState.OFF))
    return Capability(
        id=kind.id,
        title=kind.title,
        summary=kind.summary,
        state=state,
        fields=kind.fields,
        detail=getattr(row, "detail", None),
        since=getattr(row, "since", None),
    )


def _save(
    tx: Tx, kind: Kind, state: CapabilityState, values: dict[str, str], detail: str | None
) -> Capability:
    stored = {"state": state, "values": json.dumps(values), "detail": detail, "since": tx.now}
    statement = insert(capabilities).values(id=kind.id, **stored)
    tx.execute(statement.on_conflict_do_update(index_elements=[capabilities.c.id], set_=stored))
    row = tx.execute(select(capabilities).where(capabilities.c.id == kind.id)).one()
    shown = _capability(kind, row)
    tx.change(CapabilityChange(**tx.stamp(), key=kind.id, value=shown))
    return shown


def values_of(connection: Connection, id_: str) -> dict[str, str] | None:
    row = connection.execute(select(capabilities).where(capabilities.c.id == id_)).first()
    if row is None or row.state == CapabilityState.OFF:
        return None
    loaded: dict[str, str] = json.loads(row.values)
    return loaded


class Capabilities:
    def __init__(self, db: Store) -> None:
        self._store = db
        self.connects: dict[str, list[Connect]] = {}
        self.disconnects: dict[str, list[Disconnect]] = {}
        self.resumes: dict[str, list[Connect]] = {}

    def _kind(self, id_: str) -> Kind:
        kind = next((k for k in kinds if k.id == id_), None)
        if kind is None:
            message = f"There's no capability {id_}."
            raise NotFoundError(message)
        return kind

    async def read(self) -> CapabilitiesRead:
        return await self._store.read(_read)

    async def set_up(self, id_: str, values: dict[str, str]) -> Capability:
        kind = self._kind(id_)
        missing = [
            f.label for f in kind.fields if not f.optional and not values.get(f.key, "").strip()
        ]
        if missing:
            message = f"Fill in {', '.join(missing)}."
            raise InvalidError(message)
        cleaned = {k: v.strip() for k, v in values.items() if k in {f.key for f in kind.fields}}
        for connect in self.connects.get(id_, []):
            await connect(cleaned)
        return await self._store.write(_save, kind, CapabilityState.ON, cleaned, None)

    async def resume(self) -> None:
        for kind in kinds:
            values = await self._store.read(values_of, kind.id)
            if values is None:
                continue
            for resume in self.resumes.get(kind.id, []):
                try:
                    await resume(values)
                except ItoError as failed:
                    await self._store.write(
                        _save, kind, CapabilityState.NEEDS_YOU, values, failed.title
                    )

    async def turn_off(self, id_: str) -> Capability:
        kind = self._kind(id_)
        for disconnect in self.disconnects.get(id_, []):
            await disconnect()
        return await self._store.write(_save, kind, CapabilityState.OFF, {}, None)
