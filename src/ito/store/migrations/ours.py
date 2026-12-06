from sqlalchemy.schema import SchemaItem


def ours(item: SchemaItem, name: str | None, kind: str, *_: object) -> bool:
    del item
    # Why: full-text search tables are SQLite virtual tables written by hand in their migration;
    # autogenerate can't describe them, so it leaves them alone.
    return not (kind == "table" and name is not None and name.startswith("message_search"))
