"""Unit tests for :class:`xtr_http_kernel.routing.RouteLocale`, outside a container."""

from __future__ import annotations

from typing import cast

import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request

from xtr_http_kernel.routing import RouteLocale

pytestmark = pytest.mark.anyio


def _application() -> FastAPI:
    app = FastAPI()

    @app.get("/{_locale}/state", dependencies=[RouteLocale()])  # noqa: FAST003 — RouteLocale reads it
    async def read_state(request: Request) -> dict[str, object]:
        state = cast("dict[str, object]", request.scope["state"])
        return {"locale": state["locale"], "vary": state["_vary_by_language"]}

    @app.get("/plain", dependencies=[RouteLocale()])
    async def plain(request: Request) -> dict[str, object]:
        state = cast("dict[str, object]", request.scope.get("state", {}))
        return {"locale": state.get("locale")}

    return app


async def _get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=_application())
    async with httpx.AsyncClient(transport=transport, base_url="http://served.test") as client:
        return await client.get(path)


async def test_the_path_names_the_locale() -> None:
    assert (await _get("/fr_CH/state")).json() == {"locale": "fr_CH", "vary": False}


async def test_a_route_without_a_locale_is_left_alone() -> None:
    assert (await _get("/plain")).json() == {"locale": None}


@pytest.mark.parametrize("locale", ["a" * 36, "e!n"])
async def test_an_unusable_locale_is_not_found(locale: str) -> None:
    assert (await _get(f"/{locale}/state")).status_code == 404
