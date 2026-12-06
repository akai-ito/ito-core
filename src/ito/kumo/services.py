from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from zoneinfo import available_timezones

from ito.background.runs import Background
from ito.calendar.calendar import Calendars
from ito.calendar.dav import Dav, DavKind, make_dav
from ito.capabilities.capabilities import Capabilities
from ito.capabilities.hand import BrowserHand
from ito.capabilities.host import Host
from ito.contacts.contacts import Contacts
from ito.conversation.models import AskOption, Message, Outcome, StartedBy, Turn
from ito.conversation.naming import Naming
from ito.conversation.turns import Conversation
from ito.core.clock import Clock
from ito.core.config import Config
from ito.core.ids import Ids
from ito.desk.desk import Desk
from ito.dream.dream import Dreams
from ito.dream.models import Dream
from ito.engine.engine import Engine
from ito.engine.events import Failed
from ito.files.files import Files
from ito.health.issues import Issues
from ito.kumo.mind import Mind
from ito.life.lines import Lines
from ito.made.made import MadePages
from ito.mail.accounts import account_for, outlook_flow
from ito.mail.imap import ImapMailbox, Mailbox, Servers
from ito.mail.mail import Mails
from ito.memory.backup import Backups
from ito.memory.memory import Memory
from ito.memory.thread import Thread
from ito.memory.vectors import Embedder, FastEmbedder
from ito.motion import store as motion_store
from ito.motion.motion import Motions
from ito.onboarding.onboarding import GettingStarted
from ito.people.people import People
from ito.places.places import Places
from ito.places.weather import Weather
from ito.push.apns import Apns, load_key
from ito.push.models import Push, PushKind
from ito.push.notifier import Notifier
from ito.settings.store import current
from ito.settings.store import save as save_settings
from ito.shares.shares import Shares
from ito.store.database import Store
from ito.tools.callers import Caller, Callers
from ito.understanding.understanding import Understanding
from ito.wakeups.wakeups import WakeUps


# Why: one place builds Kumo's parts and joins them, so each part gets what it needs in __init__
# and nothing reaches for a global.
class Kumo:
    def __init__(
        self,
        config: Config,
        db: Store,
        clock: Clock,
        engine: Engine,
        ids: Ids,
        apns: Apns | None = None,
        embedder: Embedder | None = None,
        mailbox: Callable[[Servers], Mailbox] = ImapMailbox,
        dav: Callable[[str, str, str, DavKind], Dav] = make_dav,
    ) -> None:
        self.config = config
        self.store = db
        self.clock = clock
        self.engine = engine
        self.ids = ids
        self.callers = Callers()
        self.issues = Issues(db, clock)
        self.mind = Mind(db, clock, self.address, Path(__file__).parents[3])
        self.conversation = Conversation(db, engine, clock, ids)
        self.conversation.contexts = self.mind.context
        self.background = Background(
            db, engine, clock, ids, self.issues, self.mind.context, self._post, self.zone
        )
        self.desk = Desk(db, clock, ids, self.zone)
        self.desk.work = self.background.work
        self.wake_ups = WakeUps(db, clock, ids, self.background, self.desk, self.zone)
        self.background.held = self.wake_ups
        self.notifier = Notifier(db, clock, apns or Apns(load_key(config.home)), self.issues)
        self.files = Files(db, clock, ids, config.home / "workspace")
        self.memory = Memory(
            db,
            clock,
            ids,
            Thread(config.home / "thread", clock),
            embedder or FastEmbedder(config.home / "models"),
            self.zone,
        )
        self.backups = Backups(
            self.memory.thread, clock, self.issues, db, config, caught_up=self.memory.caught_up
        )
        self.motions = Motions(db, ids)
        self.made = MadePages(db, ids)
        self.wake_ups.is_motion = self.motions.exists
        self.understanding = Understanding(db, clock, ids)
        self.understanding.work = self.background.work
        self.desk.tracks = self.understanding
        self.dreams = Dreams(db, clock, ids, self.background, self.zone)
        self.dreams.finished.append(self._dreamt)
        self.capabilities = Capabilities(db, clock, {"outlook": outlook_flow(config.microsoft)})
        self.mails = Mails(
            db,
            clock,
            ids,
            self.background,
            self.desk,
            self.issues,
            config.home / "workspace",
            mailbox,
        )
        self.mails.sent.append(self._mail_sent)
        self.calendars = Calendars(
            db,
            clock,
            ids,
            self.issues,
            lambda base, user, password: dav(base, user, password, "calendar"),
        )
        self.wake_ups.event_line = self.calendars.event_line
        self.contacts = Contacts(
            db, clock, self.desk, lambda base, user, password: dav(base, user, password, "cards")
        )
        self.places = Places(db, clock, ids, self.issues, self.zone)
        self.shares = Shares(db, clock, ids, self.conversation, self.background.work)
        self.people = People(db, self.memory, self.contacts)
        self._wire_capabilities(config)
        self.capabilities.resumes["icloud"] = [self.calendars.connect, self.contacts.connect]
        self.capabilities.connects["icloud"] = [self.calendars.connect, self.contacts.connect]
        self.capabilities.disconnects["icloud"] = [
            self.calendars.disconnect,
            self.contacts.disconnect,
        ]
        self.mails.token_kept = self.capabilities.keep_token
        self.mails.outlook = outlook_flow(config.microsoft)
        for provider in ("icloud", "gmail", "outlook"):
            self.capabilities.connects.setdefault(provider, []).append(self._connector(provider))
            self.capabilities.disconnects.setdefault(provider, []).append(
                self._disconnector(provider)
            )
        self._wire_mind()
        self.conversation.ended += [self.notifier.turn_ended, self._turn_ended]
        self.conversation.asked.append(self.notifier.asked)
        self.conversation.posted.append(self.notifier.posted)
        self.issues.raised.append(self.notifier.issue_raised)
        self.compact_after: set[str] = set()

    def _wire_mind(self) -> None:
        self.lines = Lines(self.store, self.clock, self.engine)
        self.weather = Weather(self.store, self.clock, self.config.weather)
        self.naming = Naming(self.store, self.engine)
        self.conversation.ended.append(self.naming.turn_ended)
        self.getting_started = GettingStarted(
            self.store, self.ids, self.background, self.mails, self._active_motions
        )
        self.mails.connected.append(self.getting_started.soon)
        self.calendars.added.append(self.getting_started.calendar_added)
        self.mind.sections += [
            self.memory.in_mind_text,
            self.motions.in_mind,
            self.understanding.in_mind,
            self.mails.in_mind,
            self._calendar_in_mind,
            self.places.in_mind,
            self.wake_ups.in_mind,
            self._desk_in_mind,
            self.getting_started.in_mind,
        ]

    async def _active_motions(self) -> list[str]:
        return [saved.motion.id for saved in await self.store.read(motion_store.active)]

    def _wire_capabilities(self, config: Config) -> None:
        self.host = Host(self.issues, config.home / "capabilities")
        self.host.ask = self._approve
        self.browser = BrowserHand(
            self.host, self.conversation, self.notifier, self.clock, self.ids, self.store
        )
        self.capabilities.connects["browser"] = [self._launch_browser]
        self.capabilities.resumes["browser"] = [self._launch_browser]
        self.capabilities.disconnects["browser"] = [self._stop_browser]

    async def _approve(
        self, thread: str, question: str, options: list[AskOption], preview: str
    ) -> str | None:
        return await self.conversation.ask(thread, question, options, preview=preview)

    def address(self, caller: Caller, door: str | None = None) -> str:
        door = door or ("tools" if caller.thread is not None else "work")
        return f"http://127.0.0.1:{self.config.port}/{door}/{self.callers.token(caller)}/mcp"

    async def zone(self) -> str:
        return (await self.store.read(current)).time_zone

    def _connector(self, provider: str) -> Callable[[dict[str, str]], Awaitable[None]]:
        async def connect(values: dict[str, str]) -> None:
            await self.mails.add_account(account_for(provider, values))

        return connect

    def _disconnector(self, provider: str) -> Callable[[], Awaitable[None]]:
        async def disconnect() -> None:
            await self.mails.remove_account(provider)

        return disconnect

    async def _mail_sent(self, text: str) -> None:
        await self.notifier.push(Push(kind=PushKind.MAIL_SENT, text=text))

    async def _dreamt(self, dream: Dream) -> None:
        text = dream.headline or "Kumo dreamt"
        await self.notifier.push(Push(kind=PushKind.DREAM, text=text))

    async def _launch_browser(self, values: dict[str, str]) -> None:
        await self.host.launch(
            "browser", self.host.python("ito.capabilities.browser"), dict(values)
        )

    async def _stop_browser(self) -> None:
        await self.host.stop("browser")

    async def follow_zone(self, zone: str) -> None:
        settings = await self.store.read(current)
        if zone == settings.time_zone or zone not in available_timezones():
            return
        await self.store.write(save_settings, settings.model_copy(update={"time_zone": zone}))
        await self.wake_ups.refit()

    async def watch_places_forever(self) -> None:
        while True:
            await self.places.watch()
            await self.clock.sleep_until(self.clock.now() + timedelta(hours=1))

    async def _calendar_in_mind(self) -> str:
        return await self.calendars.in_mind(await self.zone())

    async def _desk_in_mind(self) -> str:
        return await self.desk.in_mind(self.clock.now())

    async def _post(self, text: str, by: StartedBy) -> None:
        await self.conversation.post(text, by)

    async def post(
        self, text: str, by: StartedBy, *, urgent: bool, thread: str, new_thread: str | None
    ) -> Message | None:
        return await self.conversation.post(
            text, by, urgent=urgent, thread=thread, new_thread=new_thread
        )

    async def _turn_ended(self, turn: Turn, failure: Failed | None) -> None:
        if failure is not None and failure.limited:
            await self.background.limit_reached(failure.resets_at)
        elif turn.outcome is Outcome.COMPLETED:
            await self.background.answered()
        if turn.thread in self.compact_after:
            self.compact_after.discard(turn.thread)
            await self.engine.compact(turn.thread)

    async def open(self) -> None:
        await self.memory.open()
        await self.backups.open()
        await self.conversation.open()
        await self.background.open()
        await self.notifier.open()
        await self.capabilities.resume()

    async def close(self) -> None:
        await self.conversation.close()
        await self.naming.close()
        await self.wake_ups.close()
        await self.dreams.close()
        await self.desk.close()
        await self.background.close()
        await self.notifier.close()
        await self.getting_started.close()
        await self.backups.close()
        await self.memory.close()
        await self.mails.close()
        await self.calendars.close()
        await self.contacts.close()
        await self.host.close()
