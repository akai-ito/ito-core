"""protocol/ is a valid contract: OpenAPI 3.1, JSON Schema 2020-12, and examples that hold.

These replace Redocly's lint: the rules this repository relied on are checked here in Python.
"""

import json
import re
from collections import Counter
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from openapi_spec_validator import validate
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
    resources = [
        (base + name, DRAFT202012.create_resource(body)) for name, body in schemas().items()
    ]
    openapi: Resource[Any] = DRAFT202012.create_resource(spec())
    return Registry().with_resources([*resources, (base + "openapi.yaml", openapi)])


def operations() -> Iterator[tuple[str, str, Json]]:
    for path, item in cast("dict[str, Json]", spec()["paths"]).items():
        for method in methods:
            if method in item:
                yield path, method, cast("Json", item[method])


def pointer(*parts: str) -> str:
    return "/".join(part.replace("~", "~0").replace("/", "~1") for part in parts)


def validator_at(*parts: str) -> Draft202012Validator:
    reference = {"$ref": f"{base}openapi.yaml#/{pointer(*parts)}"}
    return Draft202012Validator(reference, registry=registry(), format_checker=FormatChecker())


def test_openapi_is_valid() -> None:
    # A file URI, so the schemas openapi.yaml points at are read from protocol/, not fetched.
    validate(spec(), base_uri=(protocol / "openapi.yaml").as_uri())


@pytest.mark.parametrize("name", sorted(schemas()))
def test_schema_is_valid_json_schema(name: str) -> None:
    Draft202012Validator.check_schema(schemas()[name])


def test_operation_ids_are_present_and_unique() -> None:
    ids = Counter(operation.get("operationId") for _, _, operation in operations())
    assert None not in ids
    assert [name for name, count in ids.items() if count > 1] == []


def test_every_operation_has_a_summary_and_a_success() -> None:
    for path, method, operation in operations():
        assert operation.get("summary"), f"{method} {path} has no summary"
        responses = cast("dict[str, Any]", operation["responses"])
        # A websocket's success is 101 Switching Protocols.
        succeeds = any(str(code).startswith("2") or str(code) == "101" for code in responses)
        assert succeeds, f"{method} {path} never succeeds"


def test_path_parameters_are_declared() -> None:
    for path, method, operation in operations():
        item = cast("Json", spec()["paths"][path])
        declared = {
            parameter["name"]
            for parameter in [*item.get("parameters", []), *operation.get("parameters", [])]
            if "$ref" not in parameter and parameter.get("in") == "path"
        }
        referenced = {
            spec()["components"]["parameters"][parameter["$ref"].rsplit("/", 1)[1]]["name"]
            for parameter in [*item.get("parameters", []), *operation.get("parameters", [])]
            if "$ref" in parameter
        }
        assert set(re.findall(r"{(\w+)}", path)) <= declared | referenced, f"{method} {path}"


def bodies(operation: Json) -> Iterator[tuple[tuple[str, ...], Json]]:
    """Where an operation carries a body: its request, and each response."""
    if "content" in operation.get("requestBody", {}):
        yield ("requestBody",), operation["requestBody"]["content"]
    for code, response in cast("dict[str, Json]", operation["responses"]).items():
        if "content" in response:
            yield ("responses", str(code)), response["content"]


def examples(body: Json) -> Iterator[tuple[str, object]]:
    if "example" in body:
        yield "", body["example"]
    for name, example in cast("dict[str, Json]", body.get("examples", {})).items():
        if "value" in example:
            yield f" {name}", example["value"]


def media_examples() -> Iterator[tuple[str, tuple[str, ...], object]]:
    for path, method, operation in operations():
        for where, content in bodies(operation):
            for media, body in cast("dict[str, Json]", content).items():
                at = ("paths", path, method, *where, "content", media, "schema")
                for name, example in examples(body) if "schema" in body else ():
                    yield f"{method} {path} {' '.join(where)} {media}{name}", at, example


@pytest.mark.parametrize(("where", "at", "example"), list(media_examples()), ids=lambda x: x)
def test_media_examples_match_their_schemas(
    where: str, at: tuple[str, ...], example: object
) -> None:
    try:
        validator_at(*at).validate(example)
    except ValidationError as error:
        pytest.fail(f"{where}: {error.message}")
