"""Unit tests for :class:`xtr_http_kernel.request_lifecycle_middleware.RequestLifecycleMiddleware`.

The middleware is driven here as what it is — a callable taking a scope, a
receive and a send — so every message it forwards and every event it
dispatches lands in one shared journal, and the order of the two can be read
off a single list.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast, final, override

import anyio
import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import PlainTextResponse, Response
from xtr_event_dispatcher import EventDispatcher
from xtr_http_message import HttpFactory

import xtr_http_kernel.request_lifecycle_middleware as lifecycle_module
from xtr_http_kernel import (
    ExceptionEvent,
    FinishRequestEvent,
    RequestEvent,
    RequestLifecycleMiddleware,
    ResponseEvent,
    TerminateEvent,
)
from xtr_http_kernel.bridge import HttpMessageFactory, ResponseFactory

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from starlette.requests import Request
    from starlette.types import ASGIApp, Message, Receive, Scope, Send

pytestmark = pytest.mark.anyio


def _http_scope(path: str = "/books") -> dict[str, object]:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"bookshop.test")],
        "client": ("127.0.0.1", 51234),
        "server": ("bookshop.test", 80),
    }


async def _receive() -> Message:
    return {"type": "http.request", "body": b"", "more_body": False}


def _messages() -> HttpMessageFactory:
    # Hand-built, as the middleware is: the library works without a
    # container, so its unit tests build the bridge's factories by hand too.
    one = HttpFactory()
    return HttpMessageFactory(one, one, one, ResponseFactory(), one)


def _journalling_send(journal: list[str]) -> Send:
    async def send(message: Message) -> None:
        kind = cast("str", message["type"])
        if kind == "http.response.start":
            journal.append(f"sent:start:{cast('int', message['status'])}")
        elif kind == "http.response.body":
            body = cast("bytes", message.get("body", b""))
            journal.append(f"sent:body:{body.decode()}")
        else:
            journal.append(f"sent:{kind}")

    return send


def _journalling_dispatcher(journal: list[str]) -> EventDispatcher:
    dispatcher = EventDispatcher()

    async def on_request(_event: RequestEvent) -> None:
        journal.append("request")

    async def on_response(event: ResponseEvent) -> None:
        journal.append(f"response:{event.status_code}")

    async def on_exception(event: ExceptionEvent) -> None:
        journal.append(f"exception:{type(event.exception).__name__}")

    async def on_finish(_event: FinishRequestEvent) -> None:
        journal.append("finish_request")

    async def on_terminate(event: TerminateEvent) -> None:
        journal.append(f"terminate:{event.status_code}")

    dispatcher.add_listener(RequestEvent, on_request)
    dispatcher.add_listener(ResponseEvent, on_response)
    dispatcher.add_listener(ExceptionEvent, on_exception)
    dispatcher.add_listener(FinishRequestEvent, on_finish)
    dispatcher.add_listener(TerminateEvent, on_terminate)
    return dispatcher


def _answering_app(*chunks: bytes) -> ASGIApp:
    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        for chunk in chunks[:-1]:
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": chunks[-1], "more_body": False})

    return app


async def test_a_success_dispatches_request_response_finish_and_terminate_in_order() -> None:
    journal: list[str] = []
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"hello"),
        dispatcher=_journalling_dispatcher(journal),
        message_factory=_messages(),
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "finish_request",
        "sent:body:hello",
        "terminate:200",
    ]


async def test_finish_request_leaves_before_the_last_chunk_of_a_streamed_body() -> None:
    journal: list[str] = []
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"one", b"two", b"three"),
        dispatcher=_journalling_dispatcher(journal),
        message_factory=_messages(),
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "sent:body:one",
        "sent:body:two",
        "finish_request",
        "sent:body:three",
        "terminate:200",
    ]


async def test_a_request_listener_answer_skips_the_application() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def answer(event: RequestEvent) -> None:
        event.set_response(PlainTextResponse("down for maintenance", status_code=503))

    dispatcher.add_listener(RequestEvent, answer, priority=100)

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        journal.append("application ran")

    middleware = RequestLifecycleMiddleware(app, dispatcher=dispatcher, message_factory=_messages())

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert "application ran" not in journal
    # ``answer`` stops the event, so the journalling request listener never runs.
    assert journal == [
        "response:503",
        "sent:start:503",
        "finish_request",
        "sent:body:down for maintenance",
        "terminate:503",
    ]


async def test_a_response_listener_adjusts_the_status_and_headers_that_leave() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def adjust(event: ResponseEvent) -> None:
        event.status_code = 201
        event.headers["x-request-id"] = "42"

    dispatcher.add_listener(ResponseEvent, adjust, priority=100)
    sent: list[Message] = []

    async def send(message: Message) -> None:
        sent.append(message)

    middleware = RequestLifecycleMiddleware(
        _answering_app(b"made"), dispatcher=dispatcher, message_factory=_messages()
    )

    await middleware(_http_scope(), _receive, send)

    assert cast("int", sent[0]["status"]) == 201
    assert (b"x-request-id", b"42") in cast("list[tuple[bytes, bytes]]", sent[0]["headers"])
    assert "terminate:201" in journal


async def test_an_unanswered_exception_is_answered_500_through_the_lifecycle_and_re_raised() -> (
    None
):
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        raise RuntimeError("boom")

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    with pytest.raises(RuntimeError, match="boom"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "exception:RuntimeError",
        "response:500",
        "sent:start:500",
        "finish_request",
        "sent:body:Internal Server Error",
        "terminate:500",
    ]


async def test_an_exception_listener_answer_leaves_instead_of_the_failure() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def answer(event: ExceptionEvent) -> None:
        event.set_response(PlainTextResponse("mended", status_code=503))

    dispatcher.add_listener(ExceptionEvent, answer, priority=-100)

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        raise RuntimeError("boom")

    middleware = RequestLifecycleMiddleware(app, dispatcher=dispatcher, message_factory=_messages())

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "exception:RuntimeError",
        "response:503",
        "sent:start:503",
        "finish_request",
        "sent:body:mended",
        "terminate:503",
    ]


async def test_a_listener_answer_does_not_swallow_a_cancellation() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def answer(event: ExceptionEvent) -> None:
        event.set_response(PlainTextResponse("mended", status_code=503))

    dispatcher.add_listener(ExceptionEvent, answer, priority=-100)

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        raise asyncio.CancelledError

    middleware = RequestLifecycleMiddleware(app, dispatcher=dispatcher, message_factory=_messages())

    with pytest.raises(asyncio.CancelledError):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "exception:CancelledError",
        "finish_request",
        "terminate:500",
    ]


async def test_an_exception_after_the_response_started_ignores_a_listener_answer() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def answer(event: ExceptionEvent) -> None:
        event.set_response(PlainTextResponse("too late", status_code=503))

    dispatcher.add_listener(ExceptionEvent, answer, priority=-100)

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        raise RuntimeError("mid-stream")

    middleware = RequestLifecycleMiddleware(app, dispatcher=dispatcher, message_factory=_messages())

    with pytest.raises(RuntimeError, match="mid-stream"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "sent:body:partial",
        "exception:RuntimeError",
        "finish_request",
        "terminate:200",
    ]


async def test_a_failure_after_the_whole_response_left_declares_finished_only_once() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"done", "more_body": False})
        raise RuntimeError("after the fact")

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    with pytest.raises(RuntimeError, match="after the fact"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal.count("finish_request") == 1
    assert journal[-1] == "terminate:200"


async def test_a_second_response_start_dispatches_no_second_response_event() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        start: Message = {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/plain")],
        }
        await send(start)
        await send(dict(start))
        await send({"type": "http.response.body", "body": b"twice", "more_body": False})

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal.count("response:200") == 1


@pytest.mark.parametrize("scope_type", ["lifespan", "websocket"])
async def test_other_scopes_pass_through_untouched(scope_type: str) -> None:
    journal: list[str] = []
    scope: dict[str, object] = {"type": scope_type}
    seen: list[tuple[object, object, object]] = []

    async def app(inner_scope: Scope, receive: Receive, send: Send) -> None:
        seen.append((inner_scope, receive, send))

    async def send(_message: Message) -> None:
        return None

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    await middleware(scope, _receive, send)

    assert seen == [(scope, _receive, send)]
    assert journal == []


@final
class _UnitScopedDispatcher:
    """A dispatcher tracing per unit of work, recording when each unit opens and closes."""

    def __init__(self, journal: list[str]) -> None:
        self._inner = _journalling_dispatcher(journal)
        self._journal = journal

    async def dispatch[EventT](self, event: EventT, event_name: str | type | None = None) -> EventT:
        return await self._inner.dispatch(event, event_name)

    def begin_unit(self) -> None:
        self._journal.append("begin_unit")

    def end_unit(self) -> None:
        self._journal.append("end_unit")


@final
class _UnitAttributesAsData:
    """A dispatcher whose unit attributes exist but cannot be called."""

    begin_unit: str = "tracing is off"
    end_unit: str = "tracing is off"

    def __init__(self, journal: list[str]) -> None:
        self._inner = _journalling_dispatcher(journal)

    async def dispatch[EventT](self, event: EventT, event_name: str | type | None = None) -> EventT:
        return await self._inner.dispatch(event, event_name)


async def test_a_unit_scoped_dispatcher_frames_the_whole_request() -> None:
    journal: list[str] = []
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"traced"),
        dispatcher=_UnitScopedDispatcher(journal),
        message_factory=_messages(),
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal[0] == "begin_unit"
    assert journal[-1] == "end_unit"
    assert journal[-2] == "terminate:200"


async def test_unit_attributes_that_cannot_be_called_are_left_alone() -> None:
    journal: list[str] = []
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"plain"),
        dispatcher=_UnitAttributesAsData(journal),
        message_factory=_messages(),
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert "begin_unit" not in journal
    assert journal[0] == "request"
    assert journal[-1] == "terminate:200"


# ── every request finishes, its response event once, its cleanup whatever cancels it ──


async def test_a_pathsend_response_finishes_before_it_leaves() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.pathsend", "path": "/srv/books.csv"})

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "finish_request",
        "sent:http.response.pathsend",
        "terminate:200",
    ]


async def test_a_stream_cut_by_a_disconnect_still_finishes() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"part", "more_body": True})
        # The client went away: the response returns without its last chunk.

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal[-2:] == ["finish_request", "terminate:200"]


async def test_a_raising_response_listener_dispatches_one_response_event() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)
    raised: list[bool] = []

    async def broken_once(_event: ResponseEvent) -> None:
        if not raised:
            raised.append(True)
            raise RuntimeError("listener")

    async def answer(event: ExceptionEvent) -> None:
        event.set_response(PlainTextResponse("mended", status_code=503))

    dispatcher.add_listener(ResponseEvent, broken_once, priority=100)
    dispatcher.add_listener(ExceptionEvent, answer, priority=-100)
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"never"), dispatcher=dispatcher, message_factory=_messages()
    )

    await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert raised == [True]
    assert [entry for entry in journal if entry.startswith("response:")] == []
    assert journal[-4:] == ["sent:start:503", "finish_request", "sent:body:mended", "terminate:503"]


async def test_a_cancelled_request_lets_its_finish_and_terminate_listeners_complete() -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def slow_terminate(_event: TerminateEvent) -> None:
        await asyncio.sleep(0.1)
        journal.append("terminate:done")

    dispatcher.add_listener(TerminateEvent, slow_terminate, priority=-100)

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        _ = await asyncio.Event().wait()

    middleware = RequestLifecycleMiddleware(app, dispatcher=dispatcher, message_factory=_messages())

    with anyio.move_on_after(0.05):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal[-3:] == ["finish_request", "terminate:500", "terminate:done"]


async def test_a_cancellation_during_the_finish_listener_on_the_send_path_still_completes_it() -> (
    None
):
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)
    gate = asyncio.Event()
    waiting = asyncio.Event()

    async def gated_finish(_event: FinishRequestEvent) -> None:
        journal.append("finish:waiting")
        waiting.set()
        _ = await gate.wait()
        journal.append("finish:done")

    dispatcher.add_listener(FinishRequestEvent, gated_finish, priority=-100)
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"hello"), dispatcher=dispatcher, message_factory=_messages()
    )
    running = asyncio.ensure_future(middleware(_http_scope(), _receive, _journalling_send(journal)))
    _ = await waiting.wait()

    _ = running.cancel()
    await asyncio.sleep(0)
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await running

    assert "finish:done" in journal
    assert journal[-1] == "terminate:200"


async def test_a_terminate_listener_past_the_cleanup_timeout_is_cut(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lifecycle_module, "_CLEANUP_TIMEOUT", 0.05)
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def stuck(_event: TerminateEvent) -> None:
        _ = await asyncio.Event().wait()

    dispatcher.add_listener(TerminateEvent, stuck, priority=-100)
    middleware = RequestLifecycleMiddleware(
        _answering_app(b"hello"), dispatcher=dispatcher, message_factory=_messages()
    )

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(middleware(_http_scope(), _receive, _journalling_send(journal)), 5)

    assert journal[-1] == "terminate:200"


# ── a failure nothing answered leaves as the framework's own 500, through the lifecycle ──


async def _raising(_scope: Scope, _receive: Receive, _send: Send) -> None:
    raise RuntimeError("boom")


def _served_by(app: Starlette) -> dict[str, object]:
    # The framework parks itself on the scope before its middleware runs.
    scope = _http_scope()
    scope["app"] = app
    return scope


def _recording_send(sent: list[Message]) -> Send:
    async def send(message: Message) -> None:
        sent.append(message)

    return send


async def _failed(scope: dict[str, object], dispatcher: EventDispatcher) -> list[Message]:
    """Run the failing application under the lifecycle; return what left, the failure re-raised."""
    sent: list[Message] = []
    middleware = RequestLifecycleMiddleware(
        _raising, dispatcher=dispatcher, message_factory=_messages()
    )

    with pytest.raises(RuntimeError, match="boom"):
        await middleware(scope, _receive, _recording_send(sent))

    return sent


def _status(sent: list[Message]) -> int:
    return cast("int", sent[0]["status"])


def _headers(sent: list[Message]) -> dict[bytes, bytes]:
    return dict(cast("list[tuple[bytes, bytes]]", sent[0]["headers"]))


def _body(sent: list[Message]) -> bytes:
    return b"".join(
        cast("bytes", message.get("body", b""))
        for message in sent
        if cast("str", message["type"]) == "http.response.body"
    )


async def test_the_500_carries_what_the_response_listeners_wrote() -> None:
    dispatcher = EventDispatcher()

    async def stamp(event: ResponseEvent) -> None:
        event.headers["x-request-id"] = "42"

    dispatcher.add_listener(ResponseEvent, stamp)

    sent = await _failed(_http_scope(), dispatcher)

    assert (_status(sent), _headers(sent)[b"x-request-id"]) == (500, b"42")


async def test_the_applications_500_handler_answers_through_the_lifecycle() -> None:
    # Which answer the framework's error handling would choose is the server error
    # module's to test; here, only that the application on the scope is asked.
    async def answer(_request: Request, _error: Exception) -> Response:
        return PlainTextResponse("handled", status_code=503)

    sent = await _failed(
        _served_by(Starlette(exception_handlers={Exception: answer})), EventDispatcher()
    )

    assert (_status(sent), _body(sent)) == (503, b"handled")


async def test_an_unanswered_cancellation_sends_nothing() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        raise asyncio.CancelledError

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    with pytest.raises(asyncio.CancelledError):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == ["request", "exception:CancelledError", "finish_request", "terminate:500"]


async def test_an_unanswered_failure_after_the_response_started_sends_nothing_more() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"partial", "more_body": True})
        raise RuntimeError("mid-stream")

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    with pytest.raises(RuntimeError, match="mid-stream"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "sent:body:partial",
        "exception:RuntimeError",
        "finish_request",
        "terminate:200",
    ]


async def test_an_http_exception_is_left_to_the_layer_it_was_raised_for() -> None:
    journal: list[str] = []

    async def app(_scope: Scope, _receive: Receive, _send: Send) -> None:
        # What a body limit outside the lifecycle raises from a read past it, and answers.
        raise HTTPException(status_code=413, detail="Content Too Large")

    middleware = RequestLifecycleMiddleware(
        app, dispatcher=_journalling_dispatcher(journal), message_factory=_messages()
    )

    with pytest.raises(HTTPException):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == ["request", "exception:HTTPException", "finish_request", "terminate:500"]


# ── a request listener failing, or the answer it set, fails as the application does ──

type _RequestListener = Callable[[RequestEvent], Awaitable[None]]


@final
class _FailingAnswer(Response):
    """An answer that sends ``messages``, then raises — a response broken part-way."""

    def __init__(self, *messages: Message) -> None:
        super().__init__()
        self._messages = messages

    @override
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        for message in self._messages:
            await send(message)
        raise RuntimeError("boom")


async def _breaks(_event: RequestEvent) -> None:
    raise RuntimeError("boom")


def _answering_with(answer: Response) -> _RequestListener:
    async def answering(event: RequestEvent) -> None:
        event.set_response(answer)

    return answering


_FAILING_REQUEST_LISTENERS = pytest.mark.parametrize(
    "failing",
    [_breaks, _answering_with(_FailingAnswer())],
    ids=["the-listener", "its-answer"],
)


def _behind(failing: _RequestListener, dispatcher: EventDispatcher) -> RequestLifecycleMiddleware:
    # After the journalling request listener, so the journal shows the request arrived.
    dispatcher.add_listener(RequestEvent, failing, priority=-100)
    return RequestLifecycleMiddleware(
        _answering_app(b"never"), dispatcher=dispatcher, message_factory=_messages()
    )


@_FAILING_REQUEST_LISTENERS
async def test_a_failing_request_listener_is_answered_500_through_the_lifecycle_and_re_raised(
    failing: _RequestListener,
) -> None:
    journal: list[str] = []
    middleware = _behind(failing, _journalling_dispatcher(journal))

    with pytest.raises(RuntimeError, match="boom"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "exception:RuntimeError",
        "response:500",
        "sent:start:500",
        "finish_request",
        "sent:body:Internal Server Error",
        "terminate:500",
    ]


@_FAILING_REQUEST_LISTENERS
async def test_the_500_for_a_failing_request_listener_carries_what_the_response_listeners_wrote(
    failing: _RequestListener,
) -> None:
    dispatcher = EventDispatcher()

    async def stamp(event: ResponseEvent) -> None:
        event.headers["x-request-id"] = "42"

    dispatcher.add_listener(ResponseEvent, stamp)
    sent: list[Message] = []

    with pytest.raises(RuntimeError, match="boom"):
        await _behind(failing, dispatcher)(_http_scope(), _receive, _recording_send(sent))

    assert (_status(sent), _headers(sent)[b"x-request-id"]) == (500, b"42")


@_FAILING_REQUEST_LISTENERS
async def test_an_exception_listener_answer_leaves_instead_of_a_failing_request_listener(
    failing: _RequestListener,
) -> None:
    journal: list[str] = []
    dispatcher = _journalling_dispatcher(journal)

    async def answer(event: ExceptionEvent) -> None:
        event.set_response(PlainTextResponse("mended", status_code=503))

    dispatcher.add_listener(ExceptionEvent, answer, priority=-100)

    await _behind(failing, dispatcher)(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "exception:RuntimeError",
        "response:503",
        "sent:start:503",
        "finish_request",
        "sent:body:mended",
        "terminate:503",
    ]


async def test_an_answer_failing_after_it_started_sends_nothing_more() -> None:
    journal: list[str] = []
    started = _FailingAnswer(
        {"type": "http.response.start", "status": 200, "headers": []},
        {"type": "http.response.body", "body": b"partial", "more_body": True},
    )
    middleware = _behind(_answering_with(started), _journalling_dispatcher(journal))

    with pytest.raises(RuntimeError, match="boom"):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    assert journal == [
        "request",
        "response:200",
        "sent:start:200",
        "sent:body:partial",
        "exception:RuntimeError",
        "finish_request",
        "terminate:200",
    ]


@pytest.mark.parametrize(
    "failure",
    # What a body limit outside the lifecycle raises from a listener's read past it,
    # and a cancellation: neither is the lifecycle's to answer.
    [HTTPException(status_code=413, detail="Content Too Large"), asyncio.CancelledError()],
    ids=["http-exception", "cancellation"],
)
async def test_a_request_listener_failure_the_lifecycle_leaves_alone_sends_nothing(
    failure: BaseException,
) -> None:
    journal: list[str] = []

    async def raising(_event: RequestEvent) -> None:
        raise failure

    middleware = _behind(raising, _journalling_dispatcher(journal))

    with pytest.raises(type(failure)):
        await middleware(_http_scope(), _receive, _journalling_send(journal))

    name = type(failure).__name__
    assert journal == ["request", f"exception:{name}", "finish_request", "terminate:500"]
