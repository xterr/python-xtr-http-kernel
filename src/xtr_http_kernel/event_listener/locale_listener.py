"""Every request gets a locale: the application's default, or the one its client asks for."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from xtr_http_foundation import languages, preferred_language

from xtr_http_kernel._request_locale import LOCALE_KEY, VARY_KEY, is_valid_locale

if TYPE_CHECKING:
    from xtr_http_kernel.event import RequestEvent

__all__ = ["LocaleListener"]


@final
class LocaleListener:
    """Settles the locale a request is answered in, before anything handles it.

    The request's locale starts as the application's default. With
    ``use_accept_language``, the languages its ``Accept-Language`` header
    asks for are matched against the enabled locales — or taken as asked,
    when no locale is enabled — and the response is marked as depending on
    that header, so a cache in front keeps one copy per language.

    A locale the route names (``/{_locale}/...``) is only known after
    routing, which runs after this listener: :class:`~xtr_http_kernel.routing.RouteLocale`
    overrides what this listener settled.
    """

    __slots__ = ("_default_locale", "_enabled_locales", "_use_accept_language")

    def __init__(
        self,
        default_locale: str = "en",
        enabled_locales: tuple[str, ...] = (),
        use_accept_language: bool = False,
    ) -> None:
        """Answer in ``default_locale``, or in one of ``enabled_locales`` the client asks for."""
        self._default_locale = default_locale
        self._enabled_locales = enabled_locales
        self._use_accept_language = use_accept_language

    @property
    def enabled_locales(self) -> tuple[str, ...]:
        """Return the locales a request may be answered in; every locale when empty."""
        return self._enabled_locales

    def on_request(self, event: RequestEvent) -> None:
        """Keep the request's locale on its state bag."""
        event.state[LOCALE_KEY] = self._default_locale
        if not self._use_accept_language:
            return
        # Whatever the header says, the answer depends on it: a request without one gets the
        # default, which a cache must not hand to one asking for another language.
        event.state[VARY_KEY] = True
        if not languages(event.request):
            return
        # The default leads the list, so a header that names no enabled locale is answered in it.
        candidates = (
            (
                self._default_locale,
                *(locale for locale in self._enabled_locales if locale != self._default_locale),
            )
            if self._enabled_locales
            else None
        )
        preferred = preferred_language(event.request, candidates)
        if preferred is not None and is_valid_locale(preferred):
            event.state[LOCALE_KEY] = preferred
