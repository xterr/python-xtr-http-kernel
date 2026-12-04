"""Every service that works in a locale is told the request's."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from xtr_http_kernel._request_locale import LOCALE_KEY

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xtr_translation_contracts import LocaleAwareInterface

    from xtr_http_kernel.event import RequestEvent

__all__ = ["LocaleAwareListener"]


@final
class LocaleAwareListener:
    """Tells every locale-aware service the locale the request is answered in.

    Runs right after :class:`LocaleListener` settled the locale. A service
    refusing the locale — one it cannot work in — is told the default
    instead, so one service's refusal does not keep the others on the
    previous request's locale. The services keep the locale in the request's
    own context, so concurrent requests never see each other's.
    """

    __slots__ = ("_default_locale", "_services")

    def __init__(
        self, default_locale: str, locale_aware_services: Sequence[LocaleAwareInterface]
    ) -> None:
        """Tell ``locale_aware_services`` each request's locale, or ``default_locale``."""
        self._default_locale = default_locale
        self._services = tuple(locale_aware_services)

    def on_request(self, event: RequestEvent) -> None:
        """Tell every service the locale the request settled on."""
        locale = event.state.get(LOCALE_KEY)
        if isinstance(locale, str):
            self.set_locale(locale)

    def set_locale(self, locale: str) -> None:
        """Tell every service ``locale``; one refusing it with ``ValueError`` gets the default."""
        for service in self._services:
            try:
                service.set_locale(locale)
            except ValueError:
                service.set_locale(self._default_locale)
