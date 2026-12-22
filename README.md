<div align="center">

# xtr-http-kernel

**Requests turned into responses through events: a request lifecycle for FastAPI applications on the xtr kernel.**

<img alt="python 3.14+" src="https://img.shields.io/badge/python-%E2%89%A5%203.14-3776AB?logo=python&logoColor=white">
<img alt="typed" src="https://img.shields.io/badge/typed-ty%20%2B%20basedpyright-1f6feb">
<img alt="license MIT" src="https://img.shields.io/badge/license-MIT-blue">

</div>

---

## Why?

A web framework routes a request to the function that answers it, and that is the part worth
writing by hand. Everything an application wants *around* that function — a request id on every
response, an uncaught exception written to the log with the request that caused it, a header
keeping a page out of a search index — is not the endpoint's business, and repeating it in each
endpoint is how it comes to be missing from one.

This library puts those between the framework and the endpoint as **events**: a request
announces itself, the response it produced announces itself, and whoever listens contributes.
Listeners are services, so they come from the container with everything else they need.

- 🔁 **The framework stays the framework.** Routes, `Depends`, request bodies, serialization and
  the generated schema are FastAPI's, untouched.
- 🧩 **Listeners are services.** Registered by a bundle, injected like any other collaborator.
- 🪝 **A lifecycle you can join.** Contribute at the request, at the response, at an uncaught
  exception, and once everything has been sent.
- 🪪 **A request id for free.** Every response carries one; every log record made while handling
  carries the same.
- ✉️ **The request and the response as messages.** Ask for them by the
  [HTTP message contract](../xtr-http-message-contracts) and a library that never heard of this
  web framework can read the one and fill in the other.

## Install

```sh
uv add xtr-http-kernel     # the lifecycle, its bundle and setup
uv add xtr-logging         # beside it: the listeners that log
uv add xtr-console         # beside it: the commands that report on the router
uv add "xtr-http-kernel[yaml]"  # api:openapi:export --yaml: the description as YAML
uv add xtr-rate-limiter    # beside it: rate limits on routes, routers and the app
```

Requires Python 3.14.4+. The web framework and the container layer come with the package
itself — this *is* the integration — and so do the
[HTTP message contract](../xtr-http-message-contracts) and
[its implementation](../xtr-http-message): the bridge below is made of them. The three
packages beside it are optional: each is used when it is installed and left alone when not.

## Quick start

Write the application the way FastAPI documents it, list the bundle, and hand the app to
`setup` beside the kernel. The kernel scans the module, so the listener below is registered
without another line:

```python
# app.py
from __future__ import annotations

from fastapi import FastAPI
from xtr_dependency_injection import Kernel
from xtr_event_dispatcher import as_event_listener
from xtr_http_kernel import ResponseEvent, setup
from xtr_http_kernel.bundle import HttpKernelBundle


# A service the container registers, keyed by the event it is annotated with.
@as_event_listener()
def name_the_server(event: ResponseEvent) -> None:
    event.headers["server"] = "bookshop"


app = FastAPI()


@app.get("/books/{isbn}")
async def read_book(isbn: str) -> dict[str, str]:
    return {"isbn": isbn}


kernel = Kernel("app", bundles={HttpKernelBundle: {"all": True}})
setup(app, kernel)
```

Serve it with any ASGI server:

```sh
uv run --with 'uvicorn>=0.45' uvicorn --reset-contextvars --app-dir . app:app
```

`--reset-contextvars` starts each request in a context of its own. A server gives no promise
about the context a request's task starts with: on a kept-alive connection it can be a copy of
an earlier request's, taken while that request was being served. What the xtr libraries keep
per request is safe either way: `setup()` serves every connection in a detached context, in
which every context variable a library registered as per-request state is set back. A context
variable the application itself sets has no such registration: only the server can keep it
from reaching the next request, and the flag is how it is asked to. With it on, a context
variable set before the server started is not seen by a request; pass such a value through the
application's state. Middleware added after `setup()` runs outside the request's unit of work.
An uncaught exception no `ExceptionEvent` listener answered is answered inside the lifecycle,
with the 500 the framework would send, so it carries the request id, the session cookie and
every other header a `ResponseEvent` listener writes. The application's own handler for `500` or
`Exception` runs a second time after that, outside the request's unit of work: write it so it
needs no scoped service — see [Failures nothing answered](#failures-nothing-answered).

```console
$ curl -i localhost:8000/books/0262510871
HTTP/1.1 200 OK
server: bookshop
x-request-id: 5f4e8c1a3b2d4e6f9a0b1c2d3e4f5a6b
content-type: application/json

{"isbn":"0262510871"}
```

The `x-request-id` and the `server` header are the two listeners at work: one shipped with the
bundle, one written above.

## What `setup` does

`setup(app, kernel)` is the one call an application makes. It changes nothing about how the
application's own routes are declared; it adds the routes bundles contribute and wraps two seams
around them:

- **The routes.** `setup` compiles the kernel once — nothing is booted and no service is built
  — and adds its [route table](#routes) to the application with the framework's own
  `include_router`. From then on the application holds every route it serves, so whatever
  reads its routes — the [router commands](#router-commands), the API description,
  `url_path_for` — sees them all without starting it. Configuration and the environment are
  therefore read when `setup` runs, and a contributed route colliding with one the application
  declared itself fails right there.
- **The lifespan.** The first start of the application's lifespan boots the kernel `setup`
  compiled; every later start builds it afresh — a built container boots once, and a test starts
  the application many times. Each attaches the container so the injection markers resolve in
  routes. The application's own lifespan runs inside, its state passing through untouched; on
  the way out the container is detached and shut down.
- **One middleware.** Added when `setup` is called, so **call it before the first request** —
  after the routes and the application's own middleware is fine. Each life fetches the
  [middleware stack](#middleware-from-a-bundle) the kernel's bundles contributed and runs every
  request through it, inside the request scope the scoped services live in.

An application that has already started refuses new middleware; the framework's own error
surfaces then, rather than a request running without its lifecycle.

## The lifecycle

Every request goes through the same events, and a listener joins wherever it has something to
contribute. Each is dispatched at most once, however the request went, and each carries the
request as a message — the served request below — plus `state`, the per-request state bag the
framework's own `request.state` wraps: what a listener puts there, the framework and every other
listener read:

| Event | `KernelEvents` | When | What a listener may do |
|---|---|---|---|
| `RequestEvent` | `REQUEST` | it arrived, nothing has looked at it | read it, or `set_response(...)` to answer instead of the application |
| `ResponseEvent` | `RESPONSE` | a response is about to start | assign `status_code`, change `headers` in place |
| `ExceptionEvent` | `EXCEPTION` | handling raised, nothing was sent | read `exception`, or `set_response(...)` to answer with it — an `Exception` only: a cancellation, interrupt or exit is announced and goes on |
| `FinishRequestEvent` | `FINISH_REQUEST` | handling finished — **on every path** | put away what the request set up |
| `TerminateEvent` | `TERMINATE` | everything was sent | work worth doing once the caller has their answer |

`RequestEvent.set_response` and `ExceptionEvent.set_response` stop the event: the listeners
after them do not run, because the request has been dealt with. A response is streamed, so
`ResponseEvent` carries no body — only the head, which has not left yet, so a listener owns
exactly `status_code` and `headers`. A listener wanting to answer with a body of its own does
so at the request or the exception, where nothing has been sent.

`ExceptionEvent` fires only while nothing has been sent. Once the response has started, a
failure part-way through the body cannot be turned into a response, so the exception goes back
out as it arrived. Before that, a failure no listener answers is answered by the lifecycle with
a 500 and then goes back out as well — see [Failures nothing answered](#failures-nothing-answered).
`FinishRequestEvent` runs on every path, which is what makes it the place to close what a
request opened; `TerminateEvent` carries the status that actually left, `500` when a
cancellation, an interrupt or an exit left before the response started.
Every path includes a file a server sends whole (`http.response.pathsend`), a client gone
mid-stream and a request listener that raised. `ResponseEvent` is dispatched once per
request: when one of its listeners raises, the answer sent in its place goes out without it.

The finish and terminate listeners, and closing what the request opened, run to their end
even when the request is cancelled — a disconnect, a server's deadline. Each runs in a task of
its own, in a copy of the request's context (a listener cannot reset a context variable set
earlier in the request), and is given 30 seconds; one still running then is cancelled with a
`TimeoutError`. Keep a slow follow-up out of them: hand it to a message bus.

Events are keyed by the qualified name of their class, so a listener declared on a typed
parameter and one registered under the matching `KernelEvents` constant are the same
registration. The constants exist for the places a class cannot be written — a listener whose
event is chosen at runtime, a subscriber mapping names to methods:

```python
from xtr_event_dispatcher import as_event_listener

from xtr_http_kernel import KernelEvents, ResponseEvent


# Declared for a container to register, keyed by the annotated event…
@as_event_listener(priority=100)
def keep_it_out_of_the_index(event: ResponseEvent) -> None:
    event.headers["x-robots-tag"] = "noindex"


# …or registered by hand, under the same name.
dispatcher.add_listener(KernelEvents.RESPONSE, keep_it_out_of_the_index, priority=100)
```

### Failures nothing answered

An `Exception` raised before the response started — by the application, by a `RequestEvent`
listener, or by the response a request listener answered with — is announced to the
`ExceptionEvent` listeners, which may answer it. One none answered is answered inside the
lifecycle with the 500 the framework's own error handling would send, chosen the same way:

- when the application runs with `debug=True` (`FastAPI(debug=True)`), the framework's
  traceback page — HTML for a client accepting `text/html`, plain text otherwise;
- else the application's handler registered for `500` or `Exception` — the one registered last
  when both are, as the framework keeps it;
- else `Internal Server Error` in plain text.

That answer goes through `ResponseEvent` like any other, so it carries the request id, the
session cookie and every header a response listener writes; `FinishRequestEvent` and
`TerminateEvent` follow with its status. The exception is then raised on, so the server still
logs it and a test client that raises application exceptions still raises it.

On its way out, the framework's outermost error handling sees the exception again. It sends
nothing — the response already left — but it calls the application's handler a second time,
after `TerminateEvent` and outside the request's unit of work. So a handler for `500` or
`Exception` must not need scoped services, and must not do anything it cannot do twice. To
answer a failure with a body of your own, inside the unit of work and exactly once, answer it
from an `ExceptionEvent` listener.

The traceback page styles itself with an inline `<style>` and folds its frames with an inline
`<script>`: an enforced content security policy that allows neither blocks both, leaving the
page unstyled, every frame shown and none foldable. The traceback itself is still readable.

An HTTP exception reaching the lifecycle — raised past the framework's own handling of them —
is left to the layer it was raised for: a read past `max_body_size` is still answered 413 (see
[Configure](#configure)). A cancellation, an interrupt or an exit is never answered.

## What FastAPI already does

The lifecycle deliberately stops at the endpoint's door. FastAPI **routes** the request,
**resolves the endpoint's arguments** — path and query parameters, request bodies, `Depends`
and container markers alike — and **serializes** the return value, and it does all of that
better than a re-implementation would. So there is no controller event, no
controller-arguments event and no view event: the moments those would name are the framework's,
and the generated OpenAPI schema stays the framework's too.

What is left for the lifecycle is everything *around* the endpoint — the id, the log line, the
header, the unit of work — and that is all it does.

## The request and the response as messages

A library that reads a request and fills in a response should not have to know which web
framework the application runs on. It takes the
[HTTP message contract](../xtr-http-message-contracts) — `ServerRequestInterface`,
`ResponseInterface` — and this package hands it the request being served and a response to
answer with. An endpoint asks for the same two, naming the bridge's own `Response` where the
contract would do, so that what it returns is the type it declares:

```python
from xtr_dependency_injection import Injected
from xtr_http_message_contracts import ServerRequestInterface

from xtr_http_kernel.bridge import Response


@app.post("/tokens")
async def issue(
    request: Injected[ServerRequestInterface],
    response: Injected[Response],
) -> Response:
    _ = await response.get_body().write(await issuer.issue(request))
    return response.with_status(201).with_header("content-type", "application/json")
```

- **The served request, read through the connection.** The request the events carry is the
  message package's own `ServerRequest`, born connected over the bridge's `ServedConnection`:
  its head — method, URI, headers, cookies, query parameters, environment parameters, protocol
  version — is read straight off the connection, and its body is one lazy stream. Nothing is
  read off the wire until a listener or an endpoint reads that stream; the first read
  materialises the whole body once, parsing it per its content type on the way, and every later
  read is served out of the buffer, seekable and rewindable. One instance is parked on the
  connection's scope, so the events, the scoped `server_request` service and a route's injected
  message are all the same object.
- **A listener that reads the body drains the wire** — so the application is handed a `receive`
  that replays the buffered bytes, and its routes read the body the caller sent as if nobody
  had. A request no listener reads passes its original channel through untouched: nothing is
  buffered unless something asks to read it.
- **The parsed body answers by the time an endpoint asks.** A body that has a parsed side — a
  form, JSON — is materialised before the container hands the message to a service or an
  endpoint, so `get_parsed_body()` and `get_uploaded_files()` answer what the message contract
  promises, unconditionally, for every consumer written against it. A body with no parsed side
  is left unread. The events carry the message as it stands: a listener that asks for fields
  reads the body stream first, and the reading parses — the one place the contract's wording
  still needs that order, and a listener is the one consumer that can await.
- **The attributes are live.** `get_attributes()` reads the matched route's path parameters as
  they are now — routing fills them after the message exists. The `with_*` members return plain
  copies: immutable snapshots of the message as it stands, so a change a listener makes never
  reaches the connection.
- **Once per request.** Both the request and the response are `lifetime="scoped"`, so every
  endpoint, dependency and service of one request sees the same request message and the same
  response. `RequestInterface` and `MessageInterface` lead to the same build, so a parameter
  typed by any of the three gets it.
- **One response, two names.** `xtr_http_kernel.bridge.Response` and `ResponseInterface` lead to
  that same build: an endpoint asks for the class and declares it returns it — parameter and
  return annotation the same type, nothing to narrow and nothing to configure — while a library
  that knows only the contract asks for `ResponseInterface` and is handed that very response.
- **Returned as it is.** The injected response is `xtr_http_kernel.bridge.Response`: an
  HTTP message *and* a FastAPI response. Return it and it goes out — status, headers and
  body read at the moment of sending, so a body written through
  `await response.get_body().write(...)` after the response was handed over is the body on the
  wire. Assigning `response.body = ...` sets the body too; the body is read back through the
  message, with `await response.get_body().get_contents()`. The request id header and every
  `ResponseEvent` listener still apply to it, like any other response.
- **Every response in an application comes from one of those two.** Either it is the injected
  response, or the injected response factory made it — and every response that factory makes,
  and every response a `with_*` on either of them returns, is that same class. So there is
  nothing to configure: no default response class, no encoder registration, no route class of
  its own. Returning one is the whole of it. A route that makes responses of its own asks for
  `ResponseFactory`, the class, and stays typed through every `with_*`;
  `ResponseFactoryInterface` is the same service, for a library that knows only the contract.
  **Never build an `xtr_http_message` response or an `xtr_http_message.factory.HttpFactory` in
  code that serves a request:** those concrete classes know nothing of this web framework, so
  one of them returned from a route is not a response the framework can send. They are for code
  *outside* a served application — a test, a worker, a console command — and a message that
  arrived from there is sent by [converting it](#building-and-converting-messages).
- **Annotate the return `-> Response`.** FastAPI reads the return annotation to build the
  schema, and the class above is a response of its own, so the framework sends it rather than
  making a schema of it. A bare `ResponseInterface` annotation fails the route at definition,
  which is the framework telling you it cannot make a schema of a contract — so a route
  annotates the class at both ends and a strict type checker is satisfied with no narrowing.
- **Values are the framework's own.** `get_query_params()` and the parsed body of a submitted
  form are FastAPI's own `QueryParams` and `FormData`, handed over rather than copied: `["a"]`
  is the last value and `getlist("a")` is every value, and a bracketed name such as `items[]`
  is that name, literally. Uploaded files wrap what the framework parsed where it lies, so
  nothing is copied; a field submitted with no file reports `UploadError.NO_FILE`.
- **Per-request services only.** A service that takes a `ServerRequestInterface`, a `Response`
  or a `ResponseInterface` must be `lifetime="scoped"` or transient. A singleton would hold the
  request or the response of whichever request happened to build it, so the container refuses
  one at build time, naming the parameter.
- **A socket has no request message.** On a WebSocket route, asking for one raises
  `UnsupportedConnectionError`: take the framework's own `websocket: WebSocket` instead.

Nothing about FastAPI's own `Form`, `File`, `Body`, query and JSON parameters changes, with or
without these on the route — including its `422` bodies.

### Building and converting messages

The bundle also registers the six factories of the message contract, so a library can build a
message of its own: `RequestFactoryInterface`, `ServerRequestFactoryInterface`,
`StreamFactoryInterface`, `UploadedFileFactoryInterface` and `UriFactoryInterface` are answered
by [xtr-http-message](../xtr-http-message)'s `HttpFactory`, and `ResponseFactoryInterface` by
this package's `ResponseFactory` — so a response made through it is returnable as it is, like
the injected one.

Take those factories by their interfaces and the application decides what is behind them.
Reaching past them — `xtr_http_message.Response(...)`, `HttpFactory()` — in code that serves a
request gets you a message the framework cannot send, and is the one thing to avoid here. Those
classes are what a test, a worker or a console command builds, where there is no request being
served and no response to return.

Two more services cross between a message and the framework, for the times you hold the wrong
one:

| Service | Does |
|---|---|
| `HttpMessageFactoryInterface` | `serve(request)`: the framework's own request, as a served request — a read-through view nothing has read the body of; `await create_request(request)` and `create_response(response)`: the framework's own, as messages read whole |
| `StarletteHttpFactoryInterface` | `await create_request(message, streamed=False)` and `await create_response(message, streamed=False)`: a message, as the framework's own |

A response that arrived from outside the application — one a worker built with
`xtr_http_message.Response(...)`, say — is sent by converting it with
`await StarletteHttpFactoryInterface.create_response(...)`; `streamed=True` sends the body in
chunks instead of whole. That conversion is for a message that *came from elsewhere*; a response
the application itself is answering with comes from the injected `ResponseFactoryInterface` or is
the injected `ResponseInterface`, and needs no conversion at all.

Neither direction alters what it is handed: where it cannot carry something across, it says so.
`create_response(response)` refuses a response that streams its body with
`StreamedResponseBodyError`, because reading that body would consume it and leave the response
with nothing to send — build the message from the content being streamed instead. It refuses a
response declaring a `Content-Range` with `RangedResponseBodyError` for the mirror reason: which
bytes of the file that header names is settled where the response is sent, so the message would
carry the whole file under a header saying it carries one part of it.
`StarletteHttpFactoryInterface.create_request(message)` refuses a cookie a `Cookie` header
cannot carry unchanged with `InvalidCookieError`, naming it: the cookies of a message are a
plain mapping nothing checked on the way in, and a value holding `;` would be read back as
further cookies of its own.

## Scoped services

A service registered `lifetime="scoped"` is built once per request and **released after the
response has been sent** — FastAPI's own timing for a dependency's cleanup. A service that
opens a unit of work per request therefore commits or rolls back once the caller has their
answer, and a generator factory's cleanup runs then. Put cleanup that must survive an error in
a `finally`: the engine throws a scope's error into the generator, so a commit that fails
raises there, and — with the logging listeners active — that failure is written to the log
against the request that caused it, like any other uncaught exception.

A WebSocket or a streamed (SSE) response is one request: its unit, and every scoped service it
built — a database session, the connection that session holds — lives as long as the
connection. Open a unit per message for work that should not share one.

Each request's own state lives in the ASGI scope's `state`, which the server copies for every
request; uvicorn and hypercorn do. Under another server, confirm it copies it — a shared one
would share the request id and the security state between requests.

Nothing else is reset between requests. A service built for the application's life is shared
by every request, including the ones in flight at the same time, so the lifecycle clears no
state when a request begins or ends: a reset would wipe what a concurrent request is halfway
through. A service that must not outlive one request says so with `lifetime="scoped"`, and one
that remembers something per caller keys it by the caller instead of holding only the last.

## Listeners shipped

The bundle registers these; which ones depend on what is installed and active:

| Listener | Events | Active when | Does |
|---|---|---|---|
| `RequestIdListener` | `RequestEvent`, `ResponseEvent` | always | mints a `uuid4().hex` — or keeps a well-formed incoming id, where `trust_request_id` says to — puts it on the request's state bag, binds it to the log context when logging is around, and echoes it on the response |
| `DisallowRobotsIndexingListener` | `ResponseEvent` | always | stamps `X-Robots-Tag: noindex` on every response, when the config turns it on |
| `ErrorLoggingListener` | `ExceptionEvent` | logging bundle active | writes every uncaught exception to the request channel — `info` for a cancellation, an interrupt or an exit, and for a status below 500 (the caller's doing, so a scanner cannot flood the error log), `critical` otherwise — leaving the response to whoever answers it |
| `RateLimitHeadersListener` | `ResponseEvent` | rate limiter bundle active | writes the `X-RateLimit-*` headers of the [rate limit](#rate-limits) that speaks for the response — the one a route's limit left on the request's state bag — and makes it private |
| `LocaleListener` | `RequestEvent` | always | settles the [request's locale](#the-request-locale) on its state bag — the default, or the one `Accept-Language` asks for |
| `LocaleAwareListener` | `RequestEvent` | always | tells every service tagged `kernel.locale_aware` the request's locale; one refusing it with `ValueError` gets the default |
| `ContentLanguageListener` | `ResponseEvent` | always | writes `Content-Language` when the config says to, and adds `Accept-Language` to `Vary` when the locale was negotiated |

The request's [logging unit of work](../xtr-logging#units-of-work) is not a listener: the
logging bundle's `LogUnitParticipant` opens it with the request's unit of work and closes it
with that unit, so every record made while handling — the request id included — belongs to the
request.

## The request locale

Every request is answered in one locale, kept on its state bag under `locale`
(`request.state.locale`) and told to every service implementing `LocaleAwareInterface` from
xtr-translation-contracts — the bundle tags them `kernel.locale_aware` itself. Such a service
keeps the locale in a context variable, so concurrent requests never see each other's.

- **The default** — `default_locale`, for every request nothing else names a locale for.
- **The client's** — with `set_locale_from_accept_language`, the language the
  `Accept-Language` header wants most among `enabled_locales` (or as asked, when none is
  enabled). The response then carries `Vary: Accept-Language`, whatever the header said.
- **The route's** — a route with a `_locale` path parameter and the `RouteLocale` dependency
  names its locale outright, overriding the header, and its response no longer varies on it:

```python
from fastapi import APIRouter
from xtr_http_kernel.routing import RouteLocale

localized = APIRouter(prefix="/{_locale}", dependencies=[RouteLocale()])
```

A route's locale outside non-empty `enabled_locales`, malformed, or longer than 35 characters
is answered 404. The locale settles in a `RequestEvent` listener, before routing; a route's
`_locale` is only known after it, which is why it is a dependency. With
`set_content_language_from_locale`, every response names its language in `Content-Language`
(`fr_CH` as `fr-CH`) unless the application set one. The bundle publishes the default and the
enabled locales as the `http_kernel.default_locale` and `http_kernel.enabled_locales`
parameters, for another bundle to follow.

## Rate limits

With [xtr-rate-limiter](../xtr-rate-limiter) installed beside this package, a route, a router or
the whole application can be held to a limiter configured in that package's bundle.
`RateLimited` is one declaration, written as a decorator or wherever the framework takes a
dependency:

```python
from fastapi import APIRouter, FastAPI, Request

from xtr_http_kernel.rate_limiter import RateLimited

app = FastAPI(dependencies=[RateLimited("global")])  # every route


@app.get("/books")
@RateLimited("api", expose_headers=True)  # below the route decorator
async def list_books() -> list[Book]: ...


def by_username(request: Request) -> str:
    return request.headers.get("x-username", "anonymous")


@app.post("/login", dependencies=[RateLimited("login", key=by_username, methods="post")])
async def login() -> None: ...


reports = RateLimited("reports")(APIRouter(prefix="/reports"))  # before its routes
app.include_router(admin, dependencies=[RateLimited("admin")])  # or when included
```

- **Where it runs.** After routing and before the endpoint: routing is the framework's, so the
  limit is a dependency rather than a lifecycle listener, and runs in the framework's order —
  the application's, the routers', then the route's. As a decorator it must sit **below** the
  route decorator, which reads the endpoint when the route is declared; a router must be
  limited **before** routes are added, since each route copies its router's dependencies.
- **What a request is counted under.** `key` is a string, or a function of the request —
  awaited when it returns an awaitable. By default: the client's address, the method and the
  route's path template — `/books/{isbn}`, so asking for another book never earns a fresh
  limit. Behind a proxy the address is the proxy's unless the server trusts its forwarded
  headers (uvicorn's `--forwarded-allow-ips`).
- **`tokens`** a request consumes, and **`methods`** limited — every one when empty; `GET` also
  limits `HEAD`.
- **A refusal** is answered `429 Too Many Requests` with `Retry-After`, raised as
  `TooManyRequestsError` — the framework's own HTTP exception, so an exception handler
  registered for it reshapes the body. A `RateLimitExceededEvent` naming the limiter and the key
  is dispatched first. Limits consulted before a refusal keep their spend.
- **Headers.** With `expose_headers=True` the response carries `X-RateLimit-Limit`,
  `X-RateLimit-Remaining` and `X-RateLimit-Reset`, in calls rather than tokens, for the limit
  closest to refusing among those exposing theirs; a refusing limit always speaks, and one that
  keeps its state to itself leaves the response without them. The response is made private, so
  a shared cache never serves one caller's count to another.
- **The published schema** is untouched: the limit never appears as a parameter.

A limiter the application did not configure fails the request with `UnknownRateLimiterError`,
naming the ones it did. To limit by hand — throttling logins only on failure, say — inject the
limiter by name like any service:

```python
from typing import Annotated

from xtr_dependency_injection import Target
from xtr_rate_limiter import RateLimiterFactoryInterface


@app.post("/login")
async def login(
    limiter: Annotated[RateLimiterFactoryInterface, Target("login")],
) -> None:
    limit = limiter.create(username)
    if not (await limit.consume(0)).is_accepted():
        raise TooManyAttempts
    ...
```

## Profiler

A profile is what happened during one request, kept for a development tool to show: the
request and the response, a timeline of where the time went, every log record, every listener,
the route, the exception. Profiling is **off by default** — a profile holds every request's
headers, cookies and state — and turned on by `HttpKernelConfig.profiler`, or by the
[web profiler](../xtr-web-profiler)'s bundle wherever that is listed, which also draws the
profiles.

```python
from xtr_dependency_injection import configure

from xtr_http_kernel.bundle import HttpKernelConfig, ProfilerConfig


@configure
def http_kernel() -> HttpKernelConfig:
    return HttpKernelConfig(profiler=ProfilerConfig(enabled=True))
```

With it on, every request is profiled as its response starts, and the response names its
profile in `X-Debug-Token`. What settles later — the whole duration, the records logged while the
body streamed, the last events — is added once everything has been sent, and the profile is then
written in a worker thread, so the caller never waits for the disk. A request whose handling raised
before any response started is profiled as the 500 the server answered with.

- **Per request, whatever runs at once.** Each request's data is its own: the collectors return
  what they kept rather than holding it, the timeline is timed per request, and the event trace
  and the log records are kept per unit of work.
- **The profiler's own pages are not profiled**: `excluded_paths` leaves out `/_wdt` and
  `/_profiler` by default.
- **On demand.** `collect=False` with `collect_parameter="profile"` profiles only a request
  carrying `?profile=1` (or a state entry of that name); `only_exceptions=True` keeps only the
  failures.
- **Kept two days**, as gzipped JSON under `<cache_dir>/profiler/` — `storage_path` moves them —
  found through an index read newest first; about one write in ten deletes the expired ones.

| `ProfilerConfig` field | Default | What it sets |
|---|---|---|
| `enabled` | `False` | whether requests are profiled at all |
| `collect` | `True` | profile a request unless it asks otherwise |
| `collect_parameter` | `None` | a query parameter or state key whose boolean value turns profiling on or off for that request |
| `only_exceptions` | `False` | keep only requests whose handling raised |
| `excluded_paths` | `("^/_(wdt\|profiler)",)` | regular expressions; a matching path is not profiled |
| `excluded_status_codes` | `()` | statuses a profile is not kept for |
| `storage_path` | `None` | where profiles are kept; `None` is `<kernel.cache_dir>/profiler` |
| `lifetime_seconds` | `172800` | how long a profile is kept |

Read a profile back through the `Profiler` service — `await profiler.load_profile(token)`,
`await profiler.load_profile_from_response(response.headers)`, `await profiler.find(ip, url,
limit, method, start=, end=, status_code=)` (a `url` starting with `!` excludes) — or straight
from `FileProfilerStorage(folder)` in a test. `profiler.disable()` leaves the current request
unprofiled, and `enable()` profiles it, whatever the other requests do.

The core collectors, each a panel of the web profiler:

| Collector | Keeps |
|---|---|
| `request` | method, URI, headers, query, cookies, path parameters, an already-parsed body, state; the response's status and headers; a `curl` command. Credentials are kept as `******` |
| `time` | the duration, and every event the request's [stopwatch](../xtr-stopwatch) section timed: the section, the application's handling (`controller`), each event listener |
| `memory` | the process's peak memory |
| `ajax` | nothing: the browser lists the page's background requests |
| `exception` | the exception, its chain of causes, and each frame's source and local variables |
| `logger` | every record of the request — in debug mode, with the logging bundle active. A context entry named like a credential is kept as `******` |
| `events` | the listeners called and not called, and the events nobody heard — in debug mode, where the dispatcher is traced |
| `router` | the route that answered, and a redirect's target |
| `config` | the Python version, the environment, the active bundles, the xtr packages installed |

In debug mode with the logging bundle active, the bundle adds a handler named `profiler` to the
logging configuration — a `DebugHandler` keeping the records of each unit of work that began
recording — which the `logger` collector reads. The collector begins it as a profiled request
arrives, so a request that is not profiled, a command or a worker keeps no record.

### Writing a collector

A collector implements `DataCollectorInterface` — a `name`, and `collect(profiled)` returning
what it keeps as plain data — and `LateDataCollectorInterface` when more of it settles once the
response has left. `profiled` is a `ProfiledRequest`: the request as a message, the response's
status and headers, the request's state bag and the exception, if any. Something happening while
the request is handled records itself — on a traced service, on the state — and the collector
reads it; `clone_var(value)` turns any object into a tree the panel shows.

```python
from xtr_http_kernel.data_collector import DATA_COLLECTOR_TAG, ProfiledRequest, clone_var


class CartCollector:
    @property
    def name(self) -> str:
        return "cart"

    def collect(self, profiled: ProfiledRequest) -> dict[str, object]:
        return {"cart": clone_var(profiled.state.get("cart"))}


# in a bundle's load_extension
services.set(CartCollector).add_tag(
    DATA_COLLECTOR_TAG, name="cart", template="@shop/collector/cart.html.j2", priority=250
)
```

The tag names the collector, the template showing its panel, and a `priority` — higher first,
in the toolbar and in the menu; `request` is `335`, `config` is `-255`. The template is
`"@<bundle name>/<path under the package's templates folder>"`, a name [xtr-jinja](../xtr-jinja)
resolves: `@shop/collector/cart.html.j2` is `templates/collector/cart.html.j2` of the package whose
bundle is named `shop`, unless the application keeps a copy in `templates/bundles/shop/`. The web
profiler's README says [how a panel template is written](../xtr-web-profiler#writing-a-panel).

#### Recording while the request is handled

A library whose work happens during the request — statements run, messages dispatched, calls
made — records it into a `RequestTrace` and has its collector read the trace back. One process
serves many requests at once, so the trace keeps each request's entries in that request's own
context, a worker thread running a synchronous endpoint included; outside a profiled request,
`record` does nothing, and the instrumentation costs a lookup.

The collector implements `TracingDataCollectorInterface` as well: the profiler calls its
`begin_request()` once it has decided the request is profiled, and that starts the trace afresh.

```python
from xtr_http_kernel.data_collector import ProfiledRequest, RequestTrace


class CartCollector:
    def __init__(self) -> None:
        self._added: RequestTrace[str] = RequestTrace("cart_added")

    @property
    def name(self) -> str:
        return "cart"

    def begin_request(self) -> None:
        self._added.begin()

    def record(self, sku: str) -> None:  # called by the cart while the request is handled
        self._added.record(sku)

    def collect(self, profiled: ProfiledRequest) -> dict[str, object]:
        return {"added": list(self._added.entries())}
```

A bundle registers such a collector only when requests are profiled. `profiling_active(builder)`
answers it from `load_extension`, whatever order the bundles load in; import it only once the
http kernel's bundle is active, so the library keeps working without the http kernel installed:

```python
from xtr_dependency_injection import bundle_active

if bundle_active(builder, "http_kernel"):
    from xtr_http_kernel.bundle import profiling_active

    if profiling_active(builder):
        register_profiler(services)
```

## Use in an application

Everything adding this package to an application on
[xtr-dependency-injection](../xtr-dependency-injection) takes — and, read backwards, what
removing it undoes.

- **Install** — `uv add xtr-http-kernel`; install [xtr-logging](../xtr-logging) beside it for
  the listeners that write to a log, [xtr-console](../xtr-console) for the commands that report
  on the router, [xtr-rate-limiter](../xtr-rate-limiter) for the [rate limits](#rate-limits).
  `uv add "xtr-http-kernel[yaml]"` lets `api:openapi:export --yaml` write YAML.
  None is needed to serve requests. The
  [HTTP message contract](../xtr-http-message-contracts) and
  [its implementation](../xtr-http-message) come with the package: the
  [messages](#the-request-and-the-response-as-messages) are part of what it does. So does the
  parser a submitted form with files in it is read with: building the request as a message
  asks the web framework for the form behind every multipart body, and the framework refuses
  outright where that parser is missing.
- **Recipe** — `uv run xtr-recipes recipes:sync` does the *Activate* and *Configure* steps below:
  it lists `HttpKernelBundle` and writes `<app>/config/packages/http_kernel.py` with the bundle's
  own defaults. There is no environment or ignore line to write; it prints the
  `setup(app, kernel)` step, which a recipe cannot make for you.
- **Activate** — `HttpKernelBundle: {"all": True}` in `BUNDLES` in `<app>/config/bundles.py`, imported
  from `xtr_http_kernel.bundle`. Then call `setup(app, kernel)` where the application is built.
- **Brings along** — the [event dispatcher](../xtr-event-dispatcher) bundle always, because the
  lifecycle dispatches through it; the [logging](../xtr-logging), [console](../xtr-console) and
  [rate limiter](../xtr-rate-limiter) bundles whenever those packages are *installed* — they are
  required peers, pulled in and made active without being listed, and left out silently when the
  package is not installed. Listing is not what activates them; installing the package is. No
  bundle comes along for the messages: neither message package ships one, and this bundle
  registers their services itself.
- **Configure** — nothing is required: the recipe writes `<app>/config/packages/http_kernel.py`
  holding the lifecycle defaults — every request a fresh `uuid4` id under `X-Request-Id`, an
  inbound one is not trusted, no robots header, the `request` log channel, and the request and
  the response of a request askable as
  [messages](#the-request-and-the-response-as-messages). Changing what that `@configure`
  function returns changes that — see [Configure](#configure) and
  [Kernel / bundle](#kernel--bundle).
- **Environment** — nothing.
- **Ignore** — nothing.
- **Remove** — drop the `setup(app, kernel)` call, drop the `BUNDLES` entry;
  `uv run xtr-recipes recipes:remove xtr-http-kernel` deletes
  `<app>/config/packages/http_kernel.py`, unless you edited it, in which case it is moved aside
  to `http_kernel.py.removed`. Then `uv remove xtr-http-kernel`.
- **Check** — `debug:bundles` shows `http_kernel` as `listed` and `active`, `event_dispatcher`
  as `required`, and (when those packages are installed) `logging` and `console` as `required`;
  `debug:router` lists the application's routes.

## Configure

`HttpKernelConfig` is a frozen dataclass buildable with no arguments; every field has a
default:

| Field | Default | What it sets |
|---|---|---|
| `request_id_header` | `"X-Request-Id"` | the header the id is read from and echoed on; must be a non-empty HTTP token |
| `trust_request_id` | `False` | mint a fresh id every request; `True` keeps a well-formed incoming one |
| `disallow_search_indexing` | `False` | mark every response `X-Robots-Tag: noindex` |
| `log_channel` | `"request"` | the channel the error listener writes to |
| `middleware_priority` | `0` | where the lifecycle middleware sits among the contributed factories — highest outermost |
| `app` | `None` | the `"package.module:app"` string the router commands load the application from |
| `trusted_hosts` | `()` | the hosts a request may name — `"shop.test"`, `"*.shop.test"`, an address; any other is answered 400. Empty lets every host through |
| `max_body_size` | `10485760` | the most bytes of a request body read, uploads included (10 MiB); more is answered 413. `None` reads any body |
| `profiler` | `ProfilerConfig()` | whether and how requests are profiled — off by default; see [Profiler](#profiler) |
| `default_locale` | `"en"` | the locale a request is answered in when nothing names another; see [The request locale](#the-request-locale) |
| `enabled_locales` | `()` | the locales a request may be answered in, the first choice first; empty allows every locale |
| `set_locale_from_accept_language` | `False` | answer in the language `Accept-Language` asks for, among `enabled_locales` |
| `set_content_language_from_locale` | `False` | name the request's locale in a `Content-Language` header on every response |

The constructor refuses values the lifecycle would silently misread: a `request_id_header` that
is not an HTTP token, an empty `log_channel`, an `app` that is not exactly one module and one
attribute around a single `:`, a trusted host that names no host, a malformed locale, or a
`default_locale` that non-empty `enabled_locales` leave out, each raise `InvalidArgumentError`
— also a `ValueError`.

`trusted_hosts` entries are lowercased, and matched against the `Host` header as the client
sent it, port left out: a browser always sends the host in lowercase, and a `Host` header
written in capitals matches no entry. A request
naming another host — or a `Host` header that names none — is answered `400 Invalid host
header` just outside the lifecycle, so none of its events run and no request id is minted for
it. A health check that addresses the server by IP needs that address listed. Without
`trusted_hosts`, a `Host` header the request's URI cannot hold (`a b`, `x/y`) reads as absent:
the URI names the address the server listens on instead — which a firewall matching on the
host then sees.

A failure nothing answered — no `ExceptionEvent` listener set a response — is answered with a
500 inside the lifecycle, so that answer gets `ResponseEvent`: the request id, the session
cookie and every other response header. An application handler for `500` or `Exception`, when
there is one, builds it, and runs once more outside the lifecycle; see
[Failures nothing answered](#failures-nothing-answered).

`max_body_size` is enforced outermost, around the lifecycle, so it bounds every read — a firewall
listener reading a login form before routing as well as the route. A body declared over the
limit by its `Content-Length`, or sent past it, is answered `413 Content Too Large`. That answer
leaves from outside the lifecycle: no `ExceptionEvent` is dispatched for it, and
`TerminateEvent.status_code` is the status the application started with, not the 413. A request
listener's own read past the limit fails that listener, and is announced to the `ExceptionEvent`
listeners like any failure of one; unanswered, it is left to the 413, not answered 500. A
failure the server's `send` raises — a socket gone mid-response — is likewise announced to no
exception listener. FastAPI ignores `Starlette(max_body_size=...)`; to take larger uploads on one
route, mount a Starlette `Router` or `Route` with its own `max_body_size`, which raises the limit
for what it serves. A hand-registered `RequestLifecycleMiddleware` gets neither the host check
nor the body limit: add Starlette's `TrustedHostMiddleware` and `RequestBodyLimitMiddleware`
yourself.

An upload — a `multipart/form-data` body — read through the request message once a route asks
for it is parsed straight off the wire into spooled files; its raw bytes are not kept, so the
message's body is empty and an endpoint calling `await request.body()` after that gets the
framework's "Stream consumed" error. A body the application read itself cannot be read again
from a finish or terminate listener: read it at `RequestEvent`, or through the message.

`trust_request_id` has one prerequisite: a proxy you control in front of the application, which
sets `request_id_header` itself and strips whatever the caller sent. Reached directly, the
caller chooses the id, so it can give two requests the same one — mixing their log records on
purpose, and making the one id an auditor follows useless. Without that proxy leave it off: the
minted id still travels on `request.state.request_id`, on every log record made while handling,
and out on the response, so a caller quoting the response's id names exactly one request. A
caller with its own trace id of a wider system sends it under a header of its own, which an
application reads like any other.

The bundle declares the default `log_channel` on the logging config for you. An application
renaming it must declare the new channel in its own logging configuration — this bundle's
config resolves after logging's, so it cannot declare a name it does not yet know.

## Kernel / bundle

An application using [xtr-dependency-injection](../xtr-dependency-injection) lists
`HttpKernelBundle` in its `app/config/bundles.py`:

```python
# app/config/bundles.py
from xtr_http_kernel.bundle import HttpKernelBundle

BUNDLES = {HttpKernelBundle: {"all": True}}
```

```python
# app/config/packages/http_kernel.py
from xtr_dependency_injection import configure

from xtr_http_kernel.bundle import HttpKernelConfig


@configure
def http_kernel() -> HttpKernelConfig:
    return HttpKernelConfig(disallow_search_indexing=True, app="app.web:app")
```

The bundle registers the lifecycle middleware factory, the listeners, and — when a console
bundle is active — the router commands, plus the
[messages](#the-request-and-the-response-as-messages) and the factories behind them. It
requires the event dispatcher bundle outright, and
the logging and console bundles when installed. Its zero-config path builds and boots with no
application configuration and touches no I/O until a request arrives.

## Middleware from a bundle

The lifecycle middleware is one entry in an ordered chain that any bundle can add to. A bundle
tags a service that builds a middleware — a callable taking the downstream ASGI app and
returning it wrapped — with `MIDDLEWARE_TAG` (`"http_kernel.middleware"`) and an integer
`priority`:

```python
from xtr_http_kernel import MIDDLEWARE_TAG

services.set(compression_middleware).add_tag(MIDDLEWARE_TAG, priority=10)
```

When the kernel is built, the http_kernel bundle orders every tagged factory into a
`MiddlewareStack` — highest `priority` outermost, so it sees the request first; a missing
`priority` counts as `0`, and ties keep registration order. `setup` fetches the stack once per
application life and composes it over the application, inside the request scope. A `priority`
that is not an integer fails the build with `InvalidMiddlewarePriorityError`, naming the
offending definition.

## Routes

Routes are native framework routes, end to end. A package ships them as *route resources* —
named routers its registration functions fill — and an application registers them in its
routes files. **Routing is never imported automatically:** a resource no routes file includes
is not served. The file a package's recipe writes into `<app>/config/routes/` is what
registers its endpoints; deleting the file uninstalls them.

### What a package ships

A route resource is a plain function declared with `@as_route_resource`, filling an
`APIRouter` with the framework's own routes:

```python
from fastapi import APIRouter
from xtr_http_kernel.routing.decorator import as_route_resource


@as_route_resource("books")
def books_routes(router: APIRouter) -> None:
    """Fill the router with the books endpoints."""

    @router.get("/books", name="books_list")
    async def list_books() -> list[str]:
        return ["Dune"]

    @router.get("/books/{book_id}", name="books_show")
    async def show_book(book_id: str) -> dict[str, str]:
        return {"book": book_id}
```

Everything the framework's own decorators take — `dependencies=`, `response_class`,
`openapi_extra`, websockets — a resource takes: there is no layer in between. An endpoint
needing a service declares it `Injected[...]` as anywhere else; a controller is a service
like any other, and an application replaces one the way it replaces any service — its own
definition of the type outranks a bundle's.

The function is found like any other declaration — in the application's scan, or in a module
a bundle scans with `services.load(...)` — and `setup` calls it once per resource with a
fresh router, no services and no side effects: what a package contributes is fixed by the
code that ships it. Several functions may fill one resource; two routes of a resource
claiming one name are refused while staging. A route keeps the name it was declared with —
`url_path_for`, and anything building a URL a stranger keeps, builds it by name — and a
route a deployment turns off keeps answering: its endpoint refuses, and an application that
wants it gone filters it out of the staged router.

### The application's routes files

A routes file is a function declared `@as_routes` in `<app>/config/routes/`, receiving the
application and every staged resource as a native router:

```python
from xtr_http_kernel.routing.decorator import as_routes


@as_routes
def shop(app: FastAPI, resources: Mapping[str, APIRouter]) -> None:
    """Serve the books under /shop, under renamed names."""
    books = resources["books"]
    for route in books.routes:
        route.name = f"shop_{route.name}"
    app.include_router(books, prefix="/shop")
```

The arrangement is native calls on a staged router — before it is included, so nothing
mounted is ever rebuilt:

- **Serve** — `app.include_router(resources["books"])`.
- **Move** — `app.include_router(resources["books"], prefix="/shop")`.
- **Skip** — do not include it; omission is the skip.
- **Leave one route out** — `books.routes = [r for r in books.routes if r.name != "books_show"]`
  before including.
- **Rename the group** — the loop above sets `route.name` (and `route.operation_id`, when the
  description matters); the framework has no name-prefixed include.
- **Replace a route** — declare the application's own before `setup` — the application's
  routes come first — and filter the contributed one out of its resource.

The files run in scan order, and each sees the resources as staged. A resource is included by
the first file including it; a second include of one is refused, as every name of it would
land twice. A mistake is refused at `setup` with an `InvalidArgumentError` naming it: a file
asking for a resource nothing installed contributes, two routes of one resource claiming one
name. The kernel scans only packages, so `config/routes/` needs an `__init__.py`; xtr-recipes
creates it with the first routes file a recipe writes there.

### Collisions with the application's own routes

The application's own routes — the ones declared before `setup` — are never changed, and they
come first: a catch-all or a mount of the application's shadowing a contributed route is the
application's own doing, and `router:match` answers who serves what. What `setup` refuses with
a `RouteConflictError` naming both is the silent kind: a contributed route sharing a name with
one the application declared, so `url_path_for` would guess; a contributed route answering a
method at the path shape of one the application declared — parameters told apart by shape, not
by name; and two contributed routes answering one method and path, the second of which no
request could ever reach.

### Finding where a route is mounted

A routes file may move a package's routes under a prefix or rename them, so a package naming a
route of its own — in a redirect, a link, a published description — finds it by the endpoint
function it calls, not by its name or the path it was declared at. `paths_by_endpoint`, from
`xtr_http_kernel.routing`, maps the endpoint of every route of an application to the path it is
served at, prefixes applied:

```python
from fastapi import APIRouter, FastAPI
from xtr_http_kernel.routing import paths_by_endpoint


async def status() -> dict[str, str]:
    return {"status": "ok"}


router = APIRouter()
router.add_api_route("/status", status, methods=["GET"])
app = FastAPI()
app.include_router(router, prefix="/my-addon")  # what the application's routes file does

assert paths_by_endpoint(app.routes)[status] == "/my-addon/status"
```

An endpoint mounted twice keeps its first path, and a route calling no endpoint — a mount — is
left out, so an endpoint missing from the map is one no routes file included.

## Router commands

With a console bundle active, three commands read the application without serving it — every
route included, since `setup` added the contributed ones when the application was imported:

- **`debug:router`** lists every route in the order routing tries them, prefixes and mounts
  applied.
- **`router:match PATH [--method GET]`** names the route a path reaches, reports a route that
  matches the path but refuses the method as the near miss it is, and fails on a path no route
  answers.
- **`api:openapi:export`** writes the application's OpenAPI description — the one it serves —
  as JSON on standard output, so it pipes and redirects cleanly:

  | Option | |
  |---|---|
  | `-y`, `--yaml` | YAML instead of JSON; needs PyYAML, which the `yaml` extra installs — without it the command says so and fails |
  | `-o`, `--output PATH` | write to the file rather than to standard output |
  | `--spec-version 3` | the OpenAPI version; the application describes itself in 3, and `2` is refused |
  | `--api-gateway` | what an Amazon API Gateway import accepts: every schema renamed to its letters and digits, references following; parameters named with anything but letters, digits and `._$-` dropped; `readOnly` taken off properties |
  | `--filter-tags TAG` | only the operations carrying the tag, repeatable; a path left with none goes, and so does the description of every other tag |

  Applications mounted under the application are not in it: FastAPI leaves them out.

Each takes the application from `--app "package.module:app"`, or from `HttpKernelConfig.app`
when the option is left out, and read it either side of FastAPI's move to lazily included
routers.

## Testing

FastAPI's `TestClient` is unusable here: it leans on a deprecated framework path, and this
package's test suite turns warnings into errors. Drive the application through an ASGI transport
instead, inside its own lifespan so `setup`'s wrapper boots the kernel:

```python
import httpx
import pytest

from app import app


@pytest.mark.anyio
async def test_a_book_carries_a_request_id() -> None:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/books/0262510871")

    assert response.status_code == 200
    assert response.headers["x-request-id"]
```

To swap a service for the span of a test, park the replacements on the application with
`override_services` **before** entering the lifespan, so every kernel booted while the block is
open — every boot hook, every route — sees them:

```python
from xtr_http_kernel.testing import override_services


@pytest.mark.anyio
async def test_it_uses_the_fake_catalogue() -> None:
    with override_services(app, {Catalogue: FakeCatalogue()}):
        async with app.router.lifespan_context(app):
            ...  # requests here resolve the fake
```

A key is a type, or a `(type, qualifier)` pair for a qualified service.
The overrides live on the application itself, so two tests serving one application must not
run at the same time: the block that exits last would restore what the other replaced.

## Errors

Everything this library raises derives from `HttpKernelError`, and carries what went wrong as
typed attributes rather than only a message. All of them are importable from `xtr_http_kernel`
itself, as well as from `xtr_http_kernel.exception`.

| Error | Raised when |
|---|---|
| `InvalidArgumentError` | an `HttpKernelConfig` field holds a value the lifecycle would misread; also a `ValueError` |
| `InvalidCollectorPriorityError` | a `http_kernel.data_collector` tag's `priority` is not an integer; also a `TypeError` |
| `InvalidCollectorTagError` | a `http_kernel.data_collector` tag lacks its `name` or its `template`; also a `ValueError` |
| `InvalidCookieError` | a request message carries a cookie a `Cookie` header cannot carry unchanged — a name that is not a token, or a value holding `;`, a control character or anything beyond visible ASCII; also a `ValueError` |
| `InvalidMiddlewarePriorityError` | a `http_kernel.middleware` tag's `priority` is not an integer |
| `InvalidRateLimitError` | a `RateLimited` takes fewer than one token, limits a router that already has routes, or its key function returns no string; also a `ValueError` |
| `RangedResponseBodyError` | a response being built into a message declares one range of the file it reads its body from, so the message would carry the whole file under a header saying otherwise |
| `ResponseAlreadyAMessageError` | the response being built into a message is the bridge's own, which already is a message: there is nothing to convert, and its body is awaited rather than read |
| `StreamedResponseBodyError` | a response being built into a message streams its body, which cannot be read without consuming it |
| `TooManyRequestsError` | a limiter refused the request — a 429 the framework answers, with `Retry-After` |
| `UnknownRateLimiterError` | a `RateLimited` names a limiter the application did not configure; also a `LookupError` |
| `InvalidTokenError` | a profile token holds anything but letters, digits, `_` and `-`; also a `ValueError` |
| `UnknownCollectorError` | a profile is asked for the data of a collector it does not hold; also a `LookupError` |
| `UnsupportedConnectionError` | something asked for the request as a message while a WebSocket was being served |

The routing layer's errors live in `xtr_http_kernel.routing`, under `RoutingError` — itself an
`HttpKernelError`:

| Error | Raised when |
|---|---|
| `InvalidArgumentError` | a routes file asks for a resource nothing installed contributes, or is `async`; two routes of one resource claim one name; `@as_route_resource` decorates anything but a plain function, or names no resource. Also the library's own `InvalidArgumentError`, so a `ValueError` |
| `RouteConflictError` | `setup` finds a contributed route sharing a name with one the application declared, answering a method at the path shape of one the application declared, or answering a method and path shape another contributed route answers; or a resource included twice |

## Layout

```
xtr_http_kernel/
├── setup.py                        setup(app, kernel), the one call an application makes
├── _staging.py                     stages the resources, runs the routes files, refuses the collisions
├── testing.py                      override_services, for a served application under test
├── bridge/                         the request and the response as HTTP messages, both ways
├── event/                          the five lifecycle events, one class per file
├── kernel_events.py                KernelEvents, the name each of them is dispatched under
├── event_listener/                 the listeners the bundle registers
├── request_lifecycle_middleware.py the middleware that dispatches the events
├── middleware_stack.py             the ordered chain a bundle contributes to
├── middleware_tag.py               MIDDLEWARE_TAG, the tag bundles agree on
├── rate_limiter/                   RateLimited, when xtr-rate-limiter is installed
├── profiler/                       Profiler, Profile, FileProfilerStorage
├── data_collector/                 the collector contracts, clone_var and the core collectors
├── routing/                        as_route_resource, as_routes, the registry, paths_by_endpoint
├── command/                        debug:router, router:match and api:openapi:export
├── exception/                      HttpKernelError, the root of everything this library raises
└── bundle/                         HttpKernelBundle and HttpKernelConfig
```

## Upgrading

What changes for an application moving to 7.0, and how to keep the old behaviour where that is
still possible: [Upgrading to 7.0](../../UPGRADING.md#xtr-http-kernel).

## Development

Developed in the [python-xtr](https://github.com/xterr/python-xtr) monorepo, under
`packages/xtr-http-kernel`; run the commands below from there. The `python-xtr-http-kernel`
repository is a read-only copy, so send issues and pull requests to the monorepo.

```sh
uv sync
uv run ruff check
uv run ruff format --check
uv run basedpyright
uv run ty check
uv run pytest
```

## License

MIT — see [LICENSE](LICENSE).
