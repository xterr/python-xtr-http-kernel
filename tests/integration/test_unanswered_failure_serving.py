"""A served application failing with nothing answering: the 500 leaves through the lifecycle.

Every application here is served through ``setup(app, kernel)``, so the 500 is
the lifecycle's — chosen the way the framework's own outermost error handling
chooses it — and that outer handling still sees the failure afterwards.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI, Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from xtr_dependency_injection import Kernel, current_unit_of_work

import tests.fixtures.lifecycle_app.listeners as listening
from tests.support.serving import serving
from xtr_http_kernel import setup
from xtr_http_kernel.bundle import HttpKernelBundle

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

pytestmark = pytest.mark.anyio

HEX_32 = re.compile(r"^[0-9a-f]{32}$")


def _served(app: FastAPI) -> FastAPI:
    @app.get("/boom")
    async def boom() -> dict[str, str]:
        raise RuntimeError("boom")

    @app.get("/stream")
    async def stream() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            yield b"partial"
            raise RuntimeError("mid-stream")

        return StreamingResponse(chunks(), media_type="text/plain")

    setup(
        app,
        Kernel(
            "tests.fixtures.lifecycle_app",
            env="test",
            bundles={HttpKernelBundle: {"all": True}},
            resources=("tests.fixtures.lifecycle_app",),
        ),
    )
    return app


async def test_an_unanswered_failure_is_answered_500_with_the_request_id() -> None:
    async with serving(_served(FastAPI())) as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert HEX_32.match(response.headers["x-request-id"])
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.text == "Internal Server Error"


async def test_an_unanswered_failure_still_reaches_a_client_that_raises() -> None:
    async with serving(_served(FastAPI()), raise_app_exceptions=True) as client:
        with pytest.raises(RuntimeError, match="boom"):
            _ = await client.get("/boom")


async def test_a_debug_application_answers_an_html_client_with_the_traceback_page() -> None:
    async with serving(_served(FastAPI(debug=True))) as client:
        response = await client.get("/boom", headers={"Accept": "text/html"})

    assert response.status_code == 500
    assert HEX_32.match(response.headers["x-request-id"])
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert "<h1>500 Server Error</h1>" in response.text
    assert "RuntimeError: boom" in response.text


async def test_the_applications_last_registered_500_handler_answers() -> None:
    app = FastAPI()

    @app.exception_handler(500)
    async def registered_first(_request: Request, _error: Exception) -> PlainTextResponse:
        return PlainTextResponse("first", status_code=502)

    @app.exception_handler(Exception)
    async def registered_last(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse({"detail": "unavailable"}, status_code=503)

    async with serving(_served(app)) as client:
        response = await client.get("/boom")

    assert response.status_code == 503
    assert response.json() == {"detail": "unavailable"}
    assert HEX_32.match(response.headers["x-request-id"])


async def test_the_applications_handler_runs_again_outside_the_unit_of_work() -> None:
    app = FastAPI()
    inside_a_unit: list[bool] = []

    @app.exception_handler(Exception)
    async def answer(_request: Request, _error: Exception) -> PlainTextResponse:
        inside_a_unit.append(current_unit_of_work() is not None)
        return PlainTextResponse("handled", status_code=503)

    async with serving(_served(app)) as client:
        response = await client.get("/boom")

    # The lifecycle's call answered; the framework's outer one, after the
    # unit of work closed, found the response already sent.
    assert response.text == "handled"
    assert len(inside_a_unit) == 2
    assert inside_a_unit == [True, False]


async def test_a_failure_after_the_response_started_is_not_answered_again() -> None:
    async with serving(_served(FastAPI())) as client:
        response = await client.get("/stream")

    assert response.status_code == 200
    assert response.text == "partial"


async def test_a_failing_request_listener_is_answered_500_with_the_request_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(listening, "FAILURE", RuntimeError("listener"))

    async with serving(_served(FastAPI())) as client:
        response = await client.get("/books")

    assert response.status_code == 500
    assert HEX_32.match(response.headers["x-request-id"])
    assert response.text == "Internal Server Error"


async def test_a_failing_answer_a_request_listener_set_is_answered_500_with_the_request_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A file nobody wrote: the answer raises before its head leaves.
    monkeypatch.setattr(listening, "ANSWER", FileResponse(tmp_path / "missing.js"))

    async with serving(_served(FastAPI())) as client:
        response = await client.get("/build/missing.js")

    assert response.status_code == 500
    assert HEX_32.match(response.headers["x-request-id"])
    assert response.text == "Internal Server Error"
