"""Unit tests for :class:`xtr_http_kernel.event_listener.LocaleListener`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from xtr_http_message import ServerRequest

from xtr_http_kernel.event import RequestEvent
from xtr_http_kernel.event_listener import LocaleListener

if TYPE_CHECKING:
    from collections.abc import MutableMapping


def _event(state: MutableMapping[str, object], accept_language: str | None = None) -> RequestEvent:
    headers = {"Host": "served.test"}
    if accept_language is not None:
        headers["Accept-Language"] = accept_language
    return RequestEvent(ServerRequest("GET", "http://served.test/", headers), state)


def test_a_request_starts_in_the_default_locale(state: MutableMapping[str, object]) -> None:
    LocaleListener("ro").on_request(_event(state, "fr"))

    assert state == {"locale": "ro"}


def test_the_header_is_ignored_unless_asked_for(state: MutableMapping[str, object]) -> None:
    LocaleListener("en", ("en", "fr")).on_request(_event(state, "fr"))

    assert state["locale"] == "en"
    assert "_vary_by_language" not in state


def test_the_header_picks_among_the_enabled_locales(state: MutableMapping[str, object]) -> None:
    listener = LocaleListener("en", ("en", "fr"), use_accept_language=True)

    listener.on_request(_event(state, "fr-CH, fr;q=0.9, en;q=0.8"))

    assert state == {"locale": "fr", "_vary_by_language": True}


def test_without_enabled_locales_the_wanted_language_is_taken(
    state: MutableMapping[str, object],
) -> None:
    LocaleListener("en", use_accept_language=True).on_request(_event(state, "pt-br"))

    assert state["locale"] == "pt_BR"


def test_a_header_naming_no_enabled_locale_gets_the_default(
    state: MutableMapping[str, object],
) -> None:
    listener = LocaleListener("fr", ("en", "fr"), use_accept_language=True)

    listener.on_request(_event(state, "de"))

    assert state["locale"] == "fr"


def test_a_request_naming_no_language_keeps_the_default_but_varies(
    state: MutableMapping[str, object],
) -> None:
    LocaleListener("en", ("en", "fr"), use_accept_language=True).on_request(_event(state))

    assert state == {"locale": "en", "_vary_by_language": True}


@pytest.mark.parametrize("asked", ["x" * 40, "e!n"])
def test_an_unusable_language_keeps_the_default(
    asked: str, state: MutableMapping[str, object]
) -> None:
    LocaleListener("en", use_accept_language=True).on_request(_event(state, asked))

    assert state["locale"] == "en"


def test_the_enabled_locales_are_exposed() -> None:
    assert LocaleListener("en", ("en", "fr")).enabled_locales == ("en", "fr")
