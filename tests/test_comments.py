"""The comment rule for src/: a comment gives a reason or isn't there.

Every # comment starts with "Why:" (lines right below it continue it). Docstrings appear only
where they become documentation read elsewhere: protocol models and enums (the spec's
descriptions), routes (its operations), CLI commands (--help) and Kumo's tools (what the model
reads to choose them).
"""

import ast
import io
import tokenize
from pathlib import Path

import pytest

source = Path(__file__).parents[1] / "src" / "ito"
documented_bases = {"Model", "BaseModel", "StrEnum"}
documented_decorators = {"get", "put", "post", "delete", "patch", "command", "callback", "tool"}


def files() -> list[Path]:
    return sorted(
        path for path in source.rglob("*.py") if "migrations/versions" not in path.as_posix()
    )


def comments(text: str) -> list[int]:
    """Lines whose comment doesn't give a reason."""
    wrong: list[int] = []
    previous: tuple[int, bool] | None = None
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type != tokenize.COMMENT:
            continue
        line = token.start[0]
        alone = token.line.strip().startswith("#")
        continues = previous is not None and previous == (line - 1, True) and alone
        if not (token.string.startswith("# Why: ") or continues):
            wrong.append(line)
            previous = None
            continue
        previous = (line, alone)
    return wrong


def _base(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _decorator(node: ast.expr) -> str:
    target = node.func if isinstance(node, ast.Call) else node
    return target.attr if isinstance(target, ast.Attribute) else ""


def docstrings(text: str) -> list[int]:
    """Lines of docstrings that don't document anything read elsewhere."""
    tree = ast.parse(text)
    wrong = [1] if ast.get_docstring(tree) else []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if not ast.get_docstring(node):
            continue
        if isinstance(node, ast.ClassDef):
            documented = bool(documented_bases & {_base(base) for base in node.bases})
        else:
            documented = bool(documented_decorators & {_decorator(d) for d in node.decorator_list})
        if not documented:
            wrong.append(node.lineno)
    return wrong


@pytest.mark.parametrize("path", files(), ids=lambda path: path.relative_to(source).as_posix())
def test_comments_give_reasons(path: Path) -> None:
    text = path.read_text()
    assert comments(text) == [], "a comment must start with 'Why:'"
    assert docstrings(text) == [], "docstrings only on protocol models, routes and CLI commands"


def test_the_rule_tells_reasons_from_restating() -> None:
    assert comments("x = 1  # set x\n") == [1]
    assert comments("# Why: a reason\n# that goes on\nx = 1\n") == []
    assert comments("x = 1  # Why: a reason\n# not a continuation\n") == [2]
    assert docstrings('"""A module."""\n') == [1]
    assert docstrings('class A(Model):\n    """In the spec."""\n') == []
    assert docstrings('def helper():\n    """Restates."""\n') == [1]
