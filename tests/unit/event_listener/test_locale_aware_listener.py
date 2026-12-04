"""Unit tests for :class:`xtr_http_kernel.event_listener.LocaleAwareListener`."""

from __future__ import annotations

from typing import TYPE_CHECKING, final, override

from xtr_translation_contracts import LocaleAwareInterface

from xtr_http_kernel.event import RequestEvent
from xtr_http_kernel.event_listener import LocaleAwareListener

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from xtr_http_message_contracts import ServerRequestInterface


@final
class _Service(LocaleAwareInterface):
    def __init__(self, refused: str | None = None) -> None:
        self.locale = "none"
        self._refused = refused

    @override
    def set_locale(self, locale: str) -> None:
        if locale == self._refused:
            raise ValueError(locale)
        self.locale = locale

    @override
    def get_locale(self) -> str:
        return self.locale


def test_every_service_is_told_the_request_locale(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    services = [_Service(), _Service()]
    state["locale"] = "fr"

    LocaleAwareListener("en", services).on_request(RequestEvent(server_request, state))

    assert [service.locale for service in services] == ["fr", "fr"]


def test_a_service_refusing_the_locale_gets_the_default() -> None:
    accepting, refusing = _Service(), _Service(refused="de")

    LocaleAwareListener("en", [refusing, accepting]).set_locale("de")

    assert (refusing.locale, accepting.locale) == ("en", "de")


def test_a_request_without_a_locale_tells_nobody(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    service = _Service()

    LocaleAwareListener("en", [service]).on_request(RequestEvent(server_request, state))

    assert service.locale == "none"
