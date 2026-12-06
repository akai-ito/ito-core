import asyncio
import json
from collections.abc import Awaitable, Callable

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.capabilities.device import DeviceCode, DeviceFlow, DeviceFlowError, start, wait
from ito.capabilities.models import (
    CapabilitiesRead,
    Capability,
    CapabilityChange,
    CapabilityKind,
    CapabilityState,
    FieldKind,
    SetupField,
    SignIn,
)
from ito.capabilities.tables import capabilities
from ito.core.clock import Clock
from ito.core.models import Model
from ito.core.problems import InvalidError, ItoError, NotFoundError, UpstreamError
from ito.store.database import Store, Tx, cursor


class Kind(Model):
    id: str
    kind: CapabilityKind = CapabilityKind.DOMAIN
    title: str
    summary: str
    symbol: str | None = None
    fields: tuple[SetupField, ...]
    signs_in: bool = False
    hosts: tuple[str, ...] = ()
    folders: tuple[str, ...] = ()


type Connect = Callable[[dict[str, str]], Awaitable[None]]
type Disconnect = Callable[[], Awaitable[None]]


def _secret(key: str, label: str, placeholder: str, steps: tuple[str, ...]) -> SetupField:
    return SetupField(
        key=key,
        label=label,
        kind=FieldKind.SECRET,
        secret=True,
        help="\n".join(steps),
        placeholder=placeholder,
    )


_name = SetupField(
    key="name",
    label="Your name on mail",
    help="The name your mail goes out under.",
    optional=True,
    placeholder="Mira Kestrel",
)
kinds = (
    Kind(
        id="icloud",
        title="iCloud",
        summary="Your iCloud mail, calendar and contacts, with an app-specific password.",
        symbol="icloud",
        fields=(
            SetupField(
                key="apple_id",
                label="Apple ID email",
                help="The email address you sign in to iCloud with.",
                placeholder="you@icloud.com",
            ),
            _secret(
                "app_password",
                "App-specific password",
                "abcd-efgh-ijkl-mnop",
                (
                    "Apple has no sign-in for other apps, so Kumo uses an app-specific password.",
                    "1. Open Apple Account and sign in.",
                    "2. In Sign-In and Security, choose App-Specific Passwords.",
                    "3. Add one called Ito, and paste it here.",
                    "",
                    "It stays on your server. One password covers Mail, Calendar and Contacts.",
                ),
            ),
            _name,
        ),
        hosts=("caldav.icloud.com", "contacts.icloud.com", "imap.mail.me.com", "smtp.mail.me.com"),
    ),
    Kind(
        id="browser",
        kind=CapabilityKind.HAND,
        title="Browser",
        summary="Kumo's own browser, to act on the web for you; you take over when it needs you.",
        symbol="safari",
        fields=(),
        folders=("capabilities/browser",),
    ),
    Kind(
        id="outlook",
        title="Outlook",
        summary="Your Outlook.com mail, with a Microsoft sign-in.",
        symbol="envelope",
        fields=(
            SetupField(
                key="address",
                label="Outlook address",
                help="The email address you sign in to Outlook.com with.",
                placeholder="you@outlook.com",
            ),
            _name,
        ),
        signs_in=True,
        hosts=("login.microsoftonline.com", "outlook.office365.com", "smtp-mail.outlook.com"),
    ),
    Kind(
        id="gmail",
        title="Gmail",
        summary="Your Gmail, with an app password.",
        symbol="envelope",
        fields=(
            SetupField(
                key="address",
                label="Gmail address",
                help="The email address you sign in to Gmail with.",
                placeholder="you@gmail.com",
            ),
            _secret(
                "app_password",
                "App password",
                "abcd-efgh-ijkl-mnop",
                (
                    "Gmail lets other apps in with an app password, once 2-Step Verification's on.",
                    "1. Open Google App Passwords and sign in.",
                    "2. Make one called Ito.",
                    "3. Paste the 16 letters here.",
                    "",
                    "It stays on your server.",
                ),
            ),
            _name,
        ),
        hosts=("imap.gmail.com", "smtp.gmail.com"),
    ),
)


def _read(connection: Connection) -> CapabilitiesRead:
    rows = {r.id: r for r in connection.execute(select(capabilities))}
    found = [_capability(kind, rows.get(kind.id)) for kind in kinds]
    return CapabilitiesRead(capabilities=tuple(found), cursor=cursor(connection))


def _with_values(field: SetupField, values: dict[str, str]) -> SetupField:
    saved = values.get(field.key) or None
    shown = None if field.kind is FieldKind.SECRET else saved
    return field.model_copy(update={"value": shown, "set": saved is not None})


def _capability(kind: Kind, row: object) -> Capability:
    state = CapabilityState(getattr(row, "state", CapabilityState.OFF))
    values: dict[str, str] = json.loads(getattr(row, "values", "{}"))
    return Capability(
        id=kind.id,
        kind=kind.kind,
        title=kind.title,
        summary=kind.summary,
        symbol=kind.symbol,
        hosts=kind.hosts,
        folders=kind.folders,
        state=state,
        signs_in=kind.signs_in,
        fields=tuple(_with_values(f, values) for f in kind.fields),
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
    def __init__(self, db: Store, clock: Clock, flows: dict[str, DeviceFlow]) -> None:
        self._store = db
        self._clock = clock
        self._flows = flows
        self._signing: dict[str, asyncio.Task[None]] = {}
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

    def _checked(self, kind: Kind, values: dict[str, str]) -> dict[str, str]:
        missing = [
            f.label for f in kind.fields if not f.optional and not values.get(f.key, "").strip()
        ]
        if missing:
            message = f"Fill in {', '.join(missing)}."
            raise InvalidError(message)
        return {k: v.strip() for k, v in values.items() if k in {f.key for f in kind.fields}}

    async def set_up(self, id_: str, values: dict[str, str]) -> Capability:
        kind = self._kind(id_)
        if kind.signs_in:
            message = f"{kind.title} connects with a sign-in: use connect."
            raise InvalidError(message)
        cleaned = self._checked(kind, values)
        for connect in self.connects.get(id_, []):
            await connect(cleaned)
        return await self._store.write(_save, kind, CapabilityState.ON, cleaned, None)

    async def sign_in(self, id_: str, values: dict[str, str]) -> SignIn:
        kind = self._kind(id_)
        flow = self._flows.get(id_)
        if not kind.signs_in or flow is None:
            message = f"{kind.title} connects with its setup, not a sign-in."
            raise InvalidError(message)
        cleaned = self._checked(kind, values)
        try:
            device = await start(flow, self._clock.now())
        except DeviceFlowError as failed:
            raise UpstreamError(failed.reason) from None
        await self._store.write(_save, kind, CapabilityState.CONNECTING, cleaned, None)
        if (running := self._signing.pop(id_, None)) is not None:
            running.cancel()
        task = asyncio.create_task(self._finish(kind, flow, device, cleaned))
        self._signing[id_] = task
        return SignIn(code=device.code, url=device.url, expires_at=device.expires_at)

    async def _finish(
        self, kind: Kind, flow: DeviceFlow, device: DeviceCode, values: dict[str, str]
    ) -> None:
        try:
            token = await wait(flow, device, self._clock)
            signed = values | {"token": token.stored()}
            for connect in self.connects.get(kind.id, []):
                await connect(signed)
        except (DeviceFlowError, ItoError) as failed:
            reason = failed.reason if isinstance(failed, DeviceFlowError) else failed.title
            await self._store.write(_save, kind, CapabilityState.NEEDS_YOU, values, reason)
            return
        finally:
            self._signing.pop(kind.id, None)
        await self._store.write(_save, kind, CapabilityState.ON, signed, None)

    async def keep_token(self, id_: str, token: str) -> None:
        kind = self._kind(id_)
        values = await self._store.read(values_of, id_)
        if values is not None:
            await self._store.write(
                _save, kind, CapabilityState.ON, values | {"token": token}, None
            )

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
