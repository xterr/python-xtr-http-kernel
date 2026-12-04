"""The xtr-http-kernel bundle: the request lifecycle, under the container.

The bundle is the integration, never the library: an application drives the
lifecycle itself with :func:`xtr_http_kernel.setup`, and lists this bundle so
the container owns the pieces the lifecycle reaches for — the middleware
factory the setup call composes, and the listeners that give every request
an id, a log record on failure and a unit of work of its own — plus the
bridge, so an endpoint or a per-request service can ask for the request and
the response as HTTP messages.
"""

from __future__ import annotations

from collections.abc import Sequence  # noqa: TC003 — the container reads factory annotations
from typing import TYPE_CHECKING, Final, cast, final, override

# ServiceKey stays a runtime import: it annotates a factory parameter the
# container evaluates when the definitions are emitted.
from xtr_dependency_injection import (
    Bundle,
    ServiceKey,
    ServiceLocator,
    as_bundle,
    bundle_active,
    required_bundle,
)
from xtr_event_dispatcher.bundle import LISTENER_TAG, EventDispatcherBundle

# Read at runtime: the container fills factory parameters from annotations.
from xtr_logging_contracts import LoggerInterface
from xtr_service_contracts import ContainerInterface  # noqa: TC002 — read at runtime, as above
from xtr_translation_contracts import LocaleAwareInterface

from xtr_http_kernel._request_locale import LOCALE_AWARE_TAG
from xtr_http_kernel.event import ExceptionEvent, RequestEvent, ResponseEvent
from xtr_http_kernel.event_listener import (
    ContentLanguageListener,
    DisallowRobotsIndexingListener,
    ErrorLoggingListener,
    LocaleAwareListener,
    LocaleListener,
    RequestIdListener,
)
from xtr_http_kernel.exception import InvalidMiddlewarePriorityError
from xtr_http_kernel.middleware_stack import MiddlewareStack
from xtr_http_kernel.middleware_tag import MIDDLEWARE_TAG
from xtr_http_kernel.routing.decorator.as_route_resource import route_resources_of
from xtr_http_kernel.routing.decorator.as_routes import routes_files_of

from ._messages import register as register_messages
from ._profiler import register as register_profiler
from .http_kernel_config import HttpKernelConfig
from .profiler_pass import ProfilerPass
from .request_lifecycle_middleware_factory import RequestLifecycleMiddlewareFactory
from .route_registry_pass import RouteRegistryPass

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from fastapi import APIRouter
    from xtr_dependency_injection import ContainerBuilder, ServiceConfigurator

    from xtr_http_kernel.middleware_stack import MiddlewareFactory
    from xtr_http_kernel.routing.decorator.as_routes import RoutesFile

__all__ = ["HttpKernelBundle"]

# The request id settles before the default-priority listeners run, so every
# record made while handling carries it.
_REQUEST_ID_PRIORITY: Final = 4096

# The locale settles before the default-priority listeners run, and the services
# working in it are told right after.
_LOCALE_PRIORITY: Final = 16
_LOCALE_AWARE_PRIORITY: Final = 15


@final
@required_bundle(EventDispatcherBundle)
@required_bundle("xtr_logging.bundle:LoggingBundle", ignore_on_invalid=True)
@required_bundle("xtr_console.bundle:ConsoleBundle", ignore_on_invalid=True)
@required_bundle("xtr_rate_limiter.bundle:RateLimiterBundle", ignore_on_invalid=True)
@as_bundle("http_kernel", config=HttpKernelConfig)
class HttpKernelBundle(Bundle[HttpKernelConfig]):
    """Puts the request lifecycle's services under the container."""

    @override
    def build(self, builder: ContainerBuilder) -> None:
        """Collect the route resources and routes files from what is scanned.

        A function declared with ``@as_route_resource`` and a function
        declared with ``@as_routes`` are kept, in scan order; the registry
        pass stores them while the kernel compiles, and ``setup`` stages them
        and mounts what the routes files include. The lists are this build's
        own, so a bundle instance built twice starts from nothing found both
        times.
        """
        resources: list[tuple[str, Callable[[APIRouter], None]]] = []
        files: list[RoutesFile] = []

        def register_resource(obj: object, resource: str, services: ServiceConfigurator) -> None:
            del services
            # Only @as_route_resource writes the marker, after checking the
            # target is a plain function.
            resources.append((resource, cast("Callable[[APIRouter], None]", obj)))

        def register_routes_file(
            obj: object, file: RoutesFile, services: ServiceConfigurator
        ) -> None:
            del obj, services
            files.append(file)

        builder.register_attribute_for_autoconfiguration(route_resources_of, register_resource)
        builder.register_attribute_for_autoconfiguration(routes_files_of, register_routes_file)
        _ = builder.register_for_autoconfiguration(LocaleAwareInterface).add_tag(LOCALE_AWARE_TAG)
        builder.add_compiler_pass(RouteRegistryPass(resources, files))
        builder.add_compiler_pass(ProfilerPass())

    @override
    def prepend_extension(self, builder: ContainerBuilder) -> None:
        """When ``logging`` is active, declare the default request channel on its config.

        The channel name here is the config default: this bundle's own config
        resolves after logging's, so a renamed channel is declared by the
        application in its logging configuration instead.

        In debug mode, a handler keeping each request's records for its
        profile joins the logging configuration too.
        """
        if bundle_active(builder, "logging"):
            builder.prepend_extension_config("logging", _add_request_channel)
            if bool(builder.get_parameter("kernel.debug")):
                # Needs xtr-logging, which the logging bundle being active proves installed.
                from ._profiler_logging import add_debug_handler  # noqa: PLC0415 — optional

                builder.prepend_extension_config("logging", add_debug_handler)

    @override
    def load_extension(
        self,
        config: HttpKernelConfig,
        services: ServiceConfigurator,
        builder: ContainerBuilder,
    ) -> None:
        """Register the middleware factory, the listeners and the commands from ``config``.

        The listeners that write to a log join only when the logging bundle
        is active, and the router commands only when a console bundle is —
        loading their module late keeps the console dependency out of the
        graph of an application that never runs one.
        """
        register_messages(services)
        _ = (
            services.set(RequestLifecycleMiddlewareFactory)
            .set_argument("trusted_hosts", config.trusted_hosts)
            .set_argument("max_body_size", config.max_body_size)
            .add_tag(MIDDLEWARE_TAG, priority=config.middleware_priority)
        )
        _ = services.set(_middleware_stack).set_argument("keys", ())
        _ = (
            services.set(RequestIdListener)
            .set_argument("header", config.request_id_header)
            .set_argument("trust_incoming", config.trust_request_id)
            .add_tag(
                LISTENER_TAG,
                event=RequestEvent,
                method="on_request",
                priority=_REQUEST_ID_PRIORITY,
            )
            .add_tag(LISTENER_TAG, event=ResponseEvent, method="on_response")
        )
        _ = (
            services.set(DisallowRobotsIndexingListener)
            .set_argument("enabled", config.disallow_search_indexing)
            .add_tag(LISTENER_TAG, event=ResponseEvent, method="on_response")
        )
        _register_locale(config, services, builder)
        if bundle_active(builder, "logging"):
            # Needs xtr-logging, which the logging bundle being active proves installed.
            from ._profiler_logging import register_debug_handler  # noqa: PLC0415

            if bool(builder.get_parameter("kernel.debug")):
                register_debug_handler(services)
            _ = services.set(_error_logging_listener(config.log_channel)).add_tag(
                LISTENER_TAG, event=ExceptionEvent, method="on_exception"
            )
        if bundle_active(builder, "rate_limiter"):
            # Reads what the rate-limit dependency leaves on a request; xtr-rate-limiter is
            # installed, since its bundle is active.
            from xtr_http_kernel.event_listener.rate_limit_headers_listener import (  # noqa: PLC0415
                RateLimitHeadersListener,
            )

            _ = services.set(RateLimitHeadersListener).add_tag(
                LISTENER_TAG, event=ResponseEvent, method="on_response"
            )
        if bundle_active(builder, "console"):
            services.load("xtr_http_kernel.command")
        if config.profiler.enabled:
            register_profiler(config, services, builder)

    @override
    def process(self, builder: ContainerBuilder) -> None:
        """Order every tagged middleware into the stack, highest priority outermost.

        Runs after every bundle loaded, so the builder holds every tag. The
        tag's ``priority`` attribute is 0 when absent; ties keep
        registration order.

        Raises:
            InvalidMiddlewarePriorityError: If a tag's ``priority`` is not
                an integer.
        """
        entries: list[tuple[int, int, ServiceKey]] = []
        for order, (key, attributes) in enumerate(
            builder.find_tagged_service_ids(MIDDLEWARE_TAG).items()
        ):
            priority = attributes[0].get("priority", 0)
            if not isinstance(priority, int):
                raise InvalidMiddlewarePriorityError(key, priority)
            entries.append((priority, order, key))
        entries.sort(key=lambda entry: (-entry[0], entry[1]))
        _ = builder.get_definition(MiddlewareStack).set_argument(
            "keys", tuple(key for _, _, key in entries)
        )
        _ = builder.get_definition(LocaleAwareListener).set_argument(
            "names", _alias_locale_aware(builder)
        )


def _register_locale(
    config: HttpKernelConfig, services: ServiceConfigurator, builder: ContainerBuilder
) -> None:
    """Register the listeners settling each request's locale, and publish the locale settings.

    The parameters let another bundle — translation — follow the same default and enabled
    locales without reading this bundle's configuration.
    """
    builder.set_parameter("http_kernel.default_locale", config.default_locale)
    builder.set_parameter("http_kernel.enabled_locales", list(config.enabled_locales))
    _ = (
        services.set(LocaleListener)
        .set_argument("default_locale", config.default_locale)
        .set_argument("enabled_locales", config.enabled_locales)
        .set_argument("use_accept_language", config.set_locale_from_accept_language)
        .add_tag(LISTENER_TAG, event=RequestEvent, method="on_request", priority=_LOCALE_PRIORITY)
    )
    _ = (
        services.set(_locale_aware_listener)
        .set_argument("default_locale", config.default_locale)
        .set_argument("names", [])
        .add_tag(
            LISTENER_TAG,
            event=RequestEvent,
            method="on_request",
            priority=_LOCALE_AWARE_PRIORITY,
        )
    )
    _ = (
        services.set(ContentLanguageListener)
        .set_argument("enabled", config.set_content_language_from_locale)
        .add_tag(LISTENER_TAG, event=ResponseEvent, method="on_response")
    )


def _alias_locale_aware(builder: ContainerBuilder) -> list[str]:
    """Alias every ``kernel.locale_aware`` service under the interface, and return the qualifiers.

    A service decorating another is left out: it answers as the service it
    decorates, which carries the tag itself.
    """
    names: list[str] = []
    for service, qualifier in builder.find_tagged_service_ids(LOCALE_AWARE_TAG):
        if builder.get_definition(service, qualifier).decorates is not None:
            continue
        name = f"{LOCALE_AWARE_TAG}.{len(names)}"
        builder.set_alias(
            LocaleAwareInterface, service, alias_qualifier=name, target_qualifier=qualifier
        )
        names.append(name)
    return names


async def _locale_aware_listener(
    default_locale: str,
    services: ServiceLocator[LocaleAwareInterface],
    names: Sequence[str],
) -> LocaleAwareListener:
    """Provide the listener telling every locale-aware service the request's locale.

    Args:
        default_locale: The locale a service refusing the request's is told instead.
        services: The tagged services, built only when this is.
        names: Their qualifiers, written by the bundle's ``process`` hook.
    """
    return LocaleAwareListener(default_locale, [await services.get(name) for name in names])


async def _middleware_stack(
    container: ContainerInterface, keys: tuple[ServiceKey, ...]
) -> MiddlewareStack:
    """Build the stack by resolving each ordered key through ``container``.

    ``keys`` comes from the bundle's ``process`` hook: the tagged
    definitions, already ordered highest priority first.
    """
    factories = [
        cast("MiddlewareFactory", await container.get(provided, qualifier))
        for provided, qualifier in keys
    ]
    return MiddlewareStack(factories)


def _error_logging_listener(
    channel: str,
) -> Callable[[ContainerInterface], Coroutine[object, object, ErrorLoggingListener]]:
    """Build the factory giving the error listener the ``channel`` logger.

    The channel comes from this bundle's config, so it cannot sit in an
    annotation the way a constant channel could: the factory asks the
    container at build time instead.
    """

    async def error_logging_listener(container: ContainerInterface) -> ErrorLoggingListener:
        return ErrorLoggingListener(await container.get(LoggerInterface, channel))

    return error_logging_listener


def _add_request_channel(config: object) -> object:
    """Declare the default channel through the logging config's own ``with_channels``.

    Duck-typed: this bundle depends on the logging contracts only, never on
    xtr-logging, so it asks the config it is handed rather than importing
    its type.
    """
    with_channels = cast("Callable[[str], object] | None", getattr(config, "with_channels", None))
    default_channel = HttpKernelConfig().log_channel
    return with_channels(default_channel) if with_channels is not None else config
