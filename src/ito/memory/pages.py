import posixpath
import re
from enum import StrEnum
from typing import cast
from urllib.parse import unquote

import yaml

from ito.core.models import Model


class Shelf(StrEnum):
    """Where a page sits: one of the three pages in Kumo's mind, or a shelf of pages."""

    PORTRAIT = "portrait"
    NOW = "now"
    HELPING_YOU = "helping-you"
    PEOPLE = "people"
    GROUPS = "groups"
    GOALS = "goals"
    PROJECTS = "projects"
    PLACES = "places"
    TOPICS = "topics"
    CHAPTERS = "chapters"
    JOURNAL = "journal"


in_mind = (Shelf.PORTRAIT, Shelf.NOW, Shelf.HELPING_YOU)
shelves = tuple(s for s in Shelf if s not in in_mind)
in_mind_titles = {
    Shelf.PORTRAIT: "Portrait",
    Shelf.NOW: "Now",
    Shelf.HELPING_YOU: "How to help you",
}
# Why: past this, a page in mind gets a gentle note to move detail out; never a limit.
in_mind_words = 450

_name = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_day = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_front = re.compile(r"^---\n(?P<yaml>[\s\S]*?)\n---\n?")
_words = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*|\d+(?:[.,:]\d+)*")

# Why: the photos a page shows live in the media folder beside the shelves, so they go wherever
# the pages go, into their history and the backup; a page points at one from where it is.
media_folder = "media"
media_name = re.compile(r"^[\w-][\w.-]*\.(?:jpe?g|png|gif|webp)$", re.IGNORECASE | re.ASCII)
media_types = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
_image = re.compile(r'!\[[^\]\n]*\]\((?P<target><[^>\n]*>|[^\s()<>]+)(?:\s+"[^"\n]*")?\)')
_scheme = re.compile(r"^[a-z][a-z\d+.-]*:", re.IGNORECASE)
_drive = re.compile(r"^[a-z]:[\\/]", re.IGNORECASE)


class AddressError(ValueError): ...


class Location(Model):
    address: str
    path: str
    shelf: Shelf


class Page(Model):
    title: str
    gist: str | None = None
    circle: str | None = None
    contact: str | None = None
    began: str | None = None
    ended: str | None = None
    noticed: str | None = None
    aliases: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    markdown: str = ""


def words_in(markdown: str) -> int:
    return len(_words.findall(markdown))


def locate(address: str) -> Location:
    scheme, _, rest = address.partition(":")
    if scheme != "memory":
        message = f"{address} isn't a memory address, such as memory:people/alex."
        raise AddressError(message)
    first, _, name = rest.partition("/")
    if not name:
        if first in {s.value for s in in_mind}:
            return Location(address=address, path=f"{first}.md", shelf=Shelf(first))
        message = (
            f"memory:{first} isn't a page: use memory:portrait, memory:now, memory:helping-you "
            "or a shelf page."
        )
        raise AddressError(message)
    if "/" in name or first not in {s.value for s in shelves}:
        listed = ", ".join(f"memory:{s}/…" for s in shelves)
        message = f"{address} isn't on a shelf: use {listed}."
        raise AddressError(message)
    valid = _day.match(name) if first == Shelf.JOURNAL else _name.match(name)
    if not valid:
        extra = ", or a date" if first == Shelf.JOURNAL else ""
        message = f"{name} can't name a page: use lowercase words joined by dashes{extra}."
        raise AddressError(message)
    return Location(address=address, path=f"{first}/{name}.md", shelf=Shelf(first))


def address_of(path: str) -> str:
    return "memory:" + path.removesuffix(".md")


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        items = cast("list[object]", value)
        return tuple(str(item) for item in items if str(item).strip())
    return ()


def parse(text: str, fallback_title: str) -> Page:
    found = _front.match(text)
    fields: dict[str, object] = {}
    body = text
    if found is not None:
        # Why: BaseLoader keeps every value as text, so a title like "No" stays a word.
        loaded: object = yaml.load(found.group("yaml"), Loader=yaml.BaseLoader)
        if isinstance(loaded, dict):
            fields = {str(k): v for k, v in cast("dict[object, object]", loaded).items()}
        body = text[found.end() :]

    def text_of(key: str) -> str | None:
        value = fields.get(key)
        return value.strip() or None if isinstance(value, str) else None

    return Page(
        title=text_of("title") or fallback_title,
        gist=text_of("gist"),
        circle=text_of("circle"),
        contact=text_of("contact"),
        began=text_of("began"),
        ended=text_of("ended"),
        noticed=text_of("noticed"),
        aliases=_strings(fields.get("aliases")),
        links=_strings(fields.get("links")),
        markdown=body.lstrip("\n"),
    )


def render(page: Page) -> str:
    fields: dict[str, object] = {"title": page.title}
    for key in ("gist", "circle", "contact", "began", "ended", "noticed"):
        value = getattr(page, key)
        if value:
            fields[key] = value
    if page.aliases:
        fields["aliases"] = list(page.aliases)
    if page.links:
        fields["links"] = list(page.links)
    front = yaml.safe_dump(fields, allow_unicode=True, sort_keys=False, width=1_000).strip()
    body = page.markdown.strip("\n")
    return f"---\n{front}\n---\n\n{body}\n"


def image_sources(markdown: str) -> list[str]:
    found = (m.group("target") for m in _image.finditer(markdown))
    return [t[1:-1] if t.startswith("<") else t for t in found]


def media_name_of(page_path: str, source: str) -> str | None:
    if source.startswith("/") or (_scheme.match(source) and not _drive.match(source)):
        return None
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(page_path), unquote(source)))
    folder, _, name = resolved.partition("/")
    if folder != media_folder or "/" in name or not media_name.match(name):
        return None
    return name


def media_type_of(name: str) -> str:
    return media_types.get(posixpath.splitext(name)[1].lower(), "image/jpeg")


def number_lines(markdown: str) -> str:
    lines = markdown.rstrip("\n").split("\n")
    width = len(str(len(lines)))
    return "\n".join(f"{i + 1:>{width}}  {line}".rstrip() for i, line in enumerate(lines))


def replace_passage(markdown: str, old: str, new: str) -> str:
    if not old:
        message = "Give the passage to replace, copied exactly from the page."
        raise ValueError(message)
    count = markdown.count(old)
    if count == 0:
        message = "That passage isn't on the page. Read the page again and copy it exactly."
        raise ValueError(message)
    if count > 1:
        message = (
            f"That passage is on the page {count} times. Include more of what's around it, so "
            "it's there once."
        )
        raise ValueError(message)
    return markdown.replace(old, new, 1)


def replace_lines(markdown: str, start: int, end: int, new: str) -> str:
    lines = markdown.rstrip("\n").split("\n")
    if start < 1 or end < start or end > len(lines):
        message = f"Lines {start}–{end} aren't on the page: it has lines 1–{len(lines)}."
        raise ValueError(message)
    replacement = new.rstrip("\n").split("\n") if new else []
    return "\n".join([*lines[: start - 1], *replacement, *lines[end:]]) + "\n"
