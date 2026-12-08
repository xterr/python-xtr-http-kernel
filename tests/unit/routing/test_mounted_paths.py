"""Where an application mounted each endpoint, read off its routes."""

from __future__ import annotations

from fastapi import APIRouter, FastAPI
from starlette.routing import Mount, Router

from xtr_http_kernel import routing
from xtr_http_kernel.routing import mounted_paths, paths_by_endpoint


async def _hello() -> None:
    """Answer nothing: only the function's identity is looked up."""


def test_paths_by_endpoint_is_public() -> None:
    assert "paths_by_endpoint" in routing.__all__
    assert paths_by_endpoint is mounted_paths.paths_by_endpoint


def test_paths_by_endpoint_ignores_routes_without_an_endpoint() -> None:
    router = APIRouter()
    router.add_api_route("/hello", _hello)

    paths = paths_by_endpoint([*router.routes, Mount("/static", Router())])

    assert paths == {_hello: "/hello"}


def test_paths_by_endpoint_applies_the_prefix_a_router_is_included_under() -> None:
    router = APIRouter()
    router.add_api_route("/hello", _hello)
    app = FastAPI()
    app.include_router(router, prefix="/greetings")

    assert paths_by_endpoint(app.routes)[_hello] == "/greetings/hello"


def test_an_endpoint_mounted_twice_keeps_its_first_path() -> None:
    router = APIRouter()
    router.add_api_route("/first", _hello)
    router.add_api_route("/second", _hello)

    assert paths_by_endpoint(router.routes) == {_hello: "/first"}
