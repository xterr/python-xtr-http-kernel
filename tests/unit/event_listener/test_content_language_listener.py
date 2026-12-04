"""Unit tests for :class:`xtr_http_kernel.event_listener.ContentLanguageListener`."""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.datastructures import MutableHeaders

from xtr_http_kernel.event import ResponseEvent
from xtr_http_kernel.event_listener import ContentLanguageListener

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from xtr_http_message_contracts import ServerRequestInterface


def _respond(
    listener: ContentLanguageListener,
    request: ServerRequestInterface,
    state: MutableMapping[str, object],
    headers: MutableHeaders | None = None,
) -> MutableHeaders:
    sent = headers if headers is not None else MutableHeaders()
    listener.on_response(ResponseEvent(request, state, 200, sent))
    return sent


def test_the_locale_is_named_as_a_language_tag(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    state["locale"] = "fr_CH"

    headers = _respond(ContentLanguageListener(enabled=True), server_request, state)

    assert headers["content-language"] == "fr-CH"


def test_nothing_is_named_unless_asked_for(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    state["locale"] = "fr"

    headers = _respond(ContentLanguageListener(), server_request, state)

    assert "content-language" not in headers
    assert "vary" not in headers


def test_a_language_the_application_set_is_kept(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    state["locale"] = "fr"
    sent = MutableHeaders({"Content-Language": "de"})

    headers = _respond(ContentLanguageListener(enabled=True), server_request, state, sent)

    assert headers["content-language"] == "de"


def test_a_negotiated_response_varies_on_the_header(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    state["_vary_by_language"] = True

    headers = _respond(ContentLanguageListener(), server_request, state)

    assert headers["vary"] == "Accept-Language"


def test_an_existing_vary_is_extended_once(
    server_request: ServerRequestInterface, state: MutableMapping[str, object]
) -> None:
    state["_vary_by_language"] = True
    listener = ContentLanguageListener()

    extended = _respond(listener, server_request, state, MutableHeaders({"Vary": "Origin"}))
    kept = _respond(listener, server_request, state, MutableHeaders({"Vary": "accept-language"}))

    assert extended["vary"] == "Origin, Accept-Language"
    assert kept["vary"] == "accept-language"
