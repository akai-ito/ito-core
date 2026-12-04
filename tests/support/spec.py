"""protocol/ as data: the spec, its schemas, and a registry that resolves $refs locally."""

import json
import re
from functools import cache
from pathlib import Path
from typing import Any, cast

import yaml
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

protocol = Path(__file__).parents[2] / "protocol"
base = "https://akai-ito.github.io/ito-core/protocol/v0/"
methods = ("get", "put", "post", "delete", "patch")

type Json = dict[str, Any]


class Yaml12Loader(yaml.SafeLoader):
    """Reads YAML as 1.2 does: only true and false are booleans.

    PyYAML follows YAML 1.1, where on, off, yes and no are booleans too, so the states `on` and
    `off` in the spec would turn into True and False.
    """


Yaml12Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:bool"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
Yaml12Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf")
)


@cache
def spec() -> Json:
    return cast("Json", yaml.load((protocol / "openapi.yaml").read_text(), Yaml12Loader))


@cache
def schemas() -> dict[str, Json]:
    return {
        path.name: json.loads(path.read_text()) for path in sorted(protocol.glob("*.schema.json"))
    }


@cache
def registry() -> Registry[Any]:
    resources: list[tuple[str, Resource[Any]]] = [
        (base + name, DRAFT202012.create_resource(body)) for name, body in schemas().items()
    ]
    resources.append((base + "openapi.yaml", DRAFT202012.create_resource(spec())))
    return Registry[Any]().with_resources(resources)


def pointer(*parts: str) -> str:
    """Point at a place in openapi.yaml, escaping ~ and / in its parts."""
    return "/".join(part.replace("~", "~0").replace("/", "~1") for part in parts)
