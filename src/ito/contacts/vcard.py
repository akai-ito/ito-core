import re
import secrets
from datetime import datetime

from ito.core.models import Model

# Why: vCard folds lines longer than 75 octets.
longest_line = 75


class Prop(Model):
    group: str | None
    name: str
    params: tuple[tuple[str, str], ...]
    value: str

    def label(self) -> str | None:
        types = [v.lower() for k, v in self.params if k.upper() == "TYPE"]
        kept = [t for t in types if t not in {"internet", "pref", "voice"}]
        return kept[0] if kept else None


class Labelled(Model):
    label: str | None
    value: str


class Facts(Model):
    uid: str
    name: str
    nickname: str | None
    emails: tuple[Labelled, ...]
    phones: tuple[Labelled, ...]
    addresses: tuple[Labelled, ...]
    birthday: str | None
    organisation: str | None
    job_title: str | None
    related: tuple[Labelled, ...]
    note: str | None
    photo: str | None


_unescapes = {"\\n": "\n", "\\N": "\n", "\\,": ",", "\\;": ";", "\\\\": "\\"}


def _unescape(value: str) -> str:
    return re.sub(r"\\[nN,;\\]", lambda m: _unescapes[m.group(0)], value)


def _escape(value: str) -> str:
    return re.sub(r"[\\,;\n]", lambda m: "\\n" if m.group(0) == "\n" else "\\" + m.group(0), value)


def parse(text: str) -> list[Prop]:
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    props: list[Prop] = []
    for line in unfolded.splitlines():
        if ":" not in line:
            continue
        head, value = line.split(":", 1)
        bits = head.split(";")
        group, _, name = bits[0].rpartition(".")
        params: list[tuple[str, str]] = []
        for bit in bits[1:]:
            key, _, given = bit.partition("=")
            values = given.split(",") if given else [key]
            params.extend(((key if given else "TYPE").upper(), v.strip('"')) for v in values)
        props.append(
            Prop(group=group or None, name=name.upper(), params=tuple(params), value=value)
        )
    return props


def render(props: list[Prop]) -> str:
    lines: list[str] = []
    for prop in props:
        head = (f"{prop.group}." if prop.group else "") + prop.name
        head += "".join(f";{k}={v}" for k, v in prop.params)
        line = f"{head}:{prop.value}"
        while len(line.encode()) > longest_line:
            cut = longest_line - 1
            while len(line[:cut].encode()) > longest_line - 1:
                cut -= 1
            lines.append(line[:cut])
            line = " " + line[cut:]
        lines.append(line)
    return "\r\n".join(lines) + "\r\n"


def facts(props: list[Prop], href: str) -> Facts:
    def one(name: str) -> str | None:
        found = next((p.value for p in props if p.name == name), None)
        return None if found is None else _unescape(found)

    labels = {
        p.group: _unescape(p.value).strip("_$!<>")
        for p in props
        if p.name == "X-ABLABEL" and p.group
    }

    def labelled(name: str) -> tuple[Labelled, ...]:
        return tuple(
            Labelled(label=labels.get(p.group or "") or p.label(), value=_unescape(p.value))
            for p in props
            if p.name == name
        )

    org = one("ORG")
    return Facts(
        uid=one("UID") or href,
        name=one("FN") or "(no name)",
        nickname=one("NICKNAME"),
        emails=labelled("EMAIL"),
        phones=labelled("TEL"),
        addresses=tuple(
            Labelled(label=a.label, value=", ".join(p for p in a.value.split(";") if p.strip()))
            for a in labelled("ADR")
        ),
        birthday=one("BDAY"),
        organisation=None if org is None else org.split(";")[0] or None,
        job_title=one("TITLE"),
        related=labelled("X-ABRELATEDNAMES"),
        note=one("NOTE"),
        photo=next(
            (p.value for p in props if p.name == "PHOTO" and p.value.startswith("http")), None
        ),
    )


def _typed(name: str, given: str) -> Prop:
    found = re.match(r"^(\w[\w ]*):\s+(.+)$", given.strip())
    label, value = (found.group(1), found.group(2)) if found else ("", given.strip())
    params = (("TYPE", label.upper()),) if label else ()
    return Prop(group=None, name=name, params=params, value=_escape(value))


def _set(props: list[Prop], name: str, value: str | None) -> list[Prop]:
    kept = [p for p in props if p.name != name]
    if value:
        kept.append(Prop(group=None, name=name, params=(), value=value))
    return kept


class Change(Model):
    name: str | None = None
    add_email: tuple[str, ...] = ()
    remove_email: tuple[str, ...] = ()
    add_phone: tuple[str, ...] = ()
    remove_phone: tuple[str, ...] = ()
    add_address: tuple[str, ...] = ()
    birthday: str | None = None
    organisation: str | None = None
    job_title: str | None = None
    add_related: tuple[str, ...] = ()
    nickname: str | None = None
    caught_up: str | None = None


def apply(props: list[Prop], change: Change, now: datetime) -> list[Prop]:
    changed = list(props)
    if change.name:
        parts = change.name.split()
        family, given = (parts[-1], " ".join(parts[:-1])) if len(parts) > 1 else (parts[0], "")
        changed = _set(changed, "FN", _escape(change.name))
        changed = _set(changed, "N", f"{_escape(family)};{_escape(given)};;;")
    gone = {v.lower() for v in change.remove_email}
    changed = [p for p in changed if not (p.name == "EMAIL" and _unescape(p.value).lower() in gone)]
    digits = {re.sub(r"\D", "", v) for v in change.remove_phone}
    changed = [p for p in changed if not (p.name == "TEL" and re.sub(r"\D", "", p.value) in digits)]
    changed += [_typed("EMAIL", e) for e in change.add_email]
    changed += [_typed("TEL", t) for t in change.add_phone]
    for address in change.add_address:
        typed = _typed("ADR", address)
        changed.append(typed.model_copy(update={"value": f";;{typed.value};;;;"}))
    changed += [_typed("X-ABRELATEDNAMES", r) for r in change.add_related]
    for name, value in (
        ("BDAY", change.birthday),
        ("ORG", None if change.organisation is None else _escape(change.organisation)),
        ("TITLE", None if change.job_title is None else _escape(change.job_title)),
        ("NICKNAME", None if change.nickname is None else _escape(change.nickname)),
    ):
        if value is not None:
            changed = _set(changed, name, value)
    if change.caught_up:
        changed = _set(changed, "NOTE", _escape(change.caught_up))
    return _set(changed, "REV", now.strftime("%Y%m%dT%H%M%SZ"))


def new_card(name: str, change: Change, now: datetime) -> tuple[str, list[Prop]]:
    uid = secrets.token_hex(8).upper()
    start = [
        Prop(group=None, name="BEGIN", params=(), value="VCARD"),
        Prop(group=None, name="VERSION", params=(), value="3.0"),
        Prop(group=None, name="PRODID", params=(), value="-//Ito//Kumo//EN"),
        Prop(group=None, name="UID", params=(), value=uid),
    ]
    body = apply(start, change.model_copy(update={"name": name}), now)
    return uid, [*body, Prop(group=None, name="END", params=(), value="VCARD")]


def without_end(props: list[Prop]) -> list[Prop]:
    return [p for p in props if p.name != "END"]
