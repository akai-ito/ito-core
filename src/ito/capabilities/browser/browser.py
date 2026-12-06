import asyncio
import contextlib
import os
import re
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Annotated, Literal, Protocol, cast

from playwright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    ViewportSize,
    async_playwright,
)
from playwright.async_api import Error as PlaywrightError
from pydantic import Field, JsonValue

from ito.capabilities.rpc import RpcError
from ito.capabilities.sdk import (
    Approval,
    CallContext,
    CallResult,
    Capability,
    Context,
    Control,
    Operation,
)
from ito.core.models import Model

# Why: the browser works at a phone's size, so what Kumo reads is what they see if they take over.
viewport = ViewportSize(width=390, height=844)
lines_per_page = 250
settle_ms = 5_000
_pays = re.compile(
    r"\b(pay|place order|buy now|purchase|complete order|confirm order|checkout)\b", re.IGNORECASE
)
_secret_field = re.compile(
    r"^textbox .*(password|passcode|card number|cvv|cvc|security code|expir|one-time"
    r"|otp|verification code)",
    re.IGNORECASE,
)

Step = Annotated[str | None, Field(description="What you're doing, in a few plain words they see.")]


class OpenInput(Model):
    url: str | None = None
    new_tab: bool = False
    back: bool = False
    tab: int | None = None
    close_tab: int | None = None
    step: Step = None


class ReadInput(Model):
    screenshot: bool = False
    scope: Annotated[str | None, Field(description="Read only inside this ref.")] = None
    page: Annotated[int, Field(ge=1, description="Long pages come in parts; which part.")] = 1
    step: Step = None


class ActInput(Model):
    ref: Annotated[str, Field(description="The element's ref from the page, such as e12.")]
    action: Literal["click", "type", "select", "press", "check", "hover"] = "click"
    text: Annotated[str | None, Field(description="What to type, the option, or the key.")] = None
    step: Step = None


class TakeoverInput(Model):
    need: Literal["login", "code", "captcha", "payment", "other"]
    why: Annotated[str, Field(description="What for, in a line they'll read.")]


class CommitInput(Model):
    ref: Annotated[str, Field(description="The button that books or orders, by ref.")]
    summary: Annotated[str, Field(description="What it does, with the details that matter.")]


class SettleInput(Model):
    outcome: Literal["went_through", "didnt", "unsure"]
    reference: str | None = None


class Tap(Model):
    type: str | None = None
    kind: str | None = None
    phase: str | None = None
    x: float = 0
    y: float = 0
    dx: float = 0
    dy: float = 0
    text: str | None = None
    key: str | None = None
    url: str | None = None
    action: str | None = None
    width: float | None = None
    height: float | None = None
    keyboard: float = 0


class Nothing(Model):
    pass


_element = re.compile(r'- (\w+)(?: "([^"]*)")?.*\[ref=(e\d+)\]')
_touches = {
    "start": "touchStart",
    "began": "touchStart",
    "move": "touchMove",
    "moved": "touchMove",
    "end": "touchEnd",
    "ended": "touchEnd",
    "cancel": "touchCancel",
    "cancelled": "touchCancel",
}
# Why: the field with the focus, so the phone shows the keyboard it wants; never its value.
_focus_script = """(() => {
  if (window.__itoFocusWatched) return;
  window.__itoFocusWatched = true;
  const kinds = ["email", "number", "tel", "url", "search", "password"];
  const send = () => {
    const el = document.activeElement;
    const editable = el && (el.isContentEditable
      || ["INPUT", "TEXTAREA"].includes(el.tagName) && el.type !== "hidden");
    if (!editable) { window.__itoFocus(null); return; }
    const box = el.getBoundingClientRect();
    const type = (el.getAttribute("type") || "text").toLowerCase();
    const code = (el.getAttribute("autocomplete") || "").toLowerCase() === "one-time-code";
    const label = (el.labels && el.labels[0] && el.labels[0].innerText)
      || el.getAttribute("aria-label") || el.getAttribute("placeholder") || "";
    window.__itoFocus({
      kind: code ? "code" : kinds.includes(type) ? type : "text",
      label: label.trim().slice(0, 80),
      box: {x: box.x, y: box.y, width: box.width, height: box.height},
      length: (el.value ?? el.innerText ?? "").length,
    });
  };
  document.addEventListener("focusin", send, true);
  document.addEventListener("focusout", () => setTimeout(send, 0), true);
})();"""


def _named(lines: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for line in lines:
        match = _element.search(line)
        if match is not None:
            found[match.group(3)] = f"{match.group(1)} {match.group(2) or ''}".strip()
    return found


def _guard(action: str, described: str) -> None:
    if action == "type" and _secret_field.search(described):
        message = (
            "That field is theirs: passwords, codes and card details are never typed by you. "
            "Ask them to take over, with need login, code or payment."
        )
        raise RpcError(message)
    if action == "click" and _pays.search(described):
        message = (
            "That button moves money or places an order: put it to them with commit, which asks "
            "in the chat and presses it only on their yes (#218)."
        )
        raise RpcError(message)


class _Exposes(Protocol):
    async def expose_function(
        self, name: str, callback: Callable[[JsonValue], Awaitable[None]]
    ) -> object: ...


class _Cdp(Protocol):
    async def send(self, method: str, params: dict[str, JsonValue] | None = None) -> object: ...

    def on(self, event: str, handler: Callable[[dict[str, JsonValue]], None]) -> None: ...

    async def detach(self) -> None: ...


class Browser:
    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._folder = Path()
        self._ctx: Context | None = None
        self._lock = asyncio.Lock()
        self._cdp: _Cdp | None = None
        self._streaming: Page | None = None
        self._hooked: list[Page] = []
        self._watching = False
        self._frames: set[asyncio.Task[None]] = set()
        self._unsettled: str | None = None
        self._refs: dict[str, str] = {}
        self.state: dict[str, JsonValue] = {"state": "idle"}

    async def start(self, context: Context) -> None:
        self._ctx = context
        self._folder = context.folder
        self._playwright = await async_playwright().start()
        headless = os.environ.get("ITO_BROWSER_HEADLESS") == "1" or (
            not os.environ.get("DISPLAY") and os.uname().sysname == "Linux"
        )
        self._context = await self._playwright.chromium.launch_persistent_context(
            str(self._folder / "profile"),
            headless=headless,
            viewport=viewport,
            is_mobile=True,
            has_touch=True,
            device_scale_factor=2,
            user_agent=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
            ),
        )
        await cast("_Exposes", self._context).expose_function("__itoFocus", self._focused)
        await self._context.add_init_script(_focus_script)
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()

    async def stop(self) -> None:
        if self._context is not None:
            with contextlib.suppress(PlaywrightError):
                await self._context.close()
        if self._playwright is not None:
            await self._playwright.stop()

    def _here(self) -> Page:
        if self._page is None or self._page.is_closed():
            message = "The browser has no page open: open one first."
            raise RpcError(message)
        return self._page

    async def _publish(self, state: str, **extra: JsonValue) -> None:
        self.state = {"state": state, **extra}
        if self._ctx is not None:
            await self._ctx.publish("state", self.state)

    async def _settle(self, page: Page) -> None:
        with contextlib.suppress(PlaywrightError):
            await page.wait_for_load_state("domcontentloaded", timeout=settle_ms)
        with contextlib.suppress(PlaywrightError):
            await page.wait_for_load_state("networkidle", timeout=settle_ms)

    async def _snapshot(self, page: Page, scope: str | None) -> str:
        if scope is not None:
            try:
                return await page.get_by_ref(scope).aria_snapshot(mode="ai", timeout=settle_ms)
            except PlaywrightError:
                message = f"There's no {scope} on the page now: read it again for its refs."
                raise RpcError(message) from None
        return await page.aria_snapshot(mode="ai", timeout=settle_ms)

    async def _read(self, given: ReadInput) -> CallResult:
        page = self._here()
        await self._settle(page)
        snapshot = await self._snapshot(page, given.scope)
        lines = snapshot.splitlines()
        if given.scope is None:
            self._refs = _named(lines)
        else:
            self._refs |= _named(lines)
        parts = max(1, (len(lines) + lines_per_page - 1) // lines_per_page)
        chosen = lines[(given.page - 1) * lines_per_page : given.page * lines_per_page]
        head = f"{await page.title()} — {page.url}"
        more = (
            f"\n(part {given.page} of {parts}: read page={given.page + 1} for more)"
            if given.page < parts
            else ""
        )
        images: tuple[str, ...] = ()
        if given.screenshot:
            shot = self._folder / "screenshot.png"
            await page.screenshot(path=str(shot))
            images = (str(shot),)
        return CallResult(text=f"{head}\n{chr(10).join(chosen)}{more}", images=images)

    async def _current(self, page: Page, ref: str) -> str | None:
        # Why: a ref is good only while it names the same element it did when read (#220).
        now = _named((await page.aria_snapshot(mode="ai", timeout=settle_ms)).splitlines())
        found = now.get(ref)
        return found if found is not None and found == self._refs.get(ref) else None

    async def open(self, given: OpenInput, context: CallContext) -> CallResult:
        async with self._lock:
            if self._context is None:
                message = "The browser hasn't started."
                raise RpcError(message)
            pages = self._context.pages
            if given.close_tab is not None and 0 < given.close_tab <= len(pages):
                await pages[given.close_tab - 1].close()
                self._page = (
                    self._context.pages[-1]
                    if self._context.pages
                    else await self._context.new_page()
                )
            if given.tab is not None:
                if not 0 < given.tab <= len(pages):
                    message = f"There are {len(pages)} tabs."
                    raise RpcError(message)
                self._page = pages[given.tab - 1]
            if given.new_tab:
                self._page = await self._context.new_page()
            page = self._here()
            if given.back:
                await page.go_back()
            elif given.url:
                url = given.url if "://" in given.url else f"https://{given.url}"
                try:
                    await page.goto(url, timeout=30_000)
                except PlaywrightError as failed:
                    message = f"The page didn't open: {failed.message.splitlines()[0]}"
                    raise RpcError(message) from None
            await self._publish("working", step=given.step, site=page.url, thread=context.thread)
            await self._restream()
            return await self._read(ReadInput())

    async def read(self, given: ReadInput, context: CallContext) -> CallResult:
        del context
        async with self._lock:
            return await self._read(given)

    async def act(self, given: ActInput, context: CallContext) -> CallResult:
        async with self._lock:
            page = self._here()
            if self._unsettled is not None:
                message = (
                    f"A final step on {self._unsettled} came back uncertain: look on the site, "
                    "then settle it first."
                )
                raise RpcError(message)
            target = page.get_by_ref(given.ref)
            described = await self._current(page, given.ref)
            if described is None:
                message = f"{given.ref} isn't what it was: here's the page as it is now."
                return CallResult(text=message + "\n" + (await self._read(ReadInput())).text)
            _guard(given.action, described)
            try:
                match given.action:
                    case "click":
                        await target.click(timeout=10_000)
                    case "type":
                        await target.fill(given.text or "", timeout=10_000)
                    case "select":
                        await target.select_option(label=given.text or "", timeout=10_000)
                    case "press":
                        await target.press(given.text or "Enter", timeout=10_000)
                    case "check":
                        await target.check(timeout=10_000)
                    case "hover":
                        await target.hover(timeout=10_000)
            except PlaywrightError as failed:
                message = f"That didn't work: {failed.message.splitlines()[0]}"
                raise RpcError(message) from None
            await self._publish("working", step=given.step, site=page.url, thread=context.thread)
            return await self._read(ReadInput())

    async def takeover(self, given: TakeoverInput, context: CallContext) -> CallResult:
        page = self._here()
        await self._publish(
            "needs_you", need=given.need, why=given.why, site=page.url, thread=context.thread
        )
        return CallResult(
            text="They've been asked to take over. End your turn: you're woken in this thread "
            "when they hand the page back."
        )

    async def commit(self, given: CommitInput, context: CallContext) -> CallResult:
        page = self._here()
        target = page.get_by_ref(given.ref)
        before = await self._current(page, given.ref)
        if before is None:
            message = f"{given.ref} isn't what it was: read the page again."
            raise RpcError(message)
        shot = self._folder / "commit.png"
        await page.screenshot(path=str(shot))
        agreed = await context.approve(
            Approval(
                question=f"Press “{before.split(' ', 1)[-1][:80]}” on {page.url.split('/')[2]}?",
                preview=given.summary,
                options=("Press it", "Not now"),
                pictures=(str(shot),),
            )
        )
        if not agreed:
            return CallResult(text="They said not now: nothing was pressed.")
        async with self._lock:
            if await self._current(page, given.ref) != before:
                return CallResult(
                    text="The page changed before it could be pressed: look again, and ask again."
                )
            try:
                await target.click(timeout=10_000)
            except PlaywrightError:
                self._unsettled = page.url
                return CallResult(
                    text="The press came back uncertain: look on the site, then settle it."
                )
            await self._settle(page)
            self._unsettled = page.url
            read = await self._read(ReadInput())
        return CallResult(text="Pressed. Read the confirmation, then settle it.\n" + read.text)

    async def settle(self, given: SettleInput, context: CallContext) -> CallResult:
        del context
        self._unsettled = None
        await self._publish("idle")
        ref = f" ({given.reference})" if given.reference else ""
        return CallResult(text=f"Settled: {given.outcome.replace('_', ' ')}{ref}.")

    def _later(self, job: Coroutine[object, object, None]) -> None:
        task = asyncio.ensure_future(job)
        self._frames.add(task)
        task.add_done_callback(self._frames.discard)

    async def _restream(self) -> None:
        # Why: the page streams while anyone watches or holds it, and follows Kumo to a new tab.
        wanted = self._watching or self.state.get("state") == "taken"
        page = self._page if wanted and self._page is not None else None
        if page is self._streaming:
            return
        if self._cdp is not None:
            with contextlib.suppress(PlaywrightError):
                await self._cdp.send("Page.stopScreencast")
                await self._cdp.detach()
            self._cdp = None
        self._streaming = None
        if page is None or page.is_closed() or self._context is None:
            return
        self._cdp = cast("_Cdp", await self._context.new_cdp_session(page))
        self._cdp.on("Page.screencastFrame", lambda event: self._later(self._frame(event)))
        if page not in self._hooked:
            self._hooked.append(page)
            page.on("framenavigated", lambda frame: self._later(self._navigated(page, frame)))
        await self._cdp.send(
            "Page.startScreencast", {"format": "jpeg", "quality": 60, "everyNthFrame": 1}
        )
        self._streaming = page
        await self._view(page)

    async def _navigated(self, page: Page, frame: object) -> None:
        if page is self._streaming and frame is page.main_frame:
            await self._view(page)

    async def _view(self, page: Page) -> None:
        size = page.viewport_size or viewport
        if self._ctx is not None:
            shown: dict[str, JsonValue] = {"url": page.url, "width": size["width"]}
            await self._ctx.publish("view", shown | {"height": size["height"]})

    async def _focused(self, field: JsonValue) -> None:
        if self._ctx is not None and self.state.get("state") == "taken":
            await self._ctx.publish("focus", {"field": field})

    async def watch(self, given: Nothing, context: Context) -> JsonValue:
        del given, context
        self._watching = True
        await self._restream()
        return {}

    async def unwatch(self, given: Nothing, context: Context) -> JsonValue:
        del given, context
        self._watching = False
        await self._restream()
        return {}

    async def take(self, given: Nothing, context: Context) -> JsonValue:
        del given
        page = self._here()
        kept = {k: v for k, v in self.state.items() if k in ("need", "why", "thread")}
        await self._publish("taken", site=page.url, **kept)
        await self._restream()
        await context.publish("state", self.state)
        return {"taken": True}

    async def _frame(self, event: dict[str, JsonValue]) -> None:
        if self._cdp is None or self._ctx is None:
            return
        await self._ctx.publish(
            "frame", {"data": event.get("data"), "metadata": event.get("metadata")}
        )
        with contextlib.suppress(PlaywrightError):
            await self._cdp.send("Page.screencastFrameAck", {"sessionId": event.get("sessionId")})

    async def tap(self, given: Tap, context: Context) -> JsonValue:
        del context
        if self.state.get("state") != "taken":
            return {"refused": "Take over the page first: until then it's Kumo's."}
        page = self._here()
        try:
            await self._input(page, given)
        except (PlaywrightError, RpcError) as failed:
            return {"refused": failed.message.splitlines()[0]}
        return {}

    async def _input(self, page: Page, given: Tap) -> None:
        match given.type or given.kind:
            case "tap":
                await page.touchscreen.tap(given.x, given.y)
            case "touch":
                await self._touch(given)
            case "scroll":
                await page.mouse.move(given.x, given.y)
                await page.mouse.wheel(given.dx, given.dy)
            case "text" | "type":
                await page.keyboard.type(given.text or "")
            case "fill":
                await page.locator(":focus").fill(given.text or "", timeout=2_000)
            case "key":
                await page.keyboard.press(given.key or given.text or "Enter")
            case "navigate":
                await self._navigate(page, given)
            case "viewport" if given.width and given.height:
                room = max(given.height - given.keyboard, 100)
                await page.set_viewport_size({"width": int(given.width), "height": int(room)})
                await self._view(page)
            case other:
                message = f"The page doesn't take {other or 'that'}."
                raise RpcError(message)

    async def _touch(self, given: Tap) -> None:
        kind = _touches.get(given.phase or "")
        if kind is None or self._cdp is None:
            message = "A touch needs its phase: start, move, end or cancel."
            raise RpcError(message)
        ending = kind in {"touchEnd", "touchCancel"}
        points: list[JsonValue] = [] if ending else [{"x": given.x, "y": given.y}]
        await self._cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    async def _navigate(self, page: Page, given: Tap) -> None:
        if given.url:
            url = given.url if "://" in given.url else f"https://{given.url}"
            await page.goto(url, timeout=30_000)
            return
        match given.action:
            case "reload":
                await page.reload(timeout=30_000)
            case "back":
                await page.go_back(timeout=30_000)
            case "forward":
                await page.go_forward(timeout=30_000)
            case _:
                message = "Navigate to a url, or reload, back or forward."
                raise RpcError(message)

    async def hand_back(self, given: Nothing, context: Context) -> JsonValue:
        del given, context
        thread = self.state.get("thread")
        await self._publish("idle")
        await self._restream()
        return {"thread": thread}

    async def stop_task(self, given: Nothing, context: Context) -> JsonValue:
        del given, context
        # Why: a step Kumo is in the middle of finishes first; then the task is over, the page
        # is left as it is, and nobody is woken.
        async with self._lock:
            self._unsettled = None
            await self._publish("idle")
            await self._restream()
        return {}


_browser = Browser()

capability = Capability(
    "browser",
    "Browser",
    "A Chromium on their server, at their phone's size, signed in where they signed in.",
    [
        Operation(
            "open",
            "Open a page: a URL, a new tab, back, or another tab. Returns the page.",
            OpenInput,
            _browser.open,
        ),
        Operation(
            "read",
            "Read the page with refs: a scope ref, or a part of a long page; a screenshot only "
            "when words can't show it.",
            ReadInput,
            _browser.read,
        ),
        Operation(
            "act",
            "Act on one element by ref: click, type, select, press, check or hover. Returns the "
            "page after.",
            ActInput,
            _browser.act,
        ),
        Operation(
            "takeover",
            "Ask them to take over for a login, a code, a CAPTCHA or a payment, then end the turn.",
            TakeoverInput,
            _browser.takeover,
        ),
        Operation(
            "commit",
            "Put a booking or an order to them in the chat, with a picture; pressed only on yes.",
            CommitInput,
            _browser.commit,
        ),
        Operation(
            "settle",
            "Say how a final step ended, with the site's reference, before saying it's done.",
            SettleInput,
            _browser.settle,
        ),
    ],
    [
        Control("take", Nothing, _browser.take),
        Control("input", Tap, _browser.tap),
        Control("hand_back", Nothing, _browser.hand_back),
        Control("stop", Nothing, _browser.stop_task),
        Control("watch", Nothing, _browser.watch),
        Control("unwatch", Nothing, _browser.unwatch),
    ],
    start=_browser.start,
    stop=_browser.stop,
)
