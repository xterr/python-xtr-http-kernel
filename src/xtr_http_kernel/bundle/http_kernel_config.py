"""Configuration for :class:`~xtr_http_kernel.bundle.http_kernel_bundle.HttpKernelBundle`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from xtr_http_kernel._request_locale import MAX_LOCALE_LENGTH, is_valid_locale
from xtr_http_kernel.exception.invalid_argument_error import InvalidArgumentError

from .profiler_config import ProfilerConfig

__all__ = ["HttpKernelConfig"]

_HTTP_TOKEN: Final = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
"""What a header field name may be made of."""

_TRUSTED_HOST: Final = re.compile(
    r"(\*\.)?[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?(\.[a-z0-9_]([a-z0-9_-]*[a-z0-9_])?)*|\[[0-9a-f:.]+\]"
)
"""A host a request may name: a name or address, ``*.`` and a domain, or a bracketed address."""

_TEN_MIB: Final = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class HttpKernelConfig:
    """What an application may change about the request lifecycle.

    Attributes:
        request_id_header: The header the request id is read from and echoed
            on. Must be a non-empty HTTP token.
        trust_request_id: Whether a well-formed incoming id is kept. Off by
            default, so every request gets a fresh one: a caller can
            otherwise choose the id its own requests are logged under, and
            so collide two requests' records on purpose. Turn it on only
            where a proxy you control sets the header and strips whatever
            the caller sent.
        disallow_search_indexing: Whether every response is marked
            ``X-Robots-Tag: noindex``.
        log_channel: The logging channel the error listener writes to. The
            bundle declares the default channel on the logging config; an
            application choosing another name declares that channel in its
            own logging configuration.
        middleware_priority: Where the lifecycle middleware sits among the
            contributed factories — highest outermost.
        app: The ``"package.module:app"`` import string the console commands
            load the application from, when they need one.
        trusted_hosts: The hosts a request may name in its ``Host`` header —
            exact names, ``*.example.com`` for every subdomain, addresses (a
            long one in brackets) — lowercased, and matched against the
            ``Host`` header as the client sent it, so a header written in
            capitals matches none; any other host is answered 400 before the
            lifecycle starts. Empty, the default, lets
            every host through.
        max_body_size: The most bytes of a request body read, uploads
            included; a request sending more is answered 413. ``None`` reads
            any body. A route taking larger uploads raises its own limit.
        profiler: Whether, and how, requests are profiled; off by default.
        default_locale: The locale a request is answered in when nothing
            names another — and the one a locale-aware service refusing a
            request's locale falls back to.
        enabled_locales: The locales a request may be answered in, the
            application's own first choice first. Empty, the default, allows
            every locale. A route's ``_locale`` outside them is answered 404,
            and the ``Accept-Language`` header is matched against them.
        set_locale_from_accept_language: Whether a request's locale is the
            one its ``Accept-Language`` header asks for, when no route names
            one. Responses then vary on that header.
        set_content_language_from_locale: Whether every response carries a
            ``Content-Language`` header naming the request's locale.

    Raises:
        InvalidArgumentError: When ``request_id_header`` is not an HTTP token,
            ``log_channel`` is empty, ``app`` does not hold exactly one
            module and one attribute around a single ``:``, a trusted host
            names no host, ``max_body_size`` is not positive, a locale is
            malformed or longer than 35 characters, or ``default_locale`` is
            not among non-empty ``enabled_locales``.
    """

    request_id_header: str = "X-Request-Id"
    trust_request_id: bool = False
    disallow_search_indexing: bool = False
    log_channel: str = "request"
    middleware_priority: int = 0
    app: str | None = None
    trusted_hosts: tuple[str, ...] = ()
    max_body_size: int | None = _TEN_MIB
    profiler: ProfilerConfig = field(default_factory=ProfilerConfig)
    default_locale: str = "en"
    enabled_locales: tuple[str, ...] = ()
    set_locale_from_accept_language: bool = False
    set_content_language_from_locale: bool = False

    def __post_init__(self) -> None:
        """Refuse values the lifecycle would silently misread."""
        if not _HTTP_TOKEN.fullmatch(self.request_id_header):
            message = (
                f"request_id_header must be a non-empty HTTP token, not {self.request_id_header!r}"
            )
            raise InvalidArgumentError(message)
        if not self.log_channel:
            message = "log_channel must not be empty"
            raise InvalidArgumentError(message)
        if self.app is not None:
            module, separator, attribute = self.app.partition(":")
            if not (module and separator and attribute) or ":" in attribute:
                message = f'app must read "package.module:app", not {self.app!r}'
                raise InvalidArgumentError(message)
        if self.max_body_size is not None and self.max_body_size <= 0:
            message = f"max_body_size must be positive or None, not {self.max_body_size}"
            raise InvalidArgumentError(message)
        lowered = tuple(host.lower() for host in self.trusted_hosts)
        for host in lowered:
            if not _TRUSTED_HOST.fullmatch(host):
                message = f"trusted_hosts entries must each name a host or *.domain, not {host!r}"
                raise InvalidArgumentError(message)
        # Hosts are matched as the client wrote them, which browsers send lowercased.
        object.__setattr__(self, "trusted_hosts", lowered)
        _check_locales(self.default_locale, self.enabled_locales)


def _check_locales(default_locale: str, enabled_locales: tuple[str, ...]) -> None:
    """Refuse a malformed locale, and a default the enabled locales leave out.

    Raises:
        InvalidArgumentError: When a locale is malformed or too long, or
            ``default_locale`` is not among non-empty ``enabled_locales``.
    """
    for locale in (default_locale, *enabled_locales):
        if not is_valid_locale(locale):
            message = (
                f"locales must be made of letters, digits, '@', '_', '.' and '-', and at most "
                f"{MAX_LOCALE_LENGTH} characters long, not {locale!r}"
            )
            raise InvalidArgumentError(message)
    if enabled_locales and default_locale not in enabled_locales:
        message = (
            f"default_locale {default_locale!r} must be one of enabled_locales {enabled_locales!r}"
        )
        raise InvalidArgumentError(message)
