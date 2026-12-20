"""The 500 the framework's own outermost error handling would answer a failure with.

The lifecycle answers a failure nothing answered itself, so the answer's head
goes through the response event; it builds that answer here, chosen the way
the framework chooses it, so an application keeps the answer it configured.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import TYPE_CHECKING, Final, cast

from starlette.middleware.errors import ServerErrorMiddleware
from starlette.requests import Request
from starlette.responses import Response

if TYPE_CHECKING:
    from collections.abc import Awaitable, Mapping

    from starlette.types import HTTPExceptionHandler, Receive, Scope, Send

__all__ = ["server_error"]

_SERVER_ERROR: Final = 500


async def _no_application(_scope: Scope, _receive: Receive, _send: Send) -> None:
    """Stand in for the application the error middleware wraps: only its pages are used."""


_ERROR_PAGES: Final = ServerErrorMiddleware(_no_application)
"""The framework's outermost error handling, kept for the pages it builds."""


async def server_error(scope: Scope, error: Exception) -> Response:
    """Build the 500 the framework's outermost error handling would answer ``error`` with.

    It is chosen as that handling chooses it: the traceback page when the
    application runs in debug, else its handler for ``500`` or ``Exception`` —
    the one registered last, the one the framework keeps — else ``Internal
    Server Error``. What may block — the traceback page, a handler that is not
    a coroutine — is built on a worker thread, as there.
    """
    application = cast("object", scope.get("app"))
    request = Request(scope)
    if getattr(application, "debug", False):
        return await asyncio.to_thread(_ERROR_PAGES.debug_response, request, error)
    registered = cast(
        "Mapping[object, HTTPExceptionHandler]", getattr(application, "exception_handlers", {})
    )
    handler: HTTPExceptionHandler | None = None
    for key, candidate in registered.items():
        if key in {_SERVER_ERROR, Exception}:
            handler = candidate
    if handler is None:
        return _ERROR_PAGES.error_response(request, error)
    answered: Response | Awaitable[Response] = (
        handler(request, error)
        if inspect.iscoroutinefunction(handler)
        else await asyncio.to_thread(handler, request, error)
    )
    return answered if isinstance(answered, Response) else await answered
