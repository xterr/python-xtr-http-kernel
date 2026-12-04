"""Two enabled locales, negotiated from the header and named on every response."""

from __future__ import annotations

from xtr_dependency_injection import configure

from xtr_http_kernel.bundle import HttpKernelConfig


@configure
def http_kernel() -> HttpKernelConfig:
    return HttpKernelConfig(
        default_locale="en",
        enabled_locales=("en", "fr", "de"),
        set_locale_from_accept_language=True,
        set_content_language_from_locale=True,
    )
