"""The 500 a failure nothing answered gets: chosen as the framework's error handling chooses it."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse

from xtr_http_kernel._server_error import server_error

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

pytestmark = pytest.mark.anyio


def _scope(app: Starlette | None, *headers: tuple[bytes, bytes]) -> dict[str, object]:
    scope: dict[str, object] = {
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/books",
        "raw_path": b"/books",
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"bookshop.test"), *headers],
        "server": ("bookshop.test", 80),
    }
    # The framework parks itself on the scope before its middleware runs.
    if app is not None:
        scope["app"] = app
    return scope


def _raised() -> RuntimeError:
    """A failure as one reaches the lifecycle: raised, so it carries its traceback."""
    with pytest.raises(RuntimeError, match="boom") as raised:
        raise RuntimeError("boom")
    return raised.value


async def test_without_a_handler_the_answer_is_plain_internal_server_error() -> None:
    response = await server_error(_scope(Starlette()), _raised())

    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert (response.status_code, response.body) == (500, b"Internal Server Error")


async def test_a_scope_without_an_application_gets_the_plain_answer() -> None:
    response = await server_error(_scope(None), _raised())

    assert (response.status_code, response.body) == (500, b"Internal Server Error")


async def test_a_handler_for_another_key_is_not_asked() -> None:
    async def not_found(_request: Request, _error: Exception) -> Response:
        return PlainTextResponse("missing", status_code=404)

    application = Starlette(exception_handlers={404: not_found})

    response = await server_error(_scope(application), _raised())

    assert (response.status_code, response.body) == (500, b"Internal Server Error")


async def test_a_debug_application_answers_an_html_client_with_the_traceback_page() -> None:
    scope = _scope(Starlette(debug=True), (b"accept", b"text/html"))

    response = await server_error(scope, _raised())

    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert b"<h1>500 Server Error</h1>" in response.body
    assert b"RuntimeError: boom" in response.body


async def test_a_debug_application_answers_any_other_client_with_a_plain_traceback() -> None:
    response = await server_error(_scope(Starlette(debug=True)), _raised())

    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert bytes(response.body).startswith(b"Traceback (most recent call last):")
    assert bytes(response.body).endswith(b"RuntimeError: boom\n")


async def test_a_debug_application_answers_with_the_traceback_page_over_its_handler() -> None:
    asked: list[Exception] = []

    async def answer(_request: Request, error: Exception) -> Response:
        asked.append(error)
        return PlainTextResponse("handled", status_code=503)

    application = Starlette(debug=True, exception_handlers={Exception: answer})

    response = await server_error(_scope(application), _raised())

    assert response.status_code == 500
    assert asked == []


@pytest.mark.parametrize(
    ("first", "last"), [(500, Exception), (Exception, 500)], ids=["exception-last", "500-last"]
)
async def test_the_last_registered_500_or_exception_handler_answers(
    first: object, last: object
) -> None:
    async def registered_first(_request: Request, _error: Exception) -> Response:
        return PlainTextResponse("first", status_code=502)

    async def registered_last(_request: Request, _error: Exception) -> Response:
        return PlainTextResponse("last", status_code=503)

    application = Starlette(exception_handlers={first: registered_first, last: registered_last})

    response = await server_error(_scope(application), _raised())

    assert (response.status_code, response.body) == (503, b"last")


async def test_a_coroutine_handler_is_awaited_on_the_event_loop() -> None:
    threads: list[int] = []

    async def answer(_request: Request, _error: Exception) -> Response:
        threads.append(threading.get_ident())
        return PlainTextResponse("on the loop", status_code=503)

    application = Starlette(exception_handlers={Exception: answer})

    response = await server_error(_scope(application), _raised())

    assert (response.status_code, response.body) == (503, b"on the loop")
    assert threads == [threading.get_ident()]


async def test_a_plain_handler_answers_from_a_worker_thread() -> None:
    threads: list[int] = []

    def answer(_request: Request, _error: Exception) -> Response:
        threads.append(threading.get_ident())
        return PlainTextResponse("from a worker", status_code=503)

    application = Starlette(exception_handlers={Exception: answer})

    response = await server_error(_scope(application), _raised())

    assert (response.status_code, response.body) == (503, b"from a worker")
    assert threads != [threading.get_ident()]


async def test_the_handler_is_given_the_failure() -> None:
    asked: list[Exception] = []

    async def answer(_request: Request, error: Exception) -> Response:
        asked.append(error)
        return PlainTextResponse("handled", status_code=503)

    failure = _raised()

    _ = await server_error(_scope(Starlette(exception_handlers={Exception: answer})), failure)

    assert asked == [failure]
