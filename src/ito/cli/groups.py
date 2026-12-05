import asyncio
import json
import os
from typing import cast

import typer
from mcp.client.client import Client
from mcp.types import ImageContent, TextContent, Tool

from ito.core.models import Model

groups = {
    "mail": "Their mail: search, read, file, draft, send (with auto-send), raw .eml.",
    "contacts": "Their iCloud Contacts: search, read, add, update, propose merges and deletes.",
    "browser": "Kumo's own browser: open, read, act, take screenshots, ask before committing.",
}


class Call(Model):
    tool: str
    arguments: dict[str, object]


def _schema(tool: Tool) -> dict[str, dict[str, object]]:
    properties = tool.input_schema.get("properties", {})
    return cast("dict[str, dict[str, object]]", properties)


def _kind(spec: dict[str, object]) -> str:
    if "type" in spec:
        return str(spec["type"])
    options = cast("list[dict[str, object]]", spec.get("anyOf", []))
    kinds = [str(o.get("type")) for o in options if o.get("type") != "null"]
    return kinds[0] if kinds else "string"


def parse(tool: Tool, args: list[str]) -> dict[str, object]:
    schema = _schema(tool)
    given: dict[str, object] = {}
    index = 0
    while index < len(args):
        flag = args[index]
        if not flag.startswith("--"):
            message = f"{flag} isn't a flag: flags are --name value."
            raise typer.BadParameter(message)
        name = flag[2:].replace("-", "_")
        negated = name.startswith("no_") and name[3:] in schema
        key = name[3:] if negated else name
        if key not in schema:
            known = ", ".join("--" + k.replace("_", "-") for k in schema)
            message = f"{flag} isn't a flag of this command: {known}."
            raise typer.BadParameter(message)
        kind = _kind(schema[key])
        if kind == "boolean":
            given[key] = not negated
            index += 1
            continue
        if index + 1 >= len(args):
            message = f"{flag} needs a value."
            raise typer.BadParameter(message)
        value: object = args[index + 1]
        if kind == "integer":
            value = int(str(value))
        elif kind == "object":
            value = json.loads(str(value))
        if kind == "array":
            listed = cast("list[object]", given.setdefault(key, []))
            listed.append(value)
        else:
            given[key] = value
        index += 2
    return given


async def _run(group: str, operation: str | None, args: list[str]) -> int:
    address = os.environ.get("ITO_CLI")
    if not address:
        typer.echo(f"ito {group} works in Kumo's own shell, where ITO_CLI says where Ito is.")
        return 2
    async with Client(address) as client:
        listed = await client.list_tools()
        tools = {
            t.name.removeprefix(f"{group}_"): t
            for t in listed.tools
            if t.name.startswith(f"{group}_")
        }
        if not tools:
            return await _capability(client, group, operation, args)
        if operation is None or operation in {"--help", "commands", "help"}:
            for name, tool in tools.items():
                flags = " ".join("--" + k.replace("_", "-") for k in _schema(tool))
                typer.echo(f"ito {group} {name} {flags}\n    {(tool.description or '').strip()}\n")
            return 0
        if operation not in tools:
            typer.echo(f"There's no ito {group} {operation}: {', '.join(tools)}.")
            return 2
        tool = tools[operation]
        if "--help" in args:
            typer.echo((tool.description or "").strip())
            typer.echo(json.dumps(_schema(tool), indent=1))
            return 0
        result = await client.call_tool(tool.name, parse(tool, args))
        for part in result.content:
            if isinstance(part, TextContent):
                typer.echo(part.text)
        return 1 if result.is_error else 0


async def _capability(client: Client, group: str, operation: str | None, args: list[str]) -> int:
    found = await client.call_tool("capability_operations", {"capability": group})
    text = next((p.text for p in found.content if isinstance(p, TextContent)), "")
    if found.is_error:
        typer.echo(text)
        return 1
    manifest = cast("dict[str, object]", json.loads(text))
    operations = {
        str(o["name"]): o for o in cast("list[dict[str, object]]", manifest.get("operations", []))
    }
    if operation is None or operation in {"--help", "commands", "help"}:
        for name, spec in operations.items():
            schema = cast("dict[str, object]", spec["input"])
            flags = " ".join(
                "--" + k.replace("_", "-")
                for k in cast("dict[str, object]", schema.get("properties", {}))
            )
            typer.echo(f"ito {group} {name} {flags}\n    {spec['description']}\n")
        return 0
    if operation not in operations:
        typer.echo(f"There's no ito {group} {operation}: {', '.join(operations)}.")
        return 2
    schema = cast("dict[str, object]", operations[operation]["input"])
    pretend = Tool(name=operation, input_schema=schema)
    result = await client.call_tool(
        "capability_call",
        {"capability": group, "operation": operation, "params": parse(pretend, args)},
    )
    for part in result.content:
        if isinstance(part, TextContent):
            typer.echo(part.text)
        elif isinstance(part, ImageContent):
            typer.echo("(a screenshot came back with this)")
    return 1 if result.is_error else 0


def run(group: str, operation: str | None, args: list[str]) -> None:
    raise typer.Exit(asyncio.run(_run(group, operation, args)))
