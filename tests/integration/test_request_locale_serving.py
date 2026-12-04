"""A served application answering each request in the locale it settles on."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi import APIRouter, FastAPI
from xtr_dependency_injection import Injected, Kernel

from tests.fixtures.locale_app.services import (  # noqa: TC001 — the container reads Injected[...] at runtime
    GermanRefusingService,
    Greeter,
)
from tests.support.serving import serving
from xtr_http_kernel import setup
from xtr_http_kernel.bundle import HttpKernelBundle
from xtr_http_kernel.routing import RouteLocale

pytestmark = pytest.mark.anyio


def _application() -> FastAPI:
    app = FastAPI()

    @app.get("/hello")
    async def hello(
        greeter: Injected[Greeter], refusing: Injected[GermanRefusingService]
    ) -> dict[str, str]:
        await asyncio.sleep(0)  # let concurrent requests interleave
        return {"greeter": greeter.get_locale(), "refusing": refusing.get_locale()}

    localized = APIRouter(prefix="/{_locale}", dependencies=[RouteLocale()])

    @localized.get("/hello")
    async def localized_hello(greeter: Injected[Greeter]) -> dict[str, str]:
        return {"greeter": greeter.get_locale()}

    app.include_router(localized)
    setup(
        app,
        Kernel("tests.fixtures.locale_app", env="test", bundles={HttpKernelBundle: {"all": True}}),
    )
    return app


async def test_the_accept_language_header_picks_an_enabled_locale() -> None:
    async with serving(_application()) as client:
        response = await client.get("/hello", headers={"Accept-Language": "fr-CH, fr;q=0.9"})

    assert response.json() == {"greeter": "fr", "refusing": "fr"}
    assert response.headers["content-language"] == "fr"
    assert "Accept-Language" in response.headers["vary"]


async def test_a_request_without_the_header_gets_the_default_and_still_varies() -> None:
    async with serving(_application()) as client:
        response = await client.get("/hello")

    assert response.json()["greeter"] == "en"
    assert response.headers["content-language"] == "en"
    assert "Accept-Language" in response.headers["vary"]


async def test_a_service_refusing_the_locale_is_told_the_default() -> None:
    async with serving(_application()) as client:
        response = await client.get("/hello", headers={"Accept-Language": "de"})

    assert response.json() == {"greeter": "de", "refusing": "en"}


async def test_the_route_locale_wins_and_stops_varying() -> None:
    async with serving(_application()) as client:
        response = await client.get("/fr/hello", headers={"Accept-Language": "de"})

    assert response.json() == {"greeter": "fr"}
    assert response.headers["content-language"] == "fr"
    assert "vary" not in response.headers


@pytest.mark.parametrize("locale", ["it", "fr%20FR", "a" * 10_000])
async def test_a_route_locale_the_application_lacks_is_not_found(locale: str) -> None:
    async with serving(_application()) as client:
        started = time.perf_counter()
        response = await client.get(f"/{locale}/hello")
        elapsed = time.perf_counter() - started

    assert response.status_code == 404
    assert elapsed < 1


async def test_concurrent_requests_keep_their_own_locale() -> None:
    async with serving(_application()) as client:
        asked = ["fr", "en"] * 25
        responses = await asyncio.gather(
            *(client.get("/hello", headers={"Accept-Language": locale}) for locale in asked)
        )

    assert [response.json()["greeter"] for response in responses] == asked
