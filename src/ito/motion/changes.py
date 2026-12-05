from collections.abc import Callable, Mapping, Sequence
from typing import cast

from pydantic import JsonValue

type Fields = dict[str, JsonValue]

# Why: these fields hold lists of items with ids, which change item by item, never whole.
list_fields = frozenset(
    [
        "days",
        "stops",
        "places",
        "travel",
        "stays",
        "todo",
        "weeks",
        "sessions",
        "results",
        "options",
        "prep",
        "timeline",
        "rounds",
        "facts",
        "parts",
        "steps",
        "log",
        "notes",
        "reasons",
        "sections",
        "items",
    ]
)
card_fields = frozenset({"title", "summary", "pinned", "salience"})


class ChangeError(ValueError): ...


def _is_item(value: JsonValue) -> bool:
    return isinstance(value, dict) and isinstance(value.get("id"), str)


def _is_list(field: str, value: JsonValue) -> bool:
    return field in list_fields and isinstance(value, list) and all(_is_item(v) for v in value)


def _items(value: JsonValue) -> list[Fields]:
    return [cast("Fields", v) for v in cast("list[JsonValue]", value)]


def lists_of(content: Fields) -> dict[str, list[Fields]]:
    found: dict[str, list[Fields]] = {}

    def walk(owner: str, fields: Fields) -> None:
        for field, value in fields.items():
            if _is_list(field, value):
                items = _items(value)
                found[owner or field] = items
                for item in items:
                    walk(str(item["id"]), item)

    for field, value in content.items():
        if _is_list(field, value):
            items = _items(value)
            found[field] = items
            for item in items:
                walk(str(item["id"]), item)
    return found


def _rebuild(content: Fields, lists: Callable[[str, list[Fields]], list[Fields]]) -> Fields:
    def rebuilt(owner: str | None, given: Fields) -> Fields:
        out: Fields = {}
        for field, value in given.items():
            if _is_list(field, value):
                name = field if owner is None else owner
                kept = lists(name, [rebuilt(str(i["id"]), i) for i in _items(value)])
                out[field] = cast("JsonValue", kept)
            else:
                out[field] = value
        return out

    return rebuilt(None, content)


def _without_nulls(fields: Fields) -> Fields:
    return {k: v for k, v in fields.items() if v is not None}


def apply(
    thing: str, card: Fields, content: Fields, changes: Sequence[Mapping[str, JsonValue]]
) -> tuple[Fields, Fields]:
    for change in changes:
        if "set" in change:
            target = str(change["set"])
            fields = cast("Fields", change.get("fields") or {})
            if target == thing:
                card, content = _set_thing(card, content, fields)
            else:
                content = _set_item(content, target, fields)
        elif "add" in change:
            item = cast("Fields", change["add"])
            content = _add(thing, content, item, str(change.get("to", "")), change.get("after"))
        elif "move" in change:
            to, after = change.get("to"), change.get("after")
            content = _move(content, str(change["move"]), to, after)
        elif "remove" in change:
            content = _remove(content, str(change["remove"]))
        else:
            message = "Each change is set, add, move or remove."
            raise ChangeError(message)
    return card, content


def _set_thing(card: Fields, content: Fields, fields: Fields) -> tuple[Fields, Fields]:
    lists = lists_of(content)
    if listed := next((f for f in fields if f in lists), None):
        message = f"{listed} is a list: change it with add, move and remove."
        raise ChangeError(message)
    new_card = card | {k: v for k, v in fields.items() if k in card_fields}
    new_content = content | {k: v for k, v in fields.items() if k not in card_fields}
    return new_card, _without_nulls(new_content)


def _set_item(content: Fields, id_: str, fields: Fields) -> Fields:
    if "id" in fields:
        message = f"An item's id can't change: remove {id_} and add it again with the new id."
        raise ChangeError(message)
    if not any(i["id"] == id_ for items in lists_of(content).values() for i in items):
        message = f"There's no item {id_}."
        raise ChangeError(message)
    if listed := next((f for f in fields if f in list_fields), None):
        message = f"{listed} in {id_} is a list: change it with add, move and remove."
        raise ChangeError(message)
    return _rebuild(
        content,
        lambda _, items: [_without_nulls(i | fields) if i["id"] == id_ else i for i in items],
    )


def _list_of(lists: dict[str, list[Fields]], id_: str) -> str | None:
    return next((name for name, items in lists.items() if any(i["id"] == id_ for i in items)), None)


def _insert(items: list[Fields], item: Fields, after: JsonValue) -> list[Fields]:
    if after is None:
        return [item, *items]
    index = next(i for i, candidate in enumerate(items) if candidate["id"] == after)
    return [*items[: index + 1], item, *items[index + 1 :]]


def _add(thing: str, content: Fields, item: Fields, to: str, after: JsonValue) -> Fields:
    lists = lists_of(content)
    new_id = item.get("id")
    if not isinstance(new_id, str):
        message = "A new item needs an id."
        raise ChangeError(message)
    if new_id == thing or new_id in lists or _list_of(lists, new_id) is not None:
        message = f"{new_id} is already used in this thing: give the new item an id of its own."
        raise ChangeError(message)
    if to not in lists:
        message = f"There's no list {to}."
        raise ChangeError(message)
    if after is not None and all(i["id"] != after for i in lists[to]):
        message = f"There's no item {after} in {to}."
        raise ChangeError(message)
    return _rebuild(
        content, lambda name, items: _insert(items, item, after) if name == to else items
    )


def _remove(content: Fields, id_: str) -> Fields:
    if _list_of(lists_of(content), id_) is None:
        message = f"There's no item {id_}."
        raise ChangeError(message)
    return _rebuild(content, lambda _, items: [i for i in items if i["id"] != id_])


def _move(content: Fields, id_: str, to: JsonValue, after: JsonValue) -> Fields:
    lists = lists_of(content)
    source = _list_of(lists, id_)
    if source is None:
        message = f"There's no item {id_}."
        raise ChangeError(message)
    target = str(to) if to is not None else source
    if target not in lists:
        message = f"There's no list {target}."
        raise ChangeError(message)
    item = next(i for i in lists[source] if i["id"] == id_)
    removed = _rebuild(content, lambda _, items: [i for i in items if i["id"] != id_])
    return _rebuild(
        removed, lambda name, items: _insert(items, item, after) if name == target else items
    )
