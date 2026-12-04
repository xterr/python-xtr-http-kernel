"""A route naming the locale it answers in: ``/{_locale}/...``."""

from __future__ import annotations

from typing import cast, final

from fastapi import HTTPException
from fastapi.params import Depends
from starlette.requests import Request  # noqa: TC002 — the framework reads the signature
from xtr_dependency_injection import current_unit_of_work

from xtr_http_kernel._request_locale import LOCALE_KEY, VARY_KEY, is_valid_locale
from xtr_http_kernel.event_listener.locale_aware_listener import LocaleAwareListener
from xtr_http_kernel.event_listener.locale_listener import LocaleListener

__all__ = ["RouteLocale"]

_NOT_FOUND = 404


@final
class RouteLocale(Depends):
    """Answers a request in the locale its path names, in a ``_locale`` path parameter.

    Written wherever the framework takes a dependency:

    ```python
    app = FastAPI(dependencies=[RouteLocale()])


    @app.get("/{_locale}/books")
    async def books() -> list[Book]: ...
    ```

    It runs after routing, which is when the path's parameters are known —
    so after the request listeners, overriding the locale they settled:
    a route that names its locale wins over the ``Accept-Language`` header,
    and its response no longer varies on that header. A route without a
    ``_locale`` parameter is left alone.

    A locale that is malformed, longer than 35 characters, or — when the
    application enables locales — not one of them, is answered 404: the
    path names nothing the application has.
    """

    def __init__(self) -> None:
        """Read the locale from the ``_locale`` path parameter."""
        super().__init__(dependency=self._apply, use_cache=True)

    @staticmethod
    async def _apply(request: Request) -> None:
        """Settle the request's locale from its path, and tell the locale-aware services.

        Raises:
            HTTPException: 404, when the path names a locale the application does not have.
        """
        locale: object = request.path_params.get("_locale")
        if not isinstance(locale, str):
            return
        container = current_unit_of_work()
        enabled: tuple[str, ...] = ()
        if container is not None and container.has(LocaleListener):
            enabled = (await container.get(LocaleListener)).enabled_locales
        if not is_valid_locale(locale) or (enabled and locale not in enabled):
            raise HTTPException(status_code=_NOT_FOUND)
        state = cast("dict[str, object]", request.scope.setdefault("state", {}))
        state[LOCALE_KEY] = locale
        state[VARY_KEY] = False
        if container is not None and container.has(LocaleAwareListener):
            (await container.get(LocaleAwareListener)).set_locale(locale)
