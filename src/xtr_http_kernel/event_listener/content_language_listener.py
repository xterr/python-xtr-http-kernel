"""A response names the language it is in, and says when it depends on the client's."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from xtr_http_kernel._request_locale import LOCALE_KEY, VARY_KEY

if TYPE_CHECKING:
    from xtr_http_kernel.event import ResponseEvent

__all__ = ["ContentLanguageListener"]


@final
class ContentLanguageListener:
    """Marks a response with its language and with what it varies on.

    With ``enabled``, ``Content-Language`` carries the request's locale,
    written as a language tag (``fr_CH`` as ``fr-CH``), unless the
    application already set one. A response whose locale came from the
    ``Accept-Language`` header always gets that header added to ``Vary``.
    """

    __slots__ = ("_enabled",)

    def __init__(self, enabled: bool = False) -> None:
        """Write ``Content-Language`` when ``enabled``."""
        self._enabled = enabled

    def on_response(self, event: ResponseEvent) -> None:
        """Mark the outgoing head."""
        locale = event.state.get(LOCALE_KEY)
        if self._enabled and isinstance(locale, str) and "content-language" not in event.headers:
            event.headers["Content-Language"] = locale.replace("_", "-")
        if event.state.get(VARY_KEY) is True:
            vary = event.headers.get("vary")
            if vary is None:
                event.headers["Vary"] = "Accept-Language"
            elif "accept-language" not in {part.strip().lower() for part in vary.split(",")}:
                event.headers["Vary"] = f"{vary}, Accept-Language"
