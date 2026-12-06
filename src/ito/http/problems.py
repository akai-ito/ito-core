from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from ito.core.problems import ItoError, Problem, ProblemCode

media = "application/problem+json"
_reasons = {
    400: "The body isn't readable JSON.",
    401: "No token, or one the server didn't accept.",
    404: "Nothing by that name.",
    409: "That can't happen now: the detail says why.",
    413: "That's larger than Ito keeps.",
    422: "The request didn't match what this operation takes.",
    429: "Too many wrong tries: wait a minute.",
    502: "Something Ito relies on didn't answer.",
    503: "The server can't do this right now.",
}


def problems(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {
        status: {"model": Problem, "description": _reasons[status], "content": {media: {}}}
        for status in statuses
    }


def _answer(problem: Problem, headers: Mapping[str, str] | None = None) -> JSONResponse:
    body = problem.model_dump(exclude_none=True)
    return JSONResponse(body, problem.status, headers=headers, media_type=media)


async def _ito(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, ItoError):
        raise error
    return _answer(error.problem())


async def _invalid(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, RequestValidationError):
        raise error
    where = "; ".join(
        f"{'.'.join(str(part) for part in issue['loc'][1:]) or 'the body'}: {issue['msg']}"
        for issue in error.errors()
    )
    return _answer(
        Problem(
            title="The request isn't valid.", status=422, detail=where, code=ProblemCode.INVALID
        )
    )


async def _http(_: Request, error: Exception) -> JSONResponse:
    if not isinstance(error, HTTPException):
        raise error
    codes = {404: ProblemCode.NOT_FOUND, 405: ProblemCode.METHOD_NOT_ALLOWED}
    code = codes.get(error.status_code, ProblemCode.BAD_REQUEST)
    # Why: a 405 must say which methods are allowed (RFC 9110).
    problem = Problem(title=str(error.detail), status=error.status_code, code=code)
    return _answer(problem, error.headers)


def _problems_as_problem_json(document: dict[str, Any]) -> None:
    for item in document.get("paths", {}).values():
        for operation in item.values():
            for response in operation.get("responses", {}).values():
                content: dict[str, Any] = response.get("content", {})
                if media not in content:
                    continue
                for other in [name for name in content if name != media]:
                    if content[other].get("schema", {}).get("$ref", "").endswith("/Problem"):
                        content[media] = content.pop(other)


def install(app: FastAPI) -> None:
    app.add_exception_handler(ItoError, _ito)
    app.add_exception_handler(RequestValidationError, _invalid)
    app.add_exception_handler(HTTPException, _http)
    generate = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            _problems_as_problem_json(generate())
        return app.openapi_schema or {}

    app.openapi = openapi
